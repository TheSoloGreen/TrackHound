import { folderName } from '../utils/folders'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { settingsApi, scanApi } from '../api/client'
import { apiError } from '../api/errors'
import type { PlexChoice, ScanLocation } from '../types'

export default function PlexSelection({ initiallyOpen = false }: { initiallyOpen?: boolean }) {
  const [open, setOpen] = useState(initiallyOpen)
  const [draft, setDraft] = useState<PlexChoice>()
  const client = useQueryClient()
  const { data, error, isLoading } = useQuery({queryKey: ['plexServers'], retry: false,
    queryFn: async () => (await settingsApi.plex()).data })
  const current: PlexChoice = draft ?? data?.selection ?? {
    server_id: data?.servers.length === 1 ? data.servers[0].id : '', libraries: [], mappings: [],
  }
  const valid = !!data?.servers.some(server => server.id === current.server_id)
  const sections = useQuery({queryKey: ['plexLibraries', current.server_id], enabled: open && valid,
    queryFn: async () => (await settingsApi.libraries(current.server_id)).data })
  const folders = useQuery<ScanLocation[]>({ queryKey: ['scanLocations'], enabled: open && valid,
    queryFn: async () => (await scanApi.getLocations()).data })
  const save = useMutation({ mutationFn: settingsApi.savePlex, onSuccess: async () => {
    await client.invalidateQueries({ queryKey: ['plexServers'] })
  } })
  function change(value: PlexChoice) { setDraft(value); save.reset() }
  const roots = Array.from(new Set(sections.data?.filter(section => current.libraries.includes(section.key))
    .flatMap(section => section.roots)))
  const issue = error || sections.error || folders.error || save.error
  const needsChoice = data && !data.selection && data.servers.length > 1
  const lostServer = data?.selection && !data.servers.some(s => s.id === data.selection?.server_id)
  const missingLibrary = sections.data && current.libraries.some(key => !sections.data.some(s => s.key === key))
  return <>
    {needsChoice && !open && <button className="secondary" onClick={() => setOpen(true)}>Choose a Plex server</button>}
    {lostServer && <p role="alert">The saved Plex server is unavailable. Choose another server.</p>}
    {error && !open && <p role="alert">Cannot verify the Plex account. Check connectivity or reconnect Plex.</p>}
    <details className="file-action" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>Server, libraries &amp; folder mapping</summary>
      {open && <fieldset className="space-y-3" disabled={save.isPending}>
    {isLoading && <p>Finding servers…</p>}
    {issue && <p role="alert">{apiError(issue, 'Could not load Plex. Check access and try again.')}</p>}
    {data && (data.servers.length ? <label className="block">Plex server
      <select className="field w-full" value={valid ? current.server_id : ''} onChange={e => change({
        server_id: e.target.value, libraries: [], mappings: [],
      })}>
        <option value="">Choose a Plex server</option>
        {data.servers.map(server => <option value={server.id} key={server.id}>{server.name}</option>)}
      </select>
    </label> : <p>No servers available to this account.</p>)}
    {sections.isLoading && <p>Loading libraries…</p>}
    {sections.data && <>
      {missingLibrary && <p role="alert">A saved library is unavailable. Select the server again to reset the library list.</p>}
      {missingLibrary && <button type="button" className="secondary" onClick={() => change({...current, libraries: [], mappings: []})}>Reset library selection</button>}
      <p>{sections.data.length ? 'Use metadata from these libraries' : 'No libraries available on this server.'}</p>
      {sections.data.map(section => <label className="flex gap-2 items-center" key={section.key}>
        <input type="checkbox" checked={current.libraries.includes(section.key)} onChange={event => {
          const libraries = event.target.checked ? [...current.libraries, section.key] : current.libraries.filter(key => key !== section.key)
          change({...current, libraries, mappings: current.mappings.filter(m =>
            sections.data.some(s => libraries.includes(s.key) && s.roots.includes(m.root)))})
        }} />{section.title} · {section.type === 'show' ? 'TV' : 'Movies'}
      </label>)}
      {roots.length > 0 && <p>If Plex uses different paths, match each root to its TrackHound folder.</p>}
      {roots.map(root => <label className="block break-all" key={root}>{root}
        <select className="field w-full" value={current.mappings.find(m => m.root === root)?.location_id ?? ''}
          onChange={event => {
            const mappings = current.mappings.filter(m => m.root !== root)
            if (event.target.value) mappings.push({root, location_id: Number(event.target.value)})
            change({...current, mappings})
          }}>
          <option value="">No mapping</option>
          {folders.data?.filter(folder => folder.enabled).map(folder =>
            <option key={folder.id} value={folder.id}>{folderName(folder)} · {folder.path}</option>)}
        </select>
      </label>)}
      <button className="primary" disabled={!current.libraries.length || missingLibrary} onClick={() => save.mutate(current)}>Save Plex selection</button>
      {save.isSuccess && <p role="status">Saved. Your next library scan will use these paths.</p>}
    </>}
      </fieldset>}
    </details>
  </>
}
