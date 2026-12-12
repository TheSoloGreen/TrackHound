import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { scanApi, settingsApi } from '../api/client'
import PlexSelection from '../components/PlexSelection'
import { renderWithClient } from './helpers'

it('presents discovered resources and maps a Plex root only to enabled folders', async () => {
  vi.spyOn(settingsApi, 'plex').mockResolvedValue({data: {servers: [{id: 'a', name: 'Server A'}]}} as never)
  vi.spyOn(settingsApi, 'libraries').mockResolvedValue({data: [{key: '3', title: 'Shows', type: 'show', roots: ['/tv']}]} as never)
  vi.spyOn(scanApi, 'getLocations').mockResolvedValue({data: [
    {id: 4, enabled: true, path: '/media/tv', label: 'TV'}, {id: 7, enabled: false, path: '/disabled', label: 'Other'},
  ]} as never)
  const save = vi.spyOn(settingsApi, 'savePlex').mockResolvedValue({data: {}} as never)
  renderWithClient(<PlexSelection />)
  await userEvent.click(screen.getByText(/Server, libraries/))
  await userEvent.click(await screen.findByRole('checkbox', {name: /Shows/}))
  expect(screen.queryByText(/disabled/)).toBeNull()
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '/tv' }), '4')
  await userEvent.click(screen.getByText('Save Plex selection'))
  await waitFor(() => expect(save).toHaveBeenCalledWith({server_id: 'a', libraries: ['3'], mappings: [{root: '/tv', location_id: 4}]}, expect.anything()))
})

it('offers a direct choice for multiple servers and keeps selection explicit', async () => {
  vi.spyOn(settingsApi, 'plex').mockResolvedValue({ data: { servers: [{id: 'a', name: 'A'}, {id: 'b', name: 'B'}] } } as never)
  const libraries = vi.spyOn(settingsApi, 'libraries').mockClear()
  renderWithClient(<PlexSelection />)
  await userEvent.click(await screen.findByRole('button', { name: 'Choose a Plex server' }))
  expect(screen.getByRole('combobox', { name: 'Plex server' })).toHaveValue('')
  expect(libraries).not.toHaveBeenCalled()
})
