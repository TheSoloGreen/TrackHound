import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import { sizeLabel } from '../utils/size'
import type { MediaFile } from '../types'

type Report = {
  candidates: number; bytes: number; more: boolean
  items: { size: number; sha256: string; potential_bytes: number; limited: boolean
    files: { id: number; path: string; linked: boolean }[] }[]
}

export function Reduction({ file, keep }: { file: MediaFile; keep: number[] }) {
  const removed = file.audio_tracks.filter(track => !keep.includes(track.track_index))
  const sum = removed.reduce((total, track) => total + (track.estimated_bytes ?? 0), 0)
  if (!removed.length || !keep.length) return null
  return <p>{removed.some(t => !t.estimated_bytes) || sum > file.file_size
    ? 'Size reduction unknown. Some tracks lack reliable bitrate or duration.'
    : 'Estimated reduction · ' + sizeLabel(sum) + ' before backup. Bitrate and container overhead can vary.'}
    {' '}The original .bak will use {sizeLabel(file.file_size)}.</p>
}

export default function StorageReview() {
  const [offset, setOffset] = useState(0)
  const [rate, setRate] = useState(64)
  const client = useQueryClient()
  const report = useQuery<Report>({ queryKey: ['storage', offset], queryFn: async () => (await mediaApi.storage(offset)).data })
  const check = useMutation({
    mutationFn: async () => (await mediaApi.hash(rate)).data,
    onSuccess: () => { setOffset(0); void client.invalidateQueries({queryKey: ['jobs']}) },
  })
  const page = report.data
  return <section className="panel p-4 space-y-3 text-sm">
    <h2 className="font-semibold">Exact duplicates · Entire catalog</h2>
    <p>Only files with matching sizes and SHA-256 hashes appear here. Alternate cuts and recovery copies are excluded. This check never deletes files.</p>
    {report.isLoading && <p>Checking candidate sizes…</p>}
    {(check.error || report.error) && <p role="alert">{apiError(check.error || report.error, 'Could not load storage data.')}</p>}
    {page && <>
      <p>{page.candidates} same-size candidates · {sizeLabel(page.bytes)} to read</p>
      {page.candidates > 0 && <div className="flex flex-wrap items-center gap-3">
        <label>Read limit <select className="field" value={rate} onChange={e => setRate(Number(e.target.value))}>
          {[16, 64, 128].map(speed => <option key={speed} value={speed}>{speed} MiB/s</option>)}
        </select></label>
        <button className="secondary" disabled={check.isPending} onClick={() => check.mutate()}>Hash same-size files</button>
      </div>}
      {check.data && <p role="status">Check queued. <Link className="underline" to="/jobs">Track job #{check.data.id}</Link></p>}
      {!page.items.length && <p>No verified duplicate groups on this page.</p>}
      {page.items.map(group => <div className="space-y-1 border-t pt-3 dark:border-gray-700" key={group.sha256}>
        <h3 className="font-medium">{group.files.length} copies · {sizeLabel(group.size)} each · {sizeLabel(group.potential_bytes)} potentially recoverable</h3>
        <p className="break-all text-xs">SHA-256 · {group.sha256}</p>
        {group.limited && <p>Showing the first 100 candidates in this group.</p>}
        {group.files.map(file => <p className="break-all" key={file.id}>
          <Link className="underline" to={'/files?file_id=' + file.id + '&expanded=' + file.id}>{file.path}</Link>
          {file.linked && ' · Hard link, excluded from savings'}
        </p>)}
      </div>)}
      {(offset > 0 || page.more) && <div className="flex gap-3">
        <button disabled={!offset} onClick={() => setOffset(offset - 10)}>Previous groups</button>
        <button disabled={!page.more} onClick={() => setOffset(offset + 10)}>Next groups</button>
      </div>}
    </>}
  </section>
}
