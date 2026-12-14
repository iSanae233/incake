import { DEMO_SESSION_KEY } from '../lib/demoSession.ts'



export const READ_TTL_MS = 15_000
export const READ_CACHE_LIMIT = 60
interface ReadSnapshot<T> {
  data?: T; error?: unknown; loading: boolean; updatedAt: number
}
const EMPTY: ReadSnapshot<never> = Object.freeze({ loading: false, updatedAt: 0 })
type Entry = { snapshot: ReadSnapshot<unknown>; pending?: Promise<unknown> }
const entries = new Map<string, Entry>()
const listeners = new Set<() => void>()
let generation = 0
let context = 0
const views = new Map<string, unknown>()
const pathVersions = new Map<string, number>()
let financialReadThrough = false
const financialBarriers = new Set<string>()
const financialPath = (key: string) => !/^\/api\/(?:corrections|runs)(?:[/?]|$)/.test(key)


export function setFinancialReadThrough(active: boolean, owner = 'default') {
  if (active) financialBarriers.add(owner); else financialBarriers.delete(owner)
  const next = financialBarriers.size > 0
  if (financialReadThrough === next) return
  financialReadThrough = next
  if (next) invalidateMatching(financialPath)
}
export const readVersion = (path: string | null) => path ? pathVersions.get(readPath(path)) ?? 0 : 0
export function trackReadVersion(path: string) {
  const key = readPath(path)
  if (!pathVersions.has(key)) pathVersions.set(key, 0)
  return readVersion(path)
}


export function invalidateReadPaths(prefix: string, filter: (path: string) => boolean = () => true) {
  invalidateMatching(key => (key === prefix || key.startsWith(prefix + '/') || key.startsWith(prefix + '?')) && filter(key))
}
function invalidateMatching(matches: (key: string) => boolean) {
  for (const key of new Set([...entries.keys(), ...pathVersions.keys()])) {
    if (!matches(key)) continue
    pathVersions.set(key, (pathVersions.get(key) ?? 0) + 1)
    const entry = entries.get(key)
    if (entry) { entry.pending = undefined; entry.snapshot = { ...entry.snapshot, updatedAt: 0, loading: true, error: undefined } }
  }
  emit()
}
type ReadRefresh = () => unknown | Promise<unknown>
const refreshReaders = new Set<ReadRefresh>()
const refreshObservers = new Set<ReadRefresh>()
let refreshing: Promise<PromiseSettledResult<unknown>[]> | null = null
export const readRefreshActive = () => refreshing !== null
export function subscribeReadRefresh(fn: ReadRefresh, before = false) {
  const handlers = before ? refreshObservers : refreshReaders
  handlers.add(fn)
  return () => { handlers.delete(fn) }
}


export function refreshReadData() {
  if (refreshing) return refreshing
  for (const entry of entries.values()) entry.snapshot = { ...entry.snapshot, updatedAt: 0 }
  const ticket = context
   
  const work = Promise.resolve().then(() => {
    const failures: PromiseRejectedResult[] = []
    for (const capture of [...refreshObservers]) {
      try { capture() } catch (reason) { failures.push({ status: 'rejected', reason }) }
    }
    return Promise.allSettled([...refreshReaders].map(fn => Promise.resolve().then(() => {
      if (ticket === context) return fn()
    }))).then(results => [...failures, ...results])
  })
  refreshing = work.finally(() => { if (refreshing === active) refreshing = null })
  const active = refreshing
  return refreshing
}
export const readGeneration = () => generation
export const readContext = () => context
export function subscribeReads(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn) } }
const emit = () => { for (const fn of listeners) fn() }
export function readPath(path: string, query: Record<string, string | number | undefined> = {}) {
  const url = new URL(path, 'http://ledger.local')
  for (const [key, value] of Object.entries(query)) if (value !== undefined && value !== '') url.searchParams.set(key, String(value))
  for (const [key, value] of [...url.searchParams]) if (value === '') url.searchParams.delete(key)
  url.searchParams.sort()
  return url.pathname + (url.search ? url.search : '')
}
export function peekRead<T>(path: string | null): ReadSnapshot<T> {
  return (path ? entries.get(readPath(path))?.snapshot : undefined) as ReadSnapshot<T> ?? EMPTY
}
export function cachedRead<T>(path: string, load: () => Promise<T>): Promise<T> {
  const key = readPath(path)
  const pathTicket = trackReadVersion(path)
  let entry = entries.get(key)
  const ttl = (key === '/api/months' || key === '/api/months?view=navigation') ? 1500 : READ_TTL_MS
  if (entry?.pending) return entry.pending as Promise<T>
  if (!(financialReadThrough && financialPath(key)) && entry?.snapshot.data !== undefined && Date.now() - entry.snapshot.updatedAt < ttl) {
    entries.delete(key); entries.set(key, entry)
    return Promise.resolve(entry.snapshot.data as T)
  }
   
   
  if (!entry) {
    if (entries.size >= READ_CACHE_LIMIT) {
      const victim = [...entries].find(([, value]) => !value.pending)
      if (victim) entries.delete(victim[0])
      else {
        const ticket = generation
        return load().then(data => {
          if (ticket !== generation || pathTicket !== readVersion(path)) throw new Error('账本数据已变更，请重新读取')
          return data
        })
      }
    }
    entry = { snapshot: EMPTY }; entries.set(key, entry)
  } else { entries.delete(key); entries.set(key, entry) }
  const active = entry
  const ticket = generation
  active.snapshot = { ...active.snapshot, loading: true, error: undefined }
  const pending = Promise.resolve().then(load).then(data => {
    if (ticket !== generation || pathTicket !== readVersion(path)) throw new Error('账本数据已变更，请重新读取')
    active.snapshot = { data, updatedAt: Date.now(), loading: false }
    return data
  }, error => {
    if (ticket === generation && pathTicket === readVersion(path)) active.snapshot = { ...active.snapshot, error, loading: false }
    throw error
  }).finally(() => {
    if (active.pending === pending) active.pending = undefined
    if (ticket === generation && pathTicket === readVersion(path)) emit()
  })
  active.pending = pending; emit()
  return pending
}
export function invalidateReads(changeContext = false) {
  generation++; entries.clear()
  if (changeContext) { context++; views.clear(); pathVersions.clear(); financialReadThrough = false; financialBarriers.clear() }
  emit()
}
export function expireRead(path: string) {
  const entry = entries.get(readPath(path))
  if (entry) entry.snapshot = { ...entry.snapshot, updatedAt: 0 }
}
 
export function acceptRead<T>(path: string, data: T) {
  const key = readPath(path)
  if (!entries.get(key)?.pending && peekRead<T>(path).data !== data) {
    if (entries.size >= READ_CACHE_LIMIT) entries.delete(entries.keys().next().value!)
    entries.set(key, { snapshot: { data, loading: false, updatedAt: Date.now() } }); emit()
  }
}
export function failRead(path: string, error: unknown) {
  const key = readPath(path), old = entries.get(key)
  if (!old?.pending && old?.snapshot.error !== error) {
    if (!old && entries.size >= READ_CACHE_LIMIT) entries.delete(entries.keys().next().value!)
    entries.set(key, { snapshot: { ...(old?.snapshot ?? EMPTY), error, loading: false } }); emit()
  }
}
export function savedView<T>(key: string, initial: T): T { return views.has(key) ? views.get(key) as T : initial }
export function saveView<T>(key: string, value: T) { views.set(key, value) }
 
if (typeof window !== 'undefined') window.addEventListener('storage', event => {
  if (event.key === DEMO_SESSION_KEY || event.key === null) invalidateReads(true)
})
