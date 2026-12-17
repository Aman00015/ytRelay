import type { Execution, Platform, Preferences, ResolvedChannel, Workflow, WorkflowInput } from './model'
import { normalize } from './model'

const storageName = 'ytrelay-workspace-token'
let publicDemo = false
export function setToken(token: string) {
  if (token.trim()) sessionStorage.setItem(storageName, token.trim())
  else sessionStorage.removeItem(storageName)
}

async function request<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal, demo = publicDemo): Promise<T> {
  const headers: Record<string, string> = {}
  const token = !demo && path !== '/mode' ? sessionStorage.getItem(storageName) : null
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(`/api${demo ? '/demo' : ''}${path}`, { method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new Error('Could not reach ytRelay. Check that the backend is running.')
  }
  if (!demo && response.status === 401) window.dispatchEvent(new Event('ytrelay-auth-required'))
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : `Request failed (HTTP ${response.status}).`)
  }
  return response.status === 204 ? undefined as T : response.json()
}

async function demoWorkspace(path: string, signal?: AbortSignal) {
  const result = await request<{ workflow: Workflow; settings: Preferences }>(path, 'POST', undefined, signal)
  return { ...result, workflow: normalize(result.workflow) }
}

export const api = {
  mode: async (signal?: AbortSignal) => {
    const mode = await request<{ public_demo: boolean }>('/mode', 'GET', undefined, signal, false)
    publicDemo = mode.public_demo
    return publicDemo
  },
  demoWorkspace: (signal?: AbortSignal) => demoWorkspace('/workspace', signal),
  resetDemo: () => demoWorkspace('/workspace/reset'),
  workflows: (signal?: AbortSignal) => request<Workflow[]>('/workflows', 'GET', undefined, signal).then(rows => rows.map(normalize)),
  workflow: (id: number, signal?: AbortSignal) => request<Workflow>(`/workflows/${id}`, 'GET', undefined, signal).then(normalize),
  save: (id: number | null, body: WorkflowInput) =>
    request<Workflow>(id ? `/workflows/${id}` : '/workflows', id ? 'PUT' : 'POST', body).then(normalize),
  activate: (id: number, active: boolean) =>
    request<Workflow>(`/workflows/${id}/${active ? 'activate' : 'deactivate'}`, 'POST').then(normalize),
  remove: (id: number) => request<void>(`/workflows/${id}`, 'DELETE'),
  resolve: (value: string) => request<ResolvedChannel>('/channels/resolve', 'POST', { value }),
  test: (id: number) => request<Execution>(`/workflows/${id}/test`, 'POST'),
  testConnection: (id: number, platform: Platform) =>
    request<{ status: string }>(`/workflows/${id}/destinations/${platform}/test`, 'POST'),
  testDemoConnection: (id: number, platform: Platform) =>
    request<Execution>(`/workflows/${id}/destinations/${platform}/test`, 'POST'),
  runs: (before?: number, signal?: AbortSignal) => request<Execution[]>(`/executions${before ? `?before=${before}` : ''}`, 'GET', undefined, signal),
  run: (id: number, signal?: AbortSignal) => request<Execution>(`/executions/${id}`, 'GET', undefined, signal),
  retry: (id: number, platform: Platform) => request<Execution>(`/executions/${id}/retry/${platform}`, 'POST'),
  settings: (signal?: AbortSignal) => request<Preferences>('/settings', 'GET', undefined, signal),
  saveSettings: (body: Pick<Preferences, 'poll_interval_minutes' | 'default_template'>) => request<Preferences>('/settings', 'PUT', body),
}
