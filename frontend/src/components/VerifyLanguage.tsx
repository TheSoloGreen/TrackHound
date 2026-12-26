import { useState } from 'react'
import { LanguageInput } from './LanguageInput'
import { trackLabel, trackRole, languageCode, languageName } from '../utils/languages'
import { AudioPreview } from './AudioPreview'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import { useQueuedJob } from '../hooks/useJobs'
import { refreshLibrary } from '../api/cache'
import type { AudioTrack, MediaFile } from '../types'

function LanguageDecision({ file, track, active }: { file: MediaFile; track: AudioTrack; active: boolean }) {
  const client = useQueryClient()
  const { track_index: index, verified_language: verified } = track
  const [value, setValue] = useState(verified ?? '')
  const code = languageCode(value)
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
  const job = useQueuedJob(write.data?.id)
  const busy = preview.isPending || save.isPending || write.isPending
  const error = save.error || preview.error || write.error
  const review = preview.data
  return <fieldset aria-current={active ? 'true' : undefined}
    className={'min-w-0 rounded-lg p-2 space-y-2 ' + (active ? 'ring-2 ring-orange-500 bg-orange-500/5' : '')} disabled={busy || (write.isSuccess && !job.stopped)}>
    <legend className="font-medium">{active && 'Selected sample · '}#{index} · {trackLabel(track)} · {track.title || track.codec}</legend>
    <p className="muted">File tag {track.language_raw || 'unset'}{trackRole(track) !== 'Music only' && ' · Detected ' + languageName(track.measured_language)}
      {verified && ' · Catalog verification ' + languageName(verified)}</p>
    {trackRole(track) === 'Music only' && verified && <p className="muted">
      The track title still marks this as music. It cannot satisfy a dialogue rule or trigger an automatic replacement.
    </p>}
    <div className="flex flex-wrap gap-3 items-center">
      <LanguageInput label={'Verified language for track ' + index} value={value} onChange={v => {setValue(v); preview.reset()}} />
      <button disabled={!code || code === verified} onClick={() => code && save.mutate(code)}
        className="font-medium text-orange-700 dark:text-orange-300 disabled:opacity-50">Verify in catalog</button>
      {verified && <button onClick={() => save.mutate(null)}>Clear verification</button>}
      {verified && verified === code && file.edit_capabilities?.set_default_audio && file.edit_capabilities.remove_audio_tracks &&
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
    {write.data && <p><Link to={'/jobs?job=' + write.data.id} className="underline">View job #{write.data.id} and recovery options</Link> · {job.label}</p>}
    {job.stopped && <button className="action-link" onClick={() => {preview.reset(); write.reset()}}>Review tag again</button>}
  </fieldset>
}

export default function VerifyLanguage({ file }: { file: MediaFile }) {
  const [open, setOpen] = useState(false)
  const [sample, setSample] = useState<number>()
  if (!file.audio_tracks.length && !file.language_reviews?.length) return null
  return <details id={'listen-' + file.id} className="file-action text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Verify spoken language</summary>
    {open && !!file.audio_tracks.length && <AudioPreview key={file.id + '/' + file.last_scanned} file={file} onSample={setSample} />}
    <p>After listening, enter the language you heard. Verification updates issues and dub availability in your catalog only.</p>
    <div className="space-y-3 my-3">{file.audio_tracks.map(track => {
      const key = [track.id, track.verified_language, file.last_scanned].join('/')
      const selected = sample === track.track_index
      const decision = <LanguageDecision key={key} file={file} track={track} active={selected} />
      return trackRole(track) === 'Music only' && !track.verified_language
        ? <details key={key} className={selected ? 'text-orange-700 dark:text-orange-300' : ''}>
            <summary>{selected && 'Selected sample · '}#{track.track_index} · Music only · Correct manually</summary>{decision}
          </details> : decision
    })}</div>
    {!!file.language_reviews?.length && <details><summary>Verification history</summary>
      {file.language_reviews.slice().reverse().map((r, i) => <p key={i}>
        #{r.index} · {r.language_raw || 'untagged'} to {r.language} · {r.status} · {new Date(r.verified_at).toLocaleString()}
      </p>)}
    </details>}
  </details>
}
