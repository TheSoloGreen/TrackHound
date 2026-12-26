import { useDebounce } from '../hooks/useDebounce'
import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { ArrowLeft, Search } from 'lucide-react'
import { jobsApi } from '../api/client'
import { apiError } from '../api/errors'
import { useJobs } from '../hooks/useJobs'
import type { Job } from '../types'
import { formatServerDate, parseServerDate } from '../utils/dates'
import ScanChanges from '../components/ScanChanges'
import EditHistory from '../components/EditHistory'

const labels: Record<Job['kind'], string> = {
  delete_backup: 'Backup deletion', replacement: 'Audio replacement', backup: 'Catalog backup', hash: 'Exact duplicate check', batch: 'Reviewed batch', restore: 'Backup restore', scan: 'Library scan', rescan_file: 'File rescan', rescan_show: 'Title rescan',
  language_tag: 'Language tag correction', default_audio: 'Default audio edit', remove_audio: 'Audio track edit',
  reevaluate: 'Cached audio reevaluation',
}

const writes = ['default_audio', 'remove_audio', 'language_tag', 'restore', 'delete_backup']
const stages: Record<string, string> = {
  writing: 'Preparing edited copy', checking: 'Checking file and permissions', replacing: 'Installing and verifying edit',
  refreshing: 'Checking installed tracks', deleting: 'Securing and checking backup', restoring: 'Restoring original',
}

function RunningStage({job}: {job: Job}) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const seconds = Math.max(0, Math.floor((now - parseServerDate(job.started_at || job.created_at).getTime()) / 1000))
  return <p className="text-sm font-medium">{stages[job.stage || ''] || 'Working'} · {Math.floor(seconds / 60)}m {seconds % 60}s elapsed</p>
}

function status(job: Job) {
  if (job.result.rejected) return 'rejected'
  if (job.kind === 'scan' && job.status === 'completed_with_errors' && job.progress.warning_count &&
      !job.progress.error_count && !job.progress.errors?.length && !job.result.changes?.failed) return 'completed with warnings'
  return job.status.replaceAll('_', ' ')
}

function caption(job: Job) {
  return '#' + job.id + ' · ' + labels[job.kind] + ' · ' + status(job)
}

