import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { jobsApi } from '../api/client'
import type { Job } from '../types'

type Change = { path: string; state: string; file_id: number | null; new_issues: string[]; resolved: string[]; english_added: boolean }
type Page = { items: Change[]; more: boolean; retention: number; totals: Record<string, number> }
const filters = { changes: 'All changes', new: 'New issues', resolved: 'Resolved issues', english: 'English audio added',
  added: 'Added', changed: 'Changed', missing: 'Missing', failed: 'Failed', skipped: 'Skipped', unchanged: 'Unchanged', all: 'All files' }

export default function ScanChanges({ job }: { job: Job }) {
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('changes')
  const [offset, setOffset] = useState(0)
  const { data, isLoading, isError } = useQuery<Page>({
    queryKey: ['scanChanges', job.id, filter, offset],
    queryFn: async () => (await jobsApi.changes(job.id, filter, offset)).data, enabled: open,
  })
  const totals = job.result.changes ?? data?.totals
  return <details className="text-sm space-y-2" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">{job.result.scheduled && 'Scheduled · '}Scan history{totals &&
      ' · ' + totals.new_issues + ' new issues · ' + totals.resolved + ' resolved' +
      (totals.english_added ? ' · ' + totals.english_added + ' gained English audio' : '')}</summary>
    {job.result.locations && <p className="break-all">{job.result.incremental ? 'Incremental' : 'Full'} · {job.result.locations.join(', ')}</p>}
    {totals && <p>{totals.succeeded} succeeded · {totals.skipped} skipped · {totals.failed} failed · {totals.added} added · {totals.changed} changed · {totals.missing} missing</p>}
    <select aria-label={'Scan results for job ' + job.id} value={filter} className="rounded border p-1 dark:bg-gray-800"
      onChange={e => { setFilter(e.target.value); setOffset(0) }}>
      {Object.entries(filters).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
    </select>
    {isLoading && <p>Loading scan results…</p>}
    {isError && <p role="alert">Unable to retrieve scan results.</p>}
    {data && <p>File details are kept for the last {data.retention} scans.</p>}
    {data?.items.length === 0 && <p>No retained results for this filter.</p>}
    <ul>{data?.items.map(row => <li key={row.path} className="py-2 break-all border-t dark:border-gray-700">
      <strong className="capitalize">{row.state}</strong> · {row.file_id
        ? <Link className="underline" to={'/files?file_id=' + row.file_id + '&expanded=' + row.file_id}>{row.path}</Link> : row.path}
      {row.english_added && <p>English audio added</p>}
      {!!row.new_issues.length && <p>New · {row.new_issues.join(', ').replaceAll('_', ' ').toLowerCase()}</p>}
      {!!row.resolved.length && <p>Resolved · {row.resolved.join(', ').replaceAll('_', ' ').toLowerCase()}</p>}
    </li>)}</ul>
    {(offset > 0 || data?.more) && <div className="flex gap-4">
      <button disabled={!offset} onClick={() => setOffset(offset - 50)}>Previous files</button>
      <button disabled={!data?.more} onClick={() => setOffset(offset + 50)}>Next files</button>
    </div>}
  </details>
}
