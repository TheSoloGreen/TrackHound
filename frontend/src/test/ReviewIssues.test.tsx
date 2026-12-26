import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Link, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import axe from 'axe-core'
import { authApi, jobsApi, mediaApi, scanApi, settingsApi } from '../api/client'
import { apiError } from '../api/errors'
import FilesPage from '../pages/FilesPage'
import SettingsPage from '../pages/SettingsPage'
import { mediaFile, renderWithClient, settings } from './helpers'

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(authApi, "getConfig").mockResolvedValue({ data: { mode: "none" } } as never)
  vi.spyOn(mediaApi, 'getFiles').mockResolvedValue({ data: { items: [mediaFile], total: 1, pages: 1 } } as never)
  vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockResolvedValue({ data: { file_id: 1, last_scanned: mediaFile.last_scanned, keep_track_indices: [1] } } as never)
})

function Location() {
  const location = useLocation()
  const navigate = useNavigate()
  return <><output aria-label="Current URL">{location.pathname + location.search}</output><button onClick={() => navigate(-1)}>Browser back</button></>
}

it('preserves URL filters through Back and exposes keyboard-operable file details', async () => {
  const user = userEvent.setup()
  const view = renderWithClient(<MemoryRouter initialEntries={['/files?search=movie&issue_category=unknown_language&media_type=tv']}>
    <Location /><Link to="/settings">Settings</Link><Routes><Route path="/files" element={<FilesPage />} /><Route path="/settings" element={<p>Other page</p>} /></Routes>
  </MemoryRouter>)
  const expansion = await screen.findByRole('button', { name: 'Audio details for movie.mkv' })
  expect(screen.getByRole('textbox', { name: 'Search files' })).toHaveValue('movie')
  expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'movie', issue_category: 'unknown_language', media_type: 'tv' }))
  expansion.focus()
  await user.keyboard('{Enter}')
  expect(expansion).toHaveAttribute('aria-expanded', 'true')
  expect(await screen.findByRole('button', { name: 'Rescan File movie.mkv' })).toBeVisible()
  expect(document.getElementById(expansion.getAttribute('aria-controls')!)).toBeVisible()
  const result = await axe.run(view.container, { rules: { 'color-contrast': { enabled: false } } })
  expect(result.violations.map((violation) => violation.id)).toEqual([])
  await user.click(screen.getByRole('link', { name: 'Settings' }))
  await user.click(screen.getByRole('button', { name: 'Browser back' }))
  expect(await screen.findByRole('textbox', { name: 'Search files' })).toHaveValue('movie')
  expect(screen.getByRole('button', { name: 'Audio details for movie.mkv' })).toHaveAttribute('aria-expanded', 'true')
})

it('opens a linked file and retains its title/season return path', async () => {
  renderWithClient(<MemoryRouter initialEntries={['/files?file_id=1&expanded=1&return_to=%2Flibrary%2F3%3Fseason%3D2']}><FilesPage /></MemoryRouter>)
  expect(await screen.findByRole('button', { name: 'Rescan File movie.mkv' })).toBeVisible()
  expect(mediaApi.getFiles).toHaveBeenCalledWith(expect.objectContaining({ file_id: 1, page: 1 }))
  expect(screen.getByRole('link', { name: 'Back to title and season' })).toHaveAttribute('href', '/library/3?season=2')
})

it('ignores malformed page/filter values and never follows external return links', async () => {
  renderWithClient(<MemoryRouter initialEntries={['/files?page=NaN&file_id=-2&issue_category=bad&return_to=https://example.org']}><FilesPage /></MemoryRouter>)
  await screen.findByRole('button', { name: 'Audio details for movie.mkv' })
  expect(mediaApi.getFiles).toHaveBeenCalledWith(expect.objectContaining({ page: 1, file_id: undefined, issue_category: undefined }))
  expect(screen.queryByRole('link', { name: 'Back to title and season' })).not.toBeInTheDocument()
})

