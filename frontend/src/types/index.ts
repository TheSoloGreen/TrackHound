// User types
export interface User {
  username?: string | null
  must_change_password?: boolean
  has_local_password?: boolean
  plex_connected?: boolean
  id: number
  plex_username: string
  plex_email: string | null
  plex_thumb_url: string | null
  created_at: string
  last_login: string
}

export type IssueCategory = 'scan_failed' | 'missing_required_audio' | 'preferred_not_default' | 'missing_english' | 'missing_japanese' | 'missing_dual_audio' | 'unknown_language' | 'preferred_codec' | 'quality' | 'supplemental' | 'dialogue_subtitles'
export const animeFilters = {
  dub_missing: 'Missing English dub',
  dub_available: 'Has English dub',
  dub_unknown: 'Dub unknown',
  sub_missing: 'Missing English subtitles',
  sub_unknown: 'Subtitles need review',
  sub_unchecked: 'Subtitles not checked',
} as const
export type AnimeFilter = keyof typeof animeFilters
export type Coverage = {
  kind: 'follow' | 'audio' | 'subtitle' | 'optional_sub'
  language: string
  status: 'available' | 'missing' | 'unknown' | 'unchecked'
}
export interface FileFilters {
  coverage_kind?: Coverage['kind']
  coverage_language?: string
  coverage_status?: Coverage['status']
  information?: boolean
  anime_filter?: AnimeFilter
  page?: number
  page_size?: number
  has_issues?: boolean
  show_id?: number
  season_id?: number
  search?: string
  issue_category?: IssueCategory
  media_type?: MediaType
  file_id?: number
  location_id?: number
  language?: string
  codec?: string
  channels?: number
  default_status?: string
  sort?: string
  direction?: string
}

export interface SavedView { id: number; name: string; filters: FileFilters }

// Media type union
export type MediaType = 'tv' | 'movie' | 'anime'

// Scan types
export interface ScanLocation {
  id: number
  path: string
  label: string
  media_type: MediaType
  enabled: boolean
  last_scanned: string | null
  file_count: number
  created_at: string
}

export interface DirectoryEntry {
  name: string
  path: string
}

export interface DirectoryBrowseResponse {
  current_path: string
  directories: DirectoryEntry[]
}

