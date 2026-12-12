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
    <p className="text-sm">Check file quality and missing episodes from a title. TrackHound only reads manager data.</p>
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
    <summary>{serviceName[item.service]} · {item.changed ? 'Reconnect' : item.connected ? 'Connected' : 'Off'}</summary>
    {error && <p role="alert">{error}</p>}
    {item.connected && <p className="mb-3 break-all">{item.root} → {folders.find(f => f.id === item.location_id)?.path || 'Folder unavailable'}</p>}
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