function setupSettings() {
  vi.spyOn(settingsApi, 'backups').mockResolvedValue({ data: {owner: false} } as never)
  vi.spyOn(settingsApi, 'getEvaluation').mockResolvedValue({ data: { policy_revision: 'test', files_total: 1,
    files_current: 1, files_pending: 0, files_needing_scan: 0, latest_job: null } } as never)
  vi.spyOn(settingsApi, 'get').mockResolvedValue({ data: settings } as never)
  vi.spyOn(mediaApi, 'getCapabilities').mockResolvedValue({ data: mediaFile.edit_capabilities } as never)
  vi.spyOn(scanApi, 'getLocations').mockResolvedValue({ data: [{ id: 1, label: 'Movies', path: '/media/movies', media_type: 'movie', enabled: true, file_count: 1 }] } as never)
  vi.spyOn(scanApi, 'browse').mockResolvedValue({ data: { current_path: '/media', directories: [] } } as never)
}

const error = (detail: unknown) => ({ isAxiosError: true, response: { data: { detail } } })

it('keeps duplicate-path drafts and recovers on successful add retry', async () => {
  setupSettings()
  const create = vi.spyOn(scanApi, 'createLocation').mockRejectedValueOnce(error('Scan location with this path already exists')).mockResolvedValue({ data: {} } as never)
  renderWithClient(<MemoryRouter><SettingsPage /></MemoryRouter>)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Add Scan Location' }))
  await user.click(await screen.findByRole('button', { name: 'Select This Folder' }))
  await user.clear(screen.getByRole('textbox', { name: 'Location label' }))
  await user.type(screen.getByRole('textbox', { name: 'Location label' }), 'Draft label')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
  expect(screen.getByRole('textbox', { name: 'Location label' })).toHaveValue('Draft label')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  await waitFor(() => expect(create).toHaveBeenCalledTimes(2))
  expect(await screen.findByRole('button', { name: 'Add Scan Location' })).toBeVisible()
})

it('shows failed location loads separately from empty results and retries', async () => {
  setupSettings()
  vi.mocked(scanApi.getLocations).mockRejectedValueOnce(error('Service unavailable'))
  renderWithClient(<MemoryRouter><SettingsPage /></MemoryRouter>)
  expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable')
  expect(screen.queryByText('No scan locations configured')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Retry scan locations' }))
  expect(await screen.findByRole('button', { name: 'Delete Movies' })).toBeVisible()
})

it('reports failed toggles and deletes without pretending they succeeded', async () => {
  setupSettings()
  vi.spyOn(scanApi, 'updateLocation').mockRejectedValue(error('Permission denied'))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  vi.spyOn(scanApi, 'deleteLocation').mockRejectedValue(error('Cannot delete location'))
  renderWithClient(<MemoryRouter><SettingsPage /></MemoryRouter>)
  await userEvent.click(await screen.findByRole('checkbox', { name: 'Enable Movies' }))
  expect(await screen.findByText('Permission denied')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Enable Movies' })).toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Delete Movies' }))
  expect(await screen.findByText('Cannot delete location')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Enable Movies' })).toBeVisible()
})

it('uses source names, reveals paths and renames only the selected label', async () => {
  setupSettings()
  const folders = ['North','South'].map((server, index) => ({id: index + 1, label: 'Movies',
    path: '/media/' + server + '/archive/movies', enabled: true, file_count: 2, media_type: 'movie'}))
  vi.mocked(scanApi.getLocations).mockResolvedValue({data: folders} as never)
  const rename = vi.spyOn(scanApi, 'updateLocation').mockImplementation(async (id, {label}) => {
    folders[id - 1].label = label!
    return {data: folders[id - 1]} as never
  })
  renderWithClient(<MemoryRouter><SettingsPage /></MemoryRouter>)
  const user = userEvent.setup()
  await user.click(await screen.findByLabelText('Full path for Movies · North'))
  expect(screen.getByText('/media/North/archive/movies')).toBeVisible()
  await user.click(screen.getByRole('button', {name:'Rename Movies · South'}))
  await user.clear(screen.getByLabelText('Display name'))
  expect(screen.getByText('Save name')).toBeDisabled()
  await user.type(screen.getByLabelText('Display name'), 'Cinema')
  await user.click(screen.getByText('Save name'))
  expect(await screen.findByText('Cinema · South')).toBeVisible()
  expect(rename).toHaveBeenCalledWith(2, {label:'Cinema'})
  expect(screen.getByText('Movies · North')).toBeVisible()
})

