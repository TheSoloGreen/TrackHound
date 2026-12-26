import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { jobsApi, mediaApi } from '../api/client'
import JobsPage from '../pages/JobsPage'
import FilesPage from '../pages/FilesPage'
import { makeClient, mediaFile, renderWithClient } from './helpers'
import type { Job } from '../types'

const job: Job = { id: 11, kind: 'rescan_file', status: 'queued', progress: {}, result: {}, error: null,
  cancel_requested: false, created_at: '2026-10-15T18:00:00', started_at: null, finished_at: null, target_file_id: 1 }

it('shows saved outcomes, review links and recovery paths without exposing raw payloads', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [
    { ...job, status: 'interrupted', finished_at: '2026-10-15T18:02:00', error: 'The application stopped. This edit was not retried.' },
    { ...job, id: 12, kind: 'remove_audio', status: 'completed', result: { backup_path: '/media/movie.mkv.bak' } },
  ], total: 2 } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  expect(await screen.findByRole('alert')).toHaveTextContent('not retried')
  expect(screen.getByText('Original backup: /media/movie.mkv.bak')).toBeVisible()
  expect(screen.getAllByRole('link', { name: 'Review file #1' })[0]).toHaveAttribute('href', '/files?file_id=1&expanded=1')
  expect(screen.queryByRole('button', { name: /Cancel job/ })).not.toBeInTheDocument()
})

it('cancels queued work but disables mid-write cancellation and shows failures', async () => {
  const client = makeClient()
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [job,
    { ...job, id: 12, kind: 'remove_audio', status: 'running' },
  ], total: 2 } } as never)
  const cancel = vi.spyOn(jobsApi, 'cancel').mockRejectedValue({ isAxiosError: true, response: { data: { detail: 'This job already finished.' } } })
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>, client)
  const button = await screen.findByRole('button', { name: 'Cancel job #11' })
  expect(screen.queryByRole('button', { name: 'Cancel job #12' })).not.toBeInTheDocument()
  expect(screen.getByText(/Cancellation is disabled/)).toBeVisible()
  await userEvent.click(button)
  expect(cancel).toHaveBeenCalledWith(11, expect.anything())
  expect(await screen.findByRole('alert')).toHaveTextContent('This job already finished.')
})

it('refreshes every library view when a background job finishes', async () => {
  const client = makeClient()
  const keys = [['stats'], ['files'], ['show', '1'], ['season', '1', 1], ['scanLocations']]
  keys.forEach((key) => client.setQueryData(key, { before: true }))
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [{ ...job, status: 'completed', finished_at: '2026-10-15T18:02:00' }], total: 1 } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>, client)
  await screen.findByText(/#11 · File rescan · completed/)
  await waitFor(() => keys.forEach((key) => expect(client.getQueryState(key)?.isInvalidated).toBe(true)))
})

it('refreshes on completion even when active jobs fill the first page', async () => {
  const client = makeClient()
  client.setQueryData(['stats'], { before: true })
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [job], total: 101, latest_finished_at: '2026-10-15T18:02:00' } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>, client)
  await screen.findByRole('button', { name: 'Cancel job #11' })
  await waitFor(() => expect(client.getQueryState(['stats'])?.isInvalidated).toBe(true))
})

it('acknowledges a queued file action and links to durable progress instead of claiming completion', async () => {
  vi.spyOn(mediaApi, 'getFiles').mockResolvedValue({ data: { items: [mediaFile], total: 1, pages: 1 } } as never)
  vi.spyOn(mediaApi, 'getAudioTrackRemovalPlan').mockResolvedValue({ data: { file_id: 1, last_scanned: mediaFile.last_scanned, keep_track_indices: [1, 2, 3] } } as never)
  vi.spyOn(mediaApi, 'rescanFile').mockResolvedValue({ data: job } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?expanded=1']}><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByRole('button', { name: /Rescan File/i }))
  expect(await screen.findByText(/Job #11 queued/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'View progress and results in Jobs' })).toHaveAttribute('href', '/jobs')
})


it('distinguishes a planned backup from a confirmed recovery copy', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [], total: 0 } } as never)
  vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
    id: 3, job: 13, stage: 'review', path: '/media/movie.mkv', kind: 'remove_audio',
    flags: [true, false], backup: '/media/movie.mkv.bak', verified_output: false, created_at: job.created_at,
  }] } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  await userEvent.click(screen.getByText(/Edit history and backup recovery/))
  expect(await screen.findByText(/Planned backup path.*unconfirmed.*movie.mkv.bak/)).toBeVisible()
  expect(screen.queryByText('Review backup')).toBeNull()
})

