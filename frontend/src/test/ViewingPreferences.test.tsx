import { beforeEach, it, expect, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { mediaApi, scanApi, settingsApi } from '../api/client'
import RuleDetails from '../components/RuleDetails'
import ViewingPreferences from '../components/ViewingPreferences'
import { inventory } from '../components/RuleFields'
import DashboardPage from '../pages/DashboardPage'
import DubsPage from '../pages/DubsPage'
import type { ViewingRules } from '../types'
import { renderWithClient, settings, runningScan, mediaFile } from './helpers'

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(settingsApi, 'previewViewing').mockResolvedValue({data:{
    total:32, before:12, after:7, newly_flagged:2, cleared:7, needs_scan:3,
  }} as never)
  vi.spyOn(settingsApi, 'saveViewing').mockImplementation(async rules => ({data:{
    ...settings, viewing_rules:rules, setup_complete:true,
  }} as never))
})

it('keeps the current account unchanged until the exact language choices have been previewed', async () => {
  const user = userEvent.setup()
  const edit = vi.spyOn(settingsApi,'update')
  const request = vi.spyOn(settingsApi,'setReplacements')
  const {client} = renderWithClient(<MemoryRouter>
    <ViewingPreferences settings={{...settings, setup_complete:true}} source={null} />
  </MemoryRouter>)
  expect(screen.queryByRole('button',{name:'Skip setup'})).toBeNull()
  await user.click(screen.getByRole('button', {name:/Subtitles first/}))
  await user.click(screen.getByText('Preview changes'))
  expect(await screen.findByText('Files needing review · 12 → 7')).toBeVisible()
  expect(settingsApi.previewViewing).toHaveBeenCalledWith({account:expect.objectContaining({
    required_audio:['ja'], required_subtitles:['en'], follow_audio:['en'], check_default:false,
  })})
  expect(settingsApi.saveViewing).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', {name:'Remove English from Optional audio'}))
  expect(screen.queryByText('Apply viewing rules')).toBeNull()
  await user.type(screen.getByLabelText('Optional audio'), 'Spanish{Enter}')
  await user.type(screen.getByLabelText('Dialogue subtitles'), 'fra')
  await user.click(screen.getByText('Preview changes'))
  expect(settingsApi.previewViewing).toHaveBeenCalledTimes(1)
  await user.click(screen.getByRole('button',{name:'Add to Dialogue subtitles'}))
  await user.click(screen.getByText('Preview changes'))
  await user.click(await screen.findByText('Apply viewing rules'))
  await waitFor(() => expect(settingsApi.saveViewing).toHaveBeenCalledWith({account:expect.objectContaining({
    required_audio:['ja'], required_subtitles:['en','fr'], follow_audio:['es'],
  })}))
  await waitFor(() => expect(client.getQueryData(['settings'])).toMatchObject({setup_complete:true}))
  expect(edit).not.toHaveBeenCalled()
  expect(request).not.toHaveBeenCalled()
})

it('preserves movie overrides while editing TV playback and language alternatives', async () => {
  const user = userEvent.setup()
  const current: ViewingRules = {account:inventory, movie:{...inventory, required_audio:['it']}}
  renderWithClient(<MemoryRouter><ViewingPreferences settings={{...settings, viewing_rules:current}} source="movie" /></MemoryRouter>)
  expect(screen.getByLabelText('Rules for')).toHaveValue('movie')
  await user.click(screen.getByText('Separate rules for movies, TV or anime'))
  await user.click(screen.getByText('Add TV shows'))
  expect(screen.getByLabelText('Rules for')).toHaveValue('tv')
  await user.click(screen.getByText('Choose preset'))
  await user.click(screen.getByRole('button', {name:/Dual audio/}))
  await user.selectOptions(screen.getByLabelText('Accept'), 'any')
  await user.selectOptions(screen.getByLabelText('Default audio check'), 'info')
  await user.type(screen.getByLabelText('Preferred playback language'), 'English{Enter}')
  await user.click(screen.getByText('Advanced audio, quality and keep rules'))
  await user.selectOptions(screen.getByLabelText('Supplementary audio'),'info')
  await user.type(screen.getByLabelText('Also keep audio'),'French{Enter}')
  await user.click(screen.getByText('Preview changes'))
  expect(await screen.findByText('Apply viewing rules')).toBeVisible()
  expect(settingsApi.previewViewing).toHaveBeenCalledWith({...current, tv:expect.objectContaining({
    required_audio:['en','ja'], audio_match:'any', check_default:true, default_info:true,
    default_language:'en', supplemental:'info', keep_languages:['fr','und'],
  })})
  await user.click(screen.getByText('Discard changes'))
  expect(screen.queryByText('Apply viewing rules')).toBeNull()
  expect(settingsApi.saveViewing).not.toHaveBeenCalled()
})