it('presents structured validation messages rather than a generic error', () => {
  expect(apiError({ isAxiosError: true, response: { data: { detail: 'Invalid request input.', errors: ['path: Invalid path'] } } }, 'fallback')).toBe('path: Invalid path')
  expect(apiError(error({ errors: [{ msg: 'Choose a media type' }] }), 'fallback')).toBe('Choose a media type')
})

it('saves a user language note separately from track metadata', async () => {
  const save = vi.spyOn(mediaApi, 'updateLanguageReview').mockResolvedValue({ data: {} } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?expanded=1']}><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByText('Add review note'))
  const input = await screen.findByRole('textbox', { name: 'Your language review note' })
  await userEvent.type(input, 'Verified by listening: English')
  await userEvent.click(screen.getByRole('button', { name: 'Save review note' }))
  await waitFor(() => expect(save).toHaveBeenCalledWith(1, 'Verified by listening: English'))
  expect(await screen.findByText('Review note saved.')).toBeVisible()
})


it('keeps preference drafts across sections and protects catalog reset', async () => {
  setupSettings()
  const user = userEvent.setup()
  const reset = vi.spyOn(mediaApi, 'resetFiles')
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  renderWithClient(<MemoryRouter><SettingsPage /></MemoryRouter>)
  await user.click(await screen.findByRole('button', { name: 'Preferences' }))
  const english = screen.getByRole('checkbox', { name: /Require English audio/ })
  await user.click(english)
  expect(english).not.toBeChecked()
  await user.click(screen.getByRole('button', { name: 'Maintenance' }))
  await user.click(screen.getByRole('button', { name: 'Reset Scanned Files' }))
  expect(confirm).toHaveBeenCalledOnce()
  expect(reset).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Preferences' }))
  expect(screen.getByRole('checkbox', { name: /Require English audio/ })).not.toBeChecked()
})

it('opens file details from the row and keeps reset out of file actions', async () => {
  renderWithClient(<MemoryRouter><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByText('OK'))
  expect(screen.getByRole('button', { name: 'Audio details for movie.mkv' })).toHaveAttribute('aria-expanded', 'true')
  expect(screen.queryByText('Reset Scanned Files')).not.toBeInTheDocument()
  expect(screen.getByText('Apply audio changes')).not.toBeVisible()
})

it('includes passing files in dub searches and clears anime filters on switching to movies', async () => {
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter initialEntries={['/files?media_type=anime&anime_filter=dub_missing']}>
    <Location /><FilesPage />
  </MemoryRouter>)
  expect(await screen.findByRole('combobox', { name: 'Anime tracks' })).toHaveValue('dub_missing')
  expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({ anime_filter: 'dub_missing', has_issues: undefined }))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Media type' }), 'movie')
  expect(screen.queryByRole('combobox', { name: 'Anime tracks' })).toBeNull()
  expect(screen.getByLabelText('Current URL')).not.toHaveTextContent('anime_filter')
})

it('loads named views and keeps advanced filters in the file URL', async () => {
  const user = userEvent.setup()
  vi.spyOn(scanApi, 'getLocations').mockResolvedValue({ data: [] } as never)
  vi.spyOn(mediaApi, 'views').mockResolvedValue({ data: [{ id: 3, name: 'Surround', filters: { channels: 6, language: 'ja', sort: 'size', direction: 'asc' } }] } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?page=8']}><Location /><FilesPage /></MemoryRouter>)
  await user.click(screen.getByText(/More filters/))
  await user.click(await screen.findByRole('button', { name: 'Surround' }))
  expect(screen.getByLabelText('Current URL')).toHaveTextContent(/^\/files\?channels=6&language=ja&sort=size$/)
  expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, channels: 6, language: 'ja', sort: 'size' }))
  await user.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(screen.getByLabelText('Current URL')).toHaveTextContent(/^\/files$/)
})

