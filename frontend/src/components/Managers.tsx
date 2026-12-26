import { useState, useRef, useEffect } from 'react'
import { folderName } from '../utils/folders'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { settingsApi, type ManagerMapping, type ManagerServer } from '../api/client'
import { apiError } from '../api/errors'
import { formatServerDate } from '../utils/dates'
import type { ScanLocation } from '../types'

type Mapping = ManagerMapping & { automated: boolean; include_dubs: boolean }
type Manager = Partial<Omit<ManagerServer, 'api_key'>> & {
  name: string
  can_edit: boolean
  mappings: Mapping[]
  service: 'sonarr' | 'radarr'
  available: boolean
  changed: boolean
  connected: boolean
  replacement_access: boolean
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

export function Managers({ folders, legacy = true }: { folders: ScanLocation[]; legacy?: boolean }) {
  const { data, isLoading, isError } = useQuery<Manager[]>({ queryKey: ['managers'],
    queryFn: async () => (await settingsApi.managers()).data })
  return <section className="panel p-6 space-y-4">
    <h2 className="font-semibold text-lg">Library managers</h2>
    <p className="text-sm">Check file quality and missing episodes from a title. Connections are read-only unless you enable automatic requests.</p>
    {isLoading && <p>Loading connections…</p>}
    {isError && <p role="alert">Could not load connections.</p>}
    {data?.map(item => <ManagerForm key={item.service} item={item} folders={folders} legacy={legacy} />)}
  </section>
}

function ManagerForm({ item, folders, legacy }: { item: Manager; folders: ScanLocation[]; legacy: boolean }) {
  const [editing, setEditing] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  const wasEditing = useRef(false)
  useEffect(() => {
    if (wasEditing.current && !editing) opener.current?.focus()
    wasEditing.current = editing
  }, [editing])
  const client = useQueryClient()
  const label = serviceName[item.service]
  const refresh = async () => {
    await Promise.all(['managers', 'managedTitle'].map(key => client.invalidateQueries({ queryKey: [key] })))
  }
  const remove = useMutation({ mutationFn: () => settingsApi.disconnectManager(item.service), onSuccess: refresh })
  const mappings = item.mappings
  const status = item.changed ? 'Reconnect' : item.connected ? 'Connected' : 'Off'
  return <article className="rounded-xl border border-[var(--line)] p-4 space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <h3 className="font-semibold">{label} · {status}</h3>
        {item.connected && <p className="text-sm text-[var(--muted)] break-all">
          {item.name !== label && item.name + ' · '}{item.host && item.host + ':' + item.port + item.url_base}
        </p>}
      </div>
      {item.can_edit && <button ref={opener} aria-label={item.connected ? 'Edit ' + label : undefined} className="secondary" disabled={remove.isPending} onClick={() => setEditing(true)}>
        {item.connected ? 'Edit' : 'Add ' + label}
      </button>}
    </div>
    {editing && <ServerEditor item={item} folders={folders.filter(f => f.enabled)}
      close={() => setEditing(false)} refresh={refresh} />}
    {item.connected && mappings.map(mapping => <div key={mapping.location_id} className="text-sm">
      <p className="break-all">{mapping.root} → {folders.find(f => f.id === mapping.location_id)?.path || 'Folder unavailable'}</p>
      {(mapping.automated || (item.replacement_access && !item.changed)) && <details>
        <summary className="cursor-pointer mt-2 text-[var(--accent)]">Automatic requests · {mapping.automated ? 'On' : 'Off'}</summary>
        <ReplacementOptions legacy={legacy} key={String(legacy) + mapping.automated + mapping.root + item.host + item.port + item.url_base} item={{ ...item, ...mapping }} />
      </details>}
    </div>)}
    {!item.can_edit && <p className="text-sm">The instance owner manages server addresses.</p>}
    {item.connected && <button aria-label={'Disconnect ' + label} className="text-sm underline" disabled={remove.isPending} onClick={() => {
      if (window.confirm('Disconnect ' + label + ' and remove its mappings, request history and saved manager details? Media stays unchanged.')) remove.mutate()
    }}>Disconnect</button>}
    {remove.error && <p role="alert">{apiError(remove.error, 'Could not disconnect.')}</p>}
  </article>
}

function ServerEditor({ item, folders, close, refresh }: {
  item: Manager; folders: ScanLocation[]; close: () => void; refresh: () => Promise<void>
}) {
  const label = serviceName[item.service]
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  const [name, setName] = useState(item.name || label)
  const [server, setServer] = useState<ManagerServer>({ host: item.host || '',
    port: item.port ?? (item.service === 'sonarr' ? 8989 : 7878), ssl: !!item.ssl, url_base: item.url_base || '' })
  const [allow, setAllow] = useState(item.replacement_access)
  const empty = { root: '', location_id: 0 }
  const [pairs, setPairs] = useState<ManagerMapping[]>(item.mappings.length
    ? item.mappings.map(({root, location_id}) => ({root, location_id})) : [empty])
  const [roots, setRoots] = useState<string[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const reuse = item.connected && !item.changed && item.host === server.host && item.port === server.port
    && item.ssl === server.ssl && item.url_base === server.url_base
  function update(patch: Partial<ManagerServer>) {
    setServer({...server, ...patch})
    setRoots(null)
    setError('')
  }
  function pair(index: number, patch: Partial<ManagerMapping>) {
    setPairs(pairs.map((p,i) => i === index ? {...p,...patch} : p))
  }
  async function submit(save: boolean) {
    if (busy) return
    setBusy(true)
    setError('')
    const config = { ...server, host: server.host.trim(), api_key: server.api_key?.trim() || undefined }
    try {
      if (!save) {
        const {data} = await settingsApi.testManager(item.service, config)
        setRoots(data.roots)
        if (data.roots.length === 1 && !pairs[0].root) pair(0, {root: data.roots[0]})
        return
      }
      const removed = item.mappings.some(m => !pairs.some(p => m.root === p.root && m.location_id === p.location_id))
      if (item.connected && (removed || !reuse) &&
          !window.confirm('Changing the server or removing a folder clears affected manager history and stops its automatic requests. Continue?')) return
      await settingsApi.saveManager(item.service, {...config, name: name.trim(), mappings: pairs, allow_requests: allow})
      await refresh()
      close()
    } catch (ex) {
      setError(apiError(ex, 'Could not connect. Check the address and API key.'))
      setRoots(null)
    } finally { setBusy(false) }
  }
  const ready = !!roots?.length && pairs.every(p => roots.includes(p.root) && folders.some(f => f.id === p.location_id))
  return <dialog ref={dialog} className="manager-dialog" aria-labelledby="manager-title"
    onCancel={e => { e.preventDefault(); if (!busy) close() }}>
    <form autoComplete="off" onSubmit={e => { e.preventDefault(); void submit(!!roots?.length) }}>
      <h3 id="manager-title" className="text-lg font-semibold">{item.connected ? 'Edit' : 'Add'} {label} server</h3>
      <div className="manager-scroll">
        <fieldset disabled={busy} className="min-w-0 space-y-3 py-3 text-sm">
          <div className="fields">
            <label>Server name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} /></label>
          </div>
          <div className="fields manager-host">
            <label>Hostname or IP address<input required placeholder={item.service} value={server.host}
              onChange={e => update({host:e.target.value})} /></label>
            <label>Port<input required type="number" min="1" max="65535" value={server.port || ''}
              onChange={e => update({port:Number(e.target.value)})} /></label>
          </div>
          <label className="flex items-center gap-2"><input type="checkbox" checked={server.ssl}
            onChange={e => update({ssl:e.target.checked})} />Use HTTPS (SSL)</label>
          <div className="fields">
            <label>API key<input type="password" autoComplete="new-password" minLength={8} maxLength={256} required={!reuse}
              placeholder={reuse ? 'Leave blank to keep saved key' : 'Required'} value={server.api_key || ''}
              onChange={e => update({api_key:e.target.value})} /></label>
            <label>URL base (optional)<input placeholder={'/' + item.service} value={server.url_base}
              onChange={e => update({url_base:e.target.value})} /></label>
          </div>
          <p className="text-[var(--muted)]">Find the key in {label} → Settings → General → Security.</p>
          {roots === null ? <p>Test the connection to load {label} folders.</p> :
            !roots.length ? <p role="status">Connected. Add a root folder in {label}, then test again.</p> :
            <div className="space-y-3 border-t border-[var(--line)] pt-4">
              <p className="font-medium" role="status">Connected · Match folders containing the same files</p>
              {!folders.length && <p>Add an enabled scan folder in Settings → Folders first.</p>}
              {pairs.map((p,i) => <div key={i}>
                <div className="fields">
                  <label>{label} root<select required value={roots.includes(p.root) ? p.root : ''} onChange={e => pair(i,{root:e.target.value})}>
                    <option value="">Choose a root</option>
                    {roots.map(root => <option key={root} disabled={pairs.some((v,j) => j !== i && v.root === root)}>{root}</option>)}
                  </select></label>
                  <label>TrackHound folder<select required value={p.location_id || ''} onChange={e => pair(i,{location_id:Number(e.target.value)})}>
                    <option value="">Choose a folder</option>
                    {folders.map(f => <option key={f.id} value={f.id} disabled={pairs.some((v,j) => j !== i && v.location_id === f.id)}>{folderName(f)} · {f.path}</option>)}
                  </select></label>
                </div>
                {pairs.length > 1 && <button type="button" className="mt-1 underline" onClick={() => setPairs(pairs.filter((_,j) => i !== j))}>Remove mapping</button>}
              </div>)}
              {pairs.length < Math.min(roots.length, folders.length) && <button type="button" className="secondary"
                onClick={() => setPairs([...pairs, empty])}>Add folder mapping</button>}
              <label className="flex items-center gap-2"><input type="checkbox" checked={allow}
                onChange={e => setAllow(e.target.checked)} />Allow automatic requests on this server</label>
              <p className="text-[var(--muted)]">Each folder needs its own preview and approval. {label} keeps each title’s quality profile.</p>
              {item.mappings.some(m => m.automated) && (!allow || server.api_key) && <p>Saving will stop current automatic requests. Downloads already submitted can still finish.</p>}
            </div>}
        </fieldset>
      </div>
      {error && <p role="alert" className="mb-3 text-sm text-[var(--accent)]">{error}</p>}
      <div className="flex flex-wrap items-center justify-end gap-2">
        {busy && <span role="status" className="text-sm mr-auto">Contacting {label}…</span>}
        <button type="button" disabled={busy} onClick={close}>Cancel</button>
        {roots?.length ? <button type="button" className="secondary" disabled={busy}
          onClick={() => void submit(false)}>Test connection</button> :
          <button type="submit" className="primary" disabled={busy}>Test connection</button>}
        <button type="submit" className={roots?.length ? "primary" : "secondary"} disabled={busy || !ready || !name.trim()}>Save</button>
      </div>
    </form>
  </dialog>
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

function ReplacementOptions({ item, legacy }: { item: Manager & Mapping; legacy: boolean }) {
  const client = useQueryClient()
  const [dubs, setDubs] = useState(legacy && item.include_dubs)
  const [page, setPage] = useState(0)
  const preview = useMutation({
    mutationFn: async (offset: number): Promise<Preview> =>
      (await settingsApi.previewReplacements(item.service, dubs, offset, item.location_id)).data,
    onSuccess: (_, offset) => setPage(offset),
  })
  const save = useMutation({
    mutationFn: async (enabled: boolean) => settingsApi.setReplacements(item.service,
      { enabled, include_dubs: dubs, confirmation: preview.data?.confirmation }, item.location_id),
    onSuccess: () => client.invalidateQueries({ queryKey: ['managers'] }),
  })
  const busy = preview.isPending || save.isPending
  return <div className="my-4 space-y-3 rounded-lg border p-4 text-sm dark:border-gray-700">
    <h3 className="font-medium">Automatic audio replacements · {item.automated ? 'On' : 'Off'}</h3>
    {item.automated ? <>
      <p>{item.include_dubs && legacy ? 'Includes English dubs for anime using classic preferences.' : 'Required audio only. Followed languages never trigger requests.'} See <Link className="underline" to="/jobs">Jobs</Link> for outcomes.</p>
      <button className="secondary" disabled={busy} onClick={() => save.mutate(false)}>Turn off requests</button>
      <p>Turning this off stops checks. Downloads already sent to the manager may still finish.</p>
    </> : <>
      <p>Check this mapped library hourly for missing dialogue. Each check can request one approved release.
        The manager may replace the original on import, even when TrackHound media editing is off.</p>
      {legacy ? <label className="flex items-start gap-2">
        <input type="checkbox" checked={dubs} disabled={busy} onChange={e => {
          setDubs(e.target.checked); preview.reset(); save.reset(); setPage(0)
        }} />
        Also seek English dubs for anime while keeping Japanese audio for titles using classic preferences
      </label> : <p>Only missing required audio can trigger a request. Following a dub is for tracking only.</p>}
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
