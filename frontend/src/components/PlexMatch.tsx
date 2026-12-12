import type { MediaFile } from '../types'

export default function PlexMatch({ match }: { match: MediaFile['plex_match'] }) {
  if (!match) return null
  return match.status === 'ambiguous'
    ? <p className="text-sm text-orange-700 dark:text-orange-300">Plex found {match.candidates} matches by {match.strategy}. Check the library and folder mapping in Account.</p>
    : <p className="text-sm">Plex · {match.strategy ?? match.status}{match.confidence && ' · ' + match.confidence + ' confidence'}</p>
}