export default function JobsPage() {
  const [params, setParams] = useSearchParams()
  const offset = Math.max(0, Number(params.get('offset')) || 0)
  const attention = params.get('attention') === '1'
  const search = params.get('search') || ''
  const [draft, setDraft] = useState(search)
  useEffect(() => setDraft(search), [search])
  const query = useDebounce(search, 240)
  const target = Number(params.get('job')) || undefined
  const history = params.has('history') || params.has('edit')
  const client = useQueryClient()
  const { data, isLoading, error } = useJobs(offset, query, attention, target)
  const cancel = useMutation({ mutationFn: jobsApi.cancel,
    onSuccess: () => client.invalidateQueries({ queryKey: ['jobs'] }),
  })
  function filter(q: string, needsAttention: boolean, start = 0, typing = false) {
    const next = new URLSearchParams()
    if (q) next.set('search', q)
    if (needsAttention) next.set('attention', '1')
    if (start) next.set('offset', String(start))
    setParams(next, {replace: typing})
  }
  const filtered = !!(attention || search || offset || target)
  const latest = data?.items[0]
  return <div className="space-y-4">
    <div className="flex items-center justify-between flex-wrap gap-3">
      <h1>{history ? 'Edit history' : 'Jobs'}</h1>
      <Link to={history ? '/jobs' : '/jobs?history=1'} className="secondary">
        {history && <ArrowLeft size={16} />} {history ? 'Latest jobs' : 'Edit history and backup recovery'}
      </Link>
    </div>
    {history ? <>
      {latest && <div className="muted text-sm">Latest job · <Link className="action-link" to={'/jobs?job=' + latest.id}>{caption(latest)}</Link></div>}
      <EditHistory key={params.toString()} jobId={Number(params.get('history_job')) || undefined}
        editId={Number(params.get('edit')) || undefined} fileId={Number(params.get('file')) || undefined} />
    </> : <>
      <div className="flex items-center gap-2 flex-wrap">
        <label className="field flex gap-2 items-center flex-1 min-w-[min(100%,240px)]">
          <Search size={17} className="muted" />
          <input className="min-w-0 w-full text-sm" type="search" aria-label="Find jobs" placeholder="Title, filename or job number"
            maxLength={256} value={draft} onChange={e => {
              setDraft(e.target.value)
              filter(e.target.value, attention, 0, true)
            }} />
        </label>
        <button aria-pressed={attention} className={attention ? 'primary' : 'secondary'}
          onClick={() => filter(search, !attention)}>Needs attention</button>
        {filtered && <button className="action-link px-2 text-sm" onClick={() => filter('', false)}>Show latest jobs</button>}
      </div>
      {target && <p className="text-sm muted">Showing job #{target}</p>}
      {(error || cancel.isError) && <p role="alert" className="text-red-600 dark:text-red-400">{apiError(error || cancel.error, 'Could not load or update jobs. Please retry.')}</p>}
      {isLoading && <p>Loading jobs…</p>}
      {data?.items.length === 0 && <p>{target ? 'This job is no longer in recent history. Check edit history for retained results.' : filtered ? 'No jobs match these filters.' : 'No jobs yet.'}</p>}
      <div className="panel divide-y divide-[var(--line)]">
        {data?.items.map(job => <JobRow key={job.id} job={job} cancel={() => cancel.mutate(job.id)} cancelling={cancel.isPending} />)}
      </div>
      {(offset > 0 || (data?.total ?? 0) > 50) && <div className="flex gap-3 items-center text-sm">
        <button disabled={offset === 0} onClick={() => filter(search, attention, Math.max(0, offset - 50))} className="secondary">Previous</button>
        <span>{offset + 1}–{Math.min(offset + 50, data?.total || 0)} of {data?.total}</span>
        <button disabled={!data || offset + 50 >= data.total} onClick={() => filter(search, attention, offset + 50)} className="secondary">Next</button>
      </div>}
    </>}
  </div>
}

function JobRow({job, cancel, cancelling}: {job: Job; cancel: () => void; cancelling: boolean}) {
  const location = useLocation()
  const back = {jobs: location.pathname + location.search}
  const target = job.target_name || job.target_title
  const running = job.status === 'running'
  const active = running || job.status === 'queued'
  const write = writes.includes(job.kind)
  const canCancel = job.status === 'queued' || (running && !write && job.kind !== 'backup')
  const shade = active ? 'bg-orange-400' : job.status === 'completed' ? 'bg-emerald-500'
    : ['interrupted', 'failed'].includes(job.status) ? 'bg-red-500' : status(job).includes('with') ? 'bg-amber-500' : 'bg-gray-400'
  const timed = job.finished_at || job.started_at || job.created_at
  const details = job.result.message && !(job.kind === 'scan' && job.result.changes)
  return <section id={'job-' + job.id} aria-label={'Job #' + job.id} className="p-4 text-sm space-y-2 [overflow-wrap:anywhere]">
    <div className="flex flex-wrap gap-x-4 gap-y-1 items-baseline justify-between">
      <div className="min-w-0">
        {target && <h2 className="font-semibold text-base">{target}</h2>}
        <div className="flex items-center gap-2">
          <span className={'size-2 rounded-full shrink-0 ' + shade} />
          <span className={target ? 'muted' : 'font-semibold'}>{caption(job)}</span>
        </div>
      </div>
      <time dateTime={timed} className="muted text-xs" title={'Queued ' + formatServerDate(job.created_at) +
        (job.started_at ? ' · Started ' + formatServerDate(job.started_at) : '')}>
        {job.finished_at ? 'Finished ' : job.started_at ? 'Started ' : 'Queued '}{formatServerDate(timed)}</time>
    </div>
    {running && <RunningStage job={job} />}
    {active && job.progress.files_total !== undefined && <p>{job.progress.files_scanned || 0} / {job.progress.files_total} files processed</p>}
    {running && job.progress.current_file && <p>{job.progress.current_file}</p>}
    {details && <p>{job.result.message}</p>}
    {job.error && <p role="alert" className="text-red-700 dark:text-red-400">{job.error}</p>}
    {job.kind === 'scan' && job.finished_at && <ScanChanges job={job} />}
    {job.kind === 'reevaluate' && job.result.policy_revision && <p className="muted">{job.result.rule && job.result.rule + ' · '}
      {job.result.reevaluated || 0} reevaluated · {job.result.unchanged || 0} already current · {job.result.needs_scan || 0} need a physical scan</p>}
    <div className="flex items-center flex-wrap gap-x-4 gap-y-1 empty:hidden">
      {job.target_file_id && <Link className="action-link" data-return-id={'job-file-' + job.id}
        aria-label={target ? 'Review ' + target + ' for job #' + job.id : undefined}
        state={back} to={'/files?file_id=' + job.target_file_id + '&expanded=' + job.target_file_id}>Review file #{job.target_file_id}</Link>}
      {job.target_show_id && <Link className="action-link" state={back} to={'/library/' + job.target_show_id}>Review title #{job.target_show_id}</Link>}
      {(!!job.edit_ids?.length || job.kind === 'batch') && <Link className="action-link" aria-label={'Edit history and backups for job ' + job.id}
        to={job.edit_ids?.length === 1 ? '/jobs?edit=' + job.edit_ids[0] : '/jobs?history=1&history_job=' + job.id}>Edit history and backups</Link>}
      {job.kind === 'replacement' && <Link className="action-link" to="/settings?section=integrations">Manage automatic requests</Link>}
      {job.kind === 'backup' && <Link className="action-link" to="/settings?section=maintenance">Review catalog backups</Link>}
      {job.kind === 'hash' && <Link className="action-link" to="/files?storage=1">Review duplicates</Link>}
      {canCancel && <button className="text-red-700 dark:text-red-400" disabled={cancelling || job.cancel_requested}
        onClick={cancel}>Cancel job #{job.id}</button>}
    </div>
    {job.kind === 'batch' && <details id={'batch-' + job.id}><summary>File results and recovery</summary>
      <ul>{job.progress.items?.map(row => <li key={row.id} className="py-1">
        {row.state} · <Link className="underline" state={back} to={'/files?file_id=' + row.id + '&expanded=' + row.id}>{row.path}</Link>
        {row.message && <p>{row.message}</p>}
      </li>)}</ul>
    </details>}
    {job.result.backup_path && (!job.edit_ids?.length ? <p>Original backup: {job.result.backup_path}</p>
      : <details><summary className="muted">Recorded backup path</summary>{job.result.backup_path}</details>)}
    {(['errors', 'warnings'] as const).map(kind => !!job.progress[kind]?.length && <details key={kind} id={kind + '-' + job.id}>
      <summary>{kind === 'errors' ? 'Errors' : 'Warnings'} ({job.progress[kind]!.length} shown)</summary>
      {kind === 'warnings' && job.progress.warnings?.some(w => /plex/i.test(w)) &&
        <p className="muted">Check the title, year and folder mapping in <Link className="action-link" to="/account">Account and Plex</Link>, then rescan affected files.</p>}
      {kind === 'warnings' && job.progress.warnings?.some(w => /recovery evidence/i.test(w)) &&
        <Link className="action-link" to="/jobs?history=1">Inspect edit history and backups</Link>}
      <ul className="space-y-1">{job.progress[kind]?.map((message, index) => <li key={index}>{message}
        {kind === 'warnings' && job.warning_files?.[index] && <Link state={back} data-return-id={'job-' + job.id + '-warning-' + index}
          className="action-link ml-2" to={'/files?file_id=' + job.warning_files[index] + '&expanded=' + job.warning_files[index]}>
          Review file #{job.warning_files[index]}</Link>}
      </li>)}</ul>
    </details>)}
    {job.cancel_requested && running && <p role="status">Cancellation requested. Waiting for the current operation to stop safely.</p>}
    {running && write && <p>Media edit in progress. Cancellation is disabled until the write and verification finish.</p>}
  </section>
}
