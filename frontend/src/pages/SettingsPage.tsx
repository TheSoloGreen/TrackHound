import ViewingPreferences from '../components/ViewingPreferences'
import { folderName } from '../utils/folders'
import Maintenance from '../components/Maintenance'
import Schedules from '../components/Schedules'
import { Managers } from '../components/Managers'
import AuthenticationSettings from '../components/AuthenticationSettings'
import { refreshLibrary } from '../api/cache'
import { Link, useSearchParams } from 'react-router-dom'
import { useState } from 'react'
import { apiError } from '../api/errors'
import Profiles from '../components/Profiles'
import PreferencesForm from '../components/PreferencesForm'
import PolicyEvaluation from '../components/PolicyEvaluation'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2, FolderOpen, ChevronRight, Folder } from 'lucide-react'
import { settingsApi, scanApi, mediaApi } from '../api/client'
import type { UserSettings, ScanLocation, DirectoryBrowseResponse, MediaType, MediaEditCapabilities } from '../types'

const MEDIA_TYPE_OPTIONS: { value: MediaType; label: string }[] = [
  { value: 'movie', label: 'Movies' },
  { value: 'tv', label: 'TV Shows' },
  { value: 'anime', label: 'Anime' },
]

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

function DirectoryPicker({
  onSelect,
  onCancel,
}: {
  onSelect: (path: string, name: string) => void
  onCancel: () => void
}) {
  const [currentPath, setCurrentPath] = useState('/media')

  const { data, isLoading, error, refetch } = useQuery<DirectoryBrowseResponse>({
    queryKey: ['browse', currentPath],
    queryFn: async () => {
      const response = await scanApi.browse(currentPath)
      return response.data
    },
  })

  // Build breadcrumb parts from the current path
  const pathParts = currentPath.split('/').filter(Boolean)
  const breadcrumbs = pathParts.map((part, i) => ({
    name: part,
    path: '/' + pathParts.slice(0, i + 1).join('/'),
  }))

  return (
    <div className="border border-gray-300 dark:border-gray-600 rounded-lg overflow-hidden">
      {/* Breadcrumb */}
      <div className="flex items-center gap-1 px-3 py-2 bg-gray-100 dark:bg-gray-700 text-sm overflow-x-auto">
        {breadcrumbs.map((crumb, i) => (
          <span key={crumb.path} className="flex items-center gap-1 flex-shrink-0">
            {i > 0 && <ChevronRight className="w-3 h-3 text-gray-400" />}
            <button
              onClick={() => setCurrentPath(crumb.path)}
              className="text-orange-600 dark:text-orange-400 hover:underline"
            >
              {crumb.name}
            </button>
          </span>
        ))}
      </div>

      {/* Directory listing */}
      <div className="max-h-64 overflow-y-auto">
        {isLoading ? (
          <div className="flex items-center justify-center py-8">
            <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-orange-500"></div>
          </div>
        ) : error ? (
          <div className="p-4 text-sm text-red-600 dark:text-red-400">
            <p role="alert">{apiError(error, 'Could not browse this directory.')}</p>
            <button onClick={() => void refetch()} className="underline mt-2">Retry directory</button>
          </div>
        ) : data && data.directories.length > 0 ? (
          <div className="divide-y divide-gray-200 dark:divide-gray-700">
            {data.directories.map((dir) => (
              <button
                key={dir.path}
                onClick={() => setCurrentPath(dir.path)}
                className="w-full flex items-center gap-3 px-4 py-2.5 hover:bg-gray-50 dark:hover:bg-gray-700/50 transition-colors text-left"
              >
                <Folder className="w-4 h-4 text-orange-500 flex-shrink-0" />
                <span className="text-gray-900 dark:text-white truncate">{dir.name}</span>
                <ChevronRight className="w-4 h-4 text-gray-400 ml-auto flex-shrink-0" />
              </button>
            ))}
          </div>
        ) : (
          <div className="p-4 text-sm text-gray-500 dark:text-gray-400 text-center">
            No subdirectories found
          </div>
        )}
      </div>

      {/* Actions */}
      <div className="flex items-center justify-between px-3 py-2 bg-gray-50 dark:bg-gray-700/50 border-t border-gray-200 dark:border-gray-600">
        <span className="text-xs text-gray-500 dark:text-gray-400 truncate mr-2">
          {currentPath}
        </span>
        <div className="flex gap-2 flex-shrink-0">
          <button
            onClick={onCancel}
            className="px-3 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-lg text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-600"
          >
            Cancel
          </button>
          <button
            disabled={isLoading || !!error}
            onClick={() => {
              const name = currentPath.split('/').filter(Boolean).pop() || 'media'
              onSelect(currentPath, name)
            }}
            className="px-3 py-1.5 text-sm bg-orange-500 hover:bg-orange-600 text-white rounded-lg"
          >
            Select This Folder
          </button>
        </div>
      </div>
    </div>
  )
}