it('shows which rescan verified an earlier failed edit without starting backup cleanup', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [], total: 0 } } as never)
  vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
    id: 16, job: 44, stage: 'completed', path: '/media/movie.mkv', kind: 'remove_audio',
    flags: [true, false], backup: '/media/movie.mkv.bak', verified_output: true, reverified_by: 49,
    created_at: job.created_at,
  }] } } as never)
  const review = vi.spyOn(jobsApi, 'review')
  const remove = vi.spyOn(jobsApi, 'deleteBackup')
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  await userEvent.click(screen.getByText(/Edit history and backup recovery/))
  expect(await screen.findByText(/Rescan #49 verified the edited tracks and both file checksums/)).toBeVisible()
  expect(screen.getByText('Review backup')).toBeVisible()
  expect(screen.queryByText('Delete backup')).toBeNull()
  expect(review).not.toHaveBeenCalled()
  expect(remove).not.toHaveBeenCalled()
})

it('only queues backup deletion with the separate deletion key after explicit confirmation', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [], total: 0 } } as never)
  vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
    id: 3, job: 1, stage: 'completed', path: '/media/movie.mkv', kind: 'remove_audio',
    flags: [true], backup: '/media/movie.mkv.bak', verified_output: true, created_at: job.created_at,
  }] } } as never)
  vi.spyOn(jobsApi, 'review').mockResolvedValue({ data: { key: 'restore', delete_key: 'delete', size: 42, missing: false } } as never)
  vi.spyOn(jobsApi, 'get').mockResolvedValue({ data: { ...job, id: 18, status: 'cancelled' } } as never)
  const remove = vi.spyOn(jobsApi, 'deleteBackup').mockResolvedValue({ data: { id: 18 } } as never)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  await userEvent.click(screen.getByText(/Edit history and backup recovery/))
  await userEvent.click(await screen.findByText('Review backup'))
  await userEvent.click(await screen.findByText('Delete backup'))
  expect(confirm.mock.calls[0][0]).toContain('/media/movie.mkv.bak')
  expect(remove).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Delete backup'))
  expect(await screen.findByText(/Backup deletion cancelled/)).toBeVisible()
  expect(screen.getByText('Review backup')).toBeVisible()
  expect(remove).toHaveBeenCalledWith(3, 'delete')
})

it.each(['Backup is missing.', 'Backup changed or is unsafe.', 'Permission denied for backup.'])(
  'shows the specific backup review failure and offers no destructive action for %s', async detail => {
    vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [], total: 0 } } as never)
    vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
      id: 3, job: 1, stage: 'completed', path: '/media/movie.mkv', kind: 'remove_audio',
      flags: [true], backup: '/media/movie.mkv.bak', verified_output: true, created_at: job.created_at,
    }] } } as never)
    vi.spyOn(jobsApi, 'review').mockRejectedValue({ isAxiosError: true, response: { data: { detail } } })
    renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
    await userEvent.click(screen.getByText(/Edit history and backup recovery/))
    await userEvent.click(await screen.findByText('Review backup'))
    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.queryByText('Delete backup')).toBeNull()
    expect(screen.queryByText('Confirm restore')).toBeNull()
  })

