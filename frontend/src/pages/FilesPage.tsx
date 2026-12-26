import { Fragment, useEffect, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import AudioEditor from '../components/AudioEditor'
import { trackLabel, languageName, languageMessage } from '../utils/languages'
import StorageReview from '../components/StorageReview'
import { sizeLabel } from '../utils/size'
import PlexMatch from '../components/PlexMatch'
import BatchReview from '../components/BatchReview'
import ReviewFilters, { ActiveFilters, extraFilters } from '../components/ReviewFilters'
import RuleDetails from '../components/RuleDetails'
import VerifyLanguage from '../components/VerifyLanguage'
import LanguageReview from '../components/LanguageReview'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, AlertTriangle, FileVideo, ChevronDown, ChevronUp, Download, RefreshCw } from 'lucide-react'
import { downloadFiles } from '../api/download'
import { mediaApi } from '../api/client'
import { refreshLibrary } from '../api/cache'
import { useQueuedJob } from '../hooks/useJobs'
import { useDebounce } from '../hooks/useDebounce'
import { animeFilters, type AnimeFilter } from '../types'
import type { MediaFile, PaginatedResponse, IssueCategory, MediaType } from '../types'
import { apiError } from '../api/errors'

function ReviewReasons({ file }: { file: MediaFile }) {
  const issues = file.issues?.length ? file.issues : [{
    code: 'legacy', message: file.issue_details || 'Recheck saved audio to identify the issue', details: {},
  }]
  return <div className="flex items-start gap-1.5 text-sm text-orange-800 dark:text-orange-300 max-w-sm [overflow-wrap:anywhere]">
    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
    <ul aria-label="Review reasons" className="space-y-1">
      {issues.map(({ code, message, details }) => {
        const info: Record<string, unknown> = details
        const ids = Array.isArray(info.track_indices) ? info.track_indices : [info.track_index]
        if (code === 'UNKNOWN_LANGUAGE' && ids.length && issues.some(issue => {
          const other: Record<string, unknown> = issue.details
          const indices = other.track_indices
          return other.needs_language_review && Array.isArray(indices) && ids.every(id => indices.includes(id))
        })) return null
        const numbers = ids.filter(Number.isInteger).map(n => '#' + n).join(', ')
        const reason = code === 'UNKNOWN_LANGUAGE' ? 'Missing or unrecognized language tag'
          : code === 'WRONG_DEFAULT' && message.endsWith('expected English') ? 'Current default · English audio available on another track'
          : languageMessage(message)
        return <li key={code}>{numbers && <strong>{numbers} · </strong>}{reason}</li>
      })}
    </ul>
  </div>
}

