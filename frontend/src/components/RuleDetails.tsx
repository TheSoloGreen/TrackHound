import { Link } from 'react-router-dom'
import type { ProfileRules, RuleSnapshot, MediaFile } from '../types'
import { languageList, languageName, languageMessage, trackLabel, trackRole } from '../utils/languages'

export const ruleSources: Record<string,string> = {
  folder: 'Folder', title: 'Title', movie: 'Movies', tv: 'TV shows', anime: 'Anime',
  account: 'Account', preferences: 'Account preferences',
}

export function ruleSummary(rule: ProfileRules) {
  const audio = rule.required_audio || []
  const multiple = audio.length > 1 ? (rule.audio_match === 'any' ? 'one of ' : 'all of ') : ''
  const required = [
    audio.length ? 'Audio in ' + multiple + languageList(audio) : '',
    rule.required_subtitles?.length ? 'Dialogue subtitles in ' + languageList(rule.required_subtitles) : '',
    rule.check_default && !rule.default_info ? ('source' in rule && rule.source === 'preferences'
      ? ('anime' in rule && rule.anime ? 'English or Japanese dialogue default' : 'One dialogue default, English when available')
      : rule.default_language ? languageName(rule.default_language) + ' default' : 'One dialogue default') : '',
    rule.supplemental === 'review' ? 'Supplementary audio' : rule.commentary === 'review' ? 'Commentary' : '',
    !rule.quality_info && rule.min_channels ? 'At least ' + rule.min_channels + ' channels' : '',
    !rule.quality_info && rule.preferred_codecs?.length ? rule.preferred_codecs.join(' or ') : '',
  ].filter(Boolean)
  const optional = [
    rule.follow_audio?.length ? languageList(rule.follow_audio) + ' audio' : '',
    rule.follow_subtitles?.length ? languageList(rule.follow_subtitles) + ' subtitles' : '',
    rule.supplemental === 'info' ? 'Supplementary tracks' : '',
    rule.check_default && rule.default_info ? (rule.default_language ? languageName(rule.default_language) + ' default' : 'Default audio') : '',
    rule.quality_info && rule.min_channels ? 'At least ' + rule.min_channels + ' channels' : '',
    rule.quality_info && rule.preferred_codecs?.length ? rule.preferred_codecs.join(' or ') : '',
  ].filter(Boolean)
  return { required: required.join(' · ') || 'No language or playback requirements', optional: optional.join(' · ') }
}

function Source({rule}: {rule: RuleSnapshot}) {
  const {required, optional} = ruleSummary(rule)
  const assigned = ['title','folder'].includes(rule.source)
  const label = ruleSources[rule.source] || rule.source
  const profiles = '/settings?section=profiles' + (rule.profile_id ? '&profile=' + rule.profile_id : '')
  return <>
    <Link className="action-link" to={assigned ? profiles : '/settings?section=preferences&rule=' + rule.source}>
      {label}{rule.name && rule.name !== label && ' · ' + rule.name}
    </Link>
    <p>{required}</p>
    {optional && <p className="muted">Following · {optional}</p>}
  </>
}

export default function RuleDetails({file}: {file: MediaFile}) {
  const evaluated = file.evaluated_rule || file.profile_snapshot
  const dialogue = file.audio_tracks.filter(t => trackRole(t) === 'Dialogue')
  const defaults = file.audio_tracks.filter(t => t.is_default)
  const subtitles = [...new Set((file.subtitle_tracks || []).filter(t => t.dialogue && !t.is_forced)
    .map(t => languageName(t.language)))]
  return <div className="space-y-1 text-sm">
    {file.analysis_version === -1 ? <p>Scan failed. The previous inventory is unverified.</p>
      : <>
        {evaluated ? <div>Last checked with <Source rule={evaluated} /></div>
          : <p>Previous rule details unavailable. <Link className="action-link" to="/settings?section=preferences">Review account preferences</Link></p>}
        <p className="muted">Found · {[...new Set(dialogue.map(trackLabel))].join(', ') || 'No dialogue'} · Default {defaults.map(trackLabel).join(', ') || 'none'}
          {' · Dialogue subtitles ' + (file.subtitle_tracks ? subtitles.join(', ') || 'none identified' : 'unchecked')}</p>
        {file.coverage?.filter(c => c.kind === 'follow' || c.kind === 'optional_sub').map(c =>
          <p key={c.kind + c.language}>Optional · {languageName(c.language)} {c.kind === 'follow' ? 'audio' : 'subtitles'} {c.status}</p>)}
        {file.information?.map(i => <p key={i.code}>For information · {languageMessage(i.message)}</p>)}
      </>}
    {file.next_rule && <div className="subtle p-2 rounded-lg">Next check · <Source rule={file.next_rule} /></div>}
    {file.rule_status === 'pending' && <p>Results predate the current rule. <Link className="action-link" to="/settings?section=preferences&rule=check">Recheck saved results</Link></p>}
    {file.rule_status === 'needs_scan' && <p>Rescan to collect missing or unverified evidence.</p>}
  </div>
}
