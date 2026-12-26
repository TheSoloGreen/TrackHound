import { useId, useState, useRef, useLayoutEffect } from 'react'
import { codes, languageCode, languageName } from '../utils/languages'

const languages = codes.map(code => ({code, name: languageName(code)})).sort((a,b) => a.name.localeCompare(b.name))

export function LanguageInput({value, onChange, label, onEnter}: {
  value: string; onChange: (value: string) => void; label: string; onEnter?: () => void
}) {
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  useLayoutEffect(() => {
    input.current?.setCustomValidity(value.trim() && onEnter ? 'Add this language or clear the field to continue.' : '')
  }, [value, onEnter])
  const [active, setActive] = useState(false)
  return <>
    <input ref={input} type="text" aria-label={label} className="field w-48 max-w-full min-w-0" value={value} list={id} autoComplete="off"
      onFocus={() => setActive(true)} onBlur={() => setActive(false)}
      placeholder="Name or code" maxLength={64} onChange={e => onChange(e.target.value)}
      onKeyDown={e => { if (onEnter && e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); onEnter() } }} />
    <datalist id={id}>{active && languages.map(({code, name}) => <option value={name} label={code.toUpperCase()} key={code} />)}</datalist>
  </>
}

export function Languages({label, values, onChange, single = false, max = 20}: {
  label: string; values: string[]; onChange: (values: string[]) => void; single?: boolean; max?: number
}) {
  const [draft, setDraft] = useState('')
  const code = languageCode(draft)
  const add = () => {
    if (!code || values.includes(code) || (!single && values.length >= max)) return
    onChange(single ? [code] : [...values, code])
    setDraft('')
  }
  return <fieldset className="min-w-0 space-y-2">
    <legend className="font-medium mb-2">{label}</legend>
    <div className="flex flex-wrap items-center gap-2">
      {values.map(lang => <button key={lang} type="button" className="chip"
        aria-label={'Remove ' + languageName(lang) + ' from ' + label}
        onClick={() => onChange(values.filter(l => l !== lang))}>{languageName(lang)} <span aria-hidden>×</span></button>)}
      <span className="flex items-center gap-2 min-w-0 flex-[1_1_10rem] max-w-64"><LanguageInput value={draft} label={label} onChange={setDraft} onEnter={add} />
      <button type="button" className="action-link" aria-label={'Add to ' + label} disabled={!code || values.includes(code) ||
        (!single && values.length >= max)} onClick={add}>{single && values.length ? 'Replace' : 'Add'}</button></span>
    </div>
    {draft && code && <p className="muted text-xs">{values.includes(code) ? 'Already selected. Clear the field to continue.' : 'Choose ' + (single && values.length ? 'Replace' : 'Add') + ' to include ' + languageName(code) + '.'}</p>}
    {draft && !code && <p className="muted text-xs">Choose a language name or enter an ISO code like en or spa.</p>}
  </fieldset>
}
