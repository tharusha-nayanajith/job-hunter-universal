import { createContext, useContext, useEffect, useState } from 'react'
import { QueryClient, useMutation, useQuery } from '@tanstack/react-query'
import type { OnboardingStatus, Overview, Sources } from './types'

export const client = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, staleTime: 15000, refetchOnWindowFocus: true },
    mutations: { retry: false, gcTime: 0 },
  },
})
export class ApiError extends Error {
  constructor(
    message: string,
    readonly code?: string,
  ) {
    super(message)
  }
}
export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch('/api/' + path, {
    method,
    signal,
    headers:
      body === undefined || body instanceof FormData ? {} : { 'Content-Type': 'application/json' },
    body: body instanceof FormData ? body : JSON.stringify(body),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data || data.ok === false || data.status === 'blocked') {
    const detail =
      data?.error ||
      data?.detail ||
      data?.message ||
      (data?.pages != null
        ? 'The generated CV has ' + data.pages + ' pages. A one-page CV is required.'
        : undefined)
    throw new ApiError(
      Array.isArray(detail)
        ? detail.map((x) => x.msg).join(', ')
        : typeof detail === 'string'
          ? detail
          : data?.status === 'blocked'
            ? 'Sending was blocked by your rules.'
            : 'Could not complete this request (' + res.status + '). Check the local service.',
      data?.code,
    )
  }
  return data as T
}
export function useResource<T>(
  key: string,
  path = key,
  enabled = true,
  interval: number | false = false,
) {
  return useQuery({
    queryKey: [key, path],
    queryFn: ({ signal }) => request<T>(path, 'GET', undefined, signal),
    enabled,
    refetchInterval: interval,
  })
}
export const useOverview = () => useResource<Overview>('overview', 'overview', true, 30000)
export const useOnboarding = () => useResource<OnboardingStatus>('onboarding', 'onboarding/status')
export const useSources = () => useResource<Sources>('sources')
export const ToastContext = createContext<(message: string, error?: boolean) => void>(() => {})
export const useToast = () => useContext(ToastContext)
export function refresh(keys: string[]) {
  for (const key of keys) void client.invalidateQueries({ queryKey: [key] })
}
export function useAction<T = unknown, V = void>(
  fn: (args: V) => Promise<T>,
  success?: string | ((data: T) => void),
  keys = ['overview', 'jobs', 'job', 'runs', 'run', 'sources'],
  mutationKey?: readonly unknown[],
) {
  const toast = useToast()
  return useMutation({
    mutationKey,
    mutationFn: fn,
    onSuccess: (data) => {
      refresh(keys)
      if (typeof success === 'string') toast(success)
      else success?.(data)
    },
    onError: (e) => toast(e.message, true),
  })
}
export function useStream() {
  const [live, setLive] = useState(false)
  useEffect(() => {
    const stream = new EventSource('/api/stream')
    const pending = new Set<string>()
    let timer: number | undefined
    function enqueue(keys: string[]) {
      keys.forEach((key) => pending.add(key))
      timer ??= window.setTimeout(() => {
        refresh([...pending])
        pending.clear()
        timer = undefined
      }, 250)
    }
    const all = ['overview', 'runs', 'run', 'job', 'jobs', 'sources', 'rules']
    stream.onopen = () => {
      setLive(true)
      enqueue(all)
    }
    stream.onerror = () => setLive(false)
    for (const name of [
      'run.started',
      'run.stage',
      'run.log',
      'run.finished',
      'email.sent',
      'email.replied',
      'autopilot.changed',
    ]) {
      stream.addEventListener(name, () =>
        enqueue(name === 'run.log' ? ['run', 'jobs', 'job', 'overview'] : all),
      )
    }
    return () => {
      clearTimeout(timer)
      stream.close()
    }
  }, [])
  return live
}
