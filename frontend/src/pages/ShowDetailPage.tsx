import { ManagedTitle } from '../components/Managers'
import PlexMatch from '../components/PlexMatch'
import { ProfileChoice } from '../components/Profiles'
import { useParams, Link, useLocation, useSearchParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, AlertTriangle, RefreshCw } from 'lucide-react'
import { mediaApi } from '../api/client'
import { refreshLibrary } from '../api/cache'
import type { ShowDetail, SeasonDetail, MediaFile, MediaType } from '../types'
import { useRef, useState } from 'react'
import { trackLabel, languageMessage } from '../utils/languages'

const MEDIA_TYPE_BADGE: Record<MediaType, { label: string; classes: string }> = {
  movie: {
    label: 'Movie',
    classes: 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400',
  },
  tv: {
    label: 'TV Show',
    classes: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400',
  },
  anime: {
    label: 'Anime',
    classes: 'bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-400',
  },
}

function classificationReason(show: ShowDetail): string {
  if (show.anime_source === 'manual') {
    return show.is_anime ? 'Marked as anime manually.' : 'Marked as non-anime manually.'
  }
  return ({
    location: 'Classified as anime by the scan location.',
    folder: 'Classified as anime by a configured folder keyword.',
    plex_genre: 'Classified as anime by a configured Plex genre.',
  } as Record<string, string>)[show.anime_source ?? ''] ?? 'Anime classification source is unknown; review this title.'
}

