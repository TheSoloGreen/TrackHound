import axios from 'axios'
import type { ViewingRules, RulePreview, UserSettings, PlexChoice, BatchPlan, BatchSelection, FileFilters, SavedView, ProfileRules, ReviewProfile } from '../types'

export type ManagerServer = { host: string; port: number; ssl: boolean; url_base: string; api_key?: string }
export type ManagerMapping = { root: string; location_id: number }

const API_BASE_URL = import.meta.env.VITE_API_URL || ''

export const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Add auth token to requests
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// Handle auth errors — clear token and dispatch a storage event
// so useAuth can react via React Router instead of a hard redirect
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const currentToken = localStorage.getItem('token')
    // A request started before credential rotation must not discard the new session.
    if (error.response?.status === 401 && currentToken &&
        error.config?.headers?.Authorization === `Bearer ${currentToken}`) {
      localStorage.removeItem('token')
      // Dispatch storage event so useAuth picks up the change
      window.dispatchEvent(new StorageEvent('storage', { key: 'token', newValue: null }))
    }
    return Promise.reject(error)
  }
)

// Auth API
export const authApi = {
  getConfig: () => api.get<{ mode: 'none' | 'login' }>('/api/auth/config'),
  setConfig: (data: { mode: 'none' | 'login'; username?: string; password?: string }) => api.put('/api/auth/config', data),
  getBuildInfo: () => api.get<{ version: string; revision: string }>('/api/info', { headers: { 'Cache-Control': 'no-cache' } }),
  passwordLogin: (username: string, password: string) => api.post<{ access_token: string }>('/api/auth/login', { username, password }),
  updateAccount: (data: { username: string; current_password: string; new_password?: string }) => api.put<{ access_token: string }>('/api/auth/account', data),
  linkPlex: (pinId: number) => api.post<{ access_token: string }>(`/api/auth/plex/link?pin_id=${pinId}`),
  initiateLogin: () => api.get<{ pin_id: number; pin_code: string; auth_url: string }>('/api/auth/plex/login'),
  completeLogin: (pinId: number) => api.post<{ access_token: string }>(`/api/auth/plex/callback?pin_id=${pinId}`),
  getCurrentUser: () => api.get('/api/auth/me'),
  logout: () => api.post('/api/auth/logout'),
}

// Scan API
export const jobsApi = {
  changes: (id: number, state: string, offset: number, language?: string) => api.get('/api/jobs/' + id + '/changes', { params: { state, offset, language } }),
  history: (offset: number, job_id?: number, edit_id?: number, file_id?: number) =>
    api.get('/api/jobs/edits/history', { params: { offset, job_id, edit_id, file_id } }),
  availability: (id: number) => api.get('/api/jobs/edits/' + id + '/availability'),
  review: (id: number) => api.get('/api/jobs/edits/' + id + '/review'),
  deleteBackup: (id: number, key: string) => api.post('/api/jobs/edits/' + id + '/delete-backup', { key, confirm_delete: true }),
  restore: (id: number, key: string) => api.post('/api/jobs/edits/' + id + '/restore', { key, confirm: true }),
  list: (offset = 0, search?: string, attention?: boolean, job_id?: number) => api.get('/api/jobs', { params: { offset, limit: 50, search, attention, job_id } }),
  get: (id: number) => api.get(`/api/jobs/${id}`),
  cancel: (id: number) => api.post(`/api/jobs/${id}/cancel`),
}

export const scanApi = {
  browse: (path?: string) => api.get('/api/scan/browse', { params: { path } }),
  getLocations: () => api.get('/api/scan/locations'),
  createLocation: (data: { path: string; label: string; media_type: string }) =>
    api.post('/api/scan/locations', data),
  updateLocation: (id: number, data: { label?: string; media_type?: string; enabled?: boolean }) =>
    api.patch(`/api/scan/locations/${id}`, data),
  deleteLocation: (id: number) => api.delete(`/api/scan/locations/${id}`),
  getStatus: () => api.get('/api/scan/status'),
  start: (data?: { location_ids?: number[]; incremental?: boolean }) => api.post('/api/scan/start', data || {}),
  cancel: () => api.post('/api/scan/cancel'),
}