it('verifies a language without writing media or opening a tag preview', async () => {
  const verify = vi.spyOn(mediaApi, 'verifyLanguage').mockResolvedValue({ data: {} } as never)
  const preview = vi.spyOn(mediaApi, 'previewTag')
  const write = vi.spyOn(mediaApi, 'writeTag')
  renderWithClient(<MemoryRouter initialEntries={['/files?expanded=1']}><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByText('Verify spoken language'))
  await userEvent.type(screen.getByLabelText('Verified language for track 3'), 'ja')
  await userEvent.click(screen.getAllByRole('button', {name: 'Verify in catalog'})[2])
  await waitFor(() => expect(verify).toHaveBeenCalledWith(1, 3, {language: 'ja', previous: null, expected_last_scanned: mediaFile.last_scanned}))
  expect(preview).not.toHaveBeenCalled()
  expect(write).not.toHaveBeenCalled()
})

it('requires a fresh batch preview for the current selection before queuing', async () => {
  vi.spyOn(mediaApi, 'getCapabilities').mockResolvedValue({ data: { set_default_audio: false, remove_audio_tracks: false } } as never)
  const preview = vi.spyOn(mediaApi, 'batchPlan').mockResolvedValue({data: {
    key: 'reviewed', ready: 1, skipped: 0, enough_space: true, volumes: [],
    items: [{ id: 1, path: '/media/movie.mkv', size: 1024, warnings: [] }],
  }} as never)
  vi.spyOn(jobsApi, 'get').mockResolvedValue({data:{id:26,status:'queued'}} as never)
  const queue = vi.spyOn(mediaApi, 'queueBatch').mockResolvedValue({data: { id: 26 }} as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?search=movie']}><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByText('File tools'))
  await userEvent.click(await screen.findByRole('button',{name:'Select files'}))
  const checkbox = await screen.findByRole('checkbox', {name: 'Select movie.mkv'})
  expect(screen.getByText('Preview actions')).toBeDisabled()
  await userEvent.click(checkbox)
  await userEvent.click(screen.getByText('Preview actions'))
  expect(await screen.findByText('Confirm and queue 1 file')).toBeVisible()
  expect(preview).toHaveBeenCalledWith(expect.objectContaining({ids: [1], action: 'rescan', filters: expect.objectContaining({search: 'movie'})}))
  await userEvent.click(checkbox)
  expect(screen.queryByText('Confirm and queue 1 file')).not.toBeInTheDocument()
  expect(queue).not.toHaveBeenCalled()
  await userEvent.selectOptions(screen.getByLabelText('Apply to'), 'all')
  await userEvent.click(screen.getByText('Preview actions'))
  await userEvent.click(await screen.findByText('Confirm and queue 1 file'))
  expect(await screen.findByText(/Job #26 queued/)).toBeVisible()
  expect(queue).toHaveBeenCalledWith(expect.objectContaining({ids: undefined}), 'reviewed')
})

it('only reads file contents for duplicate checks after an explicit action', async () => {
  const hash = vi.spyOn(mediaApi, 'hash').mockResolvedValue({data: {id: 13}} as never)
  vi.spyOn(mediaApi, 'storage').mockResolvedValue({data: {candidates: 2, bytes: 2048, items: []}} as never)
  renderWithClient(<MemoryRouter><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByText('File tools'))
  await userEvent.click(await screen.findByRole('button',{name:'Find duplicates'}))
  expect(await screen.findByText(/2 same-size candidates/)).toBeVisible()
  expect(hash).not.toHaveBeenCalled()
  await userEvent.selectOptions(screen.getByLabelText('Read limit'), '16')
  await userEvent.click(screen.getByText('Hash same-size files'))
  expect(await screen.findByText('Track job #13')).toBeVisible()
  expect(hash).toHaveBeenCalledWith(16)
  expect(screen.queryByText('Delete')).not.toBeInTheDocument()
})

it('shows all actionable track reasons before expansion and retains them alongside details', async () => {
  const file = { ...mediaFile, has_issues: true, issues: [
    { code: 'UNKNOWN_LANGUAGE', details: { track_indices: [3] }, message: 'Unknown or unrecognized audio language metadata' },
    { code: 'MULTIPLE_DEFAULTS', details: { track_indices: [1, 2] }, message: 'Multiple audio tracks are flagged as default' },
  ], subtitle_tracks: null, english_subtitles: 'embedded', dub_status: 'missing' }
  vi.mocked(mediaApi.getFiles).mockResolvedValue({ data: { items: [file], total: 1, pages: 1 } } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?media_type=anime']}><FilesPage /></MemoryRouter>)
  const reasons = await screen.findByRole('list', { name: 'Review reasons' })
  expect(reasons).toHaveTextContent('#3 · Missing or unrecognized language tag')
  expect(reasons).toHaveTextContent('#1, #2 · Multiple audio tracks')
  expect(screen.getByText(/Missing English dub · Subtitles not checked/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Audio details for movie.mkv' }))
  expect(reasons).toBeVisible()
  expect(screen.getByText(/Previous English subtitle result: embedded/)).toBeInTheDocument()
})

it('preserves legacy review text directly on the row', async () => {
  const file = { ...mediaFile, has_issues: true, issue_details: 'No default audio track is flagged' }
  vi.mocked(mediaApi.getFiles).mockResolvedValue({ data: { items: [file], total: 1, pages: 1 } } as never)
  renderWithClient(<MemoryRouter><FilesPage /></MemoryRouter>)
  expect(await screen.findByText(file.issue_details)).toBeVisible()
})


it('marks a failed scan as stale even when the previous result was OK', async () => {
  const file = { ...mediaFile, has_issues: false, analysis_version: -1 }
  vi.mocked(mediaApi.getFiles).mockResolvedValue({ data: { items: [file], total: 1, pages: 1 } } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files']}><FilesPage /></MemoryRouter>)
  expect(await screen.findByText(/Scan failed .* Rescan before editing/)).toBeVisible()
  expect(screen.queryByText('OK')).not.toBeInTheDocument()
})


it('switches from No Issues to Scan failed without contradictory filters', async () => {
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter initialEntries={['/files?has_issues=false']}><FilesPage /></MemoryRouter>)
  const status = await screen.findByRole('combobox', { name: 'Issue status' })
  const category = screen.getByRole('combobox', { name: 'Issue type' })
  await user.selectOptions(category, 'scan_failed')
  expect(status).toHaveValue('true')
  await waitFor(() => expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({
    has_issues: true, issue_category: 'scan_failed',
  })))
  await user.selectOptions(status, 'false')
  expect(category).toHaveValue('')
})


it('clears incompatible anime and failed scan filters in either direction', async () => {
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter initialEntries={['/files?media_type=anime&anime_filter=sub_missing']}><FilesPage /></MemoryRouter>)
  const tracks = await screen.findByRole('combobox', { name: 'Anime tracks' })
  const category = screen.getByRole('combobox', { name: 'Issue type' })
  await user.selectOptions(category, 'scan_failed')
  expect(tracks).toHaveValue('')
  await user.selectOptions(tracks, 'sub_unknown')
  expect(category).toHaveValue('')
  expect(screen.getByRole('combobox', { name: 'Issue status' })).toHaveValue('')
})

it('leaves a focused file for a catalog search, retains the query and recovers the Jobs link on Back', async () => {
  const user = userEvent.setup()
  vi.mocked(mediaApi.getFiles).mockImplementation(async filters => ({data:{items: [
    filters?.file_id ? mediaFile : {...mediaFile, id:4, filename:'Next.mkv'},
  ],total:1,pages:1}} as never))
  renderWithClient(<MemoryRouter initialEntries={[{pathname:'/files',search:'?file_id=1&expanded=1&page=4&media_type=anime',
    state:{jobs:'/jobs?job=4&scan=4&filter=new'}}]}><Location /><FilesPage /></MemoryRouter>)
  expect(await screen.findByRole('heading',{name:'movie.mkv'})).toBeVisible()
  expect(screen.queryByText('Find duplicates')).toBeNull()
  expect(screen.queryByText('Select files')).toBeNull()
  await user.type(screen.getByLabelText('Search files'),'Next')
  expect(screen.getByText('Back to Jobs')).toHaveAttribute('href','/jobs?job=4&scan=4&filter=new')
  await user.click(screen.getByText('Search all files'))
  expect(await screen.findByRole('button',{name:'Audio details for Next.mkv'})).toBeVisible()
  expect(screen.getByLabelText('Current URL')).toHaveTextContent('/files?search=Next')
  await waitFor(() => expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({page:1,file_id:undefined,search:'Next'})))
  await user.click(screen.getByText('Browser back'))
  expect(await screen.findByRole('heading',{name:'movie.mkv'})).toBeVisible()
  expect(screen.getByLabelText('Search files')).toHaveValue('Next')
  expect(screen.getByText('Back to Jobs')).toHaveAttribute('href','/jobs?job=4&scan=4&filter=new')
})

it('explains vanished files separately from empty filtered lists', async () => {
  vi.mocked(mediaApi.getFiles).mockResolvedValue({data:{items:[],total:0,pages:1}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?file_id=5']}><FilesPage /></MemoryRouter>)
  expect(await screen.findByText(/no longer available in your catalog/)).toBeVisible()
  expect(screen.queryByText('No files found')).toBeNull()
})

it('resolves conflicts in a saved link and removes individual filters without clearing search', async () => {
  setupSettings()
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter initialEntries={['/files?has_issues=false&issue_category=missing_english&language=spa&location_id=1&search=First']}><FilesPage /></MemoryRouter>)
  expect(await screen.findByRole('button',{name:'Remove filter Movies'})).toBeVisible()
  expect(screen.getByText(/This filter requires an issue/)).toBeVisible()
  expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({language:'es',search:'First',has_issues:true}))
  await user.click(screen.getByText('Show clear files'))
  await user.click(screen.getByRole('button',{name:'Remove filter Audio · Spanish (ES)'}))
  expect(screen.getByLabelText('Search files')).toHaveValue('First')
  await waitFor(() => expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({
    language:undefined,search:'First',has_issues:false,issue_category:undefined,location_id:1,
  })))
})

it('names the matched title and season number on a saved dub drill-down instead of showing internal IDs', async () => {
  vi.spyOn(mediaApi,'getShow').mockResolvedValue({data:{id:25, title:'Stone Garden', seasons:[{id:16,season_number:2}]}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?show_id=25&season_id=16&coverage_kind=follow&coverage_language=en&coverage_status=missing']}><FilesPage /></MemoryRouter>)
  expect(await screen.findByRole('button',{name:'Remove filter Stone Garden'})).toBeVisible()
  expect(screen.getByRole('button',{name:'Remove filter Season 2'})).toBeVisible()
  expect(screen.getByText('Optional audio · English · missing')).toBeVisible()
  expect(mediaApi.getFiles).toHaveBeenCalledWith(expect.objectContaining({show_id:25,season_id:16}))
})

it.each(['audio', 'follow'])('clears the subtitle-only status when selecting %s coverage', async kind => {
  const user = userEvent.setup()
  vi.spyOn(mediaApi, 'getStats').mockResolvedValue({data:{coverage:[
    {kind:'subtitle',language:'en'}, {kind,language:'ja'},
  ]}} as never)
  vi.spyOn(mediaApi,'views').mockResolvedValue({data:[]} as never)
  vi.spyOn(scanApi,'getLocations').mockResolvedValue({data:[]} as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?coverage_kind=subtitle&coverage_language=en&coverage_status=unchecked']}>
    <Location /><FilesPage /></MemoryRouter>)
  await user.click(await screen.findByText(/More filters & saved views/))
  await waitFor(() => expect(screen.getByLabelText('Language coverage')).toHaveValue('subtitle-en'))
  expect(screen.getByLabelText('Availability')).toHaveValue('unchecked')
  await user.selectOptions(screen.getByLabelText('Language coverage'), kind + '-ja')
  expect(screen.getByLabelText('Availability')).toHaveValue('')
  expect(screen.getByLabelText('Current URL')).not.toHaveTextContent('coverage_status')
  expect(mediaApi.getFiles).toHaveBeenLastCalledWith(expect.objectContaining({
    coverage_kind:kind,coverage_language:'ja',coverage_status:undefined,
  }))
})
