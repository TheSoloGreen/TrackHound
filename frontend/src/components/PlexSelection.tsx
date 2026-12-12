import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { settingsApi, scanApi } from '../api/client'
import { apiError } from '../api/errors'
import type { PlexChoice, ScanLocation } from '../types'

export default function PlexSelection() {
  const [open, setOpen] = useState(false)
  return <details className="file-action" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Server, libraries &amp; folder mapping</summary>
    {open && <ServerPicker />}
  </details>
}

function ServerPicker() {
  const [draft, setDraft] = useState<PlexChoice>()
  const client = useQueryClient()
  const { data, error, isLoading } = useQuery({queryKey: ['plexServers'],
    queryFn: async () => (await settingsApi.plex()).data })
  const current: PlexChoice = draft ?? data?.selection ?? {
    server_id: data?.servers.length === 1 ? data.servers[0].id : '', libraries: [], mappings: [],
  }
  const valid = !!data?.servers.some(server => server.id === current.server_id)
  const sections = useQuery({queryKey: ['plexLibraries', current.server_id], enabled: valid,
    queryFn: async () => (await settingsApi.libraries(current.server_id)).data })
  const folders = useQuery<ScanLocation[]>({ queryKey: ['scanLocations'], enabled: valid,
    queryFn: async () => (await scanApi.getLocations()).data })
  const save = useMutation({ mutationFn: settingsApi.savePlex, onSuccess: async () => {
    await client.invalidateQueries({ queryKey: ['plexServers'] })
  } })
  function change(value: PlexChoice) { setDraft(value); save.reset() }
  const roots = Array.from(new Set(sections.data?.filter(section => current.libraries.includes(section.key))
    .flatMap(section => section.roots)))
  const issue = error || sections.error || folders.error || save.error
  return <fieldset className="space-y-3" disabled={save.isPending}>
    {isLoading && <p>Finding servers…</p>}
    {issue && <p role="alert">{apiError(issue, 'Could not load Plex. Check access and try again.')}</p>}
    {data && (data.servers.length ? <label className="block">Plex server
      <select className="field w-full" value={valid ? current.server_id : ''} onChange={e => change({
        server_id: e.target.value, libraries: [], mappings: [],
      })}>
        <option value="">Choose a server</option>
        {data.servers.map(server => <option value={server.id} key={server.id}>{server.name}</option>)}
      </select>
    </label> : <p>No servers available to this account.</p>)}
    {sections.isLoading && <p>Loading libraries…</p>}
    {sections.data && <>
      <p>Use metadata from these libraries</p>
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
            <option key={folder.id} value={folder.id}>{folder.label} · {folder.path}</option>)}
        </select>
      </label>)}
      <button className="primary" disabled={!current.libraries.length} onClick={() => save.mutate(current)}>Save Plex selection</button>
      {save.isSuccess && <p role="status">Saved. Your next library scan will use these paths.</p>}
    </>}
  </fieldset>
}