function FileRow({
  file,
  showEpisodeNumber,
  onRescan,
  isRescanning,
}: {
  file: MediaFile
  showEpisodeNumber: boolean
  onRescan: (fileId: number) => void
  isRescanning: boolean
}) {
  const location = useLocation()
  return (
    <div
      className={`p-3 rounded-lg border ${
        file.has_issues
          ? 'border-red-200 bg-red-50 dark:border-red-800 dark:bg-red-900/20'
          : 'border-gray-200 bg-gray-50 dark:border-gray-700 dark:bg-gray-700/50'
      }`}
    >
      <div className="flex flex-col items-start gap-3 [overflow-wrap:anywhere]">
        <div className="min-w-0">
          <p className="font-medium text-gray-900 dark:text-white [overflow-wrap:anywhere]">
            {showEpisodeNumber && file.episode_number != null && <span className="text-orange-600 mr-2">
              {file.episode_source === 'absolute' ? '#' : 'E'}{file.episode_number}{file.episode_end ? '–' + file.episode_end : ''}
            </span>}{file.episode_title || file.filename}
          </p>
          {file.episode_title && <p className="text-xs text-gray-500">{file.filename} · {file.episode_source === 'plex' ? 'Plex' : 'Filename'}</p>}
          <PlexMatch match={file.plex_match} />
          {file.episode_review && <p className="text-sm text-orange-600">{file.episode_review}</p>}
          {file.issue_details && (
            <p className="text-sm text-red-600 dark:text-red-400 mt-1">
              {languageMessage(file.issue_details)}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link data-return-id={'file-' + file.id} aria-label={'View audio details for ' + file.filename} className="text-sm action-link" to={`/files?${new URLSearchParams({ file_id: String(file.id), expanded: String(file.id), return_to: location.pathname + location.search })}`}>View audio details</Link>
          <button
            aria-label={'Rescan ' + file.filename}
            onClick={() => onRescan(file.id)}
            disabled={isRescanning}
            className="inline-flex items-center gap-1.5 px-2 py-1 text-xs border border-gray-300 dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isRescanning ? 'animate-spin' : ''}`} />
            Rescan
          </button>
          {file.audio_tracks.map((track) => (
            <span
              key={track.id}
              className={`px-2 py-0.5 text-xs rounded ${
                track.language === 'en'
                  ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400'
                  : track.language === 'ja'
                  ? 'bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-400'
                  : 'bg-gray-100 text-gray-700 dark:bg-gray-600 dark:text-gray-300'
              }`}
              title={`${track.codec} ${track.channel_layout || ''} ${track.is_default ? '(default)' : ''}`}
            >
              {trackLabel(track)}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

export default function ShowDetailPage() {
  const { id } = useParams<{ id: string }>()
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const seasonParam = params.get('season')
  const flagged = params.get('flagged') === '1'
  const episodes = useRef<HTMLHeadingElement>(null)
  const setSelectedSeason = (season: number, issuesOnly = false) => {
    const next = new URLSearchParams(params)
    next.set('season', String(season))
    if (issuesOnly) next.set('flagged', '1')
    else next.delete('flagged')
    setParams(next)
    episodes.current?.focus({ preventScroll: true })
    episodes.current?.scrollIntoView?.({block: 'nearest'})
  }
  const libraryParams = new URLSearchParams(params)
  libraryParams.delete('season')
  libraryParams.delete('flagged')
  const libraryLink = '/library' + (libraryParams.size ? '?' + libraryParams : '')
  const [rescanError, setRescanError] = useState<string | null>(null)
  const [queuedJob, setQueuedJob] = useState<number | null>(null)

  const showId = Number(id)

  const { data: show, isLoading } = useQuery<ShowDetail>({
    queryKey: ['show', id],
    queryFn: async () => {
      const response = await mediaApi.getShow(showId)
      return response.data
    },
    enabled: !isNaN(showId),
  })

  const selectedSeason = seasonParam === null
    ? (show?.seasons.length === 1 ? show.seasons[0].season_number : null)
    : /^\d+$/.test(seasonParam) && Number.isSafeInteger(Number(seasonParam)) ? Number(seasonParam) : null
  const { data: seasonDetail, isLoading: seasonLoading, isError: seasonError } = useQuery<SeasonDetail>({
    queryKey: ['season', id, selectedSeason],
    queryFn: async () => {
      const response = await mediaApi.getSeason(showId, selectedSeason!)
      return response.data
    },
    enabled: selectedSeason !== null && !isNaN(showId) && !!show && show.base_media_type !== 'movie',
  })

  const rescanFileMutation = useMutation({
    mutationFn: (fileId: number) => mediaApi.rescanFile(fileId),
    onSuccess: (response) => {
      setQueuedJob(response.data.id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      setRescanError(null)
      return refreshLibrary(queryClient)
    },
    onError: () => {
      setRescanError('Failed to rescan file. Please confirm the file still exists and try again.')
      void refreshLibrary(queryClient)
    },
  })


  const rescanShowMutation = useMutation({
    mutationFn: () => mediaApi.rescanShow(showId),
    onSuccess: (response) => {
      setQueuedJob(response.data.id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      setRescanError(null)
      return refreshLibrary(queryClient)
    },
    onError: () => {
      setRescanError('Failed to rescan series. Please confirm files still exist and try again.')
      void refreshLibrary(queryClient)
    },
  })

  const toggleAnimeMutation = useMutation({
    mutationFn: (isAnime: boolean) =>
      mediaApi.updateShow(showId, { is_anime: isAnime, anime_source: isAnime ? 'manual' : undefined }),
    onSuccess: () => {
      setRescanError(null)
      return refreshLibrary(queryClient)
    },
    onError: () => { setRescanError('Failed to update classification. Please try again.') },
  })

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500"></div>
      </div>
    )
  }

  if (!show) {
    return (
      <div className="text-center py-12">
        <p className="text-gray-500">Title not found</p>
        <Link to={libraryLink} state={{ resume: true }} aria-label="Back to library" className="text-orange-500 hover:underline mt-2 inline-block">
          Back to library
        </Link>
      </div>
    )
  }

  const badge = MEDIA_TYPE_BADGE[show.media_type] || MEDIA_TYPE_BADGE.tv
  const isMovie = show.base_media_type === 'movie'

  function renderSummary() {
    if (isMovie) {
      const count = show!.media_files?.length || show!.file_count || 0
      return `${count} file${count !== 1 ? 's' : ''}`
    }
    return `${show!.season_count} season${show!.season_count !== 1 ? 's' : ''} • ${show!.episode_count} episode${show!.episode_count !== 1 ? 's' : ''}`
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="grid grid-cols-[auto_minmax(0,1fr)] lg:grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-3">
        <Link
          to={libraryLink} state={{ resume: true }} aria-label="Back to library"
          className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg"
        >
          <ArrowLeft className="w-5 h-5 text-gray-500" />
        </Link>
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
              {show.title}
            </h1>
            <span className={`px-2 py-0.5 text-xs font-medium rounded ${badge.classes}`}>
              {badge.label}
            </span>
          </div>
          <p className="text-gray-500 dark:text-gray-400 mt-1">
            {renderSummary()}
            {show.issues_count > 0 && (
              <span className="text-red-500 ml-2">
                • {show.issues_count} file{show.issues_count !== 1 ? 's' : ''} with issues
              </span>
            )}
          </p>
          {(show.is_anime || show.anime_source === 'manual') &&
            <p className="text-sm text-gray-500 dark:text-gray-400 mt-1" aria-label="Classification reason">
              {classificationReason(show)}
            </p>}
          <ProfileChoice target="title" id={show.id} label="Title profile" />
        </div>
        <div className="col-span-2 lg:col-span-1 flex flex-wrap items-center gap-2">
          <button
            onClick={() => rescanShowMutation.mutate()}
            disabled={rescanShowMutation.isPending}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-sm border border-gray-300 dark:border-gray-600 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${rescanShowMutation.isPending ? 'animate-spin' : ''}`} />
            {isMovie ? 'Rescan Movie' : 'Rescan Series'}
          </button>
          {/* Preserve access to unmark after the title moves into the anime category. */}
            <button
              onClick={() => toggleAnimeMutation.mutate(!show.is_anime)}
              disabled={toggleAnimeMutation.isPending}
              className={`px-4 py-2 rounded-lg font-medium transition-colors ${
                show.is_anime
                  ? 'bg-purple-100 text-purple-700 hover:bg-purple-200 dark:bg-purple-900/30 dark:text-purple-400'
                  : 'bg-gray-100 text-gray-700 hover:bg-gray-200 dark:bg-gray-700 dark:text-gray-300'
              }`}
            >
              {show.is_anime ? 'Unmark as Anime' : 'Mark as Anime'}
            </button>
        </div>
      </div>

      <ManagedTitle id={show.id} />
      {queuedJob && <p role="status" className="text-sm text-orange-700 dark:text-orange-400">Job #{queuedJob} queued. <Link className="underline" to={'/jobs?job=' + queuedJob}>View progress and results in Jobs</Link>.</p>}
      {rescanError && (
        <div className="p-4 bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-800 rounded-lg">
          <p className="text-sm text-red-700 dark:text-red-400">{rescanError}</p>
        </div>
      )}

      {/* Content — Movies: flat file list, TV/Anime: season layout */}
      {isMovie ? (
        <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4">
          <h2 className="font-semibold text-gray-900 dark:text-white mb-4">Files</h2>
          {show.media_files && show.media_files.length > 0 ? (
            <div data-scroll-key="movies" className="space-y-3 lg:max-h-[600px] lg:overflow-y-auto">
              {show.media_files.map((file) => (
                <FileRow
                  key={file.id}
                  file={file}
                  showEpisodeNumber={false}
                  onRescan={(fileId) => rescanFileMutation.mutate(fileId)}
                  isRescanning={rescanFileMutation.isPending && rescanFileMutation.variables === file.id}
                />
              ))}
            </div>
          ) : (
            <p className="text-gray-500 dark:text-gray-400 text-center py-8">
              No files found
            </p>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Season List */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4">
            <h2 className="font-semibold text-gray-900 dark:text-white mb-4">Seasons</h2>
            <div className="space-y-2">
              {show.seasons.map((season) => (
                <div key={season.id} className={'flex flex-wrap items-center rounded-lg ' +
                  (selectedSeason === season.season_number ? 'bg-orange-100 dark:bg-orange-900/30' : 'hover:bg-gray-100 dark:hover:bg-gray-700')}>
                  <button onClick={() => setSelectedSeason(season.season_number)}
                    aria-pressed={selectedSeason === season.season_number && !flagged}
                    className="flex-1 flex flex-wrap items-center justify-between gap-2 py-3 px-2 text-left">
                    <span className="font-medium">{season.season_number === 0 ? 'Specials' : 'Season ' + season.season_number}</span>
                    <span className="text-sm muted">{season.episode_count} {season.episode_count === 1 ? 'ep' : 'eps'}</span>
                  </button>
                  {season.issues_count > 0 && (
                    <button className="flex items-center gap-1 p-2 text-sm text-red-600 dark:text-red-400 underline"
                      aria-label={'Review ' + season.issues_count + ' flagged in ' + (season.season_number ? 'Season ' + season.season_number : 'Specials')}
                      aria-pressed={selectedSeason === season.season_number && flagged}
                      onClick={() => setSelectedSeason(season.season_number, true)}>
                      <AlertTriangle aria-hidden className="w-4 h-4" />{season.issues_count} flagged
                    </button>
                  )}
                </div>
              ))}
              {show.seasons.length === 0 && (
                <p className="text-gray-500 dark:text-gray-400 text-center py-4 text-sm">
                  No seasons found
                </p>
              )}
            </div>
          </div>

          {/* Episode List */}
          <div className="lg:col-span-2 bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4">
            <h2 ref={episodes} tabIndex={-1} className="font-semibold text-gray-900 dark:text-white mb-4">
              {selectedSeason === 0 ? 'Specials' : selectedSeason !== null ? `Season ${selectedSeason} Episodes` : 'Select a season'}
            </h2>
            {selectedSeason !== null && flagged && <p className="mb-3 text-sm">Flagged episodes only ·{' '}
              <button className="action-link" onClick={() => setSelectedSeason(selectedSeason)}>Show all episodes</button>
            </p>}
            {seasonError || (seasonParam !== null && selectedSeason === null) ? (
              <p role="alert">That season is unavailable. Choose a season from the list.</p>
            ) : seasonLoading ? (
              <div className="flex items-center justify-center py-8">
                <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-orange-500"></div>
              </div>
            ) : seasonDetail ? (
              <div key={selectedSeason + '-' + flagged} data-scroll-key={'episodes-' + selectedSeason} className="space-y-3 lg:max-h-[500px] lg:overflow-y-auto">
                {flagged && !seasonDetail.media_files.some(file => file.has_issues) && <p role="status">No flagged episodes remain in this season.</p>}
                {seasonDetail.media_files.filter(file => !flagged || file.has_issues).map((file) => (
                  <FileRow
                    key={file.id}
                    file={file}
                    showEpisodeNumber={true}
                    onRescan={(fileId) => rescanFileMutation.mutate(fileId)}
                    isRescanning={rescanFileMutation.isPending && rescanFileMutation.variables === file.id}
                  />
                ))}
              </div>
            ) : (
              <p className="text-gray-500 dark:text-gray-400 text-center py-8">
                Click a season to view episodes
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
