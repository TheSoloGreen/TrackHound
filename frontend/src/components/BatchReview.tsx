import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mediaApi } from '../api/client'
import { apiError } from '../api/errors'
import type { BatchSelection, FileFilters, MediaEditCapabilities } from '../types'

type Props = {
  filters: FileFilters
  total: number
  checked: number[] | null
  select: (ids: number[] | null) => void
  done: (job: number) => void
}

import { sizeLabel } from '../utils/size'

export default function BatchReview({ filters, total, checked, select, done }: Props) {
  const [action, setAction] = useState<BatchSelection['action']>('rescan')
  const [language, setLanguage] = useState('en')
  const client = useQueryClient()
  const caps = useQuery<MediaEditCapabilities>({ queryKey: ['capabilities'],
    queryFn: async () => (await mediaApi.getCapabilities()).data })
  const selection: BatchSelection = { filters, ids: checked ?? undefined, action,
    language: action === 'default' ? language : undefined }
  const preview = useMutation({
    mutationFn: async (spec: BatchSelection) => (await mediaApi.batchPlan(spec)).data,
  })
  const queue = useMutation({
    mutationFn: async (key: string) => (await mediaApi.queueBatch(selection, key)).data,
    onSuccess: ({ id }) => { void client.invalidateQueries({queryKey: ['jobs']}); done(id) },
  })
  const count = checked?.length ?? total
  const ready = count > 0 && count <= 100 && (action !== 'default' || language.trim())
  const plan = JSON.stringify(preview.variables) === JSON.stringify(selection) ? preview.data : undefined
  const pending = queue.isPending || preview.isPending
  return <section className="panel p-4 space-y-3 text-sm" aria-label="Batch review">
    <fieldset className="fields" disabled={pending}>
      <label>Apply to<select value={checked ? 'checked' : 'all'} onChange={e => select(e.target.value === 'checked' ? [] : null)}>
        <option value="checked">Checked files ({checked?.length ?? 0})</option>
        <option value="all">All filtered files ({total})</option>
      </select></label>
      <label>Action<select value={action} onChange={e => setAction(e.target.value as BatchSelection['action'])}>
        <option value="rescan">Rescan metadata</option>
        {caps.data?.set_default_audio && <option value="default">Change default audio</option>}
        {caps.data?.remove_audio_tracks && <option value="remove">Remove suggested audio tracks</option>}
      </select></label>
      {action === 'default' && <label>Spoken language<input value={language} maxLength={24}
        onChange={e => setLanguage(e.target.value)} placeholder="en, ja, fr" /></label>}
    </fieldset>
    {count === 0 && <p>Check files below or choose all filtered files.</p>}
    {count > 100 && <p>Choose up to 100 files or narrow the filters.</p>}
    <button disabled={!ready || pending} className="secondary" onClick={() => { queue.reset(); preview.mutate(selection) }}>
      {preview.isPending ? 'Preparing…' : 'Preview actions'}</button>
    {(preview.error || queue.error) && <p role="alert">{apiError(preview.error || queue.error, 'Could not prepare this batch. Review the selection and try again.')}</p>}
    {plan && <div className="space-y-3">
      <h3 className="font-semibold">{plan.ready} ready · {plan.skipped} skipped</h3>
      {action === 'default' && <p>Default flags change in place. No backup is created. The original flags are recorded in Jobs.</p>}
      {action === 'remove' && <p>Originals kept as .bak files · {sizeLabel(plan.backup_bytes)}. Default and unknown-language tracks are protected.</p>}
      {plan.volumes.map(v => <p className="break-all" key={v.folder}>Volume containing {v.folder} · {sizeLabel(v.required)} required · {sizeLabel(v.free)} free</p>)}
      {!plan.enough_space && <p role="alert">Insufficient free space for this batch. Choose fewer files.</p>}
      <ol className="max-h-96 overflow-auto divide-y dark:divide-gray-700" aria-label="Proposed actions">
        {plan.items.map(row => <li key={row.id} className="py-3 break-all space-y-1">
          <strong>{row.path}</strong> · {sizeLabel(row.size)}
          {row.skip ? <p>Skip · {row.skip}</p> : action === 'rescan' ? <p>Refresh catalog metadata</p> :
            <ul>{row.tracks.map(t => <li key={t.index}>
              <strong>{action === 'remove' ? row.keep?.includes(t.index) ? 'Keep' : 'Remove' :
                row.target === t.index ? 'Set default' : t.is_default ? 'Clear default' : 'Keep'}</strong>
              {' #' + t.index + ' · ' + (t.language || 'unknown') + ' · tag ' + (t.language_raw || 'unset') +
                ' · ' + [t.title, t.role, t.codec, t.channels && t.channels + 'ch'].filter(Boolean).join(' · ')}
            </li>)}</ul>}
          {row.warnings.map(w => <p key={w}>{w}</p>)}
          {row.backup && !row.skip && <p>{row.estimated_bytes ? 'Estimated reduction before backup · ' + sizeLabel(row.estimated_bytes)
            : 'Reduction unknown. Bitrate or duration unavailable.'}</p>}
          {row.backup && !row.skip && <p>Backup · {row.backup}</p>}
        </li>)}
      </ol>
      <button className="primary" disabled={!plan.ready || !plan.enough_space || pending || queue.isError}
        onClick={() => queue.mutate(plan.key)}>Confirm and queue {plan.ready} {plan.ready === 1 ? 'file' : 'files'}</button>
    </div>}
  </section>
}
