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
  vi.spyOn(jobsApi, 'get').mockResolvedValue({data:job} as never)
  vi.spyOn(mediaApi, 'rescanFile').mockResolvedValue({ data: job } as never)
  renderWithClient(<MemoryRouter initialEntries={['/files?expanded=1']}><FilesPage /></MemoryRouter>)
  await userEvent.click(await screen.findByRole('button', { name: /Rescan File/i }))
  expect(await screen.findByText(/Job #11 queued/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'View progress and results in Jobs' })).toHaveAttribute('href', '/jobs?job=11')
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
  await userEvent.click(await screen.findByText('Restore original'))
  expect(screen.queryByText('Delete backup')).toBeNull()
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

it('opens an older filtered job, links to its edit and resets to the newest jobs', async () => {
  const list = vi.spyOn(jobsApi,'list').mockResolvedValue({data:{items:[
    {...job, id:77, kind:'remove_audio',status:'running',stage:'refreshing',target_name:'Movie A.mkv',edit_ids:[9]},
  ],total:70}} as never)
  const user = userEvent.setup()
  renderWithClient(<MemoryRouter initialEntries={['/jobs?offset=50&search=Movie&attention=1']}><JobsPage /></MemoryRouter>)
  expect(await screen.findByText('Movie A.mkv')).toBeVisible()
  expect(list).toHaveBeenCalledWith(50,'Movie',true,undefined)
  expect(screen.getByText(/Checking installed tracks.*elapsed/)).toBeVisible()
  expect(screen.queryByRole('button',{name:'Cancel job #77'})).toBeNull()
  expect(screen.getByRole('link',{name:'Edit history and backups for job 77'})).toHaveAttribute('href','/jobs?edit=9')
  await user.click(screen.getByText('Show latest jobs'))
  await waitFor(() => expect(list).toHaveBeenLastCalledWith(0,undefined,undefined,undefined))
  expect(screen.getByLabelText('Find jobs')).toHaveValue('')
  expect(screen.getByText('Needs attention')).toHaveAttribute('aria-pressed','false')
})

it('keeps an edit, later verification and failed cleanup distinct after reload', async () => {
  const user = userEvent.setup()
  vi.spyOn(jobsApi, 'list').mockResolvedValue({data:{items:[],total:0}} as never)
  const history = vi.spyOn(jobsApi,'history').mockResolvedValue({data:{items:[{
    id:5, job:7, path:'/media/Cinema.mkv', file_id:2, backup:'/media/Cinema.mkv.bak', verified_output:true,
    kind:'remove_audio', stage:'completed', created_at:job.created_at, flags:[true,false], reverified_by:8,
    verified_tracks:[{index:0,language:'es',is_default:true}],
    jobs:[{id:7,status:'failed',kind:'remove_audio'}, {id:8,status:'completed',kind:'rescan_file'},
      {id:9,status:'failed',kind:'delete_backup',error:'Protected move failed. Preserve the backup.'}],
  }]}} as never)
  const check = vi.spyOn(jobsApi,'availability').mockResolvedValue({data:{
    source:'unavailable',backup:'not_found',checked_at:job.created_at}} as never)
  vi.spyOn(jobsApi,'review').mockResolvedValue({data:{key:'restore',delete_key:'separate',size:10}} as never)
  const cleanup = vi.spyOn(jobsApi,'deleteBackup')
  const restore = vi.spyOn(jobsApi,'restore')
  const page = <MemoryRouter initialEntries={['/jobs?edit=5']}><JobsPage /></MemoryRouter>
  const view = renderWithClient(page)
  expect(await screen.findByText('Protected move failed. Preserve the backup.')).toBeVisible()
  expect(history).toHaveBeenCalledWith(0,undefined,5,undefined)
  expect(screen.getByText('Job #7')).toHaveAttribute('href','/jobs?job=7')
  expect(screen.getByText('Job #9')).toHaveAttribute('href','/jobs?job=9')
  expect(screen.getByText(/Verified at that scan.*Spanish/)).toBeVisible()
  expect(check).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button',{name:/Check file locations for Cinema.mkv/}))
  expect(await screen.findByText(/Edited path · Mount unavailable/)).toBeVisible()
  expect(screen.getByText(/Backup · Not found/)).toBeVisible()
  await user.click(screen.getByText('Review backup'))
  await user.click(await screen.findByText('Close review'))
  expect(cleanup).not.toHaveBeenCalled()
  expect(restore).not.toHaveBeenCalled()
  view.unmount()
  renderWithClient(page)
  expect(await screen.findByText('Current file and backup availability unchecked.')).toBeVisible()
  expect(screen.queryByText('Delete backup')).toBeNull()
})

it('shows a warning-only scan snapshot separately from a later resolution', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({ data: { items: [
    { ...job, kind: 'scan', status: 'completed_with_warnings', finished_at:job.created_at,target_file_id:null,
      result:{changes:{new_issues:2,failed:0,succeeded:3,skipped:7}}, progress:{warning_count:1,warnings:['Plex match ambiguous']},warning_files:{0:1} },
  ], total:1 }} as never)
  const changes = vi.spyOn(jobsApi,'changes').mockResolvedValue({data:{items:[{
    path:'Episode.mkv', file_id:1, state:'changed', english_added:false, resolved:[], new_issues:['MISSING_AUDIO_ES'],currently_flagged:false,
  }],retention:20}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/jobs?job=11&scan=11&filter=new']}><JobsPage /></MemoryRouter>)
  expect(await screen.findByText('Now clear in the catalog')).toBeVisible()
  expect(screen.getByText('New · Missing Spanish audio')).toBeVisible()
  expect(changes).toHaveBeenCalledWith(11,'new',0)
  expect(screen.getByText(/Library scan · completed with warnings/)).toBeVisible()
  expect(screen.getByText('3 checked · 7 skipped · 0 failed · 1 warning')).toBeVisible()
  await userEvent.click(screen.getByText('Warnings (1 shown)'))
  expect(screen.getByText('Review file #1')).toHaveAttribute('href','/files?file_id=1&expanded=1')
  expect(screen.getByText('Account and Plex')).toHaveAttribute('href','/account')
})

it('preserves history without offering recovery actions when the catalog entry is gone', async () => {
  vi.spyOn(jobsApi,'list').mockResolvedValue({data:{items:[],total:0}} as never)
  vi.spyOn(jobsApi,'history').mockResolvedValue({data:{items:[{
    id:42,job:7,path:'/media/Lost.mkv',file_id:null,backup:'/media/Lost.mkv.bak',verified_output:true,
    kind:'remove_audio',stage:'completed',created_at:job.created_at,flags:[true,false],
  }]}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/jobs?edit=42']}><JobsPage /></MemoryRouter>)
  expect(await screen.findByText(/no longer in the catalog/)).toBeVisible()
  expect(screen.queryByText('Review backup')).toBeNull()
  expect(screen.queryByText('Restore original')).toBeNull()
  expect(screen.queryByText('Check file locations')).toBeNull()
})

it('preserves a failed verification warning on an archived, completed file rescan', async () => {
  vi.spyOn(jobsApi, 'list').mockResolvedValue({data:{items:[],total:0}} as never)
  const warning = 'Catalog refreshed. The previous edit could not be verified. Keep any backup for manual review.'
  vi.spyOn(jobsApi, 'history').mockResolvedValue({data:{items:[{
    id:91, job:89, path:'/media/test.mkv', file_id:1, kind:'remove_audio', stage:'review',
    created_at:job.created_at, flags:[], jobs:[{id:92, status:'completed', kind:'rescan_file',
      archived:true, message:warning}],
  }]}} as never)
  renderWithClient(<MemoryRouter initialEntries={['/jobs?edit=91']}><JobsPage /></MemoryRouter>)
  expect(await screen.findByText(warning)).toBeVisible()
  expect(screen.getByText(/Job #92 · File rescan · completed/)).toBeVisible()
  expect(screen.queryByText(/Verify by rescan|verified the edited tracks/)).toBeNull()
})
