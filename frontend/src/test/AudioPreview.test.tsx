import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { AudioPreview, AudioPreviewSetting } from '../components/AudioPreview'
import VerifyLanguage from '../components/VerifyLanguage'
import { deferred, mediaFile, renderWithClient } from './helpers'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

function setup(duration_ms: number | null = 3000000, file = mediaFile) {
  vi.spyOn(api, 'get').mockResolvedValue({ data: { enabled: true, can_manage: true } })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: new Blob(['clip']) })
  const play = vi.fn().mockResolvedValue(undefined)
  const pause = vi.fn()
  vi.stubGlobal('Audio', class { play = play; pause = pause; removeAttribute = vi.fn() })
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:test')
    static revokeObjectURL = vi.fn()
  })
  const user = userEvent.setup()
  const view = renderWithClient(<VerifyLanguage file={{ ...file, duration_ms }} />)
  fireEvent.click(screen.getByText('Verify spoken language'))
  return { post, play, pause, user, view }
}

it('restarts the same scene on track changes and drops clips on seek and close', async () => {
  const { user, post, play, pause } = setup()
  await user.click(await screen.findByRole('button', { name: 'Play' }))
  const tracks = screen.getByLabelText('Sample audio track')
  await user.selectOptions(tracks, '2')
  await user.selectOptions(tracks, '1')
  expect(play).toHaveBeenCalledTimes(3)
  expect(post.mock.calls.map(([url, data]) => [url, (data as { start: number }).start])).toEqual([
    ['/api/media/files/1/tracks/1/sample', 750], ['/api/media/files/1/tracks/2/sample', 750],
  ])
  fireEvent.change(screen.getByRole('slider'), { target: { value: '120' } })
  await waitFor(() => expect(post).toHaveBeenCalledTimes(3))
  expect(post.mock.calls[2][1]).toMatchObject({ start: 120 })
  await user.click(screen.getByText('Another sample'))
  expect(post).toHaveBeenCalledTimes(4)
  await user.click(screen.getByText('Verify spoken language'))
  await waitFor(() => expect(screen.queryByRole('slider')).toBeNull())
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(5)
  expect(pause).toHaveBeenCalledTimes(5)
})

it.each([403, 404, 409])('discards cached tracks after a %i response', async status => {
  const { user, post } = setup()
  await user.click(await screen.findByText('Play'))
  const tracks = screen.getByLabelText('Sample audio track')
  post.mockRejectedValueOnce({ response: { status } })
  await user.selectOptions(tracks, '2')
  await screen.findByRole('alert')
  await user.selectOptions(tracks, '1')
  expect(post).toHaveBeenCalledTimes(3)
})

it('ignores a late response and aborts pending playback when disabled', async () => {
  const { user, post, play, view } = setup()
  const slow = deferred<never>()
  post.mockReturnValueOnce(slow.promise)
  await user.click(await screen.findByText('Play'))
  await user.selectOptions(screen.getByLabelText('Sample audio track'), '2')
  expect(post.mock.calls[0][2]?.signal?.aborted).toBe(true)
  slow.resolve({ data: new Blob() } as never)
  view.client.setQueryData(['audio-previews'], { enabled: false })
  await waitFor(() => expect(screen.queryByRole('slider')).toBeNull())
  expect(post.mock.calls[1][2]?.signal?.aborted).toBe(true)
  expect(play).toHaveBeenCalledTimes(1)
})

it('warns about shared access and hides the player until enabled', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: { enabled: false, can_manage: true } })
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { enabled: true, can_manage: true } })
  renderWithClient(<><AudioPreviewSetting shared /><AudioPreview file={mediaFile} /></>)
  expect(screen.getByText(/anyone who can reach/)).toBeVisible()
  const toggle = await screen.findByRole('checkbox')
  expect(screen.queryByRole('slider')).toBeNull()
  await userEvent.click(toggle)
  expect(put).toHaveBeenCalledWith('/api/settings/audio-previews', { enabled: true })
  expect(await screen.findByRole('slider')).toBeVisible()
})

it('keeps manual verification available on failure and retries the same scene', async () => {
  const { post, user } = setup()
  post.mockRejectedValueOnce({ response: { status: 504 } })
  await user.click(await screen.findByText('Play'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Unable to play')
  expect(screen.getByLabelText('Verified language for track 1')).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Pause')).toBeVisible()
  expect(post.mock.calls[1][1]).toEqual(post.mock.calls[0][1])
})

it.each([null, 5000])('starts at the beginning for duration %s', async duration => {
  const { user, post } = setup(duration)
  await user.click(await screen.findByText('Play'))
  expect(post.mock.calls[0][1]).toMatchObject({ start: 0 })
  expect(screen.queryByText('Another sample')).toBeNull()
  if (!duration) expect(screen.getByRole('slider')).toBeDisabled()
})

it('keeps zxx available for manual review while starting on dialogue and highlighting the selected scene', async () => {
  const {user, post} = setup(100000, {...mediaFile, audio_tracks:[
    {...mediaFile.audio_tracks[0], language_raw:'zxx', language:null, role:'music'},
    mediaFile.audio_tracks[1],
    {...mediaFile.audio_tracks[2], title:'Director commentary',role:'commentary'},
  ]})
  const selector = await screen.findByLabelText('Sample audio track')
  expect(selector).toHaveValue('2')
  expect(screen.getByText(/#1 · Music only · Correct manually/)).toBeVisible()
  expect(screen.getByLabelText('Verified language for track 1')).not.toBeVisible()
  await user.selectOptions(selector,'1')
  expect(await screen.findByText('Selected sample · #1 · Music only · Correct manually')).toBeVisible()
  await user.click(screen.getByText(/Correct manually/))
  expect(screen.getByLabelText('Verified language for track 1')).toBeVisible()
  await user.selectOptions(selector,'3')
  await waitFor(() => expect(screen.getByLabelText('Verified language for track 3').closest('fieldset')).toHaveAttribute('aria-current','true'))
  expect(screen.getByLabelText('Verified language for track 2').closest('fieldset')).not.toHaveAttribute('aria-current')
  expect(post.mock.calls.map(([url, data]) => [url, (data as {start:number}).start])).toEqual([
    ['/api/media/files/1/tracks/1/sample', 25], ['/api/media/files/1/tracks/3/sample', 25],
  ])
})

it('shows a catalog-corrected zxx tag as dialogue in the selector and verification row', async () => {
  setup(100000, {...mediaFile, audio_tracks:[
    {...mediaFile.audio_tracks[0], language_raw:'zxx', language:'en', verified_language:'en', role:'main'},
    mediaFile.audio_tracks[1],
  ]})
  expect(await screen.findByLabelText('Sample audio track')).toHaveValue('1')
  expect(screen.getByLabelText('Verified language for track 1')).toBeVisible()
  expect(screen.getByText(/Catalog verification English/)).toBeVisible()
  expect(screen.queryByText(/Music only/)).toBeNull()
})