// Media API
export const mediaApi = {
  dubs: (params: {language: string; legacy_anime?: boolean; status?: string; search?: string; page?: number}) =>
    api.get('/api/media/dubs', {params}),
  storage: (offset: number) => api.get('/api/media/storage', { params: { offset } }),
  hash: (rate: number) => api.post<{id: number}>('/api/media/storage/hash', {confirm: true, rate}),
  batchPlan: (selection: BatchSelection) => api.post<BatchPlan>('/api/media/batch/plan', selection),
  queueBatch: (selection: BatchSelection, key: string) =>
    api.post<{ id: number }>('/api/media/batch/queue', { selection, key, confirm: true }),
  getCapabilities: () => api.get('/api/media/capabilities'),
  getStats: () => api.get('/api/media/stats'),
  getShows: (params?: { page?: number; page_size?: number; media_type?: string; is_anime?: boolean; has_issues?: boolean; search?: string }) =>
    api.get('/api/media/shows', { params }),
  getArtwork: (id: number, signal?: AbortSignal) =>
    api.get<Blob>(`/api/media/shows/${id}/artwork`, { responseType: 'blob', signal }),
  getShow: (id: number) => api.get(`/api/media/shows/${id}`),
  updateShow: (id: number, data: { media_type?: string; is_anime?: boolean; anime_source?: string }) =>
    api.patch(`/api/media/shows/${id}`, data),
  getSeason: (showId: number, seasonNumber: number) =>
    api.get(`/api/media/shows/${showId}/seasons/${seasonNumber}`),
  views: () => api.get<SavedView[]>('/api/media/views'),
  saveView: (name: string, filters: FileFilters) => api.post('/api/media/views', { name, filters }),
  removeView: (id: number) => api.delete('/api/media/views/' + id),
  getFiles: (params?: FileFilters) => api.get('/api/media/files', { params }),
  exportFiles: (params?: FileFilters & { format?: 'csv' | 'json' }) => api.get('/api/media/files-export', { params, responseType: 'blob' }),
  verifyLanguage: (id: number, index: number, selection: { language: string | null; previous: string | null; expected_last_scanned: string }) =>
    api.put('/api/media/files/' + id + '/tracks/' + index + '/verification', { ...selection, confirm: true }),
  previewTag: (id: number, index: number) =>
    api.get<{ key: string; previous: string | null; language: string; backup: string; required_bytes: number }>(
      '/api/media/files/' + id + '/tracks/' + index + '/tag-preview'),
  writeTag: (id: number, index: number, key: string) =>
    api.post<{ id: number }>('/api/media/files/' + id + '/tracks/' + index + '/tag', { key, confirm: true }),
  updateLanguageReview: (id: number, note: string) => api.patch(`/api/media/files/${id}/language-review`, { note }),
  resetFiles: () => api.delete('/api/media/files'),
  getFile: (id: number) => api.get(`/api/media/files/${id}`),
  updateDefaultAudio: (id: number, data: { track_index: number; expected_last_scanned: string }) =>
    api.post<{id: number}>(`/api/media/files/${id}/default-audio`, data),
  removeAudioTracks: (
    id: number,
    data: { default_track_index?: number; write_languages?: Record<number, string>; keep_track_indices?: number[]; keep_languages?: string[]; keep_backup?: boolean; expected_last_scanned?: string; acknowledge_policy_warnings?: boolean; expected_policy_revision?: string }
  ) => api.post<{id: number}>(`/api/media/files/${id}/audio-tracks/remove`, data),
  getAudioTrackRemovalPlan: (id: number, keep_track_indices?: number[], default_track_index?: number) => api.get(`/api/media/files/${id}/audio-tracks/plan`, {
    params: { ...(keep_track_indices === undefined ? {} : { keep_track_indices, preview: true }), default_track_index }, paramsSerializer: { indexes: null },
  }),
  rescanFile: (id: number) => api.post(`/api/media/files/${id}/rescan`),
  rescanShow: (id: number) => api.post(`/api/media/shows/${id}/rescan`),
}

