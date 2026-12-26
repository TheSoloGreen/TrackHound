import type { ProfileRules } from '../types'
import { languageList } from '../utils/languages'
import { ruleSummary } from './RuleDetails'
import { Languages } from './LanguageInput'

export const inventory: ProfileRules = {
  name: 'Inventory only', required_audio: [], audio_match: 'all', required_subtitles: [],
  follow_audio: [], follow_subtitles: [], default_language: null, check_default: false,
  default_info: false, keep_languages: ['und'], commentary: 'keep', supplemental: 'off',
  preferred_codecs: [], min_channels: null, quality_info: false,
}

export function RuleSummary({rules}: {rules: ProfileRules}) {
  const {required, optional} = ruleSummary(rules)
  const keep = rules.keep_languages.filter(l => l !== 'und')
  return <div className="text-sm subtle rounded-lg p-3 space-y-1 [overflow-wrap:anywhere]">
    <p><strong>Review</strong> · {required}</p>
    <p><strong>Follow</strong> · {optional || 'No optional checks'}</p>
    {!!keep.length && <p><strong>Also keep</strong> · {languageList(keep)}</p>}
    <p className="muted">Scan failures, missing audio and unknown speech still need attention. All edits start with every track kept.</p>
  </div>
}

export default function RuleFields({rule, onChange}: {
  rule: ProfileRules; onChange: (changes: Partial<ProfileRules>) => void
}) {
  return <div className="min-w-0 space-y-4 text-sm">
    <div className="space-y-1">
      <Languages label="Required audio" values={rule.required_audio} onChange={required_audio => onChange({required_audio})} />
      {rule.required_audio.length > 1 ? <label className="flex flex-wrap items-center gap-2">Accept
        <select className="field" value={rule.audio_match || 'all'} onChange={e => onChange({audio_match: e.target.value as ProfileRules['audio_match']})}>
          <option value="all">All selected languages</option>
          <option value="any">Any one of these languages</option>
        </select></label> : <p className="muted">Leave empty to accept any language. Only dialogue counts.</p>}
    </div>
    <div className="space-y-1">
      <Languages label="Dialogue subtitles" values={rule.required_subtitles} onChange={required_subtitles => onChange({required_subtitles})} />
      <p className="muted">Each selected language is required. Forced, signs-only and song tracks don’t count as full dialogue.</p>
    </div>
    <div className="space-y-1">
      <Languages label="Optional audio" values={rule.follow_audio || []} onChange={follow_audio => onChange({follow_audio})} />
      <p className="muted">Follow a dub in your own files without adding a review issue or requesting a download.</p>
    </div>
    <Languages label="Optional subtitles" values={rule.follow_subtitles || []} onChange={follow_subtitles => onChange({follow_subtitles})} />
    <label className="block">Default audio check
      <select className="field block mt-1" value={!rule.check_default ? 'off' : rule.default_info ? 'info' : 'review'}
        onChange={e => onChange({check_default: e.target.value !== 'off', default_info: e.target.value === 'info',
          ...(e.target.value === 'off' ? {default_language: null} : {})})}>
        <option value="off">Off</option><option value="info">Information only</option><option value="review">Flag for review</option>
      </select>
    </label>
    {rule.check_default && <div className="space-y-1">
      <Languages label="Preferred playback language" single values={rule.default_language ? [rule.default_language] : []}
        onChange={v => onChange({default_language: v[0] || null})} />
      <p className="muted">Expect one default dialogue track. Leave blank to accept any default dialogue language.</p>
    </div>}
    <details className="file-action">
      <summary>Advanced audio, quality and keep rules</summary>
      <div className="space-y-3">
        <Languages label="Also keep audio" max={49} values={rule.keep_languages.filter(v => v !== 'und')}
          onChange={v => onChange({keep_languages: [...v, 'und']})} />
        <p className="muted">Removal suggestions always keep required, followed, preferred and unknown languages.</p>
        <div className="fields">
          <label>Commentary<select value={rule.commentary} onChange={e => onChange({commentary:e.target.value})}>
            <option value="keep">Always keep</option><option value="review">Keep and review</option>
            <option value="by_language">Follow keep rules</option>
          </select></label>
          <label>Supplementary audio<select value={rule.supplemental || 'off'}
            onChange={e => onChange({supplemental: e.target.value as ProfileRules['supplemental']})}>
            <option value="off">Off</option><option value="info">Information only</option><option value="review">Flag for review</option>
          </select></label>
        </div>
        <div className="fields">
          <label>Preferred codecs<input placeholder="AAC, FLAC" value={rule.preferred_codecs.join(',')}
            onChange={e => onChange({preferred_codecs: e.target.value ? e.target.value.split(',') : []})} /></label>
          <label>Minimum channels<input type="number" min="1" max="64" value={rule.min_channels ?? ''}
            onChange={e => onChange({min_channels: e.target.value ? Number(e.target.value) : null})} /></label>
          <label>Audio quality<select value={rule.quality_info ? 'info' : 'review'} onChange={e => onChange({quality_info: e.target.value === 'info'})}>
            <option value="info">Information only</option><option value="review">Flag for review</option>
          </select></label>
        </div>
        <p className="muted">Leave channels and codecs blank to skip quality checks. Separate codecs with commas.</p>
      </div>
    </details>
  </div>
}