export type ScanTotals = Partial<Record<'new_issues' | 'resolved' | 'english_added' | 'succeeded' | 'failed' | 'skipped' | 'added' | 'changed' | 'missing' | 'unchanged', number>> & {
  audio_added?: Record<string, number>
}
export interface Job {
  target_name?: string | null
  target_title?: string | null
  edit_ids?: number[]
  stage?: string
  warning_files?: Record<number, number>
  id: number
  kind: 'replacement' | 'scan' | 'rescan_file' | 'rescan_show' | 'default_audio' | 'remove_audio' | 'language_tag' | 'hash' | 'backup' | 'batch' | 'restore' | 'delete_backup' | 'reevaluate'
  target_file_id?: number | null
  target_show_id?: number | null
  status: 'queued' | 'running' | 'completed' | 'completed_with_warnings' | 'completed_with_errors' | 'cancelled' | 'failed' | 'interrupted' | 'superseded'
  progress: { error_count?: number; warning_count?: number; items?: { id: number; path: string; state: string; message?: string }[]; files_scanned?: number; files_total?: number; current_file?: string; errors?: string[]; warnings?: string[] }
  result: { rejected?: boolean; scheduled?: boolean; changes?: ScanTotals; rule?: string; incremental?: boolean; locations?: string[]; message?: string; file_id?: number; backup_path?: string; reevaluated?: number; unchanged?: number; needs_scan?: number; policy_revision?: string }
  error: string | null
  cancel_requested: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface ScanStatus {
  changes?: ScanTotals
  warning_files?: Record<number, number>
  job_id?: number
  job_status?: string
  cancel_requested?: boolean
  is_running: boolean
  current_location: string | null
  files_scanned: number
  files_total: number
  current_file: string | null
  started_at: string | null
  errors: string[]
  warnings: string[]
  error_count: number
  warning_count: number
  files_removed: number
  finished_at: string | null
  outcome: 'idle' | 'running' | 'completed' | 'completed_with_warnings' | 'completed_with_errors' | 'cancelled' | 'failed'
}

// Audio track types
export interface AudioTrack {
  id: number
  track_index: number
  language: string | null
  measured_language?: string | null
  verified_language?: string | null
  language_raw: string | null
  codec: string | null
  channels: number | null
  channel_layout: string | null
  bitrate: number | null
  estimated_bytes?: number | null
  is_default: boolean
  is_forced: boolean
  title: string | null
  role?: 'main' | 'commentary' | 'audio_description' | 'music'
}

// Media types
export interface MediaEditCapabilities {
  set_default_audio: boolean
  remove_audio_tracks: boolean
  default_audio_reason: string | null
  track_removal_reason: string | null
}

export interface AudioTrackRemovalPlan {
  file_id: number
  last_scanned: string
  keep_track_indices: number[]
  required_languages?: string[]
  warnings?: string[]
  policy_revision?: string
}

export interface SubtitleTrack {
  source: 'embedded' | 'external'
  language?: string | null
  language_raw?: string | null
  title?: string | null
  format?: string | null
  filename?: string | null
  is_default: boolean
  is_forced: boolean
  is_sdh: boolean
  dialogue: boolean
  dialogue_uncertain?: boolean
}

export type RuleSnapshot = ProfileRules & { source: string; anime?: boolean; profile_id?: number }
export interface MediaFile {
  evaluated_rule?: RuleSnapshot | null
  next_rule?: RuleSnapshot | null
  rule_status?: 'current' | 'pending' | 'needs_scan'
  information?: {code: string; message: string}[]
  coverage?: Coverage[]
  id: number
  file_path: string
  filename: string
  episode_number: number | null
  profile_snapshot?: ProfileRules & { source: string } | null
  subtitle_tracks?: SubtitleTrack[] | null
  episode_end?: number | null
  episode_source?: string | null
  episode_review?: string | null
  episode_title: string | null
  file_size: number
  container_format: string | null
  duration_ms: number | null
  last_scanned: string
  has_issues: boolean
  issue_details: string | null
  issues?: { code: string; severity: 'error' | 'warning'; message: string; details: Record<string, unknown> }[]
  issue_evaluation_version?: number | null
  dub_status?: 'available' | 'missing' | 'unknown' | null
  english_subtitles?: 'embedded' | 'external' | 'missing' | 'unknown' | null
  analysis_version?: number | null
  issue_policy_revision?: string | null
  plex_match?: { status: string; strategy?: string; candidates?: number; confidence?: string } | null
  language_reviews?: { index: number; language: string; status: string; verified_at: string; reviewer: number; language_raw: string | null }[]
  language_review_note?: string | null
  audio_tracks: AudioTrack[]
  edit_capabilities?: MediaEditCapabilities
}

export interface Season {
  id: number
  season_number: number
  episode_count: number
  issues_count: number
}

export interface SeasonDetail extends Season {
  media_files: MediaFile[]
}

export interface Show {
  id: number
  title: string
  media_type: MediaType
  base_media_type: 'tv' | 'movie'
  is_anime: boolean
  anime_source: string | null
  thumb_url: string | null
  season_count: number
  episode_count: number
  file_count: number
  issues_count: number
  created_at: string
  updated_at: string
}

export interface ShowDetail extends Show {
  seasons: Season[]
  media_files: MediaFile[]
}

// Settings types
export interface AudioPreferences {
  require_english_non_anime: boolean
  require_japanese_anime: boolean
  require_english_subtitles_anime?: boolean
  require_dual_audio_anime: boolean
  check_default_track: boolean
  preferred_codecs: string[]
  auto_fix_english_default_non_anime: boolean
  audio_track_keep_languages: string[]
}

export interface AnimeDetectionSettings {
  use_plex_genres: boolean
  anime_genres: string[]
  anime_folder_keywords: string[]
}

export type ViewingRules = { account: ProfileRules } & Partial<Record<MediaType, ProfileRules | null>>
export type RulePreview = {total: number; before: number; after: number; newly_flagged: number; cleared: number; needs_scan: number}

export interface UserSettings {
  setup_complete?: boolean
  viewing_rules?: ViewingRules | null
  audio_preferences: AudioPreferences
  anime_detection: AnimeDetectionSettings
  file_extensions: string[]
}

export interface EvaluationStatus {
  policy_revision: string
  files_total: number
  files_current: number
  files_pending: number
  files_needing_scan: number
  latest_job: Job | null
}

// Dashboard stats
export interface DashboardStats {
  coverage?: (Coverage & { count: number })[]
  review_counts?: Partial<Record<IssueCategory, number>>
  anime_counts?: Record<AnimeFilter, number>
  total_titles: number
  total_files: number
  total_files_with_issues: number
  movie_count: number
  tv_count: number
  anime_count: number
  missing_english_count: number
  missing_japanese_count: number
  missing_dual_audio_count: number
  missing_english_movies_count: number
  missing_english_tv_count: number
  missing_english_anime_count: number
  missing_japanese_movies_count: number
  missing_japanese_tv_count: number
  missing_japanese_anime_count: number
  missing_dual_audio_movies_count: number
  missing_dual_audio_tv_count: number
  missing_dual_audio_anime_count: number
  preferred_not_default_count?: number
  preferred_not_default_movies_count?: number
  preferred_not_default_tv_count?: number
  preferred_not_default_anime_count?: number
  last_scan: string | null
}

// Pagination
export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  pages: number
}

export interface ProfileRules {
  audio_match?: 'all' | 'any'
  follow_audio?: string[]
  follow_subtitles?: string[]
  default_info?: boolean
  quality_info?: boolean
  supplemental?: 'off' | 'info' | 'review'
  name: string
  required_audio: string[]
  required_subtitles: string[]
  keep_languages: string[]
  default_language: string | null
  check_default: boolean
  preferred_codecs: string[]
  min_channels: number | null
  commentary: string
}
export interface ReviewProfile extends ProfileRules {
  id: number
  location_ids: number[]
  show_ids: number[]
}

export type BatchSelection = {
  filters: FileFilters
  ids?: number[]
  action: 'rescan' | 'default' | 'remove'
  language?: string
}

export type BatchPlan = {
  key: string
  ready: number
  skipped: number
  backup_bytes: number
  enough_space: boolean
  volumes: { folder: string; free: number; required: number }[]
  items: {
    id: number; path: string; size: number; skip?: string; backup?: string
    estimated_bytes?: number | null; keep?: number[]; remove?: number[]; required: string[]; warnings: string[]; target?: number
    tracks: { index: number; language: string | null; language_raw: string | null; is_default: boolean;
      role: string; title?: string; codec?: string; channels?: number }[]
  }[]
}

export interface PlexChoice {
  server_id: string
  libraries: string[]
  mappings: { root: string; location_id: number }[]
}
