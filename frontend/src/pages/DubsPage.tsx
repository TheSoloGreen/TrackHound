import { useQuery } from '@tanstack/react-query'
import { useState, useEffect } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import { languageCode, languageName } from '../utils/languages'
import { useDebounce } from '../hooks/useDebounce'

const statuses = ['full', 'partial', 'missing', 'unknown'] as const
type Status = (typeof statuses)[number]
type Counts = {
  show_id: number; total: number; status: Status; available: number; missing: number; unknown: number
  review: number; subtitles: number; season_id?: number; season_number?: number
}
type Result = {
  page: number; total: number; page_size: number; counts: Partial<Record<Status, number>>
  items: (Counts & { title: string; seasons: Counts[] })[]
}

function Availability({row, label, language, legacy}: {
  row: Counts; label: string; language: string; legacy: boolean
}) {
  const location = useLocation()
  return <div className="space-y-1 text-sm">
    <p><strong className="capitalize">{row.status}</strong> · {row.available} of {row.total} with {languageName(language)} audio</p>
    <p className="muted">{row.subtitles} with {legacy ? 'English' : 'tracked'} dialogue subtitles · {row.review ? row.review + (row.review === 1 ? ' needs review' : ' need review') : 'No required issues'}</p>
    <div className="flex gap-x-4 gap-y-1 flex-wrap">
      {(['available', 'missing', 'unknown'] as const).map(key => {
        if (!row[key]) return null
        const params = new URLSearchParams({show_id: String(row.show_id)})
        if (row.season_id) params.set('season_id', String(row.season_id))
        if (legacy) {
          params.set('media_type', 'anime')
          params.set('anime_filter', 'dub_' + key)
        } else {
          params.set('coverage_kind', 'follow')
          params.set('coverage_language', language)
          params.set('coverage_status', key)
        }
        return <Link key={key} className="action-link" to={'/files?' + params}
          state={{dubs:location.pathname + location.search}} data-return-id={['dubs', row.show_id, row.season_id, key].join('-')}
          aria-label={label + ' · ' + row[key] + ' ' + key}>{row[key]} {key}</Link>
      })}
    </div>
  </div>
}

export default function DubsPage() {
  const [params, setParams] = useSearchParams()
  const language = languageCode(params.get('language') || 'en')
  const legacy = params.get('legacy_anime') === '1'
  const status = statuses.find(s => s === params.get('status'))
  const requestedPage = Number(params.get('page'))
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1
  const search = params.get('search') || ''
  const [draft, setDraft] = useState(search)
  useEffect(() => setDraft(search), [search])
  const query = useDebounce(search, 250)
  const {data, error, isLoading} = useQuery<Result>({
    queryKey: ['dubs', language, legacy, status, page, query],
    queryFn: async () => (await mediaApi.dubs({language: language!, legacy_anime:legacy, status, search:query, page})).data,
    enabled: !!language && (!legacy || language === 'en'),
  })
  function change(key: string, value?: string) {
    const next = new URLSearchParams(params)
    next.delete('page')
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, {replace: key === 'search'})
  }
  const pages = data ? Math.ceil(data.total / data.page_size) : 0
  if (!language || (legacy && language !== 'en')) return <p>Unknown dub selection. <Link className="action-link" to="/">Choose a language on Overview</Link>.</p>
  return <div className="space-y-4 max-w-4xl mx-auto">
    <Link className="text-sm action-link" state={{resume:true}} to="/">Back to Overview</Link>
    <h1>{languageName(language)} dub coverage</h1>
    <p className="text-sm muted">Based on {legacy ? 'anime files' : 'files following this language'} in your local library. This does not check releases online.
      Missing optional audio alone never adds a review issue. Unknown means the tags are inconclusive.</p>
    <input className="field w-full" type="search" placeholder="Search titles" aria-label="Search titles" value={draft} maxLength={512}
      onChange={e => {setDraft(e.target.value); change('search', e.target.value)}} />
    <div className="flex flex-wrap gap-2">
      {(['all', ...statuses] as const).map(key => <button key={key} aria-pressed={(status || 'all') === key}
        className={((status || 'all') === key ? 'primary' : 'secondary') + ' text-sm capitalize'}
        onClick={() => change('status', key === 'all' ? undefined : key)}>{key}{data && ' · ' + (key === 'all'
          ? Object.values(data.counts).reduce((a, b) => a + b, 0) : data.counts[key] || 0)}</button>)}
    </div>
    {error && <p role="alert">{apiError(error, 'Could not load dub coverage.')}</p>}
    {isLoading && <p role="status">Checking the catalog…</p>}
    {data && data.items.length === 0 && <div className="panel p-4">
      No matching titles. {search || status || page !== 1
        ? <button className="action-link" onClick={() => setParams({language, ...(legacy ? {legacy_anime:'1'} : {})})}>Show all titles</button>
        : <Link className="action-link" to="/settings?section=preferences">Check followed languages and saved results</Link>}
    </div>}
    {data?.items.map(row => <article key={row.show_id} className="panel p-4 space-y-2 [overflow-wrap:anywhere]">
      <h2 className="font-semibold">{row.title}</h2>
      <Availability label={row.title} row={row} language={language} legacy={legacy} />
      {!!row.seasons.length && <details id={'seasons-' + row.show_id} className="file-action">
        <summary>Seasons · {row.seasons.length}</summary>
        {row.seasons.map(season => {
          const name = season.season_number === 0 ? 'Specials' : 'Season ' + season.season_number
          return <div className="subtle rounded-lg p-3 mb-2" key={season.season_id}>
            <h3 className="font-medium text-sm">{name}</h3>
            <Availability label={row.title + ' · ' + name} row={season} language={language} legacy={legacy} />
          </div>
        })}
      </details>}
    </article>)}
    {pages > 1 && page <= pages && <div className="flex flex-wrap gap-3 items-center">
      <button className="secondary" disabled={page <= 1} onClick={() => change('page', String(page - 1))}>Previous</button>
      <span>Page {page} of {pages}</span>
      <button className="secondary" disabled={page >= pages} onClick={() => change('page', String(page + 1))}>Next</button>
    </div>}
  </div>
}
