import { screen, waitFor, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BrowserRouter, Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi, afterEach } from 'vitest'
import { mediaApi, profilesApi, settingsApi } from '../api/client'
import ShowDetailPage from '../pages/ShowDetailPage'
import { usePageMemory } from '../hooks/usePageMemory'
import { mediaFile, renderWithClient } from './helpers'
import type { ShowDetail } from '../types'

function Frame({missing=false}: {missing?:boolean}) {
  const gone = usePageMemory(1)
  return <>
    <header><Link to="/jobs">Jobs</Link></header>
    <main id="content" tabIndex={-1}>
      {gone && <p>Result gone</p>}
      <Routes>
        <Route path="/library/:id" element={<ShowDetailPage />} />
        <Route path="/files" element={<Link to="/jobs?job=7&scan=7&filter=new" state={{resume:true}}>Back to results</Link>} />
        <Route path="/jobs" element={<details id="history">
          <summary>New issues</summary>
          <div data-testid="scrolling" data-scroll-key="changes">
            {!missing && <Link data-return-id="scan-7-file-21" to="/files?file_id=21">Late episode</Link>}
          </div>
        </details>} />
      </Routes>
    </main>
  </>
}

afterEach(() => {vi.restoreAllMocks(); vi.useRealTimers()})

function series(seasons = [1], movie=false) {
  const files = Array.from({length:12}, (_,n) => ({...mediaFile, id:n+1, filename:'Episode-' + (n+1) + '.mkv',
    episode_number:n+1, has_issues:n === 11, issue_details:n === 11 ? 'Missing Japanese' : null}))
  const show: ShowDetail = {id:7, title:'Stone Garden', media_type:'anime',base_media_type:movie?'movie':'tv',
    is_anime:true,anime_source:'manual',thumb_url:null,season_count:seasons.length,episode_count:12,file_count:12,
    issues_count:1,created_at:'',updated_at:'',media_files:files.slice(0,1),
    seasons:seasons.map(num=>({id:num+9,season_number:num,episode_count:12,issues_count:1}))}
  vi.spyOn(profilesApi,'list').mockResolvedValue({data:[]} as never)
  vi.spyOn(settingsApi,'managedTitle').mockResolvedValue({data:null} as never)
  vi.spyOn(mediaApi,'getShow').mockResolvedValue({data:show} as never)
  return vi.spyOn(mediaApi,'getSeason').mockImplementation(async (_id,n) => ({data:{...show.seasons.find(s=>s.season_number===n),media_files:files}} as never))
}

it('opens a single season, jumps to its flagged finale and resumes on the matching row', async () => {
  const api=series()
  const user = userEvent.setup()
  window.history.replaceState({}, '', '/library/7?search=Stone&page=2')
  renderWithClient(<BrowserRouter><Frame /></BrowserRouter>)
  expect(await screen.findByText('Episode-1.mkv')).toBeVisible()
  expect(api).toHaveBeenCalledWith(7,1)
  expect(screen.getByRole('button',{name:'Rescan Series'})).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Review 1 flagged in Season 1'}))
  expect(screen.getByText('Missing Japanese')).toBeVisible()
  expect(screen.queryByText('Episode-1.mkv')).toBeNull()
  const row = await screen.findByRole('link',{name:'View audio details for Episode-12.mkv'})
  const dest = new URL(row.getAttribute('href')!, window.location.href)
  expect(dest.searchParams.get('return_to')).toBe('/library/7?search=Stone&page=2&season=1&flagged=1')
  expect(screen.getByLabelText('Back to library')).toHaveAttribute('href','/library?search=Stone&page=2')
  await user.click(row)
  expect(await screen.findByText('Back to results')).toBeVisible()
  act(()=>window.history.back())
  await waitFor(()=>expect(screen.getByRole('link',{name:'View audio details for Episode-12.mkv'})).toHaveFocus())
  await user.click(screen.getByText('Show all episodes'))
  expect(await screen.findByText('Episode-1.mkv')).toBeVisible()
  expect(screen.getAllByRole('link',{name:/View audio details/})).toHaveLength(12)
})

it('preserves an explicit Specials selection and keeps movie actions separate', async () => {
  const api=series([0,2])
  const view=renderWithClient(<MemoryRouter initialEntries={['/library/7?season=0']}><Frame /></MemoryRouter>)
  await screen.findByText('Episode-12.mkv')
  expect(api).toHaveBeenCalledWith(7,0)
  view.unmount()
  api.mockClear()
  series([0],true)
  renderWithClient(<MemoryRouter initialEntries={['/library/7']}><Frame /></MemoryRouter>)
  expect(await screen.findByText('Rescan Movie')).toBeVisible()
  expect(screen.queryByText('Rescan Series')).toBeNull()
  expect(api).not.toHaveBeenCalled()
})

it('restores a scan panel, nested scroll and focus, then resets on main navigation', async () => {
  const user = userEvent.setup()
  const scroll = vi.spyOn(window,'scrollTo')
  window.history.replaceState({}, '', '/jobs?job=7&scan=7&filter=new')
  renderWithClient(<BrowserRouter><Frame /></BrowserRouter>)
  await user.click(screen.getByText('New issues'))
  screen.getByTestId('scrolling').scrollTop = 327
  await user.click(screen.getByText('Late episode'))
  await user.click(await screen.findByText('Back to results'))
  await waitFor(()=>expect(screen.getByText('Late episode')).toHaveFocus())
  expect(screen.getByTestId('scrolling').scrollTop).toBe(327)
  expect(screen.getByText('Late episode')).toBeVisible()
  await user.click(screen.getByText('Late episode'))
  await screen.findByText('Back to results')
  scroll.mockClear()
  await user.click(screen.getByText('Jobs'))
  await waitFor(()=>expect(scroll).toHaveBeenCalledWith(0,0))
  expect(screen.getByRole('main')).toHaveFocus()
  expect(screen.getByText('Late episode')).not.toBeVisible()
  expect(window.location.search).toBe('')
})
