import { ApiError } from './errors'
import { cachedRead, invalidateReads, readContext } from './readCache'

const scopeHeader = 'X-Incake-Workspace'
export const ledgerNotice = 'incake:workspace-changed'
let pageScope = ''
let pageLedger = ''
let primaryLedger = ''
let suspended = false

 
async function selectedWorkspace() {
  const response = await fetch('/api/workspaces', { cache: 'no-store' })
  if (!response.ok) throw new Error('workspace unavailable')
  const next = response.headers.get(scopeHeader)
  const data = await response.json() as { current: string; workspaces: {id:string;role:string}[] }
  return { data, next }
}

export async function observeWorkspace() {
  const { data, next } = await selectedWorkspace()
  if (!next || next === 'unavailable' || !data.current) return null
  return data.current
}

export async function bindWorkspace() {
  const { data, next } = await selectedWorkspace()
  primaryLedger = data.workspaces.find(w => w.role === 'primary')?.id ?? ''
  if (!next || next === 'unavailable' || (pageScope && pageScope !== next) || !data.current) return false
  pageScope = next
  pageLedger = data.current
  suspended = false
  return true
}

export function suspendWorkspace() {
  if (!pageScope || suspended) return
  suspended = true
  window.dispatchEvent(new Event(ledgerNotice))
}

export function boundWorkspace() { return pageScope }
export function primaryWorkspace() { return primaryLedger }

export async function resumeWorkspace() {
  if (await bindWorkspace()) return true
  if (pageLedger) {
    const response = await requestJson<{current:string}>('/api/workspace', {
      method:'POST', body:JSON.stringify({id:pageLedger})
    })
    if (response.current !== pageLedger) return false
  }
  return bindWorkspace()
}

export function requireReadContext(ticket: number) {
  if (ticket !== readContext()) throw new ApiError(409, '账本已切换，请重新读取')
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text().catch(() => {
    throw new ApiError(0, '未能读取处理结果，请重试。')
  })
  if (!text) return null
  try { return JSON.parse(text) } catch { return text }
}

async function exchange<T>(
  path: string,
  init: RequestInit,
  decode: (response: Response) => Promise<T>,
  failure: string,
  onSuccess?: (result: T) => void,
): Promise<T> {
  const ticket = readContext()
  const switching = path === '/api/workspace'
  if (suspended && !switching) throw new ApiError(409, '账本已切换，请先核对。')
  if (pageScope && !switching) {
    const headers = new Headers(init.headers)
    headers.set(scopeHeader, pageScope)
    init = { ...init, headers }
  }
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    throw new ApiError(0, '连不上本地服务，请确认「incake」还在运行')
  }
  if (!response.ok) {
    const body = await readBody(response)
    if ((body as {code?:string} | null)?.code === 'workspace_changed') suspendWorkspace()
    const detail = (body as { detail?: string } | null)?.detail
    const message = response.status >= 500 ? '服务暂时无法完成此操作，请稍后重试。'
      : typeof detail === 'string' && detail.trim() ? detail : failure + '，请重试。'
    throw new ApiError(response.status, message, body)
  }
  let result: T
  try { result = await decode(response) }
  catch (failure) {
    throw failure instanceof ApiError ? failure : new ApiError(502, '读取的数据不完整，请重试。')
  }
  requireReadContext(ticket)
  if (switching) {
    try { localStorage.setItem(ledgerNotice, crypto.randomUUID()) } catch {   }
  }
  onSuccess?.(result)
  return result
}

function jsonHeaders(init?: RequestInit): RequestInit {
  return { ...init, headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) } }
}

export function requestJson<T>(path: string, init?: RequestInit, onSuccess?: () => void): Promise<T> {
  return exchange(path, jsonHeaders(init), response => readBody(response) as Promise<T>, '请求失败', onSuccess)
}

 
export function cachedJson<T>(path: string, decode?: (value: unknown) => T): Promise<T> {
  return cachedRead(path, () => decode ? requestJson(path).then(decode) : requestJson<T>(path))
}

 
export function writeJson<T>(path: string, init: RequestInit, invalidation: 'all' | 'ledger' | 'none'): Promise<T> {
  return requestJson(path, init, invalidation === 'none' ? undefined : () => invalidateReads(invalidation === 'ledger'))
}

export function postForm<T>(path: string, form: FormData, onSuccess: (result: T) => void): Promise<T> {
   
  return exchange(path, { method: 'POST', body: form }, response => readBody(response) as Promise<T>, '上传失败', onSuccess)
}

export function downloadBlob(path: string, init: RequestInit) {
  return exchange(path, jsonHeaders(init), async response => ({
    blob: await response.blob(),
    headers: response.headers,
  }), '导出失败')
}
