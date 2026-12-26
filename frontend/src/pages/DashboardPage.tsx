import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Film, Tv, Square, Sparkles, ArrowRight, ChevronRight, ScanLine, FolderPlus, CheckCircle2 } from 'lucide-react'
import { languageName } from '../utils/languages'
import { SkipSetup } from '../components/ViewingPreferences'
import { ScanLinks } from '../components/ScanChanges'
import { mediaApi, scanApi, settingsApi } from '../api/client'
import { animeFilters, type AnimeFilter } from '../types'
import type { DashboardStats, ScanStatus, ScanLocation, UserSettings, IssueCategory, Coverage } from '../types'
import { useScanStatus } from '../hooks/useScanStatus'
import ScanSummary from '../components/ScanSummary'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { apiError } from '../api/errors'
import { formatServerDate } from '../utils/dates'

function Waveform() {
  return <svg className="waveform" viewBox="0 0 560 210" aria-hidden="true">
    <defs>
      <linearGradient id="signal">
        <stop stopColor="#ff7636" stopOpacity="0" />
        <stop offset=".45" stopColor="#ff7233" />
        <stop offset=".72" stopColor="#ffb163" />
        <stop offset="1" stopColor="#ff6527" stopOpacity=".12" />
      </linearGradient>
    </defs>
    <g fill="url(#signal)">
      {Array.from({ length: 80 }, (_, i) => {
        const peak = (x: number, width: number) => Math.exp(-(((i - x) / width) ** 2))
        const level = 6 + (38 * peak(18, 6) + 71 * peak(38, 7) + 46 * peak(55, 5) + 19 * peak(71, 4))
          * (0.3 + Math.abs(Math.sin(i * 16.67)) * 0.7)
        return <rect key={i} x={i * 7} y={105 - level} width="4" height={level * 2} rx="2" />
      })}
    </g>
  </svg>
}

const issueNames: Partial<Record<IssueCategory, string>> = {
  missing_required_audio: 'Missing required audio', preferred_not_default: 'Default audio',
  unknown_language: 'Unknown speech language', dialogue_subtitles: 'Dialogue subtitles',
  quality: 'Audio quality', supplemental: 'Supplementary tracks', scan_failed: 'Scan failed',
}

function LanguagesPanel({rows}: {rows: (Coverage & {count: number})[]}) {
  const groups = [...new Set(rows.map(row => row.kind + ':' + row.language))]
  const labels = {audio:'Required audio', follow:'Optional audio', subtitle:'Dialogue subtitles', optional_sub:'Optional subtitles'}
  return <section className="panel p-5 space-y-3">
    <h2 className="text-lg font-semibold">Language coverage</h2>
    {groups.map(key => {
      const group = rows.filter(row => row.kind + ':' + row.language === key)
      const {kind, language} = group[0]
      const label = languageName(language) + ' · ' + labels[kind]
      return <div key={key} className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm">
        <h3 className="font-semibold">{label}</h3>
        {group.map(row => <Link key={row.status} className="action-link"
          aria-label={label + ' · ' + row.count + ' ' + row.status}
          to={'/files?' + new URLSearchParams({coverage_kind:kind, coverage_language:language, coverage_status:row.status})}>
          {row.count.toLocaleString()} {row.status}</Link>)}
        {kind === 'follow' && <Link className="action-link md:ml-auto" to={'/dubs?language=' + language}>
          {languageName(language)} by title and season</Link>}
      </div>
    })}
    <p className="text-xs muted">Counts reflect local files at their last check. Optional languages and individual alternatives can be missing on files that pass review.</p>
  </section>
}

