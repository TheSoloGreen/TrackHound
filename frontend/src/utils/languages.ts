import type { AudioTrack } from '../types'

// ISO 639-1 codes accepted by the analyzer. Browser names keep searches readable.
const display = new Intl.DisplayNames(['en'], {type: 'language'})
export const codes = 'aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu'.split(' ')
const names = new Map(codes.map(code => [code, display.of(code) || code.toUpperCase()]))
export function languageName(code?: string | null) {
  return !code || code.toLowerCase() === 'und' ? 'Unknown' : names.get(code.toLowerCase()) || code.toUpperCase()
}
export function languageList(values?: string[]) {
  return (values || []).map(languageName).join(', ')
}
// Format the evaluator's language placeholders without rewriting codec names or file tags.
export function languageMessage(message: string) {
  return message
    .replace(/\b(Missing|Expected|No track tagged|No main) ([A-Z]{2})\b/g,
      (_, before, code) => before + ' ' + languageName(code))
    .replace(/\b([A-Z]{2}) (subtitle language|subtitles marked)/g,
      (_, code, after) => languageName(code) + ' ' + after)
    .replace(/Need main audio in one of ([A-Z]{2}(?:, [A-Z]{2})+)/g,
      (_, codes: string) => 'Need main audio in one of ' + languageList(codes.split(', ')))
}

export function trackRole(track: Pick<AudioTrack, 'role' | 'language_raw' | 'title' | 'verified_language'>) {
  if (track.role === 'commentary') return 'Commentary'
  if (track.role === 'audio_description') return 'Audio description'
  if (track.role === 'music' || (!track.verified_language && track.language_raw?.trim().toLowerCase() === 'zxx')) return 'Music only'
  return 'Dialogue'
}
export function trackLabel(track: AudioTrack) {
  const role = trackRole(track)
  const language = track.verified_language || track.language
  return role === 'Music only' || (role !== 'Dialogue' && !language) ? role
    : role === 'Dialogue' ? languageName(language) : languageName(language) + ' · ' + role
}

const aliases = new Map('aar:aa abk:ab afr:af aka:ak alb:sq amh:am ara:ar arg:an arm:hy asm:as ava:av ave:ae aym:ay aze:az bak:ba bam:bm baq:eu bel:be ben:bn bis:bi bod:bo bos:bs bre:br bul:bg bur:my cat:ca ces:cs cha:ch che:ce chi:zh chu:cu chv:cv cor:kw cos:co cre:cr cym:cy cze:cs dan:da deu:de div:dv dut:nl dzo:dz ell:el eng:en epo:eo est:et eus:eu ewe:ee fao:fo fas:fa fij:fj fin:fi fra:fr fre:fr fry:fy ful:ff geo:ka ger:de gla:gd gle:ga glg:gl glv:gv gre:el grn:gn guj:gu hat:ht hau:ha heb:he her:hz hin:hi hmo:ho hrv:hr hun:hu hye:hy ibo:ig ice:is ido:io iii:ii iku:iu ile:ie ina:ia ind:id ipk:ik isl:is ita:it jav:jv jpn:ja kal:kl kan:kn kas:ks kat:ka kau:kr kaz:kk khm:km kik:ki kin:rw kir:ky kom:kv kon:kg kor:ko kua:kj kur:ku lao:lo lat:la lav:lv lim:li lin:ln lit:lt ltz:lb lub:lu lug:lg mac:mk mah:mh mal:ml mao:mi mar:mr may:ms mkd:mk mlg:mg mlt:mt mon:mn mri:mi msa:ms mya:my nau:na nav:nv nbl:nr nde:nd ndo:ng nep:ne nld:nl nno:nn nob:nb nor:no nya:ny oci:oc oji:oj ori:or orm:om oss:os pan:pa per:fa pli:pi pol:pl por:pt pus:ps que:qu roh:rm ron:ro rum:ro run:rn rus:ru sag:sg san:sa sin:si slk:sk slo:sk slv:sl sme:se smo:sm sna:sn snd:sd som:so sot:st spa:es sqi:sq srd:sc srp:sr ssw:ss sun:su swa:sw swe:sv tah:ty tam:ta tat:tt tel:te tgk:tg tgl:tl tha:th tib:bo tir:ti ton:to tsn:tn tso:ts tuk:tk tur:tr twi:tw uig:ug ukr:uk urd:ur uzb:uz ven:ve vie:vi vol:vo wel:cy wln:wa wol:wo xho:xh yid:yi yor:yo zha:za zho:zh zul:zu'.split(' ').map(item => item.split(':') as [string, string]))
export function languageCode(value: string): string | undefined {
  const key = value.trim().toLowerCase()
  return codes.find(code => code === key || names.get(code)?.toLowerCase() === key) || aliases.get(key)
}
