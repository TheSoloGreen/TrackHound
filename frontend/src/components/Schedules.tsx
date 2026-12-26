import { folderName } from '../utils/folders'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { settingsApi } from '../api/client'
import { apiError } from '../api/errors'
import { formatServerDate } from '../utils/dates'
import type { ScanLocation } from '../types'

type Schedule = { location_id: number; interval_hours: number; incremental: boolean; next_run: string }
type ScheduleData = {
  schedules: Schedule[]; channel: string; available: string[]
  alerts: {job_id: number; status: string; attempts: number; retry: string | null}[]
}

export default function Schedules({ folders }: { folders: ScanLocation[] }) {
  const client = useQueryClient()
  const { data, error } = useQuery<ScheduleData>({ queryKey: ['schedules'],
    queryFn: async () => (await settingsApi.schedules()).data, refetchInterval: 30000 })
  const [channel, setChannel] = useState<string>()
  const save = useMutation({mutationFn: settingsApi.notifications, onSuccess: async () => {
    await client.invalidateQueries({queryKey: ['schedules']}); setChannel(undefined)
  }})
  if (error) return <p role="alert">Could not load your schedules.</p>
  if (!data) return <p>Loading schedules…</p>
  return <div className="space-y-5 text-sm">
    <section className="panel p-6 space-y-4">
      <h2 className="text-lg font-semibold">Scheduled scans</h2>
      <p>Scheduled scans never edit media. Missed intervals combine into one catch-up scan when the worker is free.</p>
      {!folders.length && <p>Add a scan folder to set a schedule.</p>}
      {folders.map(folder => {
        const plan = data.schedules.find(p => p.location_id === folder.id)
        return <ScheduleForm key={[folder.id, plan?.next_run].join('/')} folder={folder} plan={plan} />
      })}
    </section>
    <section className="panel p-6 space-y-3">
      <h2 className="text-lg font-semibold">Scan notifications</h2>
      <p>Send a summary only for new issues or failures. File names, paths and account details stay private.</p>
      {data.available.length || data.channel !== 'off' ? <div className="flex flex-wrap gap-2">
        <label>Send to <select className="field" value={channel ?? data.channel} onChange={e => setChannel(e.target.value)}>
          <option value="off">Off</option>
          {data.available.map(c => <option key={c} value={c}>{c === 'ntfy' ? 'ntfy' : 'Webhook'}</option>)}
          {data.channel !== 'off' && !data.available.includes(data.channel) && <option value={data.channel}>Destination unavailable</option>}
        </select></label>
        <button className="secondary" disabled={!channel || save.isPending || channel === data.channel}
          onClick={() => channel && save.mutate(channel)}>Save notifications</button>
      </div> : <p>Set SCAN_WEBHOOK_URL or NTFY_URL on the server to enable notifications.</p>}
      {save.error && <p role="alert">{apiError(save.error, 'Could not save this destination.')}</p>}
      {save.isSuccess && <p role="status">Notification preference saved.</p>}
      {data.alerts.length > 0 && <details><summary>Recent deliveries</summary>
        {data.alerts.map(a => <p key={a.job_id}>Job #{a.job_id} · {a.status} · {a.attempts} attempts
          {a.retry && ' · Retry ' + formatServerDate(a.retry)}</p>)}
      </details>}
    </section>
  </div>
}

function ScheduleForm({ folder, plan }: { folder: ScanLocation; plan?: Schedule }) {
  const client = useQueryClient()
  const [hours, setHours] = useState(String(plan?.interval_hours ?? 0))
  const [incremental, setIncremental] = useState(plan?.incremental ?? true)
  const save = useMutation({
    mutationFn: () => settingsApi.schedule(folder.id, Number(hours) || null, incremental),
    onSuccess: () => client.invalidateQueries({queryKey: ['schedules']}),
  })
  const changed = Number(hours) !== (plan?.interval_hours ?? 0) || incremental !== (plan?.incremental ?? true)
  return <div className="border-t dark:border-gray-700 pt-3 space-y-2">
    <p className="font-semibold break-all">{folderName(folder)} · {folder.path}</p>
    <div className="flex flex-wrap gap-3 items-center">
      <label>Repeat <select aria-label={'Schedule for ' + folderName(folder)} className="field" value={hours} disabled={!folder.enabled && !plan}
        onChange={e => setHours(e.target.value)}>
        <option value="0">Off</option>
        {Array.from(new Set([1, 3, 6, 12, 24, 48, 168, ...(plan ? [plan.interval_hours] : [])])).map(h =>
          <option key={h} value={h} disabled={!folder.enabled}>{h === 1 ? 'Hourly' : h === 24 ? 'Daily' : h === 168 ? 'Weekly' : 'Every ' + h + ' hours'}</option>)}
      </select></label>
      {hours !== '0' && <label className="flex gap-2 items-center"><input type="checkbox" checked={incremental}
        onChange={e => setIncremental(e.target.checked)} />Incremental</label>}
      {changed && <button className="secondary" disabled={save.isPending} onClick={() => save.mutate()}>Save schedule</button>}
    </div>
    {!folder.enabled ? <p>Paused while this folder is disabled.</p> : plan && <p>Next scan · {formatServerDate(plan.next_run)}</p>}
    {save.error && <p role="alert">{apiError(save.error, 'Could not save this schedule.')}</p>}
  </div>
}
