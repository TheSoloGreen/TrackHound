import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { jobsApi } from '../api/client'
import { apiError } from '../api/errors'
import type { Job } from '../types'
import { formatServerDate } from '../utils/dates'
import { languageName } from '../utils/languages'

type Edit = {
  id: number; job: number; path: string; stage: string; kind: string; created_at: string
  flags: boolean[]; backup?: string; saved?: string; temporary?: string; verified_output: boolean; reverified_by?: number
  last_scanned?: string; file_id?: number | null; backup_sha256?: string; output_sha256?: string
  verified_tracks?: {index: number; role: string; language?: string; codec?: string; is_default: boolean}[]
  jobs?: {id: number; kind: string; status: string; rejected?: boolean; archived?: boolean; message?: string; error?: string; finished_at?: string}[]
}

const actions: Record<string, string> = {
  delete_backup: 'Delete backup', restore: 'Restore', rescan_file: 'File rescan',
  default_audio: 'Set default', remove_audio: 'Edit audio', language_tag: 'Write language tag',
}
const availability: Record<string, string> = {
  found: 'Found · metadata matches', different: 'Found · metadata differs', linked: 'Linked or unsafe',
  unavailable: 'Mount unavailable or permission denied', not_found: 'Not found at the recorded path', unrecorded: 'No backup recorded',
}

export default function EditHistory({jobId, editId, fileId}: {jobId?: number; editId?: number; fileId?: number}) {
  const [params, setParams] = useSearchParams()
  const offset = Math.max(0, Number(params.get('edits_offset')) || 0)
  function page(value: number) {
    const next = new URLSearchParams(params)
    next.set('edits_offset', String(value))
    setParams(next)
  }
  const history = useQuery<{items: Edit[]; more: boolean}>({
    queryKey: ['editHistory', offset, jobId, editId, fileId],
    queryFn: async () => (await jobsApi.history(offset, jobId, editId, fileId)).data,
    refetchInterval: 10000,
  })
  const groups = new Map<string, Edit[]>()
  for (const item of history.data?.items || []) {
    const rows = groups.get(item.path) || []
    rows.push(item)
    groups.set(item.path, rows)
  }
  return <div className="space-y-3 text-sm">
    {(jobId || editId || fileId) && <Link className="action-link" to="/jobs?history=1">Show all edits</Link>}
    {history.isLoading && <p>Loading edit history…</p>}
    {history.isError && <p role="alert">Could not load edit history.</p>}
    {history.data?.items.length === 0 && <p>No edits recorded on this page.</p>}
    {[...groups].map(([path, edits]) => <details id={'edit-' + edits[0].id} key={path}
        open={groups.size === 1 || undefined} className="panel p-4 [overflow-wrap:anywhere]">
      <summary className="font-semibold text-base">{path.split(/[/\\]/).pop()} <span className="muted text-sm font-normal">
        · {edits.length} {edits.length === 1 ? 'edit' : 'edits'} · {formatServerDate(edits[0].created_at)}</span></summary>
      {edits.map(entry => <EditRow key={[entry.id, entry.stage, entry.file_id, entry.last_scanned].join('-')} edit={entry} />)}
    </details>)}
    {(offset > 0 || history.data?.more) && <div className="flex gap-4">
      <button disabled={!offset} className="secondary" onClick={() => page(offset - 25)}>Newer edits</button>
      <button disabled={!history.data?.more} className="secondary" onClick={() => page(offset + 25)}>Older edits</button>
    </div>}
  </div>
}

