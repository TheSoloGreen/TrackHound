import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation, useSearchParams } from 'react-router-dom'
import { mediaApi, scanApi } from '../api/client'
import { apiError } from '../api/errors'
import { animeFilters, type FileFilters, type ScanLocation, type Coverage, type DashboardStats, type ShowDetail } from '../types'
import { folderName } from '../utils/folders'
import { languageName, languageCode } from '../utils/languages'
import { LanguageInput } from './LanguageInput'

export function extraFilters(params: URLSearchParams): FileFilters {
  const id = (key: string) => {
    const value = Number(params.get(key))
    return Number.isSafeInteger(value) && value > 0 ? value : undefined
  }
  const text = (key: string) => params.get(key)?.trim() || undefined
  const kind = text('coverage_kind') as Coverage['kind'] | undefined
  const status = text('coverage_status') as Coverage['status'] | undefined
  return {
    location_id: id('location_id'), show_id: id('show_id'), season_id: id('season_id'),
    coverage_kind: kind, coverage_language: text('coverage_language'),
    coverage_status: status === 'unchecked' && !kind?.includes('sub') ? undefined : status,
    information: params.get('information') === 'true' || undefined,
    language: languageCode(text('language') || '') || text('language'), codec: text('codec'), channels: id('channels'),
    default_status: text('default_status'), sort: text('sort'), direction: text('direction'),
  }
}

