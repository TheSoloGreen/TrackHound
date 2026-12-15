import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Film, Tv, Square, Sparkles, ArrowRight, ChevronRight, ScanLine, FolderPlus, CheckCircle2 } from 'lucide-react'
import { mediaApi, scanApi } from '../api/client'
import { animeFilters, type AnimeFilter } from '../types'
import type { DashboardStats, ScanStatus, ScanLocation } from '../types'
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

export default function DashboardPage() {
  const queryClient = useQueryClient()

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
  const issueRows = [
    ['No English tag', 'missing_english'], ['No Japanese tag', 'missing_japanese'],
    ['Missing dual audio', 'missing_dual_audio'], ['Default audio issues', 'preferred_not_default'],
  ] as const
  const issueCount = (category: string, type?: string) => {
    const key = `${category}_${type ? type + '_' : ''}count` as keyof DashboardStats
    const value = Number(stats?.[key] ?? 0)
    const query = new URLSearchParams({ issue_category: category })
    if (type) query.set('media_type', type === 'movies' ? 'movie' : type)
    return value > 0 ? <Link className="issue-link" to={`/files?${query}`} aria-label={`${issueRows.find(row => row[1] === category)?.[0]}, ${type || 'all media'}, ${value} files`}>{value.toLocaleString()}</Link> : value
  }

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
      {finished && stats?.last_scan ? null : <ScanSummary status={scanStatus} />}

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
              <><Link className="hover:underline" to="/files">{total.toLocaleString()} files</Link> across <Link className="hover:underline" to="/library">{stats.total_titles?.toLocaleString()} titles</Link></>}
          </p>
          {!(empty && isScanning) && <Link className="primary" to={empty ? '/settings' : flagged ? '/files?has_issues=true' : '/library'}>
            {empty ? <><FolderPlus size={17} />Manage folders</> : <>{flagged ? 'Review issues' : 'Browse library'}<ArrowRight size={17} /></>}
          </Link>}
        </div>
      </section>}

      {stats?.anime_counts && stats.anime_count > 0 && <section className="panel p-5">
        <h2 className="font-semibold">Anime files</h2>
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
          <h2 className="text-lg font-semibold">Audio issues</h2>
          <table className="issue-table w-full text-sm mt-3">
            <thead><tr>
              <th scope="col">Issue</th>
              <th scope="col">Movies</th>
              <th scope="col">TV</th>
              <th scope="col">Anime</th>
              <th scope="col">Total</th>
            </tr></thead>
            <tbody>
                {issueRows.map(([label, category]) => <tr key={category} className="border-b border-gray-100 dark:border-gray-700/60">
                  <th scope="row" className="font-normal">{label}</th>
                  <td className="py-2 px-2">{issueCount(category, 'movies')}</td>
                  <td className="py-2 px-2">{issueCount(category, 'tv')}</td>
                  <td className="py-2 px-2">{issueCount(category, 'anime')}</td>
                  <td className="py-2 pl-2 text-right font-semibold">{issueCount(category)}</td>
                </tr>)}
            </tbody>
          </table>
          <p className="mt-4 text-xs text-gray-500">A file can have several issues. Language checks use tags, not spoken audio.</p>
        </section>
        <section className="panel p-6">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Library</h2>
            <Link to="/library" className="text-sm text-gray-500 hover:underline">{stats.total_titles?.toLocaleString()} titles</Link>
          </div>
          <div className="flex rounded-full overflow-hidden h-2 mt-6 mb-4 gap-0.5" aria-hidden="true">
            {groups.map(g => !!g.count && <div key={g.type} style={{ flex: g.count, background: g.color }} />)}
          </div>
          {groups.map(({ type, label, count, color, icon: Icon }) =>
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
