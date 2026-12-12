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
  return () => Promise.all(['profiles', 'audioEvaluation', 'jobs', 'trackRemovalPlan'].map(key =>
    client.invalidateQueries({ queryKey: [key] })))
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
      <select className="field" disabled={assign.isPending} value={current?.id ?? ''} onChange={e => assign.mutate(e.target.value)}>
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
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const field = (key: string) => String(form.get(key) || '').trim()
      const list = (key: string) => field(key).split(',').map(value => value.trim()).filter(Boolean)
      return profilesApi.save({
        name: field('name'), required_audio: list('audio'), required_subtitles: list('subtitles'),
        keep_languages: list('keep'), default_language: field('language') || null,
        check_default: form.has('check'), commentary: field('commentary'),
        preferred_codecs: list('codecs'), min_channels: Number(field('channels')) || null,
      }, profile?.id)
    },
    onSuccess: async () => { await refresh(); close() },
  })
  return <form className="space-y-4 border-t border-gray-500/20 pt-4 text-sm" onSubmit={event => {
    event.preventDefault()
    save.mutate(new FormData(event.currentTarget))
  }}>
    <label className="block">Profile name<input className="block field w-full mt-1" name="name" required maxLength={64}
      placeholder="Subbed anime" defaultValue={profile?.name} /></label>
    <p className="text-gray-500">Separate language codes with commas. Leave a requirement blank to accept any language.</p>
    <div className="fields">
      <label>Required audio<input name="audio" placeholder="ja" defaultValue={profile?.required_audio.join(', ')} /></label>
      <label>Dialogue subtitles<input name="subtitles" placeholder="en" defaultValue={profile?.required_subtitles.join(', ')} /></label>
      <label>Also keep audio<input name="keep" defaultValue={profile?.keep_languages.join(', ') ?? 'en, und'} /></label>
      <label>Default language<input name="language" placeholder="Any" defaultValue={profile?.default_language ?? ''} /></label>
    </div>
    <label className="flex items-center gap-2"><input type="checkbox" name="check" defaultChecked={profile?.check_default ?? true} />Check the default audio track</label>
    <details className="file-action">
      <summary>Commentary and audio quality</summary>
      <div className="fields">
        <label>Commentary<select name="commentary" defaultValue={profile?.commentary ?? 'by_language'}>
          <option value="by_language">Follow language rules</option><option value="keep">Always keep</option>
          <option value="review">Keep and flag for review</option>
        </select></label>
        <label>Preferred codecs<input name="codecs" placeholder="AAC, FLAC" defaultValue={profile?.preferred_codecs.join(', ')} /></label>
        <label>Minimum channels<input type="number" name="channels" min="1" max="64" defaultValue={profile?.min_channels ?? ''} /></label>
      </div>
    </details>
    <p className="text-gray-500">Suggestions keep required, preferred default and unknown audio. Profiles never automatically edit files.</p>
    {save.error && <p role="alert">{apiError(save.error, 'Could not save this profile.')}</p>}
    <button className="primary mr-2" disabled={save.isPending}>Save profile</button>
    <button className="secondary" type="button" onClick={close}>Cancel</button>
  </form>
}

export function ProfileSummary({ rules }: { rules: ProfileRules }) {
  return <span className="text-gray-500 text-sm">
    Audio {rules.required_audio.join(', ') || 'any'} · Subtitles {rules.required_subtitles.join(', ') || 'any'}
    {rules.check_default && ' · Default ' + (rules.default_language || 'any main track')}
    {rules.min_channels && ' · ' + rules.min_channels + '+ channels'}
    {rules.preferred_codecs.length > 0 && ' · ' + rules.preferred_codecs.join(', ')}
    {' · Keep ' + rules.keep_languages.join(', ')}
    {rules.commentary !== 'by_language' && ' · ' + (rules.commentary === 'keep' ? 'Keep' : 'Review') + ' commentary'}
  </span>
}

export default function Profiles({ locations }: { locations: ScanLocation[] }) {
  const [editing, setEditing] = useState<ReviewProfile | 'new' | null>(null)
  const { data, error } = useProfiles()
  const refresh = useRefreshProfiles()
  const remove = useMutation({ mutationFn: profilesApi.remove, onSuccess: refresh })
  return <section className="panel p-6 space-y-4">
    <h2 className="font-semibold text-lg">Review profiles</h2>
    <p className="text-sm text-gray-500">Choose rules for a folder here or for a single title in Library.
      A title profile takes priority, then the closest assigned folder. Other files use Preferences.</p>
    {(error || remove.error) && <p role="alert">{apiError(error || remove.error, 'Could not update profiles.')}</p>}
    {data?.map(profile => <div key={profile.id} className="flex flex-wrap items-center gap-2">
      <div className="flex-1 min-w-40"><h3 className="font-medium">{profile.name}</h3><ProfileSummary rules={profile} /></div>
      <button className="secondary" disabled={!!editing} onClick={() => setEditing(profile)}>Edit</button>
      <button className="text-orange-600 text-sm" disabled={!!editing || remove.isPending} onClick={() => {
        if (window.confirm('Delete “' + profile.name + '”? Its ' + profile.show_ids.length + ' title and ' +
          profile.location_ids.length + ' folder assignments will inherit their other rules.')) remove.mutate(profile.id)
      }}>Delete</button>
    </div>)}
    {editing ? <ProfileEditor profile={editing === 'new' ? undefined : editing} close={() => setEditing(null)} /> :
      <button className="secondary" onClick={() => setEditing('new')}>New profile</button>}
    {!!data?.length && !!locations.length && <div className="file-action">
      <h3 className="font-semibold">Folder assignments</h3>
      {locations.map(folder => <ProfileChoice key={folder.id} target="folder" id={folder.id} label={folder.label} />)}
    </div>}
  </section>
}