function EditRow({edit}: {edit: Edit}) {
  const location = useLocation()
  const [intent, setIntent] = useState<'keep' | 'restore'>('keep')
  const check = useMutation({mutationFn: async () => (await jobsApi.availability(edit.id)).data})
  const client = useQueryClient()
  const review = useMutation({ mutationFn: async () => (await jobsApi.review(edit.id)).data })
  const restore = useMutation({
    mutationFn: async (key: string) => (await jobsApi.restore(edit.id, key)).data,
    onSettled: () => {
      review.reset()
      check.reset()
      void client.invalidateQueries({queryKey: ['jobs']})
      void client.invalidateQueries({queryKey: ['editHistory']})
    },
  })
  const cleanup = useMutation({
    mutationFn: async (key: string) => (await jobsApi.deleteBackup(edit.id, key)).data,
    onSettled: () => {
      review.reset()
      check.reset()
      void client.invalidateQueries({ queryKey: ['jobs'] })
      void client.invalidateQueries({ queryKey: ['editHistory'] })
    },
  })
  const disposal = useQuery<Job>({
    queryKey: ['jobs', 'cleanup', cleanup.data?.id],
    enabled: !!cleanup.data?.id && edit.stage !== 'deleted',
    queryFn: async () => (await jobsApi.get(cleanup.data.id)).data,
    refetchInterval: query => !query.state.data || ['queued', 'running'].includes(query.state.data.status) ? 2000 : false,
  })
  const cleanupStopped = disposal.data && ['failed', 'cancelled', 'interrupted'].includes(disposal.data.status)
  const busy = restore.isPending || cleanup.isPending
  const incomplete = ['interrupted', 'review'].includes(edit.stage)
  const pending = edit.jobs?.some(j => ['running', 'queued'].includes(j.status))
  const eligible = edit.file_id !== null && edit.backup && edit.verified_output && (incomplete || edit.stage === 'completed') &&
    !restore.data && (!cleanup.data || cleanupStopped) && !pending
  function begin(next: 'keep' | 'restore') {
    cleanup.reset()
    restore.reset()
    setIntent(next)
    review.mutate()
  }
  const target = edit.path.split(/[/\\]/).pop() + ' · edit #' + edit.id
  return <article className="space-y-3 border-t border-[var(--line)] mt-3 pt-3">
    <div className="flex flex-wrap gap-3 items-center">
      <h3 className="font-semibold">Edit #{edit.id} · {actions[edit.kind] || edit.kind}</h3>
      {edit.file_id && <Link className="action-link" state={{jobs: location.pathname + location.search}}
        data-return-id={'edit-file-' + edit.id} aria-label={'Review file ' + target}
        to={'/files?file_id=' + edit.file_id + '&expanded=' + edit.file_id}>Review file</Link>}
      {edit.file_id && <Link className="action-link" to={'/jobs?history=1&file=' + edit.file_id}>Other edits for this file</Link>}
    </div>
    {!!edit.jobs?.length && <ol className="space-y-2 border-l-2 pl-3 border-[var(--line)]">
      {[...edit.jobs].sort((a,b) => a.id - b.id).map(j => <li key={j.id}>
        {j.archived ? 'Job #' + j.id : <Link className="action-link" to={'/jobs?job=' + j.id}>Job #{j.id}</Link>}
        {' · ' + (actions[j.kind] || j.kind) + ' · ' + (j.rejected ? 'rejected' : j.status.replaceAll('_', ' '))}
        {j.finished_at && <span className="muted"> · {formatServerDate(j.finished_at)}</span>}
        {j.message && <p>{j.message}</p>}
        {j.error && <p className="text-red-700 dark:text-red-400">{j.error}</p>}
      </li>)}
    </ol>}
    {edit.reverified_by && <p>Rescan #{edit.reverified_by} verified the edited tracks and both file checksums. The original job remains in history as failed.</p>}
    {edit.stage === 'deleted' && <p>Backup deletion completed for this edit. The edited file was kept.</p>}
    {edit.stage === 'restored' && <p>Restore completed for this edit.</p>}
    {edit.file_id === null && <p>The file is no longer in the catalog. Check its folder and rescan before reviewing recovery options. Preserve any backups.</p>}
    {edit.last_scanned && <p className="muted">Catalog checked {formatServerDate(edit.last_scanned)}</p>}
    {!!edit.verified_tracks?.length && <p>Verified at that scan · {edit.verified_tracks.map(t =>
      '#' + t.index + ' ' + (t.role === 'music' ? 'Music only' : languageName(t.language)) +
      (t.codec ? ' ' + t.codec : '') + (t.is_default ? ' (default)' : '')).join(' · ')}</p>}
    {edit.backup && !edit.verified_output && <p>Planned backup path (creation unconfirmed) · {edit.backup}</p>}
    {incomplete && <p className="text-amber-700 dark:text-amber-300">Inspect the file and preserve any backups before retrying. Rescan to verify the current tracks.</p>}
    <details id={'paths-' + edit.id} className="muted">
      <summary>Paths, original flags and checksums</summary>
      <p>Media · {edit.path}</p>
      {edit.backup && <p>Recorded backup path · {edit.backup}</p>}
      {edit.temporary && <p>Temporary path · {edit.temporary}</p>}
      {edit.saved && <p>Edited copy path · {edit.saved}</p>}
      <p>Original default audio · {edit.flags.flatMap((flag, i) => flag ? ['#' + i] : []).join(', ') || 'none'}</p>
      {edit.output_sha256 && <p>Edited SHA-256 · {edit.output_sha256}</p>}
      {edit.backup_sha256 && <p>Backup SHA-256 · {edit.backup_sha256}</p>}
    </details>
    <div className="subtle rounded-xl p-3 space-y-1">
      {check.data ? <>
        <p>Edited path · {availability[check.data.source]}</p>
        <p>Backup · {availability[check.data.backup]}</p>
        <p className="muted">Location check only · {formatServerDate(check.data.checked_at)}</p>
      </> : <p className="muted">Current file and backup availability unchecked.</p>}
      {edit.file_id && <button className="action-link" aria-label={'Check file locations for ' + target}
        disabled={check.isPending || busy || pending} onClick={() => check.mutate()}>{check.isPending ? 'Checking…' : 'Check file locations'}</button>}
      {check.error && <p role="alert">{apiError(check.error, 'Unable to check file locations.')}</p>}
    </div>
    {review.isPending && <p role="status">Checking the backup. Verifying a large file can take several minutes.</p>}
    {busy && <p role="status">Rechecking the files before queuing your request…</p>}
    {review.error && <p role="alert">{apiError(review.error, 'Could not check the backup. Check the mount and container log.')}</p>}
    {restore.error && <p role="alert">{apiError(restore.error, 'Could not confirm the restore. Check Jobs before retrying.')}</p>}
    {cleanup.error && <p role="alert">{apiError(cleanup.error, 'Could not confirm deletion. Check Jobs before retrying.')}</p>}
    {cleanupStopped && <p role="alert">Backup deletion {disposal.data?.status}. Check job #{cleanup.data.id} before retrying.</p>}
    {cleanup.data && !cleanupStopped && edit.stage !== 'deleted' && <p role="status">Backup deletion queued as job #{cleanup.data.id}. Check its outcome in Jobs.</p>}
    {restore.data && <p role="status">Restore queued as job #{restore.data.id}. Check its outcome in Jobs.</p>}
    {eligible && !review.data && <div className="flex flex-wrap gap-3">
      <button className="secondary" disabled={review.isPending || busy} aria-label={'Review backup for ' + target}
        onClick={() => begin('keep')}>Review backup</button>
      <button className="action-link" disabled={review.isPending || busy} aria-label={'Restore original for ' + target}
        onClick={() => begin('restore')}>Restore original</button>
    </div>}
    {eligible && review.data && <div className="space-y-3 rounded-xl border border-amber-500 p-3">
      {review.data.checked_at && <p className="muted">Review checked {formatServerDate(review.data.checked_at)}</p>}
      {review.data.timestamp_verified && <p>The backup timestamp changed. Its SHA-256 checksum matches the original.</p>}
      {intent === 'restore' ? <>
        <h4 className="font-semibold">Restore original</h4>
        <p>Restore {review.data.size.toLocaleString()} bytes from {edit.backup} to {edit.path}?</p>
        <p>{review.data.missing ? 'The source is missing. This creates a new copy.' : 'The current file will be retained at ' + edit.path + '.before-restore-' + edit.id + ' before replacement.'} The backup stays in place.</p>
        <div className="flex flex-wrap gap-3">
          <button className="primary" disabled={busy} onClick={() => restore.mutate(review.data.key)}>Confirm restore</button>
          <button disabled={busy} onClick={() => review.reset()}>Cancel review</button>
        </div>
      </> : <>
        <h4 className="font-semibold">Keep edited file</h4>
        <p>{review.data.missing ? 'The edited file is missing. Preserve the backup and review recovery options.'
          : 'Keep both copies while you check playback. Closing this review leaves both files alone.'}</p>
        <button className="secondary" disabled={busy} onClick={() => review.reset()}>Close review</button>
        {review.data.delete_key && edit.stage === 'completed' && !review.data.missing ?
          <div className="border-t border-[var(--line)] pt-3 space-y-1">
            <p>Only after checking playback, you can permanently remove {edit.backup}. This removes the restore option.</p>
            <button disabled={busy} className="text-red-700 dark:text-red-400 font-semibold" aria-label={'Delete backup for ' + target}
              onClick={() => {
                if (window.confirm('I checked the edited file and want to keep it.\n\nPermanently delete ' + edit.backup +
                    ' (' + review.data.size.toLocaleString() + ' bytes)?\nThis cannot be undone.'))
                  cleanup.mutate(review.data.delete_key)
              }}>Delete backup</button>
          </div> : <p>Deletion requires a completed edit, a verified scan, both files and their recorded checksums.</p>}
      </>}
    </div>}
  </article>
}
