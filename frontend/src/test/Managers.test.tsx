import { screen, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '../api/client'
import { ManagedTitle, Managers } from '../components/Managers'
import { renderWithClient } from './helpers'

it('shows managed quality and missing episodes with a read-only review link', async () => {
  vi.spyOn(settingsApi, 'managedTitle').mockResolvedValue({data: {
    service: 'sonarr', remote_id: 5, external_id: 71, refreshed: '2026-01-02T00:00:00',
    files: [{file_id: 17, path: '/media/title/file.mkv', manager_file_id: 70, quality: 'WEB-1080p', episodes: ['S01E01']}],
    expected: 2, missing: ['S01E02'],
  }} as never)
  const refresh = vi.spyOn(settingsApi, 'refreshManaged')
  renderWithClient(<MemoryRouter><ManagedTitle id={7} /></MemoryRouter>)
  await userEvent.click(await screen.findByText(/Sonarr/))
  expect(screen.getByText('S01E02')).toBeVisible()
  expect(screen.getByText('WEB-1080p')).toBeVisible()
  expect(screen.getByRole('link')).toHaveAttribute('href', '/files?file_id=17&expanded=17')
  expect(refresh).not.toHaveBeenCalled()
})


it('requires a current preview for library automation and confirms before saving', async () => {
  vi.spyOn(settingsApi, 'managers').mockResolvedValue({ data: [
    {service:'sonarr', connected:true, available:true, replacement_access:true, automated:false,
      mappings:[{ include_dubs:false, automated:false, location_id:1, root:'/tv' }]}
  ] } as never)
  const preview = vi.spyOn(settingsApi, 'previewReplacements').mockResolvedValue({data: {
    confirmation: 'selected', items: [{id: 5, filename:'sample.mkv', reason:'Missing main audio (EN)', eligible:true}],
  }} as never)
  const save = vi.spyOn(settingsApi, 'setReplacements').mockResolvedValue({data:{}} as never)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  renderWithClient(<MemoryRouter><Managers folders={[]} /></MemoryRouter>)
  await userEvent.click(await screen.findByText(/Automatic requests · Off/))
  expect(screen.queryByText('Enable library requests')).toBeNull()
  await userEvent.click(screen.getByText('Preview eligible files'))
  expect(await screen.findByText('sample.mkv')).toBeVisible()
  expect(preview).toHaveBeenCalledWith('sonarr', false, 0, 1)
  await userEvent.click(screen.getByRole('checkbox'))
  expect(screen.queryByText('Enable library requests')).toBeNull()
  await userEvent.click(screen.getByText('Preview eligible files'))
  await userEvent.click(await screen.findByText('Enable library requests'))
  expect(save).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Enable library requests'))
  expect(save).toHaveBeenCalledWith('sonarr', {enabled:true, include_dubs:true, confirmation:'selected'}, 1)
  confirm.mockRestore()
})


it('tests a manager before saving, invalidates stale results and pairs two libraries', async () => {
  const user = userEvent.setup()
  vi.spyOn(settingsApi, 'managers').mockResolvedValue({data: [
    {service:'radarr', name:'Radarr', connected:false, can_edit:true, replacement_access:false, mappings:[]}
  ]} as never)
  const test = vi.spyOn(settingsApi, 'testManager').mockResolvedValue({data:{roots:['/movies','/movies2']}} as never)
  const save = vi.spyOn(settingsApi, 'saveManager').mockResolvedValue({data:{}} as never)
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: {configurable:true, value() { this.setAttribute('open','') }},
    close: {configurable:true, value() { this.removeAttribute('open') }},
  })
  const folders = [1,2].map(id => ({id, path:'/media/' + id, label:'Movies ' + id, enabled:true, media_type:'movie' as const, file_count:0, last_scanned:null, created_at:'2026-01-01'}))
  renderWithClient(<MemoryRouter><Managers folders={folders} /></MemoryRouter>)
  await user.click(await screen.findByText('Add Radarr'))
  expect(screen.getByText('Save')).toBeDisabled()
  await user.type(screen.getByLabelText('Hostname or IP address'), 'radarr')
  await user.type(screen.getByLabelText('API key'), 'synthetic123')
  await user.click(screen.getByText('Test connection'))
  expect(test).toHaveBeenCalledWith('radarr', {host:'radarr',port:7878,ssl:false,url_base:'',api_key:'synthetic123'})
  expect(save).not.toHaveBeenCalled()
  await user.click(screen.getByLabelText(/Use HTTPS/))
  expect(screen.queryByLabelText('Radarr root')).toBeNull()
  await user.click(screen.getByText('Test connection'))
  await user.selectOptions(await screen.findByLabelText('Radarr root'), '/movies')
  await user.selectOptions(screen.getByLabelText('TrackHound folder'), '1')
  await user.click(screen.getByText('Add folder mapping'))
  await user.selectOptions(screen.getAllByLabelText('Radarr root')[1], '/movies2')
  await user.selectOptions(screen.getAllByLabelText('TrackHound folder')[1], '2')
  await user.click(screen.getByText('Save'))
  expect(save).toHaveBeenCalledWith('radarr', expect.objectContaining({ssl:true, allow_requests:false,
    mappings:[{root:'/movies',location_id:1},{root:'/movies2',location_id:2}]}))
})

it.each(['sonarr', 'radarr'])('returns focus after dismissing a blank %s setup', async service => {
  const label = service === 'sonarr' ? 'Sonarr' : 'Radarr'
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: {configurable:true, value() { this.setAttribute('open','') }},
    close: {configurable:true, value() { this.removeAttribute('open') }},
  })
  vi.spyOn(settingsApi, 'managers').mockResolvedValue({data: [
    {service, name:label, connected:false, can_edit:true, replacement_access:false, mappings:[]}
  ]} as never)
  const test = vi.spyOn(settingsApi, 'testManager')
  const save = vi.spyOn(settingsApi, 'saveManager')
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter><Managers folders={[]} /></MemoryRouter>)
  const opener = await screen.findByRole('button', {name:'Add ' + label})
  opener.focus()
  for (const escape of [true, false]) {
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog')
    screen.getByLabelText('Hostname or IP address').focus()
    if (escape) fireEvent(dialog, new Event('cancel', {cancelable:true}))
    else await user.click(screen.getByText('Cancel'))
    await waitFor(() => expect(opener).toHaveFocus())
    expect(screen.queryByRole('dialog')).toBeNull()
  }
  expect(test).not.toHaveBeenCalled()
  expect(save).not.toHaveBeenCalled()
})

it('keeps the old anime request switch out of custom viewing rules', async () => {
  vi.spyOn(settingsApi, 'managers').mockResolvedValue({data:[
    {service:'sonarr',connected:true,available:true,replacement_access:true,
     mappings:[{include_dubs:true,automated:false,location_id:1,root:'/tv'}]},
  ]} as never)
  const preview = vi.spyOn(settingsApi, 'previewReplacements').mockResolvedValue({data:{items:[]}} as never)
  renderWithClient(<MemoryRouter><Managers folders={[]} legacy={false} /></MemoryRouter>)
  await userEvent.click(await screen.findByText(/Automatic requests · Off/))
  expect(screen.getByText(/Following a dub is for tracking only/)).toBeVisible()
  expect(screen.queryByRole('checkbox')).toBeNull()
  await userEvent.click(screen.getByText('Preview eligible files'))
  expect(preview).toHaveBeenCalledWith('sonarr', false, 0, 1)
})
