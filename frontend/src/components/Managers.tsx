import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { settingsApi } from '../api/client'
import { apiError } from '../api/errors'
import { formatServerDate } from '../utils/dates'
import type { ScanLocation } from '../types'

type Manager = {
  service: 'sonarr' | 'radarr'
  available: boolean
  changed: boolean
  connected: boolean
  root: string
  location_id: number | null
  replacement_access: boolean
  automated: boolean
  include_dubs: boolean
}
type Context = {
  service: Manager['service']
  remote_id?: number
  external_id?: number
  refreshed?: string
  expected?: number
  missing?: string[]
  files?: { file_id: number; manager_file_id: number; path: string; quality: string; episodes: string[] }[]
}

const serviceName = { sonarr: 'Sonarr', radarr: 'Radarr' }

export function Managers({ folders }: { folders: ScanLocation[] }) {
  const { data, isLoading, isError } = useQuery<Manager[]>({ queryKey: ['managers'],
    queryFn: async () => (await settingsApi.managers()).data })
  return <section className="panel p-6 space-y-4">
    <h2 className="font-semibold text-lg">Library managers</h2>
    <p className="text-sm">Check file quality and missing episodes from a title. Connections are read-only unless you enable automatic requests.</p>
    {isLoading && <p>Loading connections…</p>}
    {isError && <p role="alert">Could not load connections.</p>}
    {data?.map(item => <ManagerForm key={item.service} item={item} folders={folders} />)}
  </section>
}

function ManagerForm({ item, folders }: { item: Manager; folders: ScanLocation[] }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const client = useQueryClient()
  async function change(form?: HTMLFormElement) {
    setBusy(true)
    setError('')
    try {
      if (form) {
        const values = new FormData(form)
        form.reset()
        await settingsApi.connectManager(item.service, {api_key: String(values.get('key')).trim(),
          root: String(values.get('root')).trim(), location_id: Number(values.get('folder'))})
      } else {
        await settingsApi.disconnectManager(item.service)
      }
      await client.invalidateQueries({ queryKey: ['managers'] })
      await client.invalidateQueries({ queryKey: ['managedTitle'] })
    } catch (ex) { setError(apiError(ex, 'Could not update the connection.')) }
    finally { setBusy(false) }
  }
  return <details className="file-action">
    <summary>{serviceName[item.service]} · {item.changed ? 'Reconnect' : item.automated ? 'Automatic requests' : item.connected ? 'Connected' : 'Off'}</summary>
    {error && <p role="alert">{error}</p>}
    {item.connected && <p className="mb-3 break-all">{item.root} → {folders.find(f => f.id === item.location_id)?.path || 'Folder unavailable'}</p>}
    {item.connected && (item.automated || (item.replacement_access && !item.changed)) &&
      <ReplacementOptions key={String(item.automated) + item.root + item.location_id} item={item} />}
    {!item.available ? <p>Set {item.service.toUpperCase()}_URL on the TrackHound server to enable this connection.</p> :
      <form autoComplete="off" className="space-y-3" key={item.root + item.location_id} onSubmit={e => { e.preventDefault(); void change(e.currentTarget) }}>
        <div className="fields">
          <label>{serviceName[item.service]} library root<input name="root" required placeholder={item.service === 'sonarr' ? '/tv' : '/movies'} defaultValue={item.root} /></label>
          <label>TrackHound folder<select name="folder" required defaultValue={item.location_id || ''}>
            <option value="">Choose a folder</option>
            {folders.filter(f => f.enabled).map(f => <option key={f.id} value={f.id}>{f.label} · {f.path}</option>)}
          </select></label>
          <label>API key<input name="key" type="password" autoComplete="off" maxLength={256} required /></label>
        </div>
        <button className="secondary" disabled={busy}>{item.connected ? 'Test and replace connection' : 'Test and connect'}</button>
      </form>}
    {item.connected && <button className="mt-3 underline" disabled={busy} onClick={() => {
      if (window.confirm('Disconnect ' + serviceName[item.service] + ' and clear saved manager details? Media files stay unchanged.')) void change()
    }}>Disconnect</button>}
  </details>
}

