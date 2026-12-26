import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import Profiles, { ProfileChoice } from '../components/Profiles'
import { profilesApi } from '../api/client'
import { renderWithClient } from './helpers'

it('saves custom profile rules and assigns a folder without media writes', async () => {
  const user = userEvent.setup()
  const profile = { id: 4, name: 'Original audio', required_audio: ['ja'], required_subtitles: ['en'],
    keep_languages: ['en', 'und'], preferred_codecs: [], show_ids: [], location_ids: [] }
  const list = vi.spyOn(profilesApi, 'list').mockResolvedValue({ data: [] } as never)
  const save = vi.spyOn(profilesApi, 'save').mockResolvedValue({ data: profile } as never)
  const assign = vi.spyOn(profilesApi, 'assign').mockResolvedValue({ data: {} } as never)
  renderWithClient(<><Profiles locations={[{ id: 7, label: 'Anime' } as never]} />
    <ProfileChoice id={20} target="title" label="Title profile" /></>)
  await user.click(screen.getByRole('button', { name: 'New profile' }))
  await user.type(screen.getByLabelText('Profile name'), 'Original audio')
  await user.type(screen.getByLabelText('Required audio'), 'Japanese{Enter}')
  await user.type(screen.getByLabelText('Dialogue subtitles'), 'en{Enter}')
  list.mockResolvedValue({ data: [profile] } as never)
  await user.click(screen.getByRole('button', { name: 'Save profile' }))
  await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
    required_audio: ['ja'], required_subtitles: ['en'],
  }), undefined))
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Anime' }), '4')
  expect(assign).toHaveBeenCalledWith('folder', 7, 4)
  await user.selectOptions(screen.getByRole('combobox', { name: 'Title profile' }), '4')
  expect(assign).toHaveBeenCalledWith('title', 20, 4)
})
