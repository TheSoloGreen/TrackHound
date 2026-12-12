import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '../api/client'
import Maintenance from '../components/Maintenance'
import { renderWithClient } from './helpers'

it('only checks live mounts on demand and hides owner controls on shared accounts', async () => {
  vi.spyOn(settingsApi, 'backups').mockResolvedValue({data: {owner: false}} as never)
  const run = vi.spyOn(settingsApi, 'diagnostics').mockResolvedValue({data: {checks: [
    {name: 'Movies', ok: false, detail: 'Check the mount path and permissions.'},
  ]}} as never)
  renderWithClient(<MemoryRouter><Maintenance /></MemoryRouter>)
  expect(run).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Run diagnostics'))
  expect(await screen.findByText('Needs attention')).toBeVisible()
  expect(screen.queryByText('Back up now')).toBeNull()
})

it('requires confirmation for shorter retention and never starts a backup when saving', async () => {
  vi.spyOn(settingsApi, 'backups').mockResolvedValue({data: {owner: true, retention: 7, interval_days: null, items: []}} as never)
  const save = vi.spyOn(settingsApi, 'saveBackups').mockResolvedValue({data: {}} as never)
  const now = vi.spyOn(settingsApi, 'backupNow')
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  renderWithClient(<MemoryRouter><Maintenance /></MemoryRouter>)
  await userEvent.click(await screen.findByText(/Schedule · Off/))
  await userEvent.selectOptions(screen.getByLabelText('Repeat'), '7')
  const keep = screen.getByLabelText('Backups to keep')
  await userEvent.clear(keep)
  await userEvent.type(keep, '3')
  await userEvent.click(screen.getByText('Save backup settings'))
  expect(confirm).toHaveBeenCalled()
  expect(save).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  await userEvent.click(screen.getByText('Save backup settings'))
  await waitFor(() => expect(save).toHaveBeenCalledWith(7, 3))
  expect(now).not.toHaveBeenCalled()
  confirm.mockRestore()
})
