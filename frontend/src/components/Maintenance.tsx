import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { settingsApi } from '../api/client'
import { apiError } from '../api/errors'
import { formatServerDate } from '../utils/dates'
import { sizeLabel } from '../utils/size'

type Check = { name: string; ok: boolean | null; detail: string; free?: number; selection_needed?: boolean }
type Backups = {owner: boolean; interval_days: number | null; retention: number; next_run?: string
  latest?: { id: number; status: string; error: string | null }
  items: {filename: string; size: number; sha256: string; created_at: string}[]}

export default function Maintenance() {
  const client = useQueryClient()
  const checks = useMutation<Check[]>({mutationFn: async () => (await settingsApi.diagnostics()).data.checks})
  const { data, isError } = useQuery<Backups>({queryKey: ['backups'],
    queryFn: async () => (await settingsApi.backups()).data,
    refetchInterval: query => ['queued', 'running'].includes(query.state.data?.latest?.status ?? '') ? 3000 : false,
  })
  const reload = () => client.invalidateQueries({queryKey: ['backups']})
  const save = useMutation({
    mutationFn: (form: FormData) => settingsApi.saveBackups(Number(form.get('interval')) || null, Number(form.get('keep'))),
    onSuccess: reload,
  })
  const backup = useMutation({
    mutationFn: async () => (await settingsApi.backupNow()).data,
    onSuccess: async () => { void client.invalidateQueries({queryKey: ['jobs']}); await reload() },
  })
  const active = data?.latest && ['running', 'queued'].includes(data.latest.status)
  return <>
    <section className="panel p-6 text-sm space-y-3">
      <h2 className="font-semibold text-lg">Diagnostics</h2>
      <p>Check the database, enabled folders, free space, media tools and Plex connection.</p>
      <button className="secondary" onClick={() => checks.mutate()} disabled={checks.isPending}>
        {checks.isPending ? 'Checking…' : 'Run diagnostics'}
      </button>
      {checks.error && <p role="alert">{apiError(checks.error, 'Could not run diagnostics. Check server availability.')}</p>}
      {checks.data && <ul aria-live="polite">{checks.data.map((item, i) => <li key={i}
        className="flex flex-wrap gap-2 py-2 border-t dark:border-gray-700">
        <strong className={item.ok === false ? 'text-orange-700 dark:text-orange-300' : ''}>{item.name}</strong>
        {item.ok === false && <span>Needs attention</span>}
        <span>{item.detail}{item.free != null && ' · ' + sizeLabel(item.free) + ' free'}</span>
        {item.selection_needed && <Link to="/account?section=plex" className="underline">Plex settings</Link>}
      </li>)}</ul>}
    </section>
    {isError && <p role="alert">Cannot load backup settings.</p>}
    {data?.owner && <section className="panel p-6 text-sm space-y-3">
      <h2 className="font-semibold text-lg">Catalog backups</h2>
      <p>Save all accounts and catalog data on the server. Keep your matching encryption and signing keys separately. Media files and .bak recovery copies stay untouched.</p>
      <button className="secondary" disabled={active || backup.isPending} onClick={() => backup.mutate()}>Back up now</button>
      {data.latest && <p role="status"><Link className="underline" to="/jobs">Backup job #{data.latest.id}</Link> · {data.latest.status.replaceAll('_', ' ')} {data.latest.error}</p>}
      {backup.error && <p role="alert">{apiError(backup.error, 'Could not queue backup.')}</p>}
      <details className="file-action">
        <summary>Schedule · {data.interval_days ? data.interval_days === 1 ? 'Daily' : 'Every ' + data.interval_days + ' days' : 'Off'}</summary>
        <form key={[data.interval_days, data.retention].join('/')} className="space-y-3" onSubmit={e => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          if (Number(form.get('keep')) >= data.retention || window.confirm('Keep fewer backups? After the next verified backup, TrackHound will remove older managed snapshots beyond this limit.')) save.mutate(form)
        }}>
          <div className="fields">
            <label>Repeat<select name="interval" defaultValue={data.interval_days ?? 0}>
              <option value="0">Off</option>
              {[...new Set([1, 3, 7, 14, 30, ...(data.interval_days ? [data.interval_days] : [])])].map(days =>
                <option key={days} value={days}>{days === 1 ? 'Daily' : days === 7 ? 'Weekly' : 'Every ' + days + ' days'}</option>)}
            </select></label>
            <label>Backups to keep<input name="keep" required type="number" min={1} max={100} defaultValue={data.retention} /></label>
          </div>
          <p>After each verified backup, older managed snapshots beyond this limit are removed.</p>
          <button className="secondary" disabled={save.isPending}>Save backup settings</button>
          {save.error && <p role="alert">{apiError(save.error, 'Could not save backup settings.')}</p>}
          {save.isSuccess && <p role="status">Backup settings saved.</p>}
        </form>
      </details>
      {data.next_run && <p>Next backup · {formatServerDate(data.next_run)}</p>}
      {data.items.length > 0 && <details className="file-action">
        <summary>Backup records ({data.items.length})</summary>
        <ul className="max-h-64 overflow-auto space-y-3">{data.items.map(row => <li key={row.filename} className="break-all">
          <strong>{formatServerDate(row.created_at)} · {sizeLabel(row.size)}</strong>
          <p>{row.filename}</p>
          <p className="text-xs">SHA-256 · {row.sha256}</p>
        </li>)}</ul>
      </details>}
    </section>}
  </>
}
