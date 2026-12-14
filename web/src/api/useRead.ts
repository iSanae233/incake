import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { publicErrorMessage } from './errors'
import { acceptRead, expireRead, failRead, peekRead, readContext, readGeneration, readVersion, trackReadVersion, saveView, savedView, subscribeReads, subscribeReadRefresh } from './readCache'

function requestSnapshot<T>(path: string, load: () => Promise<T>, force = false) {
  const ticket = readGeneration()
  const pathTicket = trackReadVersion(path)
  if (force) expireRead(path)
  return load().then(data => { if (ticket === readGeneration() && pathTicket === readVersion(path)) acceptRead(path, data) })
    .catch(error => { if (ticket === readGeneration() && pathTicket === readVersion(path)) failRead(path, error) })
}



export function useRead<T>(path: string | null, load: () => Promise<T>, canRead?: () => boolean) {
  const loader = useRef(load); loader.current = load
  const permitted = useRef(canRead); permitted.current = canRead
  const revision = useSyncExternalStore(subscribeReads, readGeneration)
  const pathRevision = useSyncExternalStore(subscribeReads, () => readVersion(path))
  const snapshot = useSyncExternalStore(subscribeReads, () => peekRead<T>(path))
   
   
   
  const ledger = readContext()
  const last = useRef<{ path: string | null; ledger: number; data: T } | null>(null)
  if (snapshot.data !== undefined) last.current = { path, ledger, data: snapshot.data }
  const data = snapshot.data ?? (last.current?.path === path && last.current.ledger === ledger ? last.current.data : undefined)
  useEffect(() => {
    if (!path) return
    const fetchValue = loader.current
     
     
     
    const refresh = () => permitted.current && !permitted.current() ? Promise.resolve() : requestSnapshot(path, fetchValue)
    refresh()
    const unsubscribe = subscribeReadRefresh(refresh)
    window.addEventListener('online', refresh)
    return () => { unsubscribe(); window.removeEventListener('online', refresh) }
  }, [path, revision, pathRevision])
  const error = snapshot.error ? publicErrorMessage(snapshot.error, '暂时无法读取，请重试。') : null
  return { data: data ?? null, error, failure: snapshot.error, busy: snapshot.loading || (Boolean(path) && snapshot.data === undefined && !snapshot.error),
    retry: () => { if (path && (!permitted.current || permitted.current())) requestSnapshot(path, loader.current, true) } }
}



export function useReadRefresh(load: () => unknown | Promise<unknown>, before = false) {
  const latest = useRef(load); latest.current = load
  useEffect(() => {
    let active = true
    const unsubscribe = subscribeReadRefresh(() => active ? latest.current() : undefined, before)
    return () => { active = false; unsubscribe() }
  }, [before])
}

 
export function useViewState<T>(key: string, initial: T) {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  const [state, setState] = useState(() => ({ ledger, key, value: savedView(key, initial) }))
  const value = state.ledger === ledger && state.key === key ? state.value : savedView(key, initial)
  const set = (next: T | ((old: T) => T)) => {
    if (readContext() !== ledger) return
    const result = typeof next === 'function' ? (next as (old: T) => T)(savedView(key, value)) : next
    saveView(key, result); setState({ ledger, key, value: result })
  }
  return [value, set] as const
}
