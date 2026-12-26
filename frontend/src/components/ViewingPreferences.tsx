import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { settingsApi } from '../api/client'
import { refreshLibrary } from '../api/cache'
import { apiError } from '../api/errors'
import type { MediaType, ProfileRules, UserSettings, ViewingRules } from '../types'
import RuleFields, { inventory, RuleSummary } from './RuleFields'
import { ruleSources } from './RuleDetails'

const presets: [ProfileRules, string][] = [
  [inventory, 'List your tracks without requiring a particular language.'],
  [{...inventory, name: 'Preferred audio', required_audio: ['en']}, 'Require English dialogue, or choose your own language.'],
  [{...inventory, name: 'Subtitles first', required_audio: ['ja'], required_subtitles: ['en'], follow_audio: ['en']},
    'Watch in Japanese with English subtitles and follow the English dub.'],
  [{...inventory, name: 'Dual audio', required_audio: ['en', 'ja']}, 'Require both English and Japanese dialogue.'],
  [{...inventory, name: 'Custom'}, 'Choose your own mix of audio, subtitles and playback checks.'],
]
const types: MediaType[] = ['movie', 'tv', 'anime']

export function SkipSetup({returnHome = false}: {returnHome?: boolean}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const skip = useMutation({mutationFn: settingsApi.skipSetup, onSuccess: async () => {
    await client.cancelQueries({queryKey: ['settings']})
    client.setQueryData<UserSettings>(['settings'], existing => existing && {...existing, setup_complete: true})
    if (returnHome) navigate('/')
  }})
  return <>
    <button className="action-link text-sm" disabled={skip.isPending} onClick={() => skip.mutate()}>Skip setup</button>
    {skip.error && <p role="alert">Could not skip setup. Try again.</p>}
  </>
}