function FolderRow({folder, busy, toggle, remove}: {
  folder: ScanLocation; busy: boolean; toggle: (enabled: boolean) => void; remove: () => void
}) {
  const client = useQueryClient()
  const name = folderName(folder)
  const [draft, setDraft] = useState<string | null>(null)
  const rename = useMutation({
    mutationFn: (label: string) => scanApi.updateLocation(folder.id, {label}),
    onSuccess: async () => {
      await client.invalidateQueries({queryKey: ['scanLocations']})
      setDraft(null)
    },
  })
  const badge = MEDIA_TYPE_BADGE[folder.media_type] || MEDIA_TYPE_BADGE.tv
  return <article className="subtle p-3 rounded-lg space-y-2 text-sm [overflow-wrap:anywhere]">
    <div className="flex flex-wrap gap-2 items-center">
      <h3 className="font-semibold text-base">{name}</h3>
      <span className={'px-2 py-0.5 text-xs rounded ' + badge.classes}>{badge.label}</span>
      <span className="muted">{folder.file_count} {folder.file_count === 1 ? 'file' : 'files'}</span>
    </div>
    <details id={'path-' + folder.id}>
      <summary aria-label={'Full path for ' + name}>Full path</summary>
      <p className="mt-1 select-all">{folder.path}</p>
    </details>
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
      <label className="flex gap-2 items-center">
        <input type="checkbox" aria-label={'Enable ' + name} checked={folder.enabled}
          disabled={busy || rename.isPending} onChange={e => toggle(e.target.checked)} />
        Enabled
      </label>
      {draft === null && <button disabled={busy} aria-label={'Rename ' + name} className="action-link"
        onClick={() => { rename.reset(); setDraft(folder.label) }}>Rename</button>}
      <button aria-label={'Delete ' + name} className="flex items-center gap-1 text-red-600 dark:text-red-400 ml-auto"
        disabled={busy || draft !== null} onClick={() => {
          if (window.confirm('Remove ' + name + ' from scan locations? This also removes its assignments and mappings. Media stays unchanged.')) remove()
        }}><Trash2 aria-hidden size={15} /> Remove</button>
    </div>
    {draft !== null && <form className="flex flex-wrap gap-2 items-end" onSubmit={e => {
      e.preventDefault()
      if (draft.trim() && !rename.isPending && !busy) rename.mutate(draft.trim())
    }}>
      <label className="min-w-0 flex-auto">Display name
        <input autoFocus className="field w-full" value={draft} maxLength={255} disabled={rename.isPending}
          onChange={e => setDraft(e.target.value)} />
      </label>
      <button className="primary" disabled={busy || rename.isPending || !draft.trim() || draft.trim() === folder.label}>Save name</button>
      <button type="button" className="secondary" disabled={rename.isPending} onClick={() => setDraft(null)}>Cancel</button>
      {rename.error && <p role="alert">{apiError(rename.error, 'Could not rename folder.')}</p>}
    </form>}
  </article>
}

