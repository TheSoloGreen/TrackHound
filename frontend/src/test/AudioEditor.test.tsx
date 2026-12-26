import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { jobsApi, mediaApi } from '../api/client'
import AudioEditor from '../components/AudioEditor'
import { mediaFile, renderWithClient } from './helpers'

function mount(file = mediaFile) {
  const queued = vi.fn()
  renderWithClient(<MemoryRouter><AudioEditor file={file} onQueued={queued} /></MemoryRouter>)
  return queued
}

it.each(['default', 'tag'] as const)('keeps every track for a %s-only edit even with removal suggestions', async mode => {
  const user = userEvent.setup()
  const file = {...mediaFile, audio_tracks: mediaFile.audio_tracks.map(t => mode === 'tag' && t.track_index === 2
    ? {...t, verified_language: 'es'} : t)}
  vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockImplementation(async (_, keep) => ({data: {
    file_id: 1, last_scanned: file.last_scanned, keep_track_indices: keep || [2], policy_revision: 'policy',
  }}) as never)
  const remove = vi.spyOn(mediaApi, 'removeAudioTracks').mockResolvedValue({data: {id: 10}} as never)
  const set = vi.spyOn(mediaApi, 'updateDefaultAudio').mockResolvedValue({data: {id: 10}} as never)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  vi.spyOn(jobsApi, 'get').mockResolvedValue({data:{status:'queued'}} as never)
  const queued = mount(file)
  await user.click(screen.getByText('Edit audio tracks'))
  const apply = await screen.findByText('Apply audio changes')
  expect(apply).toBeDisabled()
  for (const checkbox of screen.getAllByRole('checkbox', {name: /^Keep #/})) expect(checkbox).toBeChecked()
  await user.click(screen.getByText('Use suggested removals'))
  expect(screen.getByLabelText(/without a default/)).not.toBeChecked()
  await user.click(screen.getByText('Keep all'))
  expect(apply).toBeDisabled()
  if (mode === 'default') await user.selectOptions(screen.getByRole('combobox'), '2')
  else await user.click(screen.getByLabelText(/Write verified tag/))
  await waitFor(() => expect(apply).toBeEnabled())
  await user.click(apply)
  expect(confirm.mock.calls[0][0]).toContain('Remove: none')
  expect(set).not.toHaveBeenCalled()
  expect(remove).not.toHaveBeenCalled()
  await user.click(apply)
  await waitFor(() => expect(queued).toHaveBeenCalledWith(10))
  if (mode === 'default') {
    expect(set).toHaveBeenCalledWith(1, {track_index: 2, expected_last_scanned: file.last_scanned})
    expect(remove).not.toHaveBeenCalled()
  } else {
    expect(remove).toHaveBeenCalledWith(1, {keep_track_indices: [1,2,3], keep_backup: true,
      expected_policy_revision: 'policy', expected_last_scanned: file.last_scanned, write_languages: {2: 'es'}})
    expect(set).not.toHaveBeenCalled()
  }
})

it.each(['Linked media needs manual review.', 'The media file is unavailable.', 'File changed. Rescan before editing.'])(
  'keeps blocked inventory read-only for %s', async detail => {
    vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockRejectedValue({isAxiosError: true, response: {data: {detail}}})
    mount()
    await userEvent.click(screen.getByText('Edit audio tracks'))
    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.queryByText('Apply audio changes')).toBeNull()
    expect(screen.getByText('Inspect file information')).toBeVisible()
  })

it('renders no draft checkboxes while file checks are pending', async () => {
  vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockImplementation(() => new Promise(() => {}))
  mount()
  await userEvent.click(screen.getByText('Edit audio tracks'))
  expect(screen.getByRole('status')).toHaveTextContent('Checking')
  expect(screen.queryByRole('checkbox')).toBeNull()
  expect(screen.queryByText('Apply audio changes')).toBeNull()
})

it.each(['cancelled', 'failed', 'interrupted'])('offers a fresh review after a %s edit without automatically retrying', async status => {
  const user = userEvent.setup()
  vi.spyOn(jobsApi, 'get').mockResolvedValue({data:{id:80, status, error:'Check the backup.'}} as never)
  const preview = vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockImplementation(async (_, keep) => ({data:{
    file_id:1, last_scanned:mediaFile.last_scanned, keep_track_indices:keep || [1,2], policy_revision:'p',
  }}) as never)
  const removed = vi.spyOn(mediaApi, 'removeAudioTracks').mockReset().mockResolvedValue({data:{id:80}} as never)
  const confirm = vi.spyOn(window, 'confirm').mockReset().mockReturnValue(true)
  mount()
  await user.click(screen.getByText('Edit audio tracks'))
  await user.click(await screen.findByText('Use suggested removals'))
  await waitFor(() => expect(screen.getByText('Apply audio changes')).toBeEnabled())
  await user.click(screen.getByText('Apply audio changes'))
  expect(await screen.findByText('Check the backup.')).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('Job #80 ' + status)
  const count = preview.mock.calls.length
  await user.click(screen.getByText('Review tracks again'))
  await waitFor(() => expect(preview.mock.calls.length).toBeGreaterThan(count))
  expect(screen.getByText('Apply audio changes')).toBeDisabled()
  for (const checkbox of screen.getAllByRole('checkbox', {name: /^Keep #/})) expect(checkbox).toBeChecked()
  expect(removed).toHaveBeenCalledTimes(1)
  expect(confirm).toHaveBeenCalledTimes(1)
})

it('keeps a submitted edit locked while the job outcome is unavailable', async () => {
  const user = userEvent.setup()
  vi.spyOn(jobsApi, 'get').mockReset().mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({data:{id:121,status:'running'}} as never)
  vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockResolvedValue({data:{
    file_id:1, last_scanned:mediaFile.last_scanned, keep_track_indices:[1,2,3],
  }} as never)
  const requested = vi.spyOn(mediaApi,'updateDefaultAudio').mockReset().mockResolvedValue({data:{id:121}} as never)
  vi.spyOn(window,'confirm').mockReset().mockReturnValue(true)
  mount()
  await user.click(screen.getByText('Edit audio tracks'))
  await user.selectOptions(await screen.findByRole('combobox'), '2')
  await user.click(screen.getByText('Apply audio changes'))
  await user.click(await screen.findByText('Check job again'))
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Job #121 running'))
  expect(screen.queryByText('Review tracks again')).toBeNull()
  expect(screen.queryByText('Apply audio changes')).toBeNull()
  expect(requested).toHaveBeenCalledTimes(1)
})
