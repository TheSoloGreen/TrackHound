import RuleFields, { inventory } from './RuleFields'
import { languageList } from '../utils/languages'
import { ruleSummary } from './RuleDetails'
import { refreshLibrary } from '../api/cache'
import { folderName } from '../utils/folders'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { profilesApi } from '../api/client'
import { apiError } from '../api/errors'
import type { ProfileRules, ReviewProfile, ScanLocation } from '../types'

function useProfiles() {
  return useQuery({ queryKey: ['profiles'], queryFn: async () => (await profilesApi.list()).data, staleTime: 20000 })
}

function useRefreshProfiles() {
  const client = useQueryClient()
  return () => Promise.all([refreshLibrary(client), ...['profiles', 'audioEvaluation', 'jobs'].map(key =>
    client.invalidateQueries({ queryKey: [key] }))])
}

export function ProfileChoice({ target, id, label }: { target: 'title' | 'folder'; id: number; label: string }) {
  const { data, error } = useProfiles()
  const refresh = useRefreshProfiles()
  const assign = useMutation({ mutationFn: (value: string) => profilesApi.assign(target, id, Number(value) || null), onSuccess: refresh })
  if (error) return <p role="alert" className="text-sm">Could not load profiles.</p>
  if (!data?.length) return null
  const current = data.find(p => (target === 'title' ? p.show_ids : p.location_ids).includes(id))
  return <div className="text-sm mt-2">
    <label className="flex flex-wrap items-center gap-2">{label}
      <select className="field min-w-0 max-w-full" disabled={assign.isPending} value={current?.id ?? ''} onChange={e => assign.mutate(e.target.value)}>
        <option value="">{target === 'folder' ? 'Inherit preferences' : 'Use folder or preferences'}</option>
        {data.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </label>
    {assign.error && <p role="alert">{apiError(assign.error, 'Could not assign profile.')}</p>}
    {assign.isSuccess && <p role="status" className="text-gray-500">Saved. Rechecking the catalog in Jobs.</p>}
  </div>
}

function ProfileEditor({ profile, close }: { profile?: ReviewProfile; close: () => void }) {
  const refresh = useRefreshProfiles()
  const [rule, setRule] = useState<ProfileRules>(() => {
    if (!profile) return { ...inventory, name: '' }
    const {id: _id, location_ids: _locations, show_ids: _shows, ...settings} = profile
    return settings
  })
  const save = useMutation({
    mutationFn: () => profilesApi.save(rule, profile?.id),
    onSuccess: async () => { await refresh(); close() },
  })
  return <form className="space-y-4 border-t border-gray-500/20 pt-4 text-sm" onSubmit={event => {
    event.preventDefault()
    if (!save.isPending && rule.name.trim()) save.mutate()
  }}>
    <fieldset className="min-w-0 space-y-4" disabled={save.isPending}>
      <label className="block">Profile name<input className="block field w-full mt-1" required maxLength={64}
        placeholder="Subbed anime" value={rule.name} onChange={e => setRule({...rule, name: e.target.value})} /></label>
      <RuleFields rule={rule} onChange={changes => {setRule({...rule, ...changes}); save.reset()}} />
      <ProfileSummary rules={rule} />
      <p className="muted">Suggestions protect unknown audio. Saving only rechecks the catalog.</p>
      {save.error && <p role="alert">{apiError(save.error, 'Could not save this profile.')}</p>}
      <button className="primary mr-2" disabled={!rule.name.trim()}>Save profile</button>
      <button className="secondary" type="button" onClick={close}>Cancel</button>
    </fieldset>
  </form>
}

export function ProfileSummary({ rules }: { rules: ProfileRules }) {
  const {required, optional} = ruleSummary(rules)
  return <span className="muted text-sm [overflow-wrap:anywhere]">
    {required}{optional && ' · Following ' + optional}
    {' · Keep ' + languageList(rules.keep_languages)}
    {rules.commentary === 'keep' && ' · Keep commentary'}
  </span>
}

export default function Profiles({ locations, selectedId }: { locations: ScanLocation[]; selectedId?: number }) {
  const [editing, setEditing] = useState<ReviewProfile | 'new' | null>(null)
  const { data, error } = useProfiles()
  const refresh = useRefreshProfiles()
  const remove = useMutation({ mutationFn: profilesApi.remove, onSuccess: refresh })
  const selected = data?.find(p => p.id === selectedId)
  const rows = selected ? [selected, ...data!.filter(p => p.id !== selectedId)] : data
  return <section className="panel p-6 space-y-4">
    <h2 className="font-semibold text-lg">Review profiles</h2>
    <p className="text-sm text-gray-500">Choose rules for a folder here or for a single title in Library.
      A title profile takes priority, then the closest assigned folder. Other files use Preferences.</p>
    {(error || remove.error) && <p role="alert">{apiError(error || remove.error, 'Could not update profiles.')}</p>}
    {selectedId && data && !selected && <p role="status">The linked profile is no longer available. Check the current assignments.</p>}
    {rows?.map(profile => <div key={profile.id} id={'profile-' + profile.id} tabIndex={-1} className="flex flex-wrap items-center gap-2">
      <div className="flex-1 min-w-40 [overflow-wrap:anywhere]">
        {profile === selected && <p className="text-sm text-[var(--accent)]">Linked profile</p>}
        <h3 className="font-medium">{profile.name}</h3><ProfileSummary rules={profile} /></div>
      <button aria-label={'Edit ' + profile.name} className="secondary" disabled={!!editing} onClick={() => setEditing(profile)}>Edit</button>
      <button aria-label={'Delete ' + profile.name} className="text-orange-600 text-sm" disabled={!!editing || remove.isPending} onClick={() => {
        if (window.confirm('Delete “' + profile.name + '”? Its ' + profile.show_ids.length + ' title and ' +
          profile.location_ids.length + ' folder assignments will inherit their other rules.')) remove.mutate(profile.id)
      }}>Delete</button>
    </div>)}
    {editing ? <ProfileEditor profile={editing === 'new' ? undefined : editing} close={() => setEditing(null)} /> :
      <button className="secondary" onClick={() => setEditing('new')}>New profile</button>}
    {!!data?.length && !!locations.length && <div className="file-action">
      <h3 className="font-semibold">Folder assignments</h3>
      {locations.map(folder => <ProfileChoice key={folder.id} target="folder" id={folder.id} label={folderName(folder)} />)}
    </div>}
  </section>
}
