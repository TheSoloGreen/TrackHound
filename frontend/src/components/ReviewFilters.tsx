import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { mediaApi, scanApi } from '../api/client'
import { apiError } from '../api/errors'
import type { FileFilters, ScanLocation } from '../types'

export function extraFilters(params: URLSearchParams): FileFilters {
  const id = (key: string) => {
    const value = Number(params.get(key))
    return Number.isSafeInteger(value) && value > 0 ? value : undefined
  }
  const text = (key: string) => params.get(key)?.trim() || undefined
  return {
    location_id: id('location_id'), show_id: id('show_id'), season_id: id('season_id'),
    language: text('language'), codec: text('codec'), channels: id('channels'),
    default_status: text('default_status'), sort: text('sort'), direction: text('direction'),
  }
}

export default function ReviewFilters({ filters }: { filters: FileFilters }) {
  const [params, setParams] = useSearchParams()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const client = useQueryClient()
  const folders = useQuery<ScanLocation[]>({ queryKey: ['scanLocations'], enabled: open,
    queryFn: async () => (await scanApi.getLocations()).data })
  const views = useQuery({ queryKey: ['reviewViews'], enabled: open,
    queryFn: async () => (await mediaApi.views()).data })
  const save = useMutation({
    mutationFn: async (id?: number) => { if (id) await mediaApi.removeView(id); else await mediaApi.saveView(name.trim(), filters) },
    onSuccess: async () => {
      setName('')
      await client.invalidateQueries({ queryKey: ['reviewViews'] })
    },
  })
  const change = (key: string, value: string, replace = false) => {
    const next = new URLSearchParams(params)
    next.delete('page')
    next.delete('expanded')
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace })
  }
  const apply = (view: FileFilters) => {
    const next = new URLSearchParams()
    for (const [key, value] of Object.entries(view)) {
      if (value == null || (key === 'sort' && value === 'path') || (key === 'direction' && value === 'asc')) continue
      next.set(key, String(value))
    }
    setParams(next)
  }
  const active = Object.entries(extraFilters(params)).filter(([, value]) => value != null).length
  return <details className="panel p-4 text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="font-medium">More filters &amp; saved views{active ? ' (' + active + ')' : ''}</summary>
    {open && <div className="space-y-4 mt-4">
      <div className="fields">
        <label>Folder<select value={filters.location_id ?? ''} onChange={e => change('location_id', e.target.value)}>
          <option value="">All folders</option>
          {folders.data?.map(folder => <option key={folder.id} value={folder.id}>{folder.label}</option>)}
          {filters.location_id && folders.data && !folders.data.some(f => f.id === filters.location_id) &&
            <option value={filters.location_id}>Folder unavailable</option>}
        </select></label>
        <label>Audio language<input maxLength={50} placeholder="en, ja or und" value={params.get('language') ?? ''}
          onChange={e => change('language', e.target.value, true)} /></label>
        <label>Codec<input maxLength={50} placeholder="AAC" value={params.get('codec') ?? ''}
          onChange={e => change('codec', e.target.value, true)} /></label>
        <label>Channels<input type="number" min={1} max={256} placeholder="Any" value={params.get('channels') ?? ''}
          onChange={e => change('channels', e.target.value, true)} /></label>
        <label>Default audio<select value={filters.default_status ?? ''} onChange={e => change('default_status', e.target.value)}>
          <option value="">Any track</option><option value="default">Default track</option><option value="other">Other tracks</option>
          <option value="none">No default</option><option value="multiple">Multiple defaults</option>
        </select></label>
        <label>Sort by<select value={filters.sort ?? 'path'} onChange={e => change('sort', e.target.value)}>
          <option value="path">File path</option><option value="filename">Filename</option>
          <option value="size">Size</option><option value="scanned">Last scanned</option>
          <option value="modified">Last modified</option><option value="issues">Issue status</option>
        </select></label>
        <label>Order<select value={filters.direction ?? 'asc'} onChange={e => change('direction', e.target.value)}>
          <option value="asc">Ascending</option><option value="desc">Descending</option>
        </select></label>
      </div>
      <form className="flex flex-wrap gap-2 items-center" onSubmit={e => { e.preventDefault(); save.mutate(undefined) }}>
        <input aria-label="View name" className="field" placeholder="Name this view" maxLength={64} value={name} onChange={e => setName(e.target.value)} />
        <button disabled={!name.trim() || save.isPending} className="secondary">Save view</button>
      </form>
      {!!views.data?.length && <div className="flex flex-wrap gap-2">
        {views.data.map(view => <div key={view.id} className="flex max-w-full items-center gap-1">
          <button className="secondary min-w-0 [overflow-wrap:anywhere]" onClick={() => apply(view.filters)}>{view.name}</button>
          <button className="icon-btn" disabled={save.isPending} aria-label={'Delete view ' + view.name}
            onClick={() => { if (window.confirm('Delete saved view “' + view.name + '”?')) save.mutate(view.id) }}>×</button>
        </div>)}
      </div>}
      {(folders.error || views.error || save.error) && <p role="alert">{apiError(save.error || views.error || folders.error, 'Could not load or save this view.')}</p>}
    </div>}
  </details>
}