// Settings API
export const settingsApi = {
  previewViewing: (rules: ViewingRules) => api.post<RulePreview>('/api/settings/viewing/preview', rules),
  saveViewing: (rules: ViewingRules) => api.put<UserSettings>('/api/settings/viewing', rules),
  skipSetup: () => api.post('/api/settings/viewing/skip'),
  diagnostics: () => api.get('/api/settings/maintenance/diagnostics'),
  backups: () => api.get('/api/settings/maintenance/backups'),
  saveBackups: (interval_days: number | null, retention: number) =>
    api.put('/api/settings/maintenance/backups', {interval_days, retention}),
  backupNow: () => api.post<{id: number}>('/api/settings/maintenance/backups'),
  schedules: () => api.get('/api/settings/schedules'),
  schedule: (id: number, interval_hours: number | null, incremental: boolean) =>
    api.put('/api/settings/schedules/' + id, {interval_hours, incremental}),
  notifications: (channel: string) => api.put('/api/settings/schedules/notifications', {channel}),
  previewReplacements: (service: string, include_dubs: boolean, offset: number, location_id?: number) =>
    api.get('/api/settings/managers/' + service + '/replacements', { params: { include_dubs, offset, location_id } }),
  setReplacements: (service: string, body: { enabled: boolean; include_dubs: boolean; confirmation?: string }, location_id?: number) =>
    api.put('/api/settings/managers/' + service + '/replacements', body, { params: { location_id } }),
  managers: () => api.get('/api/settings/managers'),
  testManager: (service: string, body: ManagerServer) =>
    api.post<{ roots: string[] }>('/api/settings/managers/' + service + '/test', body),
  saveManager: (service: string, body: ManagerServer & { name: string; mappings: ManagerMapping[]; allow_requests: boolean }) =>
    api.put('/api/settings/managers/' + service + '/server', body),
  connectManager: (service: string, body: { root: string; location_id: number; api_key: string }) =>
    api.put('/api/settings/managers/' + service, body),
  disconnectManager: (service: string) => api.delete('/api/settings/managers/' + service),
  managedTitle: (id: number) => api.get('/api/settings/managers/title/' + id),
  refreshManaged: (id: number) => api.post('/api/settings/managers/title/' + id + '/refresh'),
  plex: () => api.get<{ servers: {id: string; name: string}[]; selection: PlexChoice | null }>('/api/settings/plex'),
  libraries: (server_id: string) => api.get<{key: string; title: string; type: string; roots: string[]}[]>(
    '/api/settings/plex/libraries', { params: { server_id } }),
  savePlex: (choice: PlexChoice) => api.put('/api/settings/plex', choice),
  getEvaluation: () => api.get('/api/settings/evaluation'),
  reevaluate: () => api.post('/api/settings/reevaluate'),
  get: () => api.get('/api/settings'),
  update: (data: object) => api.put('/api/settings', data),
  reset: () => api.delete('/api/settings'),
}

const profileRoot = '/api/settings/profiles'
export const profilesApi = {
  list: () => api.get<ReviewProfile[]>(profileRoot),
  save: (rules: ProfileRules, id?: number) => id ? api.put(profileRoot + '/' + id, rules) : api.post(profileRoot, rules),
  remove: (id: number) => api.delete(profileRoot + '/' + id),
  assign: (target: 'folder' | 'title', id: number, profile_id: number | null) =>
    api.put(profileRoot + '/assign/' + target + '/' + id, { profile_id }),
}