function AudioTrackBadge({ track }: { track: MediaFile['audio_tracks'][0] }) {
  const langColors: Record<string, string> = {
    en: 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400',
    ja: 'bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-400',
  }
  const color = langColors[track.language || ''] || 'bg-gray-100 text-gray-700 dark:bg-gray-600 dark:text-gray-300'

  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 text-xs rounded ${color}`}
      title={`${track.codec || 'Unknown codec'} ${track.channel_layout || ''} ${track.bitrate ? `${Math.round(track.bitrate / 1000)}kbps` : ''} ${track.is_default ? '(default)' : ''}`}
    >
      {trackLabel(track)}
      {track.is_default && <span className="text-[10px]" aria-label="Default audio">★</span>}
    </span>
  )
}

export default function FilesPage() {
  const [params, setParams] = useSearchParams()
  const positiveInt = (value: string | null) => value && /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined
  const location = useLocation()
  const fileId = positiveInt(params.get('file_id'))
  const page = fileId ? 1 : positiveInt(params.get('page')) ?? 1
  const search = params.get('search') ?? ''
  const [searchDraft, setSearchDraft] = useState(search)
  useEffect(() => setSearchDraft(search), [search])
  const requestedStatus = params.get('has_issues') === 'true' ? true : params.get('has_issues') === 'false' ? false : undefined
  const categories: IssueCategory[] = ['scan_failed', 'missing_required_audio', 'preferred_not_default', 'missing_english', 'missing_japanese', 'missing_dual_audio', 'unknown_language', 'preferred_codec', 'quality', 'supplemental', 'dialogue_subtitles']
  const issueCategory = categories.includes(params.get('issue_category') as IssueCategory) ? params.get('issue_category') as IssueCategory : undefined
  const conflict = requestedStatus === false && !!issueCategory
  const hasIssues = conflict ? true : requestedStatus
  const animeKey = params.get('anime_filter') as AnimeFilter | null
  const mediaType = ['tv', 'movie', 'anime'].includes(params.get('media_type') || '') ? params.get('media_type') as MediaType : undefined
  const animeFilter = issueCategory !== 'scan_failed' && mediaType === 'anime' && animeKey && Object.hasOwn(animeFilters, animeKey) ? animeKey : undefined
  const expandedFile = positiveInt(params.get('expanded'))
  const returnTo = params.get('return_to')
  const safeReturn = returnTo && /^\/library(?:\/\d+)?(?:\?[^#]*)?$/.test(returnTo) ? returnTo : null
  const update = (values: Record<string, string | undefined>, replace = false) => {
    setParams((previous) => {
      const next = new URLSearchParams(previous)
      Object.entries(values).forEach(([key, value]) => value === undefined ? next.delete(key) : next.set(key, value))
      return next
    }, { replace, state: location.state })
  }
  const setPage = (value: number | ((previous: number) => number)) => update({ page: String(typeof value === 'function' ? value(page) : value) })
  const setExpandedFile = (id: number | null) => update({ expanded: id === null ? undefined : String(id) })
  const [actionError, setActionError] = useState<string | null>(null)
  const [queuedJob, setQueuedJob] = useState<number | null>(null)
  const latest = useQueuedJob(queuedJob)
  const queryClient = useQueryClient()
  const debouncedSearch = useDebounce(search, 300)

  const refreshMedia = () => refreshLibrary(queryClient)

  const showActionError = (error: unknown) => {
    setActionError(apiError(error, 'The operation failed. Please try again.'))
    void refreshMedia()
  }

  const rescanFile = useMutation({
    mutationFn: (fileId: number) => mediaApi.rescanFile(fileId),
    onSuccess: (response) => {
      setQueuedJob(response.data.id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      setActionError(null)
      return refreshMedia()
    },
    onError: showActionError,
  })

  const extra = extraFilters(params)
  const filters = fileId ? {file_id: fileId} : {
    ...extra,
    search: debouncedSearch || undefined, has_issues: hasIssues, issue_category: issueCategory,
    media_type: mediaType, anime_filter: animeFilter, file_id: fileId,
  }
  const { data, isLoading, error } = useQuery<PaginatedResponse<MediaFile>>({
    queryKey: ['files', page, filters],
    queryFn: async () => (await mediaApi.getFiles({ ...filters, page, page_size: 25 })).data,
  })

  const storage = params.get('storage') === '1'
  const [batch, setBatch] = useState(false)
  const [checked, setChecked] = useState<number[] | null>([])
  const currentFilters = { ...filters, search: searchDraft || undefined }
  const updatingSearch = searchDraft !== debouncedSearch
  const scope = JSON.stringify(currentFilters)
  useEffect(() => { setChecked([]); setBatch(false) }, [scope])
  const closeTools = (button: HTMLButtonElement) => {
    const tools = button.closest('details')!
    tools.open = false
    tools.querySelector('summary')?.focus({preventScroll:true})
  }
  const handleExport = async (format: 'csv' | 'json' = 'csv') => {
    try {
      setActionError(null)
      await downloadFiles(currentFilters, format)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      setActionError('Failed to export files. Check the filters and try again.')
    }
  }

  const formatFileSize = (bytes: number) => {
    const gb = bytes / (1024 * 1024 * 1024)
    if (gb >= 1) return `${gb.toFixed(2)} GB`
    const mb = bytes / (1024 * 1024)
    return `${mb.toFixed(1)} MB`
  }

  const fileDetails = (file: MediaFile) => (
    <div className="space-y-4 min-w-0 [overflow-wrap:anywhere]">
      <RuleDetails file={file} />
      <VerifyLanguage file={file} />
      <AudioEditor file={file} onQueued={id => {setQueuedJob(id); setActionError(null)}} />
      <div>
        <span className="text-sm font-medium text-gray-700 dark:text-gray-300">Audio tracks</span>
        <div className="mt-2 space-y-2">
          {file.audio_tracks.map((track) => (
            <div key={track.id} className="flex flex-wrap items-center gap-2 text-sm">
              <span>#{track.track_index} · File tag {track.language_raw || 'not tagged'}</span>
              <AudioTrackBadge track={track} />
              {track.verified_language && <span>Verified in catalog</span>}
              <span className="text-gray-600 dark:text-gray-400">
                {track.codec} • {track.channel_layout || `${track.channels}ch`}
                {track.estimated_bytes ? ' · ~' + sizeLabel(track.estimated_bytes) : null}
                {track.bitrate && ` • ${Math.round(track.bitrate / 1000)}kbps`}
                {track.title && ` • "${track.title}"`}
              </span>
            </div>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button
          onClick={(e) => {
            e.stopPropagation()
            rescanFile.mutate(file.id)
          }}
          aria-label={'Rescan File ' + file.filename}
          disabled={rescanFile.isPending}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${rescanFile.isPending && rescanFile.variables === file.id ? 'animate-spin' : ''}`} />
          Rescan File
        </button>
        <Link className="text-sm action-link" to={'/jobs?history=1&file=' + file.id}
          data-return-id={'edits-' + file.id}>Edit history and backups</Link>
      </div>
      <details id={`info-${file.id}`} className="file-action">
        <summary>File information</summary>
        <PlexMatch match={file.plex_match} />
      <div>
        <span className="text-sm font-medium text-gray-700 dark:text-gray-300">Full Path:</span>
        <p className="text-sm text-gray-500 dark:text-gray-400 break-all">{file.file_path}</p>
      </div>
        <p className="text-sm">{formatFileSize(file.file_size)} · {file.container_format}</p>
      </details>
      <details className="file-action">
        <summary>Subtitles · {file.subtitle_tracks?.length ?? 'Not checked'}</summary>
        {!file.subtitle_tracks ? <p>Rescan this file to see subtitle details.
          {file.english_subtitles && ' Previous English subtitle result: ' + file.english_subtitles + '.'}</p> :
          !file.subtitle_tracks.length ? <p>No subtitle tracks found.</p> :
            <ul className="space-y-2">{file.subtitle_tracks.map((track, i) => <li key={i}>
              <strong>{languageName(track.language)}</strong> · {track.source} · {track.format || 'Unknown format'}
              {track.is_default && ' · Default'}{track.is_forced && ' · Forced'}{track.is_sdh && ' · SDH'}
              {track.dialogue_uncertain && ' · Check dialogue coverage'}
              {!track.dialogue && !track.is_forced && ' · Supplemental'}
              <span className="block text-gray-500">{track.filename || track.title}</span>
            </li>)}</ul>}
      </details>
      <details className="file-action">
        <summary>{file.language_review_note ? 'View review note' : 'Add review note'}</summary>
      <LanguageReview key={file.id} file={file} />
      </details>
    </div>
  )
  const feedback = <>
    {/* Error message */}
      {error && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">{apiError(error, 'Failed to load files. Please try again.')}</p>
        </div>
      )}

      {queuedJob && <p role="status" className="text-sm text-orange-700 dark:text-orange-400">Job #{queuedJob} {latest.label}. <Link className="underline" to={'/jobs?job=' + queuedJob}>View progress and results in Jobs</Link>.</p>}
      {actionError && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">{actionError}</p>
        </div>
      )}
  </>
  if (fileId) {
    const file = data?.items.find(f => f.id === fileId)
    const origin = location.state?.jobs
    const jobsReturn = typeof origin === 'string' && /^\/jobs(?:\?[^#]*)?$/.test(origin) ? origin : null
    return <div className="max-w-4xl mx-auto space-y-4">
      <div className="flex flex-wrap gap-4 text-sm">
        {safeReturn && <Link state={{resume: true}} to={safeReturn} className="action-link">Back to title and season</Link>}
        {jobsReturn && <Link state={{resume: true}} to={jobsReturn} className="action-link">Back to Jobs</Link>}
        <Link className="action-link" to="/files">Browse all files</Link>
      </div>
      <h1 className="[overflow-wrap:anywhere]">{file?.filename || 'File #' + fileId}</h1>
      {feedback}
      {isLoading ? <p role="status">Loading file…</p> : file ? <>
        {file.has_issues ? <ReviewReasons file={file} /> : <p className="text-sm muted">No required issues found.</p>}
        <div className="panel p-4 md:p-6">{fileDetails(file)}</div>
      </> : !error && <p>This file is no longer available in your catalog. Search the library or return to the previous list.</p>}
      <form className="flex flex-wrap gap-2" onSubmit={e => {
        e.preventDefault()
        setParams(searchDraft.trim() ? {search: searchDraft.trim()} : {})
      }}>
        <input aria-label="Search files" className="field flex-1 min-w-0" placeholder="Find another file" maxLength={512}
          value={searchDraft} onChange={e => {setSearchDraft(e.target.value); update({search: e.target.value || undefined}, true)}} />
        <button className="secondary">Search all files</button>
      </form>
    </div>
  }
  return (
    <div className="space-y-3 md:space-y-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          <h1>Files</h1>
          {data && <span className="text-gray-500">{data.total.toLocaleString()}</span>}
        </div>
        <details className="relative" onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false
        }} onKeyDown={event => {
          if (event.key === 'Escape') {
            event.currentTarget.open = false
            event.currentTarget.querySelector('summary')?.focus()
          }
        }}>
          <summary className="secondary list-none">File tools<ChevronDown size={15} /></summary>
          <div className="panel absolute top-full mt-2 right-0 z-10 p-1 shadow-lg w-52 text-sm">
            <button className="block px-3 py-2 w-full text-left rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700"
              disabled={updatingSearch} onClick={event => {
                closeTools(event.currentTarget)
                setChecked([])
                setBatch(!batch)
                if (storage) update({storage: undefined})
              }}>{batch ? 'Exit selection' : 'Select files'}</button>
            <button className="block px-3 py-2 w-full text-left rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700"
              onClick={event => {
                closeTools(event.currentTarget)
                setBatch(false)
                update({storage: storage ? undefined : '1'})
              }}>{storage ? 'Close duplicates' : 'Find duplicates'}</button>
            <p className="text-xs border-t border-[var(--line)] muted px-3 py-1">
              {updatingSearch ? 'Updating results…' : 'Export filtered files' + (data ? ' · ' + data.total.toLocaleString() : '')}
            </p>
            {(['csv','json'] as const).map(format => <button key={format} disabled={updatingSearch || !data} className="flex gap-2 items-center w-full text-left px-3 py-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700"
              onClick={event => {
                closeTools(event.currentTarget)
                void handleExport(format)
              }}><Download size={16} />Export {format.toUpperCase()}</button>)}
          </div>
        </details>
      </div>

      {location.state?.dubs && /^\/dubs(?:\?[^#]*)?$/.test(location.state.dubs) &&
        <Link to={location.state.dubs} state={{resume: true}} className="action-link text-sm">Back to dub coverage</Link>}
      {conflict && <p role="status" className="text-sm">This filter requires an issue. Showing matching issues instead of clear files.
        <button className="action-link ml-2" onClick={() => update({issue_category: undefined, page: undefined})}>Show clear files</button></p>}
      <div className="file-filters flex flex-wrap gap-2 text-sm">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-gray-400" />
          <input
            type="text"
            aria-label="Search files"
            maxLength={512} placeholder="Search files..."
            value={searchDraft}
            onChange={(e) => {
              setSearchDraft(e.target.value)
              update({ search: e.target.value || undefined, page: undefined, expanded: undefined }, true)
            }}
            className="w-full pl-10 pr-10 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-800 text-gray-900 dark:text-white focus:ring-2 focus:ring-orange-500 focus:border-transparent"
          />
          {searchDraft && <button aria-label="Clear search" className="absolute right-0 top-0 px-3 h-full" onClick={() => {
            setSearchDraft(''); update({search: undefined, page: undefined, expanded: undefined}, true)
          }}>×</button>}
        </div>
        <select
          aria-label="Issue status"
          value={hasIssues === undefined ? '' : hasIssues.toString()}
          onChange={(e) => {
            update({ has_issues: e.target.value || undefined, page: undefined, expanded: undefined,
              ...(e.target.value === 'false' && issueCategory ? { issue_category: undefined } : {}) })
          }}
          className="px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
        >
          <option value="">All Files</option>
          <option value="true">Has Issues</option>
          <option value="false">No Issues</option>
        </select>
        <select
          aria-label="Issue type"
          value={issueCategory ?? ''}
          onChange={(e) => {
            update({ issue_category: e.target.value || undefined, page: undefined, expanded: undefined,
              ...(e.target.value && hasIssues === false ? {has_issues: 'true'} : {}),
              ...(e.target.value === 'scan_failed' ? {has_issues: 'true', anime_filter: undefined, coverage_language: undefined, coverage_kind: undefined, coverage_status: undefined, information: undefined} : {}) })
          }}
          className="px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
        >
          <option value="">All Issue Types</option>
          <option value="missing_required_audio">Missing required audio</option>
          <option value="preferred_not_default">Default audio issues</option>
          <option value="missing_english">No English tag</option>
          <option value="missing_japanese">No Japanese tag</option>
          <option value="missing_dual_audio">Missing dual audio</option>
          <option value="unknown_language">Unknown language</option>
          <option value="scan_failed">Scan failed</option>
          <option value="dialogue_subtitles">Dialogue subtitles</option>
          <option value="quality">Audio quality</option>
          <option value="supplemental">Supplementary audio</option>
          <option value="preferred_codec">No preferred audio codec</option>
        </select>
        <select aria-label="Media type" value={mediaType || ''} onChange={(event) => update({ anime_filter: undefined, media_type: event.target.value || undefined, page: undefined, expanded: undefined })}
          className="rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3 py-2">
          <option value="">All media types</option><option value="movie">Movies</option><option value="tv">TV shows</option><option value="anime">Anime</option>
        </select>
        {mediaType === 'anime' && <select aria-label="Anime tracks" value={animeFilter || ''}
          className="px-3 py-2 text-sm rounded-lg border border-gray-300 dark:border-gray-600 dark:bg-gray-700"
          onChange={event => update({ anime_filter: event.target.value || undefined, page: undefined, expanded: undefined,
            ...(event.target.value && issueCategory === 'scan_failed' ? { issue_category: undefined, has_issues: undefined } : {}) })}>
          <option value="">All anime tracks</option>
          {Object.entries(animeFilters).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>}
      </div>
      <ActiveFilters filters={currentFilters} />

      <div className="flex flex-wrap gap-2 items-start">
        <div className="w-full min-w-0 md:flex-1"><ReviewFilters filters={currentFilters} /></div>
        {storage && <button className="secondary text-sm" onClick={() => update({storage: undefined})}>Close duplicates</button>}
        {batch && <button className="secondary text-sm" onClick={() => {setChecked([]); setBatch(false)}}>Exit selection</button>}
      </div>
      {storage && <StorageReview />}
      {batch && !updatingSearch && data && <BatchReview key={scope} filters={filters} checked={checked} select={setChecked} total={data.total}
        done={id => { setBatch(false); setChecked([]); setQueuedJob(id) }} />}

      {feedback}


      {/* Files Table */}
      {isLoading ? (
        <div className="flex items-center justify-center py-12">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500"></div>
        </div>
      ) : (
        <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 overflow-x-auto">
          <table className="w-full files-table">
            <thead className="bg-gray-50 dark:bg-gray-700/50">
              <tr>
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-500 dark:text-gray-400">File</th>
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-500 dark:text-gray-400 hidden md:table-cell">Size</th>
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-500 dark:text-gray-400">Audio Tracks</th>
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-500 dark:text-gray-400">Status</th>
                <th className="relative w-10"><span className="sr-only">Details</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
              {data?.items.map((file) => (
                <Fragment key={file.id}>
                  <tr onClick={() => setExpandedFile(expandedFile === file.id ? null : file.id)}
                    className="hover:bg-gray-50 dark:hover:bg-gray-700/50 cursor-pointer"
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        {batch && <input type="checkbox" aria-label={'Select ' + file.filename} disabled={checked === null}
                          checked={checked === null || checked.includes(file.id)} onClick={e => e.stopPropagation()}
                          onChange={e => setChecked(e.target.checked ? [...(checked ?? []), file.id] : checked?.filter(id => id !== file.id) ?? [])} />}
                        <FileVideo className="w-5 h-5 text-gray-400 flex-shrink-0" />
                        <button type="button" aria-label={`Audio details for ${file.filename}`} aria-expanded={expandedFile === file.id}
                          data-return-id={`files-${file.id}`} aria-controls={`file-details-${file.id}`}
                          className="text-left text-sm text-gray-900 dark:text-white max-w-sm min-w-0 [overflow-wrap:anywhere] font-medium">
                          {file.filename}
                          {file.coverage?.filter(c => c.kind === 'follow' || c.kind === 'optional_sub').map(c =>
                            <span className="block mt-1 text-xs muted" key={c.kind + c.language}>
                              {languageName(c.language)} {c.kind === 'follow' ? 'audio' : 'subtitles'} · {c.status} (optional)
                            </span>)}
                          {mediaType === 'anime' && (!file.profile_snapshot || animeFilter) && <span className="block mt-1 text-xs text-gray-500 dark:text-gray-400">
                            {animeFilters[`dub_${file.dub_status ?? 'unknown'}`]} · {file.subtitle_tracks == null ? animeFilters.sub_unchecked : file.english_subtitles === 'embedded' || file.english_subtitles === 'external'
                              ? 'English subtitles (' + file.english_subtitles + ')' : animeFilters[`sub_${file.english_subtitles ?? 'unchecked'}`]}
                          </span>}
                        </button>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-500 dark:text-gray-400 hidden md:table-cell">
                      {formatFileSize(file.file_size)}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {file.audio_tracks.slice(0, 3).map((track) => (
                          <AudioTrackBadge key={track.id} track={track} />
                        ))}
                        {file.audio_tracks.length > 3 && (
                          <span className="text-xs text-gray-500">+{file.audio_tracks.length - 3}</span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      {file.analysis_version === -1 ? <strong className="text-sm text-orange-400">Scan failed · Rescan before editing</strong>
                        : file.has_issues ? <ReviewReasons file={file} /> : <span className="text-sm text-gray-500">OK</span>}
                    </td>
                    <td className="px-4 py-3">
                      {expandedFile === file.id ? (
                        <ChevronUp className="w-4 h-4 text-gray-400" />
                      ) : (
                        <ChevronDown className="w-4 h-4 text-gray-400" />
                      )}
                    </td>
                  </tr>
                  {expandedFile === file.id && (
                    <tr id={`file-details-${file.id}`} className="bg-gray-50 dark:bg-gray-700/30">
                      <td colSpan={5} className="px-4 py-4">
                        {fileDetails(file)}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
          {data?.items.length === 0 && (
            <div className="p-8 text-center text-gray-500 dark:text-gray-400">
              <p>No files found</p>
              <p className="text-sm mt-1">{searchDraft ? 'Try a shorter title or clear individual filters above.' : 'Broaden the filters or check that your folders have been scanned.'}</p>
              {page > 1 && <button className="action-link" onClick={() => setPage(1)}>First page</button>}
            </div>
          )}
        </div>
      )}

      {/* Pagination */}
      {data && data.pages > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm text-gray-600 dark:text-gray-400">
            Showing {(page - 1) * 25 + 1} - {Math.min(page * 25, data.total)} of {data.total} files
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page === 1}
              className="px-3 py-1 rounded border border-gray-300 dark:border-gray-600 disabled:opacity-50"
            >
              Previous
            </button>
            <span className="text-sm text-gray-600 dark:text-gray-400">
              Page {page} of {data.pages}
            </span>
            <label className="text-sm text-gray-600 dark:text-gray-400">Jump to</label>
            <input
              aria-label="Page number"
              type="number"
              min={1}
              max={data.pages}
              value={page}
              onChange={(e) => {
                const value = Number(e.target.value)
                if (!Number.isNaN(value)) {
                  setPage(Math.min(data.pages, Math.max(1, value)))
                }
              }}
              className="w-16 px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
            />
            <button
              onClick={() => setPage((p) => Math.min(data.pages, p + 1))}
              disabled={page === data.pages}
              className="px-3 py-1 rounded border border-gray-300 dark:border-gray-600 disabled:opacity-50"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
