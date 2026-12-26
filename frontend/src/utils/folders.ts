import type { ScanLocation } from '../types'

export function folderName(folder: Pick<ScanLocation, 'label' | 'path'>) {
  const parts = (folder.path || '').split(/[/\\]/).filter(Boolean)
  const source = parts.length > 2 ? parts[1] : parts.at(-1)
  if (!source || folder.label.toLowerCase().includes(source.toLowerCase())) return folder.label
  return folder.label + ' · ' + source.replaceAll('_', ' ')
}