it('can skip fresh setup without connecting a service or delaying a scan', async () => {
  vi.spyOn(settingsApi,'get').mockResolvedValue({data:{...settings, setup_complete:false}} as never)
  const skip = vi.spyOn(settingsApi,'skipSetup').mockResolvedValue({data:{setup_complete:true}} as never)
  vi.spyOn(mediaApi,'getStats').mockResolvedValue({data:{total_files:0}} as never)
  vi.spyOn(scanApi,'getLocations').mockResolvedValue({data:[{enabled:true}]} as never)
  vi.spyOn(scanApi,'getStatus').mockResolvedValue({data:{outcome:'idle'}} as never)
  renderWithClient(<MemoryRouter><DashboardPage /></MemoryRouter>)
  expect(await screen.findByRole('link',{name:'Choose viewing preferences'})).toHaveAttribute('href','/settings?section=preferences')
  expect(screen.getByText('Start Scan')).toBeEnabled()
  await userEvent.click(screen.getByText('Skip setup'))
  await waitFor(() => expect(screen.queryByText('Skip setup')).toBeNull())
  expect(skip).toHaveBeenCalledOnce()
  expect(settingsApi.saveViewing).not.toHaveBeenCalled()
})

it('links a clean incremental scan to new issues and followed audio without requiring anime', async () => {
  vi.spyOn(settingsApi,'get').mockResolvedValue({data:{...settings, setup_complete:true, viewing_rules:{account:inventory}}} as never)
  vi.spyOn(mediaApi,'getStats').mockResolvedValue({data:{total_files:10, total_titles:1, last_scan:runningScan.started_at,
    tv_count:1, total_files_with_issues:2, review_counts:{dialogue_subtitles:2},
    coverage:[{kind:'follow', language:'es', status:'missing', count:3}],
  }} as never)
  vi.spyOn(scanApi,'getStatus').mockResolvedValue({data:{...runningScan,is_running:false,outcome:'completed',job_id:37,
    changes:{new_issues:2, audio_added:{es:1}}}} as never)
  renderWithClient(<MemoryRouter><DashboardPage /></MemoryRouter>)
  expect(await screen.findByText('Spanish by title and season')).toHaveAttribute('href','/dubs?language=es')
  expect(screen.getByText('3 missing')).toHaveAttribute('href','/files?coverage_kind=follow&coverage_language=es&coverage_status=missing')
  expect(screen.getByText('Spanish audio added · 1')).toHaveAttribute('href','/jobs?job=37&scan=37&filter=audio-es')
  expect(screen.getByText('2 new issues')).toHaveAttribute('href','/jobs?job=37&scan=37&filter=new')
  expect(screen.getByText('Dialogue subtitles')).toHaveAttribute('href','/files?issue_category=dialogue_subtitles')
  expect(screen.queryByText('Anime')).toBeNull()
  expect(screen.queryByText('1 titles')).toBeNull()
})

it.each([true,false])('links partial seasons to the matching local files, legacy %s', async legacy => {
  const lang = legacy ? 'en' : 'es'
  const row = {show_id:5, total:3, available:1, missing:1, unknown:1, review:0, subtitles:2, status:'partial'}
  const api = vi.spyOn(mediaApi,'dubs').mockResolvedValue({data:{items:[{...row,title:'Series',seasons:[{
    ...row, season_id:16, season_number:1,
  }]}], counts:{full:4, partial:1, missing:6, unknown:3},total:1,page_size:25,page:1}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/dubs?language=' + lang + (legacy ? '&legacy_anime=1' : '') + '&status=partial&search=series']}><DubsPage /></MemoryRouter>)
  const article = await screen.findByRole('article')
  expect(api).toHaveBeenCalledWith({language:lang, legacy_anime:legacy,status:'partial',search:'series',page:1})
  expect(within(article).getAllByText(/No required issues/)[0]).toBeVisible()
  await userEvent.click(screen.getByText('Seasons · 1'))
  expect(screen.getByRole('link',{name:'Series · Season 1 · 1 missing'})).toHaveAttribute('href',
    '/files?show_id=5&season_id=16&' + (legacy ? 'media_type=anime&anime_filter=dub_missing' :
    'coverage_kind=follow&coverage_language=es&coverage_status=missing'))
  await userEvent.click(screen.getByText('unknown · 3'))
  await waitFor(() => expect(api).toHaveBeenLastCalledWith(expect.objectContaining({status:'unknown', page:1})))
})

it('links to the active assigned profile and keeps the historical rule separate', () => {
  renderWithClient(<MemoryRouter><RuleDetails file={{...mediaFile, rule_status:'pending',
    evaluated_rule:{...inventory,source:'folder',name:'Previous'},
    next_rule:{...inventory,source:'title',profile_id:21,name:'Current',required_audio:['es']},
  }} /></MemoryRouter>)
  expect(screen.getByText('Folder · Previous')).toHaveAttribute('href','/settings?section=profiles')
  expect(screen.getByText('Title · Current')).toHaveAttribute('href','/settings?section=profiles&profile=21')
  expect(screen.getByText('Audio in Spanish')).toBeVisible()
})