export default function ReviewFilters({ filters }: { filters: FileFilters }) {
  const [params, setParams] = useSearchParams()
  const { state } = useLocation()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const client = useQueryClient()
  const folders = useQuery<ScanLocation[]>({ queryKey: ['scanLocations'], enabled: open,
    queryFn: async () => (await scanApi.getLocations()).data })
  const stats = useQuery<DashboardStats>({queryKey: ['stats'], enabled: open,
    queryFn: async () => (await mediaApi.getStats()).data})
  const coverage = [...new Set(stats.data?.coverage?.map(c => c.kind + '-' + c.language) ?? [])]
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
    if (key === 'coverage') {
      const [kind, lang] = value.split('-')
      if (value) {
        next.set('coverage_kind', kind)
        next.set('coverage_language', lang)
        if (!kind.includes('sub') && next.get('coverage_status') === 'unchecked') next.delete('coverage_status')
        if (filters.issue_category === 'scan_failed') {
          next.delete('issue_category')
          next.delete('has_issues')
        }
      } else {
        next.delete('coverage_kind')
        next.delete('coverage_language')
        next.delete('coverage_status')
      }
    } else if (value) {
      next.set(key, value)
      if (key === 'information' && filters.issue_category === 'scan_failed') {
        next.delete('issue_category')
        next.delete('has_issues')
      }
    }
    else next.delete(key)
    setParams(next, { replace, state })
  }
  const apply = (view: FileFilters) => {
    const next = new URLSearchParams()
    for (const [key, value] of Object.entries(view)) {
      if (value == null || (key === 'sort' && value === 'path') || (key === 'direction' && value === 'asc')) continue
      next.set(key, String(value))
    }
    setParams(next, { state })
  }
  const active = Object.entries(extraFilters(params)).filter(([key, value]) =>
    value != null && key !== 'coverage_status' && key !== 'coverage_language').length
  return <details id="advanced-filters" className="panel p-3 text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="font-medium">More filters &amp; saved views{active ? ' (' + active + ')' : ''}</summary>
    {open && <div className="space-y-4 mt-4">
      <div className="fields">
        <label>Folder<select value={filters.location_id ?? ''} onChange={e => change('location_id', e.target.value)}>
          <option value="">All folders</option>
          {folders.data?.map(folder => <option key={folder.id} value={folder.id}>{folderName(folder)}</option>)}
          {filters.location_id && folders.data && !folders.data.some(f => f.id === filters.location_id) &&
            <option value={filters.location_id}>Folder unavailable</option>}
        </select></label>
        <label>Audio language<LanguageInput label="Audio language" value={params.get('language') ?? ''}
          onChange={value => change('language', value, true)} /></label>
        {(!!coverage.length || filters.coverage_language) && <label>Language coverage
          <select value={filters.coverage_language ? filters.coverage_kind + '-' + filters.coverage_language : ''}
            onChange={e => change('coverage', e.target.value)}>
            <option value="">Any preference</option>
            {coverage.map(key => {
              const [kind, lang] = key.split('-')
              return <option key={key} value={key}>{coverageLabel(kind, lang)}</option>
            })}
          </select></label>}
        {filters.coverage_language && <label>Availability<select value={filters.coverage_status || ''} onChange={e => change('coverage_status', e.target.value)}>
          <option value="">Any status</option><option value="available">Available</option>
          <option value="missing">Missing</option><option value="unknown">Unknown</option>
          {filters.coverage_kind?.includes('sub') && <option value="unchecked">Not checked</option>}
        </select></label>}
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
      <label className="flex items-center gap-2"><input type="checkbox" checked={!!filters.information}
        onChange={e => change('information', e.target.checked ? 'true' : '')} />Include only files with informational notes</label>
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

const coverageLabel = (kind: string, lang: string) => ({
  follow: 'Optional audio', audio: 'Required audio', subtitle: 'Dialogue subtitles', optional_sub: 'Optional subtitles',
}[kind] || 'Language') + ' · ' + languageName(lang)

export function ActiveFilters({filters}: {filters: FileFilters}) {
  const [params, setParams] = useSearchParams()
  const { state } = useLocation()
  const folders = useQuery<ScanLocation[]>({ queryKey: ['scanLocations'], enabled: !!filters.location_id,
    queryFn: async () => (await scanApi.getLocations()).data })
  const folder = filters.location_id && folders.data?.find(f => f.id === filters.location_id)
  const {data: title} = useQuery<ShowDetail>({
    queryKey: ['show', String(filters.show_id)], enabled: !!filters.show_id,
    queryFn: async () => (await mediaApi.getShow(filters.show_id!)).data,
  })
  const season = title?.seasons?.find(s => s.id === filters.season_id)
  const labels: Record<string, string | undefined> = {
    location_id: folder ? folderName(folder) : 'Folder #' + filters.location_id,
    show_id: title?.title || 'Title ID ' + filters.show_id,
    season_id: season ? season.season_number === 0 ? 'Specials' : 'Season ' + season.season_number : 'Season ID ' + filters.season_id,
    language: 'Audio · ' + languageName(filters.language) + ' (' + filters.language?.toUpperCase() + ')',
    codec: 'Codec · ' + filters.codec, channels: filters.channels + ' channels',
    default_status: 'Default · ' + filters.default_status, sort: 'Sort · ' + filters.sort, direction: 'Order · ' + filters.direction,
    has_issues: filters.has_issues ? 'Has issues' : 'No issues',
    issue_category: filters.issue_category?.replaceAll('_', ' '),
    media_type: filters.media_type === 'tv' ? 'TV shows' : filters.media_type === 'anime' ? 'Anime' : 'Movies',
    anime_filter: filters.anime_filter && animeFilters[filters.anime_filter], information: 'Informational notes',
    coverage_kind: coverageLabel(filters.coverage_kind || '', filters.coverage_language || '') +
      (filters.coverage_status ? ' · ' + filters.coverage_status : ''),
    coverage_language: filters.coverage_kind ? undefined : languageName(filters.coverage_language),
    coverage_status: filters.coverage_kind ? undefined : filters.coverage_status,
  }
  const active = Object.entries(filters).filter(([key, value]) => value != null && labels[key])
  if (!active.length) return null
  function clear(key?: string) {
    const next = new URLSearchParams(params)
    if (!key) { setParams(filters.search ? {search: filters.search} : {}, { state }); return }
    for (const item of [key, 'page', 'expanded']) next.delete(item)
    if (key === 'media_type') next.delete('anime_filter')
    if (key === 'coverage_kind') { next.delete('coverage_status'); next.delete('coverage_language') }
    if (key === 'show_id') next.delete('season_id')
    setParams(next, { state })
  }
  return <div aria-label="Active filters" className="flex items-center gap-2 flex-wrap text-sm">
    {active.map(([key]) => <button key={key} className="chip max-w-full" aria-label={'Remove filter ' + labels[key]} onClick={() => clear(key)}>
      <span className="truncate" title={labels[key]}>{labels[key]}</span> <span aria-hidden>×</span>
    </button>)}
    <button onClick={() => clear()} className="action-link">Clear filters</button>
  </div>
}