export default function DashboardPage() {
  const queryClient = useQueryClient()

  const {data: settings} = useQuery<UserSettings>({
    queryKey: ['settings'], queryFn: async () => (await settingsApi.get()).data,
  })

  const { data: stats, isLoading: statsLoading, error: statsError } = useQuery<DashboardStats>({
    queryKey: ['stats'],
    queryFn: async () => {
      const response = await mediaApi.getStats()
      return response.data
    },
  })

  const { data: scanStatus } = useScanStatus()
  const [incremental, setIncremental] = useState(true)

  const startScan = useMutation({
    mutationFn: () => scanApi.start({ incremental }),
    onMutate: async () => {
      await queryClient.cancelQueries({ queryKey: ['scanStatus'] })
      const previousStatus = queryClient.getQueryData<ScanStatus>(['scanStatus'])

      queryClient.setQueryData<ScanStatus>(['scanStatus'], {
        is_running: true, outcome: 'running', current_location: null,
        files_scanned: 0, files_total: 0, files_removed: 0, current_file: 'Starting…',
        started_at: null, finished_at: null, errors: [], warnings: [], error_count: 0, warning_count: 0,
      })

      return { previousStatus }
    },
    onSuccess: (response) => {
      queryClient.setQueryData(['scanStatus'], response.data)
      queryClient.invalidateQueries({ queryKey: ['scanStatus'] })
    },
    onError: (_error, _variables, context) => {
      if (context?.previousStatus) {
        queryClient.setQueryData(['scanStatus'], context.previousStatus)
      }
      queryClient.invalidateQueries({ queryKey: ['scanStatus'] })
    },
  })

  const cancelScan = useMutation({
    mutationFn: () => scanApi.cancel(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scanStatus'] })
    },
    onError: () => {
      queryClient.invalidateQueries({ queryKey: ['scanStatus'] })
    },
  })

  const isScanning = scanStatus?.is_running
  const total = stats?.total_files ?? 0
  const flagged = stats?.total_files_with_issues ?? 0
  const empty = stats?.total_files === 0
  const { data: locations } = useQuery<ScanLocation[]>({
    queryKey: ['scanLocations'], enabled: empty,
    queryFn: async () => (await scanApi.getLocations()).data,
  })
  const needsFolder = empty && locations && !locations.some(folder => folder.enabled)
  const scanFailed = !isScanning && (scanStatus?.outcome === 'failed' || !!scanStatus?.error_count)
  const emptyMessage = needsFolder
    ? ['Start with a media folder', 'Add or enable a folder in Settings to get started.']
    : isScanning
      ? ['Scanning your folders', 'You can leave this page while the scan runs.']
      : scanFailed
        ? ['No files indexed', 'Check the scan errors above and verify your media folders before retrying.']
        : scanStatus?.outcome === 'completed'
          ? ['No matching files found', 'Check your folders and file extensions in Settings.']
          : ['No files scanned yet', 'Start a scan to check the audio in your media folders.']
  const groups = [
    { label: 'Movies', type: 'movie', count: stats?.movie_count, icon: Film, color: '#ff924b' },
    { label: 'TV shows', type: 'tv', count: stats?.tv_count, icon: Tv, color: '#65c6be' },
    { label: 'Anime', type: 'anime', count: stats?.anime_count, icon: Sparkles, color: '#aa96ee' },
  ]
  const reviewRows = Object.entries(stats?.review_counts || {}).filter(([, count]) => count > 0)
  const titles = (stats?.total_titles ?? 0).toLocaleString() + (stats?.total_titles === 1 ? ' title' : ' titles')
  const lastScan = scanStatus?.finished_at || stats?.last_scan
  const finished = !scanStatus?.files_removed && scanStatus?.outcome === 'completed' && !scanStatus.error_count && !scanStatus.warning_count
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1>Overview</h1>
          {lastScan && <p className="text-sm text-gray-500 mt-1">Last scan: {formatServerDate(lastScan)}</p>}
        </div>
        {isScanning ? <button onClick={() => cancelScan.mutate()} disabled={cancelScan.isPending}
          className="secondary text-red-500"><Square size={16} />Cancel Scan</button> : needsFolder ? null :
          <div className="flex gap-3 items-center">
            <label title="Check every file, including unchanged files" className="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-300">
              <input className="size-4" type="checkbox" checked={!incremental} onChange={e => setIncremental(!e.target.checked)} />Full scan
            </label>
            <button className="secondary" onClick={() => startScan.mutate()} disabled={startScan.isPending}>
              <ScanLine size={17} />Start Scan
            </button>
          </div>}
      </div>
      {finished && stats?.last_scan ?
        (scanStatus.job_id && scanStatus.changes?.new_issues !== undefined
          ? <ScanLinks id={scanStatus.job_id} totals={scanStatus.changes} /> : null)
        : <ScanSummary status={scanStatus} />}

      {/* Error message */}
      {statsError && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">Failed to load dashboard stats. Please try again.</p>
        </div>
      )}

      {/* Scan error messages */}
      {(startScan.isError || cancelScan.isError) && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">
            {apiError(startScan.isError ? startScan.error : cancelScan.error, startScan.isError ? 'Failed to start scan. Please try again.' : 'Failed to cancel scan. Please try again.')} <Link className="underline" to="/settings">Check scan locations</Link>
          </p>
        </div>
      )}

      {statsLoading && <p role="status">Loading library…</p>}
      {stats && <section className="panel overview-hero">
        <Waveform />
        <div className="relative">
          <h2 className="text-2xl sm:text-3xl font-semibold tracking-tight">
            {empty ? emptyMessage[0] : flagged ?
              <>{flagged.toLocaleString()} {flagged === 1 ? 'file needs' : 'files need'} review</> :
              <span className="flex items-center gap-2"><CheckCircle2 className="text-teal-400" />{scanFailed ? 'No issues in indexed files' : 'No issues found'}</span>}
          </h2>
          <p className="mt-2 mb-5 text-sm sm:text-base text-gray-300">
            {empty ? emptyMessage[1] :
              <><Link className="hover:underline" to="/files">{total.toLocaleString()} {total === 1 ? 'file' : 'files'}</Link> across <Link className="hover:underline" to="/library">{titles}</Link></>}
          </p>
          {!(empty && isScanning) && <Link className="primary" to={empty ? '/settings' : flagged ? '/files?has_issues=true' : '/library'}>
            {empty ? <><FolderPlus size={17} />Manage folders</> : <>{flagged ? 'Review issues' : 'Browse library'}<ArrowRight size={17} /></>}
          </Link>}
        </div>
      </section>}

      {settings?.setup_complete === false && <section className="panel p-5 space-y-2">
        <h2 className="font-semibold">What do you like to watch?</h2>
        <p className="text-sm muted">Choose audio and subtitle languages, or scan with the defaults and decide later. No external services required.</p>
        <div className="flex items-center gap-4 flex-wrap">
          <Link className="secondary" to="/settings?section=preferences">Choose viewing preferences</Link>
          <SkipSetup />
        </div>
      </section>}
      {!!stats?.coverage?.length && <LanguagesPanel rows={stats.coverage} />}
      {!settings?.viewing_rules && stats?.anime_counts && stats.anime_count > 0 && <section className="panel p-5">
        <div className="flex flex-wrap gap-2 justify-between">
          <h2 className="font-semibold">Anime files</h2>
          <Link className="action-link text-sm" to="/dubs?language=en&legacy_anime=1">English dubs by title and season</Link>
        </div>
        <div className="mt-2 flex flex-wrap gap-x-6 gap-y-2 text-sm">
          {(Object.keys(animeFilters) as AnimeFilter[]).map(key => {
            const count = stats.anime_counts?.[key] ?? 0
            if (!count && key !== 'dub_missing') return null
            return <Link key={key} to={'/files?media_type=anime&anime_filter=' + key}
              className="hover:underline">{animeFilters[key]} <strong className="ml-1 text-orange-600 dark:text-orange-400">{count.toLocaleString()}</strong></Link>
          })}
        </div>
        {!!stats.anime_counts.sub_unchecked && <p className="mt-2 text-sm text-gray-500 dark:text-gray-400">
          Run a full scan to collect missing subtitle details. Rechecking saved audio alone cannot fill these gaps.
        </p>}
      </section>}
      {stats && !empty && <div className="grid gap-5 lg:grid-cols-[1.55fr_1fr]">
        <section className="panel p-6">
          <h2 className="text-lg font-semibold">Review reasons</h2>
          <div className="divide-y divide-gray-500/20 mt-2">
            {reviewRows.map(([key, count]) => <Link to={'/files?issue_category=' + key}
              className="flex items-center py-3 gap-2 text-sm hover:underline" key={key}>
              {issueNames[key as IssueCategory] || key.replaceAll('_', ' ')}
              <span className="ml-auto font-semibold">{count.toLocaleString()}</span>
              <ChevronRight size={15} className="muted" />
            </Link>)}
            {!reviewRows.length && <p className="text-sm muted py-2">{flagged ? 'Open Review issues for individual reasons.' : 'All current checks passed.'}</p>}
          </div>
          <p className="mt-3 text-xs muted">A file can have several issues. Language checks use tags and saved decisions. Listen to verify speech.</p>
          <Link className="action-link text-sm mt-3 inline-block" to="/settings?section=preferences">Review preferences</Link>
        </section>
        <section className="panel p-6">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Library</h2>
            <Link to="/library" className="text-sm text-gray-500 hover:underline">{titles}</Link>
          </div>
          <div className="flex rounded-full overflow-hidden h-2 mt-6 mb-4 gap-0.5" aria-hidden="true">
            {groups.map(g => !!g.count && <div key={g.type} style={{ flex: g.count, background: g.color }} />)}
          </div>
          {groups.filter(g => !!g.count).map(({ type, label, count, color, icon: Icon }) =>
            <Link key={type} to={'/library?media_type=' + type} className="flex items-center gap-3 py-4 text-sm hover:underline">
              <Icon size={18} style={{color}} />{label}
              <span className="ml-auto font-semibold">{count?.toLocaleString() ?? 0}</span>
              <ChevronRight className="text-gray-500" size={15} />
            </Link>)}
        </section>
      </div>}
    </div>
  )
}
