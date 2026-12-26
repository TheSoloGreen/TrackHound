import { useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { jobsApi } from '../api/client'
import { refreshLibrary } from '../api/cache'
import type { Job } from '../types'

const completions = new WeakMap<object, string>()

export function useJobs(offset = 0, search = '', attention = false, jobId?: number) {
  const key = search || attention || jobId ? ['jobs', offset, search, attention, jobId] : ['jobs', offset]
  const client = useQueryClient()
  const query = useQuery<{ items: Job[]; total: number; latest_finished_at?: string | null }>({
    queryKey: key,
    queryFn: async () => (await jobsApi.list(offset, search || undefined, attention || undefined, jobId)).data,
    refetchInterval: (query) => query.state.data?.items.some((job) => ['queued', 'running'].includes(job.status)) ? 2000 : 10000,
  })
  useEffect(() => {
    if (!query.data) return
    const marker = query.data.latest_finished_at || query.data.items.filter((job) => job.finished_at).map((job) => `${job.id}:${job.finished_at}`).join(',')
    const cacheQuery = client.getQueryCache().find({ queryKey: key, exact: true })
    if (!cacheQuery || !marker || completions.get(cacheQuery) === marker) return
    completions.set(cacheQuery, marker)
    void refreshLibrary(client)
    void client.invalidateQueries({ queryKey: ['scanStatus'] })
    void client.invalidateQueries({ queryKey: ['audioEvaluation'] })
  }, [query.data, client, offset, search, attention, jobId])
  return query
}

// Queue acceptance is not the outcome. A stopped edit may leave every file
// field unchanged, so a new scan timestamp cannot be the signal to unlock it.
export function useQueuedJob(id?: number | null) {
  const client = useQueryClient()
  const query = useQuery<Job>({
    queryKey: ['jobs', 'outcome', id], enabled: !!id,
    queryFn: async () => (await jobsApi.get(id!)).data, retry: false,
    refetchInterval: q => q.state.status === 'error' ? false :
      !q.state.data || ['queued', 'running'].includes(q.state.data.status) ? 2000 : false,
  })
  const status = query.data?.status
  const stopped = !!status && ['cancelled', 'interrupted', 'failed', 'completed_with_errors'].includes(status)
  useEffect(() => {
    if (status && status !== 'running' && status !== 'queued') void refreshLibrary(client)
  }, [status, id, client])
  return {stopped, error: query.data?.error,
    label: query.isError ? 'status unavailable' : status?.replaceAll('_', ' ') ?? 'queued',
    unavailable: query.isError, refetch: query.refetch}
}
