import ScanChanges from '../components/ScanChanges'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { jobsApi } from '../api/client'
import { apiError } from '../api/errors'
import { useJobs } from '../hooks/useJobs'
import type { Job } from '../types'
import { formatServerDate } from '../utils/dates'

const labels: Record<Job['kind'], string> = {
  delete_backup: 'Backup deletion', replacement: 'Audio replacement', backup: 'Catalog backup', hash: 'Exact duplicate check', batch: 'Reviewed batch', restore: 'Backup restore', scan: 'Library scan', rescan_file: 'File rescan', rescan_show: 'Title rescan',
  language_tag: 'Language tag correction', default_audio: 'Default audio edit', remove_audio: 'Audio track edit',
  reevaluate: 'Cached audio reevaluation',
}

export default function JobsPage() {
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState(false)
  const [target, setTarget] = useState<number>()
  const client = useQueryClient()
  const { data, isLoading, error } = useJobs(offset)
  const cancel = useMutation({ mutationFn: jobsApi.cancel,
    onSuccess: () => client.invalidateQueries({ queryKey: ['jobs'] }),
  })
  return <div className="space-y-6 text-gray-900 dark:text-gray-100">
    <h1 className="text-2xl font-bold">Jobs</h1>
    <p className="text-sm text-gray-600 dark:text-gray-400">Jobs run in the background. Interrupted jobs won’t restart automatically.</p>
    <details id="recovery" onToggle={event => setOpen(event.currentTarget.open)} className="rounded-xl border border-gray-300 dark:border-gray-700 p-4">
      <summary className="cursor-pointer font-semibold">Edit history and backup recovery</summary>
      {open && target && <p className="mt-2 text-sm">Job #{target} · <button className="underline" onClick={() => setTarget(undefined)}>Show all edits</button></p>}
      {open && <EditHistory key={target} jobId={target} />}
    </details>
    {(error || cancel.isError) && <p role="alert" className="text-red-600">{apiError(error || cancel.error, 'Could not load or update jobs. Please retry.')}</p>}
    {isLoading && <p>Loading jobs…</p>}
    {data?.items.length === 0 && <p>No jobs yet.</p>}
    {data?.items.map((job) => <section key={job.id} id={`job-${job.id}`} aria-label={`Job #${job.id}`} className="p-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 space-y-2 break-words">
      <h2 className="font-semibold">#{job.id} · {labels[job.kind]} · {job.result.rejected ? 'rejected' : job.status.replaceAll('_', ' ')}</h2>
      <p className="text-sm text-gray-500">{job.result.rejected ? 'Requested' : 'Queued'} {formatServerDate(job.created_at)}{job.finished_at && !job.result.rejected && ` · Finished ${formatServerDate(job.finished_at)}`}</p>
      {job.progress.files_total !== undefined && <p>{job.progress.files_scanned || 0} / {job.progress.files_total} files processed</p>}
      {job.progress.current_file && job.status === 'running' && <p>{job.progress.current_file}</p>}
      {job.kind === 'replacement' && <Link className="underline" to="/settings?section=integrations">Manage automatic requests</Link>}
      {job.kind === 'backup' && <Link className="underline" to="/settings?section=maintenance">Review catalog backups</Link>}
      {job.kind === 'hash' && <Link className="underline" to="/files?storage=1">Review storage</Link>}
      {job.kind === 'batch'  && <details className="text-sm">
        <summary>File results and recovery</summary>
        <a href="#recovery" className="underline" onClick={() => { setTarget(job.id); document.getElementById('recovery')?.setAttribute('open', '') }}>
          Review original flags and backups for job #{job.id}</a>
        <ul>{job.progress.items?.map(row => <li key={row.id} className="py-1 break-all">
          {row.state} · <Link className="underline" to={'/files?file_id=' + row.id + '&expanded=' + row.id}>{row.path}</Link>
          {row.message && <p>{row.message}</p>}
        </li>)}</ul>
      </details>}
      {job.kind === 'scan' && job.finished_at && <ScanChanges job={job} />}
      {job.result.message && <p>{job.result.message}</p>}
      {job.kind === 'reevaluate' && job.result.policy_revision && <p className="text-sm">{job.result.reevaluated || 0} reevaluated · {job.result.unchanged || 0} already current · {job.result.needs_scan || 0} need a physical scan</p>}
      {job.target_file_id && <Link className="underline text-orange-600" to={`/files?file_id=${job.target_file_id}&expanded=${job.target_file_id}`}>Review file #{job.target_file_id}</Link>}
      {job.target_show_id && <Link className="underline text-orange-600" to={`/library/${job.target_show_id}`}>Review title #{job.target_show_id}</Link>}
      {job.result.backup_path && <p>Original backup: {job.result.backup_path}</p>}
      {job.error && <p role="alert" className="text-red-600 dark:text-red-400">{job.error}</p>}
      {(['errors', 'warnings'] as const).map((kind) => !!job.progress[kind]?.length && <details key={kind}>
        <summary>{kind === 'errors' ? 'Errors' : 'Warnings'} (first 50)</summary>
        <ul className="space-y-1 text-sm">{job.progress[kind]?.map((message, index) => <li key={index}>{message}</li>)}</ul>
      </details>)}
      {job.cancel_requested && job.status === 'running' && <p role="status">Cancellation requested; waiting for the current operation to stop safely.</p>}
      {(job.status === 'queued' || job.status === 'running' && !['backup', 'default_audio', 'remove_audio', 'language_tag', 'restore', 'delete_backup'].includes(job.kind)) && <button
        className="px-3 py-1 rounded border border-red-400 text-red-600 disabled:opacity-50" disabled={cancel.isPending || job.cancel_requested}
        onClick={() => cancel.mutate(job.id)}>Cancel job #{job.id}</button>}
      {job.status === 'running' && ['default_audio', 'remove_audio', 'language_tag', 'restore', 'delete_backup'].includes(job.kind) && <p className="text-sm">Media edit in progress. Cancellation is disabled until the write and verification finish.</p>}
    </section>)}
    {(offset > 0 || (data?.total ?? 0) > 50) && <div className="flex gap-3">
      <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))} className="disabled:opacity-40">Previous</button>
      <button disabled={!data || offset + 50 >= data.total} onClick={() => setOffset(offset + 50)} className="disabled:opacity-40">Next</button>
    </div>}
  </div>
}


type Edit = {
  id: number; job: number; path: string; stage: string; kind: string; created_at: string
  flags: boolean[]; backup?: string; saved?: string; temporary?: string; verified_output: boolean; reverified_by?: number
}

function EditHistory({ jobId }: { jobId?: number }) {
  const [offset, setOffset] = useState(0)
  const history = useQuery<{items: Edit[]; more: boolean}>({
    queryKey: ['editHistory', offset, jobId],
    queryFn: async () => (await jobsApi.history(offset, jobId)).data,
    refetchInterval: 10000,
  })
  return <div className="mt-3 text-sm space-y-3">
    {history.isLoading && <p>Loading edit history…</p>}
    {history.isError && <p role="alert">Could not load edit history.</p>}
    {history.data?.items.length === 0 && <p>No edits recorded on this page.</p>}
    {history.data?.items.map(edit => <EditRow key={edit.id} edit={edit} />)}
    {(offset > 0 || history.data?.more) && <div className="flex gap-4">
      <button disabled={!offset} className="disabled:opacity-40" onClick={() => setOffset(offset - 25)}>Newer edits</button>
      <button disabled={!history.data?.more} className="disabled:opacity-40" onClick={() => setOffset(offset + 25)}>Older edits</button>
    </div>}
  </div>
}

function EditRow({ edit }: {edit: Edit}) {
  const client = useQueryClient()
  const review = useMutation({ mutationFn: async () => (await jobsApi.review(edit.id)).data })
  const restore = useMutation({
    mutationFn: async (key: string) => (await jobsApi.restore(edit.id, key)).data,
    onSettled: () => {
      review.reset()
      void client.invalidateQueries({queryKey: ['jobs']})
      void client.invalidateQueries({queryKey: ['editHistory']})
    },
  })
  const cleanup = useMutation({
    mutationFn: async (key: string) => (await jobsApi.deleteBackup(edit.id, key)).data,
    onSettled: () => {
      review.reset()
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
  return <article className="space-y-2 break-all border-t border-gray-300 dark:border-gray-700 pt-3">
    <h3 className="font-semibold">Job #{edit.job} · {edit.kind === 'remove_audio' ? 'Audio track edit' : edit.kind === 'language_tag' ? 'Language tag' : 'Default audio'} · {edit.stage}</h3>
    <p>{formatServerDate(edit.created_at)} · {edit.path}</p>
    {edit.reverified_by && <p>Rescan #{edit.reverified_by} verified the edited tracks and both file checksums. The original job remains in history as failed.</p>}
    <p>Original default audio indices (zero-based): {edit.flags.flatMap((flag, i) => flag ? [i] : []).join(', ') || 'none'}</p>
    {edit.stage === 'deleted' && <p>Backup deleted. The edited file was kept.</p>}
    {edit.backup && edit.stage !== 'deleted' && <p>{edit.verified_output ? 'Recorded backup path' : 'Planned backup path (creation unconfirmed)'}: {edit.backup}</p>}
    {edit.saved && <p>Edited copy path: {edit.saved}</p>}
    {incomplete && <p className="text-amber-700 dark:text-amber-300">Inspect the file and preserve any backups before retrying. Rescan to verify the current tracks.
      {edit.temporary && ' Temporary output path: ' + edit.temporary}</p>}
    {review.isPending && <p role="status">Checking the backup. Verifying a large file can take several minutes.</p>}
    {busy && <p role="status">Rechecking the files before queuing your request…</p>}
    {review.error && <p role="alert">{apiError(review.error, 'Could not check the backup. Check the mount and container log.')}</p>}
    {restore.error && <p role="alert">{apiError(restore.error, 'Could not confirm the restore. Check Jobs before retrying.')}</p>}
    {cleanup.error && <p role="alert">{apiError(cleanup.error, 'Could not confirm deletion. Check Jobs before retrying.')}</p>}
    {cleanupStopped && <p role="alert">Backup deletion {disposal.data?.status}. Check job #{cleanup.data.id} before retrying.</p>}
    {cleanup.data && !cleanupStopped && edit.stage !== 'deleted' && <p role="status">Backup deletion queued as job #{cleanup.data.id}. Check its outcome below.</p>}
    {restore.data && <p role="status">Restore queued as job #{restore.data.id}. Check its outcome below.</p>}
    {edit.backup && edit.verified_output && (incomplete || edit.stage === 'completed') && !restore.data && (!cleanup.data || cleanupStopped) &&
      (review.data ? <div className="space-y-2 rounded border border-amber-500 p-3">
        {review.data.timestamp_verified && <p>The backup timestamp changed. Its SHA-256 checksum matches the original.</p>}
        <p>Restore {review.data.size.toLocaleString()} bytes from {edit.backup} to {edit.path}?</p>
        <p>{review.data.missing ? 'The source is missing. This creates a new copy.' : 'The current file will be retained at ' + edit.path + '.before-restore-' + edit.id + ' before replacement.'} The backup stays in place.</p>
        <div className="flex gap-4">
          <button className="font-semibold text-orange-700 dark:text-orange-300" disabled={busy}
            onClick={() => restore.mutate(review.data.key)}>Confirm restore</button>
          <button disabled={busy} onClick={() => { review.reset(); restore.reset() }}>Cancel review</button>
        </div>
        {!review.data.delete_key && <p>Deletion requires a completed edit, a verified scan, both files and their recorded checksums.</p>}
        {review.data.delete_key && edit.stage === 'completed' && !review.data.missing &&
          <div className="border-t border-gray-300 dark:border-gray-700 pt-3">
            <p>Happy with the edited file? Deleting the backup permanently removes this restore option.</p>
            <button disabled={busy} className="text-red-700 dark:text-red-400 font-semibold" onClick={() => {
              if (window.confirm(`I checked the edited file and want to keep it.\n\nPermanently delete ${edit.backup} (${review.data.size.toLocaleString()} bytes)?\nThis cannot be undone.`))
                cleanup.mutate(review.data.delete_key)
            }}>Delete backup</button>
          </div>}
      </div> : <button className="underline" disabled={review.isPending || busy} onClick={() => {
          cleanup.reset()
          restore.reset()
          review.mutate()
        }}>Review backup</button>)}
  </article>
}
