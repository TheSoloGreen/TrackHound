import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import { refreshLibrary } from '../api/cache'
import type { AudioTrack, AudioTrackRemovalPlan, MediaFile } from '../types'
import { languageMessage, languageName, trackLabel, trackRole } from '../utils/languages'
import { useQueuedJob } from '../hooks/useJobs'
import { Reduction } from './StorageReview'

function describe(t: AudioTrack) {
  return '#' + t.track_index + ' ' + trackLabel(t)
}
function instructions(reason: string) {
  if (/linked/i.test(reason)) return 'Check for hard links or symbolic links. Only an independent file can be edited.'
  if (/changed|out of date|rescan/i.test(reason)) return 'Rescan the file and review its tracks again.'
  if (/only.*mkv/i.test(reason)) return 'Use a Matroska file for audio editing. You can still review the catalog.'
  if (/disabled by/i.test(reason)) return 'The server is in read-only mode. You can still review the catalog.'
  return 'Check the source folder and permissions, then rescan the file.'
}

function Blocked({file, reason, retry}: { file: MediaFile; reason: string; retry?: () => void }) {
  return <div className="space-y-2 text-sm">
    <p role="alert">{reason}</p>
    <p className="muted">{instructions(reason)}</p>
    <button className="action-link mr-4" onClick={() => {
      const info = document.getElementById('info-' + file.id) as HTMLDetailsElement | null
      if (info) { info.open = true; info.querySelector('summary')?.focus() }
    }}>Inspect file information</button>
    {retry && <button className="action-link" onClick={retry}>Check again</button>}
  </div>
}

type Props = {file: MediaFile; onQueued: (id: number) => void}
export default function AudioEditor({file, onQueued}: Props) {
  const access = file.edit_capabilities
  if (!access || !file.audio_tracks.length) return null
  if (!access.remove_audio_tracks && !access.set_default_audio) return <Blocked file={file}
    reason={access.track_removal_reason || access.default_audio_reason || 'Editing is unavailable.'} />
  return <details className="file-action" id={'audio-edit-' + file.id}>
    <summary>{access.remove_audio_tracks ? 'Edit audio tracks' : 'Change default audio'}</summary>
    <Selection key={JSON.stringify([file.id, file.last_scanned, file.audio_tracks.map(t => [t.id, t.verified_language])])}
      file={file} onQueued={onQueued} />
  </details>
}

