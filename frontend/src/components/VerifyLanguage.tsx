import { useState } from 'react'
import { AudioPreview } from './AudioPreview'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import { refreshLibrary } from '../api/cache'
import type { AudioTrack, MediaFile } from '../types'

function LanguageDecision({ file, track }: { file: MediaFile; track: AudioTrack }) {
  const client = useQueryClient()
  const { track_index: index, verified_language: verified } = track
  const [value, setValue] = useState(verified ?? '')
  const preview = useMutation({ mutationFn: async () => (await mediaApi.previewTag(file.id, index)).data })
  const save = useMutation({
    mutationFn: (language: string | null) => mediaApi.verifyLanguage(file.id, index,
      { language, previous: verified ?? null, expected_last_scanned: file.last_scanned }),
    onSuccess: () => { preview.reset(); return refreshLibrary(client) },
  })
  const write = useMutation({
    mutationFn: async (key: string) => (await mediaApi.writeTag(file.id, index, key)).data,
    onSuccess: () => client.invalidateQueries({ queryKey: ['jobs'] }),
  })
  const busy = preview.isPending || save.isPending || write.isPending
  const error = save.error || preview.error || write.error
  const review = preview.data
  return <fieldset className="space-y-2 py-2" disabled={busy || write.isSuccess}>
    <legend>#{index} {track.title || track.codec} · Tag {track.language_raw || 'unset'} · Detected {track.measured_language || 'unknown'}</legend>
    <div className="flex flex-wrap gap-3 items-center">
      <input aria-label={'Verified language for track ' + index} className="rounded border bg-transparent p-1 w-36"
        maxLength={24} placeholder="e.g. en, ja, fr" value={value} onChange={e => { setValue(e.target.value); preview.reset() }} />
      <button disabled={!value.trim() || value.trim() === verified} onClick={() => save.mutate(value.trim())}
        className="font-medium text-orange-700 dark:text-orange-300 disabled:opacity-50">Verify in catalog</button>
      {verified && <button onClick={() => save.mutate(null)}>Clear verification</button>}
      {verified && verified === value && file.edit_capabilities?.set_default_audio && file.edit_capabilities.remove_audio_tracks &&
        !review && <button className="underline" onClick={() => preview.mutate()}>Preview MKV tag change</button>}
    </div>
    {review && !write.isSuccess && <div className="space-y-2 rounded border border-amber-500 p-3 break-words">
      <p>Change the embedded language on audio #{index} from {review.previous || 'unset'} to {review.language} in {file.filename}?</p>
      <p className="break-all">Keep the original at {review.backup}. Requires {Math.ceil(review.required_bytes / 1048576)} MiB free.</p>
      <div className="flex gap-4">
        <button className="font-semibold" onClick={() => write.mutate(review.key)}>Confirm MKV change</button>
        <button onClick={() => { preview.reset(); write.reset() }}>Cancel</button>
      </div>
    </div>}
    {error && <p role="alert">{apiError(error, 'Could not verify this language. Refresh the file and try again.')}</p>}
    {write.data && <Link to="/jobs" className="underline">View job #{write.data.id} and recovery options</Link>}
  </fieldset>
}

export default function VerifyLanguage({ file }: { file: MediaFile }) {
  const [open, setOpen] = useState(false)
  if (!file.audio_tracks.length && !file.language_reviews?.length) return null
  return <details className="file-action text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Verify spoken language</summary>
    {open && !!file.audio_tracks.length && <AudioPreview key={file.id + '/' + file.last_scanned} file={file} />}
    <p>After listening, enter the language you heard. Verification updates issues and dub availability in your catalog only.</p>
    {file.audio_tracks.map(track =>
      <LanguageDecision file={file} key={[track.id, track.verified_language, file.last_scanned].join('/')} track={track} />)}
    {!!file.language_reviews?.length && <details><summary>Verification history</summary>
      {file.language_reviews.slice().reverse().map((r, i) => <p key={i}>
        #{r.index} · {r.language_raw || 'untagged'} to {r.language} · {r.status} · {new Date(r.verified_at).toLocaleString()}
      </p>)}
    </details>}
  </details>
}
