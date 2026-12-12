import { screen } from '@testing-library/react'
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
      include_dubs:false, location_id:1, root:'/tv'}
  ] } as never)
  const preview = vi.spyOn(settingsApi, 'previewReplacements').mockResolvedValue({data: {
    confirmation: 'selected', items: [{id: 5, filename:'sample.mkv', reason:'Missing main audio (EN)', eligible:true}],
  }} as never)
  const save = vi.spyOn(settingsApi, 'setReplacements').mockResolvedValue({data:{}} as never)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  renderWithClient(<MemoryRouter><Managers folders={[]} /></MemoryRouter>)
  await userEvent.click(await screen.findByText(/Sonarr · Connected/))
  expect(screen.queryByText('Enable library requests')).toBeNull()
  await userEvent.click(screen.getByText('Preview eligible files'))
  expect(await screen.findByText('sample.mkv')).toBeVisible()
  expect(preview).toHaveBeenCalledWith('sonarr', false, 0)
  await userEvent.click(screen.getByRole('checkbox'))
  expect(screen.queryByText('Enable library requests')).toBeNull()
  await userEvent.click(screen.getByText('Preview eligible files'))
  await userEvent.click(await screen.findByText('Enable library requests'))
  expect(save).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Enable library requests'))
  expect(save).toHaveBeenCalledWith('sonarr', {enabled:true, include_dubs:true, confirmation:'selected'})
  confirm.mockRestore()
})
