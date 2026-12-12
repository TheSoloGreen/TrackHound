import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '../api/client'
import Schedules from '../components/Schedules'
import { renderWithClient } from './helpers'

it('defaults new schedules to incremental and only presents configured destinations', async () => {
  vi.spyOn(settingsApi, 'schedules').mockResolvedValue({data: {schedules: [], available: ['ntfy'], channel: 'off', alerts: []}} as never)
  const save = vi.spyOn(settingsApi, 'schedule').mockResolvedValue({data: {}} as never)
  const notify = vi.spyOn(settingsApi, 'notifications')
  renderWithClient(<Schedules folders={[{id: 3, label: 'Films', enabled: true} as never]} />)
  const interval = await screen.findByRole('combobox', {name: 'Schedule for Films'})
  expect(interval).toHaveValue('0')
  expect(screen.queryByText('Webhook')).not.toBeInTheDocument()
  await userEvent.selectOptions(interval, '24')
  expect(screen.getByLabelText('Incremental')).toBeChecked()
  await userEvent.click(screen.getByText('Save schedule'))
  await waitFor(() => expect(save).toHaveBeenCalledWith(3, 24, true))
  expect(notify).not.toHaveBeenCalled()
})
