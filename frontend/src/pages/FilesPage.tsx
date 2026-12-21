import { Fragment, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import StorageReview, { Reduction } from '../components/StorageReview'
import { sizeLabel } from '../utils/size'
import PlexMatch from '../components/PlexMatch'
import BatchReview from '../components/BatchReview'
import ReviewFilters, { extraFilters } from '../components/ReviewFilters'
import { ProfileSummary } from '../components/Profiles'
import VerifyLanguage from '../components/VerifyLanguage'
import LanguageReview from '../components/LanguageReview'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, AlertTriangle, FileVideo, ChevronDown, ChevronUp, Download, RefreshCw } from 'lucide-react'
import { downloadFiles } from '../api/download'
import { mediaApi } from '../api/client'
import { refreshLibrary } from '../api/cache'
import { useDebounce } from '../hooks/useDebounce'
import { animeFilters, type AnimeFilter } from '../types'
import type { MediaFile, PaginatedResponse, AudioTrackRemovalPlan, IssueCategory, MediaType } from '../types'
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
          : message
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
      {track.language?.toUpperCase() || 'UND'}
      {track.is_default && <span className="text-[10px]" aria-label="Default audio">★</span>}
    </span>
  )
}

export default function FilesPage() {
  const [params, setParams] = useSearchParams()
  const positiveInt = (value: string | null) => value && /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined
  const page = positiveInt(params.get('page')) ?? 1
  const search = params.get('search') ?? ''
  const [searchDraft, setSearchDraft] = useState(search)
  useEffect(() => setSearchDraft(search), [search])
  const hasIssues = params.get('has_issues') === 'true' ? true : params.get('has_issues') === 'false' ? false : undefined
  const categories: IssueCategory[] = ['scan_failed', 'missing_required_audio', 'preferred_not_default', 'missing_english', 'missing_japanese', 'missing_dual_audio', 'unknown_language', 'preferred_codec']
  const issueCategory = categories.includes(params.get('issue_category') as IssueCategory) ? params.get('issue_category') as IssueCategory : undefined
  const animeKey = params.get('anime_filter') as AnimeFilter | null
  const mediaType = ['tv', 'movie', 'anime'].includes(params.get('media_type') || '') ? params.get('media_type') as MediaType : undefined
  const animeFilter = mediaType === 'anime' && animeKey && Object.hasOwn(animeFilters, animeKey) ? animeKey : undefined
  const fileId = positiveInt(params.get('file_id'))
  const expandedFile = positiveInt(params.get('expanded'))
  const returnTo = params.get('return_to')
  const safeReturn = returnTo && /^\/library(?:\/\d+)?(?:\?[^#]*)?$/.test(returnTo) ? returnTo : null
  const update = (values: Record<string, string | undefined>, replace = false) => {
    setParams((previous) => {
      const next = new URLSearchParams(previous)
      Object.entries(values).forEach(([key, value]) => value === undefined ? next.delete(key) : next.set(key, value))
      return next
    }, { replace })
  }
  const setPage = (value: number | ((previous: number) => number)) => update({ page: String(typeof value === 'function' ? value(page) : value) })
  const setExpandedFile = (id: number | null) => update({ expanded: id === null ? undefined : String(id) })
  const [trackKeepSelections, setTrackKeepSelections] = useState<Record<string, number[]>>({})
  const [tagSelections, setTagSelections] = useState<Record<string, number[]>>({})
  const editKey = (file: MediaFile) => `${file.id}:${file.last_scanned}`
  const [defaultTrackSelections, setDefaultTrackSelections] = useState<Record<string, string>>({})
  const [actionError, setActionError] = useState<string | null>(null)
  const [queuedJob, setQueuedJob] = useState<number | null>(null)
  const queryClient = useQueryClient()
  const debouncedSearch = useDebounce(search, 300)

  const refreshMedia = () => {
    setTrackKeepSelections({})
    setDefaultTrackSelections({})
    setTagSelections({})
    return refreshLibrary(queryClient)
  }

  const showActionError = (error: unknown) => {
    setActionError(apiError(error, 'The operation failed. Please try again.'))
    void refreshMedia()
  }

  const updateDefaultAudio = useMutation({
    mutationFn: ({ file, trackIndex }: { file: MediaFile; trackIndex: number }) =>
      mediaApi.updateDefaultAudio(file.id, { track_index: trackIndex, expected_last_scanned: file.last_scanned }),
    onSuccess: (response) => {
      setQueuedJob(response.data.id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      setActionError(null)
      return refreshMedia()
    },
    onError: showActionError,
  })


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

  const removeAudioTracks = useMutation({
    mutationFn: ({ file, keepTrackIndices, target, tags }: { file: MediaFile; keepTrackIndices: number[]; target?: number; tags: number[] }) =>
      mediaApi.removeAudioTracks(file.id, { keep_track_indices: keepTrackIndices, keep_backup: true, expected_last_scanned: file.last_scanned,
        ...(target != null ? { default_track_index: target } : {}),
        ...(tags.length ? { write_languages: Object.fromEntries(tags.map(i => [i, file.audio_tracks.find(t => t.track_index === i)!.verified_language!])) } : {}),
        ...(removalPlan?.policy_revision ? { expected_policy_revision: removalPlan.policy_revision } : {}),
        ...(removalPlan?.warnings?.length ? { acknowledge_policy_warnings: true } : {}),
      }),
    onSuccess: (response) => {
      setQueuedJob(response.data.id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      setActionError(null)
      return refreshMedia()
    },
    onError: showActionError,
  })

  const extra = extraFilters(params)
  const filters = {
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
  const expandedMediaFile = data?.items.find((file) => file.id === expandedFile)
  const previewKeepIndices = expandedMediaFile ? trackKeepSelections[`${expandedMediaFile.id}:${expandedMediaFile.last_scanned}`] : undefined
  const draftDefault = expandedMediaFile && defaultTrackSelections[editKey(expandedMediaFile)]
  const { data: removalPlan, isFetching: planLoading, error: planError } = useQuery<AudioTrackRemovalPlan>({
    queryKey: ['trackRemovalPlan', expandedFile, expandedMediaFile?.last_scanned, previewKeepIndices, draftDefault],
    queryFn: async () => (await mediaApi.getAudioTrackRemovalPlan(expandedFile!, previewKeepIndices, draftDefault ? Number(draftDefault) : undefined)).data,
    enabled: !!expandedMediaFile?.edit_capabilities?.remove_audio_tracks,
    retry: false,
  })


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

  const selectedKeepTrackIndices = (file: MediaFile) =>
    trackKeepSelections[`${file.id}:${file.last_scanned}`] ??
      (removalPlan?.file_id === file.id && removalPlan.last_scanned === file.last_scanned ? removalPlan.keep_track_indices : [])

  const toggleKeepTrack = (file: MediaFile, trackIndex: number) => {
    const selected = new Set(selectedKeepTrackIndices(file))
    if (selected.has(trackIndex)) {
      selected.delete(trackIndex)
      const key = editKey(file)
      if (defaultTrackSelections[key] === String(trackIndex)) setDefaultTrackSelections(prev => ({ ...prev, [key]: '' }))
      setTagSelections(prev => ({ ...prev, [key]: (prev[key] ?? []).filter(i => i !== trackIndex) }))
    } else {
      selected.add(trackIndex)
    }
    setTrackKeepSelections((prev) => ({
      ...prev,
      [`${file.id}:${file.last_scanned}`]: [...selected].sort((a, b) => a - b),
    }))
  }

  const handleRemoveAudioTracks = (file: MediaFile) => {
    if (planLoading || planError || !file.edit_capabilities?.remove_audio_tracks) return
    const keepTrackIndices = selectedKeepTrackIndices(file)
    const removeCount = file.audio_tracks.length - keepTrackIndices.length
    if (keepTrackIndices.length === 0) {
      setActionError('Select at least one audio track to keep.')
      return
    }
    const selection = defaultTrackSelections[editKey(file)]
    const target = selection ? Number(selection) : undefined
    const tags = (tagSelections[editKey(file)] ?? []).filter(i => keepTrackIndices.includes(i))
    if (tags.some(i => !file.audio_tracks.find(t => t.track_index === i)?.verified_language) ||
        file.audio_tracks.some(t => t.verified_language && !tags.includes(t.track_index))) {
      setActionError('Keep and write all verified tags, or clear those language decisions before editing.')
      return
    }
    if (!removeCount && !tags.length && target != null) return handleDefaultAudio(file)
    if (!removeCount && !tags.length) {
      setActionError('Choose a default, a verified tag or tracks to remove.')
      return
    }
    const describe = (keep: boolean) => file.audio_tracks
      .filter((track) => keepTrackIndices.includes(track.track_index) === keep)
      .map((track) => `#${track.track_index} ${(track.language || track.language_raw || 'und').toUpperCase()}${track.title ? ` (${track.title})` : ''}`)
      .join(', ')
    const changes = [
      target != null ? 'Set default track #' + target :
        file.audio_tracks.some(t => t.is_default && keepTrackIndices.includes(t.track_index))
          ? 'Keep existing flags on retained tracks' : 'No retained audio track is flagged as default.',
      ...tags.map(i => 'Write tag #' + i + ' → ' + file.audio_tracks.find(t => t.track_index === i)?.verified_language),
    ]
    const confirmed = window.confirm(
      `Edit ${file.filename}?\n\nKeep: ${describe(true)}\nRemove: ${describe(false) || "none"}\n${changes.join("\n")}${removalPlan?.warnings?.length ? `\n\nNew audio issues to acknowledge:\n${removalPlan.warnings.join('\n')}` : ''}\n\nThe original will be preserved as a .bak file. Existing backups will not be overwritten.`
    )
    if (!confirmed) return
    removeAudioTracks.mutate({ file, keepTrackIndices, tags, target })
  }

  const roleLabel = (role?: string) => role === 'music' ? 'Music only' : role === 'commentary' ? 'Commentary' : role === 'audio_description' ? 'Audio description' : 'Main audio'
  const handleDefaultAudio = (file: MediaFile) => {
    const selection = defaultTrackSelections[`${file.id}:${file.last_scanned}`]
    if (selection === undefined || selection === '') return
    const track = file.audio_tracks.find((track) => track.track_index === Number(selection))
    if (!track) return
    if (!window.confirm(`Set track #${track.track_index} as the only default in ${file.filename}?\n${(track.language || track.language_raw || 'UND').toUpperCase()} · ${roleLabel(track.role)}${track.title ? ` · ${track.title}` : ''}\nThe original will be kept as a .bak file. Move any existing backup first.`)) return
    updateDefaultAudio.mutate({ file, trackIndex: track.track_index })
  }

  return (
    <div className="space-y-6">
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
          <summary className="secondary list-none"><Download size={16} />Export<ChevronDown size={15} /></summary>
          <div className="panel absolute top-full mt-2 right-0 z-10 p-1 shadow-lg w-44">
            {(['csv','json'] as const).map(format => <button key={format} className="w-full text-left px-3 py-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700"
              onClick={event => {
                event.currentTarget.closest('details')!.open = false
                void handleExport(format)
              }}>Export {format.toUpperCase()}</button>)}
          </div>
        </details>
      </div>

      {safeReturn && <Link to={safeReturn} className="text-orange-600 underline">Back to title and season</Link>}
      {fileId && <p className="text-sm">Viewing file #{fileId}. <Link className="text-orange-600 underline" to="/files">Browse all files</Link></p>}
      {/* Search and Filters */}
      <div className="file-filters flex flex-wrap gap-2 text-sm">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-gray-400" />
          <input
            type="text"
            aria-label="Search files"
            placeholder="Search files..."
            value={searchDraft}
            onChange={(e) => {
              setSearchDraft(e.target.value)
              update({ search: e.target.value || undefined, page: undefined }, true)
            }}
            className="w-full pl-10 pr-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-800 text-gray-900 dark:text-white focus:ring-2 focus:ring-orange-500 focus:border-transparent"
          />
        </div>
        <select
          aria-label="Issue status"
          value={hasIssues === undefined ? '' : hasIssues.toString()}
          onChange={(e) => {
            update({ has_issues: e.target.value || undefined, page: undefined,
              ...(e.target.value === 'false' && issueCategory === 'scan_failed' ? { issue_category: undefined } : {}) })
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
            update({ issue_category: e.target.value || undefined, page: undefined,
              ...(e.target.value === 'scan_failed' ? { has_issues: 'true', anime_filter: undefined } : {}) })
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
          <option value="preferred_codec">No preferred audio codec</option>
        </select>
        <select aria-label="Media type" value={mediaType || ''} onChange={(event) => update({ anime_filter: undefined, media_type: event.target.value || undefined, page: undefined })}
          className="rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3 py-2">
          <option value="">All media types</option><option value="movie">Movies</option><option value="tv">TV shows</option><option value="anime">Anime</option>
        </select>
        {mediaType === 'anime' && <select aria-label="Anime tracks" value={animeFilter || ''}
          className="px-3 py-2 text-sm rounded-lg border border-gray-300 dark:border-gray-600 dark:bg-gray-700"
          onChange={event => update({ anime_filter: event.target.value || undefined, page: undefined,
            ...(event.target.value && issueCategory === 'scan_failed' ? { issue_category: undefined, has_issues: undefined } : {}) })}>
          <option value="">All anime tracks</option>
          {Object.entries(animeFilters).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>}
        {(search || issueCategory || mediaType || hasIssues !== undefined || Object.values(extra).some(Boolean)) &&
          <button onClick={() => setParams({})} className="text-sm text-orange-600 px-2">Clear filters</button>}
      </div>

      <div className="flex flex-wrap gap-2 items-start">
        <div className="w-full min-w-0 md:flex-1"><ReviewFilters filters={currentFilters} /></div>
        <button className="secondary text-sm" aria-expanded={storage} onClick={() => update({ storage: storage ? undefined : '1' })}>
          {storage ? 'Close storage' : 'Storage'}
        </button>
        <button className="secondary text-sm" aria-expanded={batch} disabled={updatingSearch} onClick={() => { setChecked([]); setBatch(!batch) }}>
          {batch ? 'Exit selection' : 'Select files'}
        </button>
      </div>
      {storage && <StorageReview />}
      {batch && !updatingSearch && data && <BatchReview key={scope} filters={filters} checked={checked} select={setChecked} total={data.total}
        done={id => { setBatch(false); setChecked([]); setQueuedJob(id) }} />}

      {/* Error message */}
      {error && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">{apiError(error, 'Failed to load files. Please try again.')}</p>
        </div>
      )}

      {queuedJob && <p role="status" className="text-sm text-orange-700 dark:text-orange-400">Job #{queuedJob} queued. <Link className="underline" to="/jobs">View progress and results in Jobs</Link>.</p>}
      {actionError && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">{actionError}</p>
        </div>
      )}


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
                          aria-controls={`file-details-${file.id}`}
                          className="text-left text-sm text-gray-900 dark:text-white max-w-sm min-w-0 [overflow-wrap:anywhere] font-medium">
                          {file.filename}
                          {mediaType === 'anime' && <span className="block mt-1 text-xs text-gray-500 dark:text-gray-400">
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
                        <div className="space-y-3">
                          <p className="text-sm">Last checked with {file.profile_snapshot ? <>
                            <strong>{file.profile_snapshot.name}</strong> ({file.profile_snapshot.source})<br />
                            <ProfileSummary rules={file.profile_snapshot} />
                          </> : <Link className="underline" to="/settings?section=preferences">account preferences</Link>}</p>
                          <div>
                            <span className="text-sm font-medium text-gray-700 dark:text-gray-300">Audio tracks</span>
                            <div className="mt-2 space-y-2">
                              {file.audio_tracks.map((track) => (
                                <div key={track.id} className="flex flex-wrap items-center gap-2 text-sm">
                                  <span>#{track.track_index} · Tag: {track.language_raw || 'not tagged'}</span>
                                  <AudioTrackBadge track={track} />
                                  {track.role && track.role !== 'main' && <span>{roleLabel(track.role)}</span>}
                                  {track.verified_language && <span>Verified</span>}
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
                              disabled={rescanFile.isPending}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50"
                            >
                              <RefreshCw className={`w-3.5 h-3.5 ${rescanFile.isPending && rescanFile.variables === file.id ? 'animate-spin' : ''}`} />
                              Rescan File
                            </button>
                          </div>
                          <details className="file-action">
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
                                  <strong>{(track.language || 'und').toUpperCase()}</strong> · {track.source} · {track.format || 'Unknown format'}
                                  {track.is_default && ' · Default'}{track.is_forced && ' · Forced'}{track.is_sdh && ' · SDH'}
                                  {track.dialogue_uncertain && ' · Check dialogue coverage'}
                                  {!track.dialogue && !track.is_forced && ' · Supplemental'}
                                  <span className="block text-gray-500">{track.filename || track.title}</span>
                                </li>)}</ul>}
                          </details>
                          <VerifyLanguage file={file} />
                          <details className="file-action">
                            <summary>{file.language_review_note ? 'View review note' : 'Add review note'}</summary>
                          <LanguageReview key={file.id} file={file} />
                          </details>
                          {file.edit_capabilities?.set_default_audio && !file.edit_capabilities.remove_audio_tracks && <details className="file-action">
                            <summary>Change default audio</summary>
                            <div className="flex flex-wrap gap-2 items-center">
                            <span className="text-sm font-medium text-gray-700 dark:text-gray-300">Set default audio:</span>
                            <select aria-label={`Default audio track for ${file.filename}`}
                              value={defaultTrackSelections[`${file.id}:${file.last_scanned}`] ?? ''}
                              onChange={(event) => setDefaultTrackSelections((previous) => ({ ...previous, [`${file.id}:${file.last_scanned}`]: event.target.value }))}
                              disabled={updateDefaultAudio.isPending || removeAudioTracks.isPending || !file.edit_capabilities?.set_default_audio}
                              className="max-w-full px-2 py-1 text-sm rounded border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800">
                              <option value="">Choose an exact track…</option>
                              {file.audio_tracks.map((track) => <option key={track.id} value={track.track_index}>
                                #{track.track_index} {(track.language || track.language_raw || 'UND').toUpperCase()} · {roleLabel(track.role)}{track.title ? ` · ${track.title}` : ''}{track.codec ? ` · ${track.codec}` : ''}{track.channels ? ` · ${track.channels}ch` : ''}
                              </option>)}
                            </select>
                            <button onClick={() => handleDefaultAudio(file)}
                              disabled={!defaultTrackSelections[`${file.id}:${file.last_scanned}`] || updateDefaultAudio.isPending || removeAudioTracks.isPending || !file.edit_capabilities?.set_default_audio}
                              className="px-2.5 py-1 text-xs rounded border border-gray-300 dark:border-gray-600 disabled:opacity-50">
                              Set selected track as default
                            </button>
                          </div>
                          {file.edit_capabilities?.default_audio_reason && (
                            <p className="text-xs text-gray-500 dark:text-gray-400">{file.edit_capabilities.default_audio_reason}</p>
                          )}
                          </details>}
                          {file.edit_capabilities?.remove_audio_tracks && <details className="file-action">
                            <summary>Edit audio tracks</summary>
                          <div className="rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 p-3 space-y-3">
                            <div>
                              <span className="text-sm font-medium text-amber-800 dark:text-amber-300">Choose tracks to keep</span>
                              <p className="text-xs text-amber-700 dark:text-amber-400 mt-1">
                                Your audio rules suggest which tracks to keep. Unchecked tracks will be removed.
                                <button className="ml-2 underline" disabled={planLoading || removeAudioTracks.isPending}
                                  onClick={() => setTrackKeepSelections(prev => ({ ...prev, [editKey(file)]: file.audio_tracks.map(t => t.track_index) }))}>Keep all</button>
                              </p>
                              {removalPlan && !planLoading && <Reduction file={file} keep={selectedKeepTrackIndices(file)} />}
                              {!!removalPlan?.warnings?.length && <div role="alert" className="text-sm text-amber-800 dark:text-amber-300 mt-2">
                                This selection introduces audio issues:
                                <ul className="list-disc pl-5">{removalPlan.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
                              </div>}
                              <p className="text-xs text-amber-700 dark:text-amber-400 mt-1" role="status">
                                {file.edit_capabilities?.track_removal_reason || (planError ? apiError(planError, 'Unable to verify the selection. Check the tracks and try again.') : planLoading ? 'Loading saved track preferences...' : '')}
                              </p>
                            </div>
                            <div className="flex flex-wrap gap-2">
                              {file.audio_tracks.map((track) => {
                                const selected = selectedKeepTrackIndices(file).includes(track.track_index)
                                return (
                                  <div key={track.id} className="flex flex-wrap items-center gap-2">
                                  <label
                                    className="inline-flex items-center gap-2 px-2.5 py-1 text-xs rounded border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-200"
                                  >
                                    <input
                                      type="checkbox"
                                      checked={selected}
                                      disabled={planLoading || removeAudioTracks.isPending || !file.edit_capabilities?.remove_audio_tracks}
                                      onChange={() => toggleKeepTrack(file, track.track_index)}
                                      className="w-3.5 h-3.5 text-orange-500 rounded"
                                    />
                                    Keep #{track.track_index} {track.language?.toUpperCase() || track.language_raw?.toUpperCase() || 'UND'}
                                  </label>
                                  {selected && track.verified_language &&
                                    <label className="flex items-center gap-2 text-xs">
                                      <input type="checkbox" disabled={planLoading || removeAudioTracks.isPending}
                                        checked={tagSelections[editKey(file)]?.includes(track.track_index) ?? false}
                                        onChange={event => {
                                          const key = editKey(file)
                                          const tags = tagSelections[key] ?? []
                                          const checked = event.target.checked
                                          setTagSelections(prev => ({ ...prev, [key]: checked
                                            ? [...tags, track.track_index] : tags.filter(i => i !== track.track_index) }))
                                        }} />
                                      Write verified tag #{track.track_index} · {track.language_raw || 'und'} → {track.verified_language}
                                    </label>}
                                  </div>
                                )
                              })}
                            </div>
                            <label className="flex flex-wrap items-center gap-2 text-sm">Default audio
                              <select aria-label={`Default audio track for ${file.filename}`}
                                value={defaultTrackSelections[editKey(file)] ?? ''}
                                onChange={event => {
                                  const value = event.target.value
                                  setTrackKeepSelections(prev => ({ ...prev, [editKey(file)]: selectedKeepTrackIndices(file) }))
                                  setDefaultTrackSelections(prev => ({ ...prev, [editKey(file)]: value }))
                                }}
                                disabled={planLoading || updateDefaultAudio.isPending || removeAudioTracks.isPending || !file.edit_capabilities?.set_default_audio}
                                className="max-w-full px-2 py-1 rounded border dark:border-gray-600 bg-white dark:bg-gray-800">
                                <option value="">Keep existing flags</option>
                                {file.audio_tracks.filter(t => selectedKeepTrackIndices(file).includes(t.track_index) && (!t.role || t.role === 'main'))
                                  .map(t => <option key={t.id} value={t.track_index}>#{t.track_index} {t.language?.toUpperCase()} {t.title} {t.codec} {t.channels ? t.channels + 'ch' : ''}</option>)}
                              </select>
                            </label>
                            <p className="text-xs">Verify spoken language above to include tag corrections. All changes use one backup.</p>
                            <button
                              onClick={(e) => {
                                e.stopPropagation()
                                handleRemoveAudioTracks(file)
                              }}
                              disabled={removeAudioTracks.isPending || updateDefaultAudio.isPending || planLoading || !!planError || removalPlan?.last_scanned !== file.last_scanned || !file.edit_capabilities?.remove_audio_tracks}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white"
                            >
                              {removeAudioTracks.isPending && removeAudioTracks.variables?.file.id === file.id
                                ? 'Queuing…'
                                : 'Apply audio changes'}
                            </button>
                          </div>
                          </details>}
                          {!file.edit_capabilities?.set_default_audio && file.edit_capabilities?.default_audio_reason &&
                            <p className="text-sm text-gray-500">{file.edit_capabilities.default_audio_reason}</p>}
                          {!file.edit_capabilities?.remove_audio_tracks && file.edit_capabilities?.track_removal_reason !== file.edit_capabilities?.default_audio_reason &&
                            <p className="text-sm text-gray-500">{file.edit_capabilities?.track_removal_reason}</p>}
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
          {data?.items.length === 0 && (
            <div className="p-8 text-center text-gray-500 dark:text-gray-400">
              {fileId ? 'File not found or unavailable with these filters.' : 'No files found'}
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