function Selection({file, onQueued}: Props) {
  const client = useQueryClient()
  const tracks = file.audio_tracks
  const access = file.edit_capabilities!
  const all = tracks.map(t => t.track_index).sort((a, b) => a - b)
  const [keep, setKeep] = useState(all)
  const [tags, setTags] = useState<number[]>([])
  const [choice, setChoice] = useState('')
  const [acknowledged, acknowledge] = useState(false)
  const target = choice === '' ? undefined : Number(choice)
  const removed = tracks.filter(t => !keep.includes(t.track_index))
  const retained = tracks.filter(t => keep.includes(t.track_index))
  const defaults = retained.filter(t => target === undefined ? t.is_default : t.track_index === target)
  const lostDefault = !defaults.length && tracks.some(t => t.is_default)
  const changedDefault = target !== undefined && (tracks.filter(t => t.is_default).length !== 1 ||
    !tracks.some(t => t.track_index === target && t.is_default))
  const changed = !!(removed.length || tags.length || changedDefault)
  const defaultOnly = changedDefault && !removed.length && !tags.length
  const unhandled = tracks.some(t => t.verified_language && !tags.includes(t.track_index))
  const key = ['trackRemovalPlan', file.id, file.last_scanned, tracks.map(t => t.verified_language)]
  const base = useQuery<AudioTrackRemovalPlan>({
    queryKey: [...key, 'suggestions'], queryFn: async () => (await mediaApi.getAudioTrackRemovalPlan(file.id)).data,
    enabled: access.remove_audio_tracks, retry: false,
  })
  const current = (plan?: AudioTrackRemovalPlan) => plan?.file_id === file.id && plan.last_scanned === file.last_scanned
  const valid = !access.remove_audio_tracks || (current(base.data) && !base.error)
  const preview = useQuery<AudioTrackRemovalPlan>({
    queryKey: [...key, 'selection', keep, target, base.data?.policy_revision],
    queryFn: async () => (await mediaApi.getAudioTrackRemovalPlan(file.id, keep, target)).data,
    enabled: access.remove_audio_tracks && valid && changed && !defaultOnly && keep.length > 0,
    retry: false,
  })
  const plan = !defaultOnly && changed && keep.length ? preview.data : undefined
  const matches = current(plan) && plan?.keep_track_indices.length === keep.length &&
    keep.every(i => plan?.keep_track_indices.includes(i))
  const checkPending = base.isFetching || preview.isFetching
  const warnings = plan?.warnings || []
  const suggestions = base.data?.keep_track_indices || []
  const selected = new Set(tags)
  const queue = useMutation({
    mutationFn: () => defaultOnly
      ? mediaApi.updateDefaultAudio(file.id, {track_index: target!, expected_last_scanned: file.last_scanned})
      : mediaApi.removeAudioTracks(file.id, {
          keep_track_indices: keep, keep_backup: true, expected_last_scanned: file.last_scanned,
          ...(target !== undefined ? {default_track_index: target} : {}),
          ...(tags.length ? {write_languages: Object.fromEntries(retained.filter(t => selected.has(t.track_index))
            .map(t => [t.track_index, t.verified_language!]))} : {}),
          ...(plan?.policy_revision ? {expected_policy_revision: plan.policy_revision} : {}),
          ...(warnings.length ? {acknowledge_policy_warnings: true} : {}),
        }),
    onSuccess: response => {
      onQueued(response.data.id)
      void client.invalidateQueries({queryKey: ['jobs']})
      return refreshLibrary(client)
    },
    onError: () => refreshLibrary(client),
  })
  const job = useQueuedJob(queue.data?.data.id)
  function reviewAgain() {
    if (!job.stopped) return
    setKeep(all)
    setTags([])
    setChoice('')
    acknowledge(false)
    void refreshLibrary(client)
    queue.reset()
  }
  const ready = valid && !checkPending && !queue.isPending && !queue.isSuccess && keep.length > 0 && changed &&
    !unhandled && (!lostDefault || acknowledged) && (defaultOnly ? access.set_default_audio :
      access.remove_audio_tracks && matches && !preview.error && (!tags.length || access.set_default_audio))
  function select(indices: number[]) {
    setKeep([...indices].sort((a,b) => a - b))
    setTags(tags.filter(i => indices.includes(i)))
    if (target != null && !indices.includes(target)) setChoice('')
    acknowledge(false)
  }
  function submit() {
    if (!ready) return
    const names = (items: AudioTrack[]) => items.map(t => describe(t) + (t.title ? ' (' + t.title + ')' : '')).join(', ') || 'none'
    const actions = [
      target != null ? 'Set default track #' + target : defaults.length ? 'Keep existing flags on retained tracks' : 'No retained audio track is flagged as default.',
      ...tags.map(i => 'Write tag #' + i + ' → ' + tracks.find(t => t.track_index === i)?.verified_language),
    ]
    const review = ['Edit ' + file.filename + '?', '', 'Keep: ' + names(retained), 'Remove: ' + names(removed),
      ...actions, ...(warnings.length ? ['', 'New audio issues to acknowledge:', ...warnings] : []), '',
      'The original will be preserved as a .bak file. Existing backups will not be overwritten.']
    if (window.confirm(review.join('\n'))) queue.mutate()
  }
  if (access.remove_audio_tracks && base.isLoading) return <p role="status">Checking the file and current tracks…</p>
  if (!valid) return <Blocked file={file} reason={apiError(base.error, 'File or tracks changed. Rescan before editing.')} retry={() => void base.refetch()} />
  if (queue.isSuccess) return <div className="space-y-2">
    <p role="status">Job #{queue.data.data.id} {job.label}. <Link className="action-link" to={'/jobs?job=' + queue.data.data.id}>Check progress</Link></p>
    {job.unavailable && <button className="action-link" onClick={() => void job.refetch()}>Check job again</button>}
    {job.stopped && <>
      {job.error && <p role="alert">{job.error}</p>}
      <p>Check the file and preserve any backup before trying again.</p>
      <button className="secondary" onClick={reviewAgain}>Review tracks again</button>
    </>}
  </div>
  return <div className="space-y-3">
    {access.remove_audio_tracks && <>
      <div className="flex flex-wrap gap-3 items-center">
        <span>Unchecked tracks will be removed.</span>
        {suggestions.length > 0 && suggestions.length < all.length &&
          <button className="action-link" disabled={queue.isPending || checkPending}
            onClick={() => select(suggestions)}>Use suggested removals</button>}
        <button className="action-link" disabled={!removed.length || queue.isPending} onClick={() => select(all)}>Keep all</button>
      </div>
      <div className="space-y-2">{tracks.map(t => {
        const i = t.track_index
        const kept = keep.includes(i)
        return <div className="flex flex-wrap gap-x-4 gap-y-2" key={i}>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={kept} disabled={queue.isPending}
              onChange={() => select(kept ? keep.filter(index => index !== i) : [...keep, i])} />
            Keep {describe(t)}
          </label>
          <span className="muted">{t.title || t.codec} {t.channels ? t.channels + 'ch' : ''} {t.is_default && '· Current default'}</span>
          {kept && t.verified_language && <label className="flex items-center gap-2">
            <input type="checkbox" checked={selected.has(i)} disabled={queue.isPending || !access.set_default_audio}
              onChange={() => setTags(selected.has(i) ? tags.filter(n => i !== n) : [...tags, i])} />
            Write verified tag #{i} · {t.language_raw || 'untagged'} → {languageName(t.verified_language)} ({t.verified_language})
          </label>}
        </div>
      })}</div>
      {!keep.length && <p role="alert">Select at least one audio track to keep.</p>}
      {!!removed.length && !!keep.length && <Reduction file={file} keep={keep} />}
    </>}
    {access.set_default_audio ? <label className="flex flex-wrap items-center gap-2">
      Default audio
      <select aria-label={'Default audio track for ' + file.filename} value={choice} className="field"
        disabled={queue.isPending || !keep.length} onChange={e => {setChoice(e.target.value); acknowledge(false)}}>
        <option value="">Keep existing flags</option>
        {retained.filter(t => trackRole(t) === 'Dialogue').map(t =>
          <option key={t.id} value={t.track_index}>{describe(t)} {t.title} {t.codec} {t.channels ? t.channels + 'ch' : ''}</option>)}
      </select>
    </label> : <p>{access.default_audio_reason}</p>}
    <div className="subtle p-3 rounded-xl space-y-1">
      <p>Keep {keep.length} · Remove {removed.length}{!!removed.length && ' (' + removed.map(describe).join(', ') + ')'}</p>
      <p>Resulting default · {defaults.map(describe).join(', ') || 'None'}</p>
      <p>Write tags · {tags.map(i => '#' + i + ' → ' + languageName(tracks.find(t => t.track_index === i)?.verified_language)).join(', ') || 'None'}</p>
      <p className="muted">One .bak backup. Existing backups are never overwritten.</p>
    </div>
    {lostDefault && <label className="flex items-center gap-2"><input type="checkbox"
      checked={acknowledged} onChange={e => acknowledge(e.target.checked)} />I want to leave the file without a default audio track.</label>}
    {unhandled && <p>Keep and write all verified tags, or clear those language decisions before editing.</p>}
    {checkPending && <p role="status">Checking selection…</p>}
    {!checkPending && preview.error && changed && !defaultOnly && <p role="alert">{apiError(preview.error, 'Unable to verify this selection. Check the tracks and try again.')}</p>}
    {!checkPending && plan && !matches && <p role="alert">The selection no longer matches the file. Rescan before editing.</p>}
    {!checkPending && !!warnings.length && <ul role="alert" className="text-amber-800 dark:text-amber-300">{warnings.map(w => <li key={w}>{languageMessage(w)}</li>)}</ul>}
    {queue.error && <p role="alert">{apiError(queue.error, 'Could not queue this edit. Check Jobs before retrying.')}</p>}
    <button className="primary" disabled={!ready} onClick={submit}>{queue.isPending ? 'Queuing…' : 'Apply audio changes'}</button>
  </div>
}
