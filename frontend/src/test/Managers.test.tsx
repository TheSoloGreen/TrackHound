import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '../api/client'
import { ManagedTitle } from '../components/Managers'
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
