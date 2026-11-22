import { mockApi } from './mockClient.js'

const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')
const USE_MOCK = String(import.meta.env.VITE_USE_MOCK_API || 'false') === 'true'

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

async function request(method, path, body, { timeoutMs = 20000 } = {}) {
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeoutMs)
  let res
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    })
  } catch (e) {
    throw new ApiError(0, e.name === 'AbortError' ? 'TIMEOUT' : 'NETWORK',
      e.name === 'AbortError' ? 'The server took too long to answer.' : 'Cannot reach the CleanRoute server.')
  } finally {
    clearTimeout(timer)
  }
  let data = null
  try { data = await res.json() } catch { /* empty body */ }
  if (!res.ok) {
    const err = data?.error || {}
    throw new ApiError(res.status, err.code || `HTTP_${res.status}`, err.message || `Request failed (${res.status})`, err.details)
  }
  return data
}

const realApi = {
  meta: () => request('GET', '/meta'),
  status: () => request('GET', '/pollution/status'),
  map: ({ step, version } = {}) => {
    const q = new URLSearchParams()
    if (step != null) q.set('step', step)
    if (version) q.set('forecast_version', version)
    return request('GET', `/pollution/map?${q}`)
  },
  sensors: () => request('GET', '/pollution/sensors'),
  routes: (body) => request('POST', '/routes', body),
  departure: (body) => request('POST', '/routes/departure', body, { timeoutMs: 60000 }),
}

export const api = USE_MOCK ? mockApi : realApi
export const usingMockApi = USE_MOCK
