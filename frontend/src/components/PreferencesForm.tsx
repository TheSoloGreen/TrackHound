import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { settingsApi } from '../api/client'
import type { UserSettings, MediaEditCapabilities } from '../types'

const splitList = (text: string) => text.split(',').map((value) => value.trim()).filter(Boolean)

export default function PreferencesForm({ initialSettings, editCapabilities }: {
  initialSettings: UserSettings
  editCapabilities?: MediaEditCapabilities
}) {
  const queryClient = useQueryClient()
  const [settings, setSettings] = useState(initialSettings)
  const [keywords, setKeywords] = useState(initialSettings.anime_detection.anime_folder_keywords.join(', '))
  const [genres, setGenres] = useState(initialSettings.anime_detection.anime_genres.join(', '))
  const [extensions, setExtensions] = useState(initialSettings.file_extensions.join(', '))
  const revision = useRef(0)
  const inFlight = useRef(false)
  const [savedRevision, setSavedRevision] = useState(0)
  const dirty = revision.current !== savedRevision

  const editSettings = (changes: Partial<UserSettings>) => {
    revision.current++
    setSettings((previous) => ({ ...previous, ...changes }))
  }
  const save = useMutation({
    mutationFn: async (submission: { settings: UserSettings; revision: number }) => {
      await queryClient.cancelQueries({ queryKey: ['settings'] })
      return (await settingsApi.update(submission.settings)).data as UserSettings
    },
    onSuccess: (response, submission) => {
      queryClient.setQueryData(['settings'], response)
      setSavedRevision(submission.revision)
      // A response may normalize saved values, but cannot replace newer local edits.
      if (revision.current === submission.revision) {
        setSettings(response)
        setKeywords(response.anime_detection.anime_folder_keywords.join(', '))
        setGenres(response.anime_detection.anime_genres.join(', '))
        setExtensions(response.file_extensions.join(', '))
      }
      return Promise.all(['trackRemovalPlan', 'audioEvaluation', 'jobs'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
    onSettled: () => { inFlight.current = false },
  })
  const handleSave = (event: React.FormEvent) => {
    event.preventDefault()
    // Also guard same-tick submissions before React has disabled the button.
    if (inFlight.current || !dirty) return
    inFlight.current = true
    save.mutate({ revision: revision.current, settings: {
      ...settings,
      anime_detection: { ...settings.anime_detection, anime_folder_keywords: splitList(keywords), anime_genres: splitList(genres) },
      file_extensions: splitList(extensions),
    } })
  }
  const errorDetail = isAxiosError(save.error)
    ? (save.error.response?.data?.errors?.join(' ') || save.error.response?.data?.detail)
    : null

  return (
    <form onSubmit={handleSave} className="space-y-4" aria-label="Preferences">
      {!initialSettings.viewing_rules && <section className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-6">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">
          Audio Preferences
        </h2>

        <div className="space-y-4">
          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.audio_preferences.require_english_non_anime ?? true}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  audio_preferences: {
                    ...settings.audio_preferences,
                    require_english_non_anime: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Require English audio for non-anime
              </span>

            </div>
          </label>

          <div className="flex items-center gap-4 justify-between border-t border-gray-200 dark:border-gray-700 pt-4">
            <div>
              <h3 className="font-semibold">Anime</h3>
              <p className="text-sm text-gray-500 dark:text-gray-400">Watch in Japanese with English subtitles. Keep English dubs optional and track them on the dashboard.</p>
            </div>
            <button type="button" className="shrink-0 text-sm font-semibold text-orange-600 dark:text-orange-400"
              disabled={!settings} onClick={() => settings && editSettings({ audio_preferences: {
                ...settings.audio_preferences, require_japanese_anime: true, require_dual_audio_anime: false,
                require_english_subtitles_anime: true,
                audio_track_keep_languages: [...new Set([...(settings.audio_preferences.audio_track_keep_languages ?? ['und']), 'en'])],
              } })}>Use Sub first</button>
          </div>
          <label className="flex items-center gap-3">
            <input type="checkbox" className="w-4 h-4 accent-orange-500"
              checked={settings?.audio_preferences.require_english_subtitles_anime ?? false}
              onChange={e => settings && editSettings({ audio_preferences: {
                ...settings.audio_preferences, require_english_subtitles_anime: e.target.checked,
              } })} />
            <span className="font-medium">Require English subtitles for anime</span>
          </label>
          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.audio_preferences.require_japanese_anime ?? true}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  audio_preferences: {
                    ...settings.audio_preferences,
                    require_japanese_anime: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Require Japanese audio for anime
              </span>

            </div>
          </label>

          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.audio_preferences.require_dual_audio_anime ?? true}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  audio_preferences: {
                    ...settings.audio_preferences,
                    require_dual_audio_anime: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Require dual audio for anime
              </span>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                Flag anime files without both English and Japanese audio
              </p>
            </div>
          </label>

          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.audio_preferences.check_default_track ?? true}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  audio_preferences: {
                    ...settings.audio_preferences,
                    check_default_track: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Check default audio track
              </span>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                Flag missing or multiple defaults, commentary defaults, and the wrong preferred language.
              </p>
            </div>
          </label>


          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.audio_preferences.auto_fix_english_default_non_anime ?? false}
              disabled={!editCapabilities?.set_default_audio && !settings.audio_preferences.auto_fix_english_default_non_anime}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  audio_preferences: {
                    ...settings.audio_preferences,
                    auto_fix_english_default_non_anime: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Auto-fix default to English (non-anime)
              </span>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                {editCapabilities?.default_audio_reason || 'Automatically set English as default during scans for writable non-anime MKV files.'}
              </p>
            </div>
          </label>

          <div className="rounded-lg border border-gray-200 dark:border-gray-700 p-4 space-y-3">
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Default audio tracks to keep when removing tracks
              </span>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                Removal suggestions also preserve the languages required by this title's audio rules. Unknown language tracks stay selected for review when UND is enabled.
              </p>
            </div>
            <div className="flex flex-wrap gap-4">
              {[
                { value: 'en', label: 'English' },
                { value: 'und', label: 'Undefined / UND' },
                { value: 'ja', label: 'Japanese' },
              ].map((option) => {
                const keepLanguages = settings?.audio_preferences.audio_track_keep_languages ?? ['en', 'und']
                const checked = keepLanguages.includes(option.value)
                return (
                  <label key={option.value} className="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        if (!settings) return
                        const current = new Set(settings.audio_preferences.audio_track_keep_languages ?? ['en', 'und'])
                        if (e.target.checked) {
                          current.add(option.value)
                        } else {
                          current.delete(option.value)
                        }
                        editSettings({
                          audio_preferences: {
                            ...settings.audio_preferences,
                            audio_track_keep_languages: [...current],
                          },
                        })
                      }}
                      className="w-4 h-4 text-orange-500 rounded"
                    />
                    {option.label}
                  </label>
                )
              })}
            </div>
          </div>
        </div>
      </section>}

      {/* Anime Detection */}
      <section className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-6">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">
          Anime Detection
        </h2>

        <div className="space-y-4">
          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={settings?.anime_detection.use_plex_genres ?? true}
              onChange={(e) => {
                if (!settings) return
                editSettings({
                  anime_detection: {
                    ...settings.anime_detection,
                    use_plex_genres: e.target.checked,
                  },
                })
              }}
              className="w-4 h-4 text-orange-500 rounded"
            />
            <div>
              <span className="font-medium text-gray-900 dark:text-white">
                Use Plex genres
              </span>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                Match only the Plex genre labels listed below. Animation alone does not mean anime.
              </p>
            </div>
          </label>

          <div>
            <label htmlFor="anime-genres" className="block font-medium text-gray-900 dark:text-white mb-2">
              Plex genres indicating anime
            </label>
            <p id="anime-genres-help" className="text-sm text-gray-500 dark:text-gray-400 mb-2">
              Exact genre labels, separated by commas. Defaults are Anime and アニメ. Leave blank to disable genre detection.
            </p>
            <input
              type="text"
              id="anime-genres"
              aria-describedby="anime-genres-help"
              value={genres}
              onChange={(e) => { revision.current++; setGenres(e.target.value) }}
              placeholder="Anime, アニメ"
              className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
            />
          </div>

          <div>
            <label htmlFor="anime-keywords" className="block font-medium text-gray-900 dark:text-white mb-2">
              Anime folder keywords
            </label>
            <p className="text-sm text-gray-500 dark:text-gray-400 mb-2">
              Match whole terms in folder names, including terms separated by spaces, hyphens, or underscores. Leave blank to disable folder detection.
            </p>
            <input
              type="text"
              id="anime-keywords"
              value={keywords}
              onChange={(e) => { revision.current++; setKeywords(e.target.value) }}
              placeholder="anime"
              className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
            />
          </div>
        </div>
      </section>

      {/* File Extensions */}
      <section className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-6">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">
          File Extensions
        </h2>

        <div>
          <p className="text-sm text-gray-500 dark:text-gray-400 mb-2">
            File extensions to scan (comma-separated)
          </p>
          <input
            type="text"
            id="file-extensions"
            aria-label="File extensions"
            value={extensions}
            onChange={(e) => { revision.current++; setExtensions(e.target.value) }}
            placeholder=".mkv, .mp4, .avi"
            className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
          />
        </div>
      </section>
      <div className="panel p-4 sticky bottom-20 md:bottom-3 shadow-lg flex flex-wrap items-center gap-3">
        <button type="submit" disabled={!dirty || save.isPending}
          className="px-4 py-2 bg-orange-500 hover:bg-orange-600 disabled:opacity-50 text-white rounded-lg">
          {save.isPending ? 'Saving…' : 'Save preferences'}
        </button>
        <p role="status" className="text-sm text-gray-600 dark:text-gray-400">
          {save.isPending ? 'Saving preferences…' : dirty ? 'Unsaved changes' : save.isSuccess ? 'Preferences saved' : 'No unsaved changes'}
        </p>
        <p className="text-sm text-gray-600 dark:text-gray-400">{!initialSettings.viewing_rules && 'Audio rules update saved results. '}Detection and file types apply on the next scan.</p>
      </div>
      {save.isError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">
        Could not save preferences. {typeof errorDetail === 'string' ? errorDetail : 'Please try again.'} Your edits have been kept.
      </p>}
    </form>
  )
}
