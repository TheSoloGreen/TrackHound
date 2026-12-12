import { api, mediaApi } from './client'
import type { FileFilters } from '../types'

type SavePicker = (options: { suggestedName: string }) => Promise<{ createWritable(): Promise<WritableStream> }>

export async function downloadFiles(filters: FileFilters, format: 'csv' | 'json') {
  const params = { ...filters, format }
  const filename = 'trackhound-files-' + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-') + '.' + format
  const picker = (window as Window & { showSaveFilePicker?: SavePicker }).showSaveFilePicker
  if (picker) {
    const handle = await picker.call(window, { suggestedName: filename })
    const token = localStorage.getItem('token')
    const response = await fetch(api.getUri({ url: '/api/media/files-export', params }), {
      headers: token ? { Authorization: 'Bearer ' + token } : {},
      redirect: 'error',
    })
    if (!response.ok || !response.body) throw new Error('Download failed')
    await response.body.pipeTo(await handle.createWritable())
    return
  }

  // Insecure LAN origins and browsers without a file picker use a normal Blob download.
  const { data } = await mediaApi.exportFiles(params)
  const link = document.createElement('a')
  link.download = filename
  link.href = URL.createObjectURL(data)
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
