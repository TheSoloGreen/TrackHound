import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, Pause, Play, SkipForward } from 'lucide-react'
import { trackLabel, trackRole } from '../utils/languages'
import { api } from '../api/client'
import type { MediaFile } from '../types'

type Policy = { enabled: boolean; can_manage: boolean }
const endpoint = '/api/settings/audio-previews'
const policy = {
  queryKey: ['audio-previews'],
  queryFn: async ({ signal }: { signal: AbortSignal }) => (await api.get<Policy>(endpoint, { signal })).data,
  retry: false,
}

export function AudioPreviewSetting({ shared }: { shared: boolean }) {
  const client = useQueryClient()
  const { data, isError, refetch } = useQuery(policy)
  const save = useMutation({
    mutationFn: async (enabled: boolean) => (await api.put<Policy>(endpoint, { enabled })).data,
    onSuccess: async updated => {
      await client.cancelQueries({ queryKey: policy.queryKey })
      client.setQueryData(policy.queryKey, updated)
    },
  })
  return <div className="border-t border-gray-500/30 pt-4 space-y-2 text-sm">
    {shared && <p className="text-amber-700 dark:text-amber-300">Without login, anyone who can reach TrackHound can turn on audio previews and listen to your library.</p>}
    {data && <label className="flex items-center gap-2 font-medium">
      <input type="checkbox" className="accent-orange-500" checked={save.isPending ? save.variables : data.enabled}
        disabled={!data.can_manage || save.isPending} onChange={e => save.mutate(e.target.checked)} />
      Allow audio previews
    </label>}
    <p>Play 15-second samples in Verify spoken language. Listening never changes your files.</p>
    {data && !data.can_manage && <p>Only the instance owner can change this setting.</p>}
    {isError && <button onClick={() => refetch()}>Retry loading audio settings</button>}
    {save.isError && <p role="alert">Could not save audio preview settings. Try again.</p>}
  </div>
}

type PlayerProps = { file: MediaFile; onSample?: (index: number | undefined) => void }

export function AudioPreview({ file, onSample }: PlayerProps) {
  const { data, isError } = useQuery({ ...policy, refetchInterval: 30000 })
  return data?.enabled && !isError ? <Player file={file} onSample={onSample} /> : null
}

function clock(seconds: number) {
  return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0')
}

function Player({ file, onSample }: PlayerProps) {
  const client = useQueryClient()
  const duration = Math.max(0, (file.duration_ms ?? 0) / 1000)
  const last = Math.max(0, Math.ceil(duration) - 1)
  const [start, setStart] = useState(Math.max(0, Math.floor(Math.min(duration / 4, duration - 15))))
  const [track, setTrack] = useState((file.audio_tracks.find(t => trackRole(t) === 'Dialogue') || file.audio_tracks[0]).track_index)
  const [state, setState] = useState<'idle' | 'loading' | 'playing' | 'paused'>('idle')
  const [elapsed, setElapsed] = useState(0)
  const [error, setError] = useState('')
  const clips = useRef(new Map<number, Blob>())
  const active = useRef<AbortController | null>(null)
  const audio = useRef<HTMLAudioElement | null>(null)
  const seek = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const next = start + Math.max(15, Math.floor(duration / 5))
  const nextStart = next > duration - 15 ? (start === 0 ? Math.ceil(duration - 15) : 0) : next

  function stop() {
    clearTimeout(seek.current)
    active.current?.abort()
    active.current = null
    audio.current = null
  }

  useEffect(() => {
    const cache = clips.current
    return () => { stop(); cache.clear(); onSample?.(undefined) }
  }, [])

  async function play(index: number, position: number) {
    stop()
    onSample?.(index)
    setElapsed(0)
    setError('')
    setState('loading')
    const controller = new AbortController()
    active.current = controller
    const { signal } = controller
    try {
      let clip = clips.current.get(index)
      if (!clip) {
        const result = await api.post<Blob>('/api/media/files/' + file.id + '/tracks/' + index + '/sample',
          { start: position, expected_last_scanned: file.last_scanned }, { signal, responseType: 'blob' })
        if (signal.aborted) return
        clip = result.data
        clips.current.set(index, clip)
      }
      const src = URL.createObjectURL(clip)
      const player = new Audio(src)
      audio.current = player
      signal.onabort = () => {
        player.onended = player.ontimeupdate = player.onerror = null
        player.pause()
        player.removeAttribute('src')
        URL.revokeObjectURL(src)
      }
      player.ontimeupdate = () => setElapsed(player.currentTime)
      player.onended = () => { stop(); setState('idle'); setElapsed(0) }
      player.onerror = () => {
        stop()
        clips.current.delete(index)
        setState('idle')
        setError('Could not decode this sample.')
      }
      await player.play()
      if (!signal.aborted) setState('playing')
    } catch (err) {
      if (signal.aborted) return
      stop()
      setState('idle')
      const status = (err as { response?: { status?: number } }).response?.status
      if (status === 403 || status === 404 || status === 409) clips.current.clear()
      if (status === 403) void client.invalidateQueries({ queryKey: policy.queryKey })
      setError(status === 409 || status === 404 ? 'File or tracks changed. Refresh or rescan the file.'
        : 'Unable to play this sample. Try again or choose another scene.')
    }
  }

  function changeScene(position: number, debounce = false) {
    stop()
    clips.current.clear()
    setStart(position)
    setElapsed(0)
    setState('loading')
    setError('')
    if (debounce) seek.current = setTimeout(() => play(track, position), 300)
    else void play(track, position)
  }

  function toggle() {
    const player = audio.current
    if (player && state === 'playing') {
      player.pause()
      setState('paused')
    } else if (player && state === 'paused') {
      setState('playing')
      void player.play().catch(() => { if (audio.current === player) void play(track, start) })
    } else void play(track, start)
  }

  const action = state === 'playing' ? 'Pause' : state === 'paused' ? 'Resume' : error ? 'Retry' : 'Play'
  return <section aria-label="Audio sample" className="my-3 space-y-3 rounded-xl border border-orange-500/25 bg-orange-500/5 p-3">
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" className="inline-flex items-center gap-2 rounded-lg bg-orange-500 px-3 py-2 font-semibold text-black"
        onClick={toggle} disabled={state === 'loading'}>
        {state === 'loading' ? <LoaderCircle size={16} className="animate-spin" /> :
          state === 'playing' ? <Pause size={16} /> : <Play size={16} />}
        {state === 'loading' ? 'Loading…' : action}
      </button>
      <select aria-label="Sample audio track" value={track} className="min-w-0 max-w-full flex-[1_1_10rem] rounded-lg border bg-white p-2 dark:bg-gray-900"
        onChange={e => { const index = Number(e.target.value); setTrack(index); void play(index, start) }}>
        {file.audio_tracks.map(t => <option key={t.id} value={t.track_index}>
          #{t.track_index} · {trackLabel(t)} {t.title} {t.codec}
        </option>)}
      </select>
      {duration > 15 && <button type="button" className="inline-flex items-center gap-1" onClick={() => changeScene(nextStart)}>
        <SkipForward size={15} /> Another sample
      </button>}
    </div>
    <div className="flex items-center gap-3 text-xs tabular-nums">
      <span>{clock(start + elapsed)}</span>
      <input type="range" aria-label="Sample position" className="min-w-0 flex-1 accent-orange-500"
        min={0} max={last} disabled={!last} value={Math.min(last, start + Math.floor(elapsed))} aria-valuetext={clock(start + elapsed)}
        onChange={e => changeScene(Number(e.target.value), true)} />
      <span>{duration ? clock(duration) : 'Duration unknown'}</span>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>
}