export function ManagedTitle({ id }: { id: number }) {
  const client = useQueryClient()
  const { data } = useQuery<Context | null>({ queryKey: ['managedTitle', id],
    queryFn: async () => (await settingsApi.managedTitle(id)).data })
  const refresh = useMutation({ mutationFn: () => settingsApi.refreshManaged(id),
    onSuccess: () => client.invalidateQueries({ queryKey: ['managedTitle', id] }) })
  if (!data) return null
  return <details className="panel p-4 text-sm space-y-3">
    <summary className="font-medium">{serviceName[data.service]}{data.missing ? ' · ' + data.missing.length + ' missing episodes' : ''}</summary>
    <button className="secondary" disabled={refresh.isPending} onClick={() => refresh.mutate()}>
      {refresh.isPending ? 'Checking…' : data.refreshed ? 'Refresh manager details' : 'Match by folder and file'}
    </button>
    {refresh.error && <p role="alert">{apiError(refresh.error, 'Could not check this title.')}</p>}
    {data.refreshed && <>
      <p>Last checked {formatServerDate(data.refreshed)} · ID {data.remote_id}
        {data.external_id && ' · ' + (data.service === 'sonarr' ? 'TVDB ' : 'TMDB ') + data.external_id}</p>
      {data.expected !== undefined && <p>{data.expected} monitored episodes aired · {data.missing?.length ?? 0} missing</p>}
      {!!data.missing?.length && <p>{data.missing.join(', ')}</p>}
      <ul className="max-h-72 space-y-2 overflow-auto">{data.files?.map(row => <li key={row.manager_file_id} className="break-all">
        <strong>{row.quality}</strong> · {row.episodes.join(', ')} · File #{row.manager_file_id}
        <Link className="block underline" to={'/files?file_id=' + row.file_id + '&expanded=' + row.file_id}>{row.path}</Link>
      </li>)}</ul>
    </>}
  </details>
}


type Preview = {
  confirmation: string
  items: { id: number; filename: string; reason: string; eligible: boolean }[]
  more: boolean
}

function ReplacementOptions({ item }: { item: Manager }) {
  const client = useQueryClient()
  const [dubs, setDubs] = useState(item.include_dubs)
  const [page, setPage] = useState(0)
  const preview = useMutation({
    mutationFn: async (offset: number): Promise<Preview> =>
      (await settingsApi.previewReplacements(item.service, dubs, offset)).data,
    onSuccess: (_, offset) => setPage(offset),
  })
  const save = useMutation({
    mutationFn: async (enabled: boolean) => settingsApi.setReplacements(item.service,
      { enabled, include_dubs: dubs, confirmation: preview.data?.confirmation }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['managers'] }),
  })
  const busy = preview.isPending || save.isPending
  return <div className="my-4 space-y-3 rounded-lg border p-4 text-sm dark:border-gray-700">
    <h3 className="font-medium">Automatic audio replacements · {item.automated ? 'On' : 'Off'}</h3>
    {item.automated ? <>
      <p>{item.include_dubs ? 'Includes optional anime dubs.' : 'Required audio only.'} See <Link className="underline" to="/jobs">Jobs</Link> for outcomes.</p>
      <button className="secondary" disabled={busy} onClick={() => save.mutate(false)}>Turn off requests</button>
      <p>Turning this off stops checks. Downloads already sent to the manager may still finish.</p>
    </> : <>
      <p>Check this mapped library hourly for missing dialogue. Each check can request one approved release.
        The manager may replace the original on import, even when TrackHound media editing is off.</p>
      <label className="flex items-start gap-2">
        <input type="checkbox" checked={dubs} disabled={busy} onChange={e => {
          setDubs(e.target.checked); preview.reset(); save.reset(); setPage(0)
        }} />
        Also seek English dubs for anime while keeping Japanese audio
      </label>
      <button className="secondary" disabled={busy} onClick={() => preview.mutate(0)}>Preview eligible files</button>
      {preview.data && <>
        <p>Local candidates only. The manager must confirm the file, monitoring, queue and release languages.
          Audio and subtitles are verified after import.</p>
        {!preview.data.items.length && <p>No matching files on this page.</p>}
        <ul className="max-h-60 space-y-2 overflow-auto">{preview.data.items.map(row =>
          <li key={row.id} className="break-all"><Link className="underline" to={'/files?file_id=' + row.id}>{row.filename}</Link>
            <p>{row.eligible ? 'Candidate' : 'Skipped'} · {row.reason}</p></li>)}</ul>
        <div className="flex flex-wrap items-center gap-3">
          {page > 0 && <button disabled={busy} onClick={() => preview.mutate(page - 50)}>Previous</button>}
          {preview.data.more && <button disabled={busy} onClick={() => preview.mutate(page + 50)}>Next</button>}
        </div>
        <button disabled={busy} className="primary" onClick={() => {
          if (window.confirm('Enable automatic requests for all current and future eligible files in this mapped library? ' +
              serviceName[item.service] + ' can download and replace files. Keep backups of your originals.')) save.mutate(true)
        }}>Enable library requests</button>
      </>}
    </>}
    {(preview.error || save.error) && <p role="alert">{apiError(preview.error || save.error, 'Could not update replacement settings.')}</p>}
  </div>
}