export default function SettingsPage() {
  const queryClient = useQueryClient()
  const { data: editCapabilities } = useQuery<MediaEditCapabilities>({
    queryKey: ['mediaCapabilities'],
    queryFn: async () => (await mediaApi.getCapabilities()).data,
  })
  const [params, setParams] = useSearchParams()
  const sections = ['Folders', 'Preferences', 'Profiles', 'Schedules', 'Integrations', 'Sign-in', 'Maintenance']
  const selected = sections.find(name => name.toLowerCase() === params.get('section')) ?? sections[0]
  const [showPicker, setShowPicker] = useState(false)
  const [newLocation, setNewLocation] = useState({
    path: '',
    label: '',
    media_type: 'tv' as MediaType,
  })

  // Fetch settings
  const { data: settings, isLoading: settingsLoading } = useQuery<UserSettings>({
    queryKey: ['settings'],
    queryFn: async () => {
      const response = await settingsApi.get()
      return response.data
    },
  })

  // Fetch scan locations
  const { data: locations, isLoading: locationsLoading, error: locationsError, refetch: retryLocations } = useQuery<ScanLocation[]>({
    queryKey: ['scanLocations'],
    queryFn: async () => {
      const response = await scanApi.getLocations()
      return response.data
    },
  })

  // Location mutations
  const addLocation = useMutation({
    mutationFn: (data: { path: string; label: string; media_type: string }) =>
      scanApi.createLocation(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scanLocations'] })
      setNewLocation({ path: '', label: '', media_type: 'tv' })
      setShowPicker(false)
    },
  })

  const deleteLocation = useMutation({
    mutationFn: (id: number) => scanApi.deleteLocation(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scanLocations'] })
    },
  })

  const toggleLocation = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      scanApi.updateLocation(id, { enabled }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scanLocations'] })
    },
  })

  const handleAddLocation = (e: React.FormEvent) => {
    e.preventDefault()
    if (newLocation.path && newLocation.label) {
      addLocation.mutate({...newLocation, label: newLocation.label.trim()})
    }
  }

  const handleDirectorySelect = (path: string, name: string) => {
    setNewLocation((prev) => ({
      ...prev,
      path,
      label: prev.label || name.charAt(0).toUpperCase() + name.slice(1),
    }))
  }

  if (settingsLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500"></div>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <h1>Settings</h1>
      <div className="settings-grid">
      <nav aria-label="Settings sections">
        {sections.map(name => <button key={name} aria-current={selected === name ? 'page' : undefined}
          onClick={() => setParams({section: name.toLowerCase()})}>{name}</button>)}
      </nav>
      <div className="min-w-0">
      <section hidden={selected !== 'Folders'} className="panel p-4 sm:p-6">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white mb-4 flex items-center gap-2">
          <FolderOpen className="w-5 h-5" />
          Scan Locations
        </h2>

        {locationsLoading && <p role="status">Loading scan locations…</p>}
        {locationsError && <div role="alert" className="text-red-600 mb-3">
          <p>{apiError(locationsError, 'Could not load scan locations.')}</p>
          <button onClick={() => void retryLocations()} className="underline">Retry scan locations</button>
        </div>}
        {deleteLocation.isError && <p role="alert" className="text-red-600">{apiError(deleteLocation.error, 'Could not delete location. Please try again.')}</p>}
        {toggleLocation.isError && <p role="alert" className="text-red-600">{apiError(toggleLocation.error, 'Could not change location. Please try again.')}</p>}
        {(deleteLocation.isPending || toggleLocation.isPending) && <p role="status">{deleteLocation.isPending ? 'Deleting location…' : 'Updating location…'}</p>}
        {/* Existing locations */}
        <div className="space-y-3 mb-6">
          {locations?.map(loc => <FolderRow key={loc.id} folder={loc}
            busy={toggleLocation.isPending || deleteLocation.isPending}
            toggle={enabled => toggleLocation.mutate({id: loc.id, enabled})}
            remove={() => deleteLocation.mutate(loc.id)} />)}
          {locations?.length === 0 && (
            <p className="text-gray-500 dark:text-gray-400 text-center py-4">
              No scan locations configured
            </p>
          )}
        </div>

        {addLocation.isError && <p role="alert" className="text-red-600 mb-3">{apiError(addLocation.error, 'Could not add location. Please try again.')}</p>}
        {/* Add new location */}
        {showPicker ? (
          <div className="space-y-4">
            <DirectoryPicker
              onSelect={handleDirectorySelect}
              onCancel={() => setShowPicker(false)}
            />
            {newLocation.path && (
              <form onSubmit={handleAddLocation} className="flex flex-col lg:flex-row lg:flex-wrap gap-3">
                <div className="flex-1 px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-gray-50 dark:bg-gray-700 text-gray-700 dark:text-gray-300 text-sm [overflow-wrap:anywhere]">
                  {newLocation.path}
                </div>
                <input
                  type="text"
                  aria-label="Location label" maxLength={255}
                  placeholder="Label"
                  value={newLocation.label}
                  onChange={(e) => setNewLocation({ ...newLocation, label: e.target.value })}
                  className="sm:w-40 px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                />
                <select
                  aria-label="Location media type"
                  value={newLocation.media_type}
                  onChange={(e) => setNewLocation({ ...newLocation, media_type: e.target.value as MediaType })}
                  className="sm:w-36 px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                >
                  {MEDIA_TYPE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  disabled={!newLocation.path || !newLocation.label.trim() || addLocation.isPending}
                  className="flex items-center gap-2 px-4 py-2 bg-orange-500 hover:bg-orange-600 disabled:opacity-50 text-white rounded-lg"
                >
                  <Plus className="w-4 h-4" />
                  {addLocation.isPending ? 'Adding…' : 'Add'}
                </button>
              </form>
            )}
          </div>
        ) : (
          <button
            onClick={() => setShowPicker(true)}
            className="flex items-center gap-2 px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg"
          >
            <Plus className="w-4 h-4" />
            Add Scan Location
          </button>
        )}
      </section>

      <div hidden={selected !== 'Preferences'} className="space-y-4">
        {settings ? <>
          {selected === 'Preferences' && params.get('rule') === 'check' && <PolicyEvaluation />}
          <ViewingPreferences key={params.get('rule')} settings={settings} source={params.get('rule')} />
          {selected === 'Preferences' && params.get('rule') !== 'check' && <PolicyEvaluation />}
          <details id="scan-preferences" className="panel p-4" open={!settings.viewing_rules && params.get('rule') === 'preferences' || undefined}>
            <summary>{settings.viewing_rules ? 'Anime detection and file types' : 'Existing audio preferences, anime detection and file types'}</summary>
            <div className="mt-4"><PreferencesForm initialSettings={settings} editCapabilities={editCapabilities} /></div>
          </details>
        </> : <p role="alert">Could not load preferences. Refresh the page to try again.</p>}
      </div>
      <div hidden={selected !== 'Sign-in'} className="space-y-4">
        <AuthenticationSettings />
        <Link to="/account" className="secondary">Manage account and Plex <ChevronRight size={16} /></Link>
      </div>
      {selected === 'Schedules' && <Schedules folders={locations ?? []} />}
      {selected === 'Integrations' && <Managers folders={locations ?? []} legacy={!!settings && !settings.viewing_rules} />}
      {selected === 'Profiles' && <Profiles locations={locations ?? []} selectedId={Number(params.get('profile')) || undefined} />}
      {selected === 'Maintenance' && <div className="space-y-5">
        <Maintenance />
        <PolicyEvaluation />
        <ResetCatalog />
      </div>}
      </div>
      </div>
    </div>
  )
}

export function ResetCatalog() {
  const client = useQueryClient()
  const reset = useMutation({
    mutationFn: () => mediaApi.resetFiles(),
    onSuccess: () => Promise.all([refreshLibrary(client), client.invalidateQueries({ queryKey: ['audioEvaluation'] })]),
  })
  return <section className="panel space-y-3 p-6">
    <h2 className="font-semibold text-lg">Reset catalog</h2>
    <p className="text-sm text-gray-500">Clears titles, scanned files, notes and issues from TrackHound. Media, scan folders, jobs and backup history stay in place.</p>
    <button disabled={reset.isPending} className="secondary text-red-600 dark:text-red-400" onClick={() => {
      if (window.confirm('Reset scanned files? This clears scanned files, shows, notes and current issues from the catalog. Media, scan locations and job history stay in place.')) reset.mutate()
    }}>{reset.isPending ? 'Resetting…' : 'Reset Scanned Files'}</button>
    {reset.isError && <p role="alert">{apiError(reset.error, 'Failed to reset scanned files. Please try again.')}</p>}
    {reset.isSuccess && <p role="status">Catalog cleared. Start a scan to rebuild it.</p>}
  </section>
}