export default function ViewingPreferences({settings, source}: {settings: UserSettings; source: string | null}) {
  const client = useQueryClient()
  const [draft, setDraft] = useState<ViewingRules | null>(null)
  const saved = settings.viewing_rules
  const current = draft || saved
  const [scope, setScope] = useState<MediaType | 'account'>(() => types.find(key => key === source && saved?.[key]) || 'account')
  const [choosing, setChoosing] = useState(!saved)
  const [revision, setRevision] = useState(0)
  const form = useRef<HTMLFormElement>(null)
  const rule = current?.[scope]
  const preview = useMutation({mutationFn: async (rules: ViewingRules) => (await settingsApi.previewViewing(rules)).data})
  const save = useMutation({
    mutationFn: async (rules: ViewingRules) => {
      await client.cancelQueries({queryKey: ['settings']})
      return (await settingsApi.saveViewing(rules)).data
    },
    onSuccess: async response => {
      await client.cancelQueries({queryKey: ['settings']})
      client.setQueryData(['settings'], response)
      setDraft(null)
      preview.reset()
      setChoosing(false)
      setRevision(version => version + 1)
      await Promise.all([refreshLibrary(client), ...['audioEvaluation', 'jobs'].map(key => client.invalidateQueries({queryKey: [key]}))])
    },
  })
  function change(next: ViewingRules) {
    setDraft(next)
    preview.reset()
    save.reset()
  }
  function setRule(next: ProfileRules) {
    change(current ? {...current, [scope]: next} : {account: next})
  }
  function select(type: typeof scope) {
    if (!form.current?.reportValidity()) return
    setScope(type)
    setChoosing(false)
  }
  const busy = save.isPending || preview.isPending
  const counts = draft && preview.variables === draft && preview.data
  return <section className="panel p-4 sm:p-6 space-y-4 min-w-0">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-lg font-semibold">What should need review?</h2>
      {settings.setup_complete === false && <SkipSetup returnHome />}
    </div>
    {!saved && <p className="muted text-sm">
      {settings.setup_complete ? 'Your existing audio preferences stay in effect until you apply new rules.' :
        'Start with a preset or skip and scan with the existing defaults. You can change this at any time.'}
      {' '}No Plex, Sonarr or Radarr connection is needed.
    </p>}
    <form ref={form} onSubmit={e => {
      e.preventDefault()
      if (draft && !busy && !counts) preview.mutate(draft)
    }}>
      <fieldset className="space-y-4 min-w-0" disabled={busy}>
        {current && <div className="flex gap-2 items-center flex-wrap text-sm">
          <label className="flex flex-wrap items-center gap-2">Rules for
            <select className="field" value={scope} onChange={e => select(e.target.value as typeof scope)}>
              <option value="account">Account default</option>
              {types.filter(type => current[type]).map(type => <option key={type} value={type}>{ruleSources[type]}</option>)}
            </select>
          </label>
          {!choosing && <button type="button" className="action-link" onClick={() => setChoosing(true)}>Choose preset</button>}
          {choosing && <button type="button" className="action-link" onClick={() => setChoosing(false)}>Keep current choices</button>}
        </div>}
        {choosing && <div className="grid gap-2 sm:grid-cols-2">
          {presets.map(([preset, description]) =>
            <button key={preset.name} className="rounded-lg border border-[var(--line)] text-left p-3 hover:border-orange-500"
              type="button" onClick={() => {
                setRule({...preset})
                setRevision(version => version + 1)
                setChoosing(false)
              }}>
              <strong className="text-sm">{preset.name}</strong>
              <span className="block text-sm muted">{description}</span>
            </button>)}
        </div>}
        {current && rule && <>
          <RuleSummary rules={rule} />
          <RuleFields key={scope + revision} rule={rule} onChange={changes => setRule({...rule, name: 'Custom', ...changes})} />
          <details className="file-action">
            <summary>Separate rules for movies, TV or anime</summary>
            <p className="text-sm muted">Start with a copy of the account default. A title profile takes priority, then the nearest folder profile, media type and account.</p>
            <div className="flex flex-wrap gap-2 text-sm">
              {types.map(type => <button type="button" key={type} className="secondary" onClick={() => {
                if (!form.current?.reportValidity()) return
                if (!current[type]) change({...current, [type]: {...current.account}})
                select(type)
              }}>{current[type] ? 'Edit ' : 'Add '}{ruleSources[type]}</button>)}
            </div>
            {scope !== 'account' && <button type="button" className="action-link text-sm" onClick={() => {
              change({...current, [scope]: null})
              setScope('account')
              setChoosing(false)
            }}>Use account default for {ruleSources[scope]}</button>}
            <Link className="block action-link text-sm" to="/settings?section=profiles">Manage folder and title profiles</Link>
          </details>
        </>}
        {draft && <>
          <p className="text-sm muted">Applies to this account. Rechecking saved results cannot edit files, schedule scans or request downloads.
            {settings.audio_preferences.auto_fix_english_default_non_anime && ' New rules also stop automatic English default changes during scans.'}</p>
          {counts && <div role="status" className="subtle p-3 rounded-lg text-sm space-y-1">
            <p className="font-semibold">Files needing review · {counts.before} → {counts.after}</p>
            <p>{counts.newly_flagged} newly flagged · {counts.cleared} cleared · {counts.total} in catalog</p>
            {!!counts.needs_scan && <p>{counts.needs_scan} need a scan for complete results.</p>}
            {types.filter(type => draft[type]).map(type => <p key={type}>{ruleSources[type]} uses a separate rule.</p>)}
          </div>}
          <div className="flex flex-wrap gap-2">
            {counts ? <button className="primary" type="button" onClick={() => {
              if (form.current?.reportValidity() && !busy) save.mutate(draft)
            }}>{save.isPending ? 'Applying…' : 'Apply viewing rules'}</button>
              : <button className="primary">{preview.isPending ? 'Checking…' : 'Preview changes'}</button>}
            <button className="secondary" type="button" onClick={() => {
              setScope('account')
              setChoosing(!saved)
              setDraft(null)
              setRevision(version => version + 1)
              preview.reset()
              save.reset()
            }}>Discard changes</button>
          </div>
        </>}
        {(preview.error || save.error) && <p role="alert" className="text-sm">{apiError(preview.error || save.error, 'Could not update viewing rules. Please try again.')}</p>}
      </fieldset>
    </form>
    {save.isSuccess && <p className="text-sm" role="status">Viewing rules saved. Check progress below or <Link className="action-link" to="/">return to Overview</Link>.</p>}
  </section>
}
