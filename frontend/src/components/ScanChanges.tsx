import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { jobsApi } from '../api/client'
import { languageName } from '../utils/languages'
import type { Job, ScanTotals } from '../types'

type Change = { path: string; state: string; file_id: number | null; new_issues: string[]; resolved: string[]
  english_added: boolean; audio_added?: string[]; currently_flagged?: boolean | null }
type Page = { items: Change[]; more: boolean; retention: number; totals: ScanTotals; expired?: boolean }
const filters = { changes: 'All changes', new: 'New issues', resolved: 'Resolved issues', english: 'English audio added',
  added: 'Added', changed: 'Changed', missing: 'Missing', failed: 'Failed', skipped: 'Skipped', unchanged: 'Unchanged', all: 'All files' }

export function ScanCounts({ totals, warnings }: {totals: ScanTotals; warnings: number}) {
  return <p className="text-sm muted">{totals.succeeded ?? 0} checked · {totals.skipped ?? 0} skipped · {totals.failed ?? 0} failed · {warnings} {warnings === 1 ? 'warning' : 'warnings'}</p>
}

export function ScanLinks({id, totals}: {id: number; totals: ScanTotals}) {
  const added = totals.new_issues || 0
  const link = '/jobs?job=' + id + '&scan=' + id + '&filter='
  return <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
    <Link className="action-link" to={link + 'new'}>{added ? added + ' new ' + (added === 1 ? 'issue' : 'issues') : 'No new issues'}</Link>
    {!!totals.english_added && !totals.audio_added?.en && <Link className="action-link" to={link + 'english'}>English audio added · {totals.english_added}</Link>}
    {Object.entries(totals.audio_added || {}).map(([lang, count]) =>
      <Link key={lang} className="action-link" to={link + 'audio-' + lang}>{languageName(lang)} audio added · {count}</Link>)}
  </div>
}

const names: Record<string,string> = {
  MISSING_AUDIO_ANY: 'None of the accepted dialogue languages found', MISSING_ENGLISH: 'Missing English audio',
  MISSING_JAPANESE: 'Missing Japanese audio', MISSING_DUAL_ENGLISH: 'Missing English audio for dual audio',
  MISSING_DUAL_JAPANESE: 'Missing Japanese audio for dual audio', UNKNOWN_LANGUAGE: 'Unknown dialogue language',
  MISSING_ENGLISH_SUBTITLES: 'Missing English dialogue subtitles', NO_AUDIO: 'No audio tracks',
  UNKNOWN_SUBTITLES: 'Check English subtitle coverage', WRONG_DEFAULT: 'Unexpected default audio',
  WRONG_DEFAULT_ANIME: 'Unexpected default audio for anime', SPECIAL_DEFAULT: 'Default is supplementary audio',
  NO_DEFAULT: 'No default audio', MULTIPLE_DEFAULTS: 'Multiple audio defaults',
  NO_PREFERRED_CODEC: 'Preferred codec missing', LOW_CHANNEL_COUNT: 'Below preferred channel count',
}
function reason(code: string) {
  if (names[code]) return names[code]
  if (/^UNKNOWN_SUBTITLES_[A-Z]{2}$/.test(code)) return 'Check ' + languageName(code.slice(-2)) + ' subtitle coverage'
  const lang = code.match(/^MISSING_(?:AUDIO|SUBTITLES)_([A-Z]{2})$/)
  return lang ? 'Missing ' + languageName(lang[1]) + (code.includes('SUBTITLES') ? ' subtitles' : ' audio')
    : code.toLowerCase().replaceAll('_', ' ')
}