it('shows verified late timestamps and refreshes rejected deletions without keeping stale confirmations', async () => {
  const rejected = { ...job, kind: 'delete_backup', status: 'failed', result: { rejected: true },
    error: 'Backup deletion rejected for edit #3. Backup is missing.' }
  vi.spyOn(jobsApi, 'list').mockResolvedValueOnce({ data: { items: [], total: 0 } } as never)
    .mockResolvedValue({ data: { items: [rejected], total: 1 } } as never)
  vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
    id: 3, job: 1, stage: 'completed', path: '/media/movie.mkv', kind: 'remove_audio',
    flags: [true], backup: '/media/movie.mkv.bak', verified_output: true, created_at: job.created_at,
  }] } } as never)
  vi.spyOn(jobsApi, 'review').mockResolvedValue({ data: { key: 'restore', delete_key: 'delete', size: 42,
    missing: false, timestamp_verified: true } } as never)
  vi.spyOn(jobsApi, 'deleteBackup').mockRejectedValue({ isAxiosError: true,
    response: { data: { detail: 'Deletion rejected (job #11). Backup is missing.' } } })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  await userEvent.click(screen.getByText(/Edit history and backup recovery/))
  await userEvent.click(await screen.findByText('Review backup'))
  expect(await screen.findByText(/SHA-256 checksum matches/)).toBeVisible()
  await userEvent.click(screen.getByText('Delete backup'))
  expect(await screen.findByText(/Deletion rejected \(job #11\)/)).toBeVisible()
  expect(await screen.findByText('#11 · Backup deletion · rejected')).toBeVisible()
  expect(screen.queryByText('Delete backup')).toBeNull()
  expect(screen.queryByText('Confirm restore')).toBeNull()
  await userEvent.click(screen.getByText('Review backup'))
  expect(await screen.findByText('Delete backup')).toBeVisible()
  expect(screen.queryByText(/Deletion rejected \(job #11\)/)).toBeNull()
})

it('requires a separate review and confirmation before queuing a restore', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [], total: 0 } } as never)
  vi.spyOn(jobsApi, 'history').mockResolvedValue({ data: { items: [{
    id: 3, job: 1, stage: 'interrupted', path: '/media/movie.mkv', kind: 'remove_audio',
    flags: [true, false], backup: '/media/movie.mkv.bak', verified_output: true, created_at: job.created_at,
  }] } } as never)
  vi.spyOn(jobsApi, 'review').mockResolvedValue({ data: { key: 'reviewed', size: 42, missing: false } } as never)
  const restore = vi.spyOn(jobsApi, 'restore').mockResolvedValue({ data: { id: 15 } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  await userEvent.click(screen.getByText(/Edit history and backup recovery/))
  await userEvent.click(await screen.findByText('Review backup'))
  expect(await screen.findByText(/before-restore-3/)).toBeVisible()
  expect(restore).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Confirm restore'))
  expect(await screen.findByText(/Restore queued as job #15/)).toBeVisible()
  expect(restore).toHaveBeenCalledWith(3, 'reviewed')
})

it('loads owned scan details on demand and links newly available dubs to Files', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [
    { ...job, kind: 'scan', status: 'completed', finished_at: '2026-10-15T18:02:00', target_file_id: null },
  ], total: 1 } } as never)
  const changes = vi.spyOn(jobsApi, 'changes').mockResolvedValue({ data: { retention: 20, items: [
    {path: 'movie.mkv', file_id: 42, state: 'changed', english_added: true, resolved: ['MISSING_ENGLISH'], new_issues: []},
  ] } } as never)
  renderWithClient(<MemoryRouter><JobsPage /></MemoryRouter>)
  const summary = await screen.findByText('Scan history')
  expect(changes).not.toHaveBeenCalled()
  await userEvent.click(summary)
  expect(await screen.findByRole('link', {name: 'movie.mkv'})).toHaveAttribute('href', '/files?file_id=42&expanded=42')
  await userEvent.selectOptions(screen.getByRole('combobox', {name: 'Scan results for job 11'}), 'english')
  await waitFor(() => expect(changes).toHaveBeenCalledWith(11, 'english', 0))
})