export default function ScanChanges({ job }: { job: Job }) {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const open = params.get('scan') === String(job.id)
  const filter = open ? params.get('filter') || 'changes' : 'changes'
  const offset = open ? Math.max(Number(params.get('part')) || 0, 0) : 0
  const lang = filter.match(/^audio-([a-z]{2})$/)?.[1]
  const update = (next?: string, part = 0) => {
    const p = new URLSearchParams(params)
    for (const key of ['scan', 'part', 'filter']) p.delete(key)
    if (next) { p.set('scan', String(job.id)); p.set('filter', next) }
    if (part) p.set('part', String(part))
    setParams(p, {replace: true})
  }
  const { data, isLoading, isError } = useQuery<Page>({
    queryKey: ['scanChanges', job.id, filter, offset],
    queryFn: async () => (lang ? await jobsApi.changes(job.id, 'audio', offset, lang) : await jobsApi.changes(job.id, filter, offset)).data,
    enabled: open,
  })
  const totals = job.result.changes ?? data?.totals
  return <div className="text-sm space-y-2">
    {totals && <ScanCounts totals={totals} warnings={job.progress.warning_count ?? job.progress.warnings?.length ?? 0} />}
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
      <button aria-expanded={open} aria-label={'Scan history for job ' + job.id} className="action-link" onClick={() => update(open ? undefined : 'changes')}>Scan history</button>
      {totals && <ScanLinks id={job.id} totals={totals} />}
    </div>
    {open && <div className="space-y-3 pt-2">
      {job.result.locations && <p className="break-all muted">{job.result.incremental ? 'Incremental' : 'Full'} · {job.result.locations.join(', ')}</p>}
      {totals && <p>{totals.added || 0} added · {totals.changed || 0} changed · {totals.missing || 0} missing · {totals.resolved || 0} resolved</p>}
      <select aria-label={'Scan results for job ' + job.id} value={filter} className="field" onChange={e => update(e.target.value)}>
        {Object.entries(filters).filter(([value]) => value !== 'english' || filter === value ||
          (!totals || (!!totals.english_added && !totals.audio_added?.en))).map(([value, label]) =>
          <option value={value} key={value}>{label}</option>)}
        {Object.keys(totals?.audio_added || {}).map(code =>
          <option key={code} value={'audio-' + code}>{languageName(code)} audio added</option>)}
      </select>
      {isLoading && <p>Loading scan results…</p>}
      {isError && <p role="alert">Unable to retrieve scan results.</p>}
      {data?.expired ? <p>File details expired after {data.retention} scans. The original totals are still available.</p>
        : data?.items.length === 0 ? <p>{filter === 'new' ? 'This scan found no new issues.' : 'No files match this scan filter.'}</p>
        : data && <p className="muted">Results at scan time · File details kept for the last {data.retention} scans.</p>}
      <ul>{data?.items.map(row => <li key={row.path} className="py-2 border-t dark:border-gray-700">
        <strong className="capitalize">{row.state}</strong> {row.file_id
          ? <Link className="block w-full py-1 font-medium underline [overflow-wrap:anywhere]" data-return-id={'scan-' + job.id + '-file-' + row.file_id}
              state={{jobs: location.pathname + location.search}} to={'/files?file_id=' + row.file_id + '&expanded=' + row.file_id}>{row.path.split(/[/\\]/).pop()}</Link> : row.path}
        {row.english_added && !row.audio_added?.includes('en') && <p>English audio added</p>}
        {row.audio_added?.map(code => <p key={code}>{languageName(code)} audio added</p>)}
        {!!row.new_issues.length && <p>New · {row.new_issues.map(reason).join(', ')}</p>}
        {!!row.resolved.length && <p>Resolved · {row.resolved.map(reason).join(', ')}</p>}
        {!!row.new_issues.length && row.currently_flagged === false && <p className="muted">Now clear in the catalog</p>}
        {row.file_id && <details><summary className="muted">Path</summary>{row.path}</details>}
      </li>)}</ul>
      {(offset > 0 || data?.more) && <div className="flex gap-4">
        <button disabled={!offset} onClick={() => update(filter, offset - 50)}>Previous files</button>
        <button disabled={!data?.more} onClick={() => update(filter, offset + 50)}>Next files</button>
      </div>}
    </div>}
  </div>
}
