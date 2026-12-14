import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { accountsApi } from '../api/accounts'
import { ApiError } from '../api/errors'
import { initialization, initializationState } from '../api/initialization'
import type { InitDraft, Initialization } from '../api/initializationTypes'
import { readContext, subscribeReads } from '../api/readCache'
import type { CatalogChannel } from '../api/types'

const signature = (value: unknown): string => JSON.stringify(value)
const copy = <T,>(value: T): T => structuredClone(value)
export function useInitialization() {
 const context = useSyncExternalStore(subscribeReads, readContext)
 const [server, setServer] = useState<Initialization | null>(null), [draft, setDraft] = useState<InitDraft | null>(null)
 const [catalog, setCatalog] = useState<CatalogChannel[]>([]), [loading, setLoading] = useState(true), [saving, setSaving] = useState(false), [busy, setBusy] = useState(false)
 const [error, setError] = useState(''), [conflict, setConflict] = useState(false), [uncertain, setUncertain] = useState<'save' | 'confirm' | 'recover' | null>(null)
 const [fieldFailure, setFieldFailure] = useState<Initialization['issues'][number] | null>(null)
 const [pendingLeave, setPendingLeave] = useState<(() => unknown) | null>(null)
 const stateRef = useRef<Initialization | null>(null), draftRef = useRef<InitDraft | null>(null), saved = useRef('')
 const pending = useRef<Promise<Initialization> | null>(null), commandBusy = useRef(false), submitted = useRef<InitDraft | null>(null)
 const owner = useRef(context)
 const alive = useRef(false)
 const epoch = useRef(0), reads = useRef(0)
 const keys = useRef(new Map<string, string>()), failed = useRef(false)
 const dirtyNow = () => Boolean(draftRef.current && signature(draftRef.current) !== saved.current)
 const current = (ticket = epoch.current) => alive.current && ticket === epoch.current && context === readContext() && owner.current === context
 const accept = (state: Initialization, replace: boolean) => {
  stateRef.current = state; setServer(state)
  const value = copy(state.draft ?? state.defaults); saved.current = signature(value)
  if (replace) { draftRef.current = value; setDraft(value) }
 }
 const fail = (value: unknown, kind: 'save' | 'confirm' | 'recover') => {
  if (!current()) return
  const failure = value instanceof ApiError ? value : new ApiError(0, '请求结果尚未确认，请重新读取账本状态。')
  const body = failure.body as { field?: unknown; code?: unknown } | null
  setFieldFailure(typeof body?.field === 'string' ? { field: body.field.replace(/^draft\./, ''), code: typeof body.code === 'string' ? body.code : 'invalid_input', detail: failure.detail } : null)
  failed.current = true; setError(failure.detail)
  if (failure.status === 409) setConflict(true)
  if (!failure.status || failure.status >= 500) setUncertain(kind)
 }
 const load = useCallback(async (replace = false) => {
  const ticket = epoch.current, reading = ++reads.current
  const active = () => current(ticket) && reading === reads.current
  setLoading(true)
  try {
   const [setup, channels] = await Promise.all([accountsApi.setup(), accountsApi.catalog().catch(() => null)]); if (!active()) return
   const state = initializationState(setup.initialization), stored = state.draft ?? state.defaults
   if (!channels && !state.limits.managed_products?.length) throw new ApiError(503, '账户目录暂时不可用，请重新读取。')
   setCatalog(channels?.channels.filter(channel => channel.role !== 'enrichment') ?? [])
   if (!draftRef.current || replace || !dirtyNow() || state.status === 'ready' || state.status === 'recovery_required') {
    accept(state, true); failed.current = false; setError(''); setFieldFailure(null); setConflict(false); setUncertain(null)
   } else if (submitted.current && signature(stored) === signature(submitted.current)) {
    accept(state, signature(draftRef.current) === signature(submitted.current)); failed.current = false; setError(''); setFieldFailure(null); setConflict(false); setUncertain(null)
   } else {
    stateRef.current = state; setServer(state); failed.current = true; setConflict(true); setError('已保存的内容有变化，本次输入仍保留。')
   }
  } catch (failure) { if (active()) { failed.current = true; setError(failure instanceof ApiError ? failure.detail : '建账状态读取失败，请重试。') } }
  finally { if (active()) setLoading(false) }
 }, [context])
 useEffect(() => {
  epoch.current++; alive.current = true; owner.current = context; stateRef.current = null; draftRef.current = null; saved.current = ''; pending.current = null; commandBusy.current = false; failed.current = false; submitted.current = null
  setServer(null); setDraft(null); setError(''); setFieldFailure(null); setConflict(false); setUncertain(null); setPendingLeave(null); setBusy(false); setSaving(false)
  void load()
  return () => { alive.current = false }
 }, [load])
 const save = useCallback(async (): Promise<Initialization> => {
  const ticket = epoch.current
  if (pending.current) await pending.current
  if (!current(ticket) || !stateRef.current || !draftRef.current) throw new ApiError(409, '账本已切换，请重新读取。')
  if (!dirtyNow() && stateRef.current.status !== 'not_started') return stateRef.current
  if (failed.current || stateRef.current.mode !== 'own' || !stateRef.current.required || !stateRef.current.allowed_actions.includes('save')) throw new ApiError(409, '当前内容尚不能保存，请先读取并核对状态。')
  const value = copy(draftRef.current), revision = stateRef.current.revision; submitted.current = value; setSaving(true); setError('')
  const work = initialization.save(revision, value).then(result => {
   if (!current(ticket)) throw new ApiError(409, '账本已切换，请重新读取。')
   accept(result.initialization, signature(draftRef.current) === signature(value)); failed.current = false; setFieldFailure(null); return result.initialization
  }).catch(failure => { if (current(ticket)) fail(failure, 'save'); throw failure }).finally(() => { if (current(ticket)) { pending.current = null; setSaving(false) } })
  pending.current = work
  return work
 }, [context])
 const encoded = signature(draft)
 useEffect(() => {
  if (!draft || !dirtyNow() || saving || busy || loading || failed.current || conflict || uncertain || !server?.allowed_actions.includes('save')) return
  const timer = setTimeout(() => { void save().catch(() => {}) }, 500)
  return () => clearTimeout(timer)
 }, [encoded, saving, busy, loading, server?.revision, conflict, uncertain, save])
 const change = (next: InitDraft | ((old: InitDraft) => InitDraft)) => {
  if (!draftRef.current || commandBusy.current) return
  const value = typeof next === 'function' ? next(draftRef.current) : next
  draftRef.current = value; setDraft(value)
  if (!uncertain && !conflict) { failed.current = false; setError(''); setFieldFailure(null) }
 }
 const key = (intent: unknown) => { const name = signature([context, intent]); if (!keys.current.has(name)) keys.current.set(name, crypto.randomUUID()); return keys.current.get(name)! }
 const commit = async (recover = false) => {
  if (commandBusy.current || uncertain || conflict) return null
  commandBusy.current = true; setBusy(true); setError('')
  try {
   const state = recover ? stateRef.current : await save()
   if (!state || !current()) return null
   let result
   if (recover) {
    if (!state.execution || !state.allowed_actions.includes('recover')) throw new ApiError(409, '没有可恢复的建账任务。')
    result = await initialization.recover(state.revision, state.execution.id, key(['recover', state.revision, state.execution.id]))
   } else {
    if (state.issues.length || !state.allowed_actions.includes('confirm')) throw new ApiError(400, '请先核对并补齐标出的内容。')
    result = await initialization.confirm(state.revision, key(['confirm', state.revision]))
   }
   if (!current()) return null
   if (result.initialization.status === 'ready' && !result.initialization.required) {
    const checked = initializationState((await accountsApi.setup()).initialization)
    if (!current()) return null
    if (checked.status !== 'ready' || checked.required) throw new ApiError(409, '建账结果尚未核实，请重新读取。')
    accept(checked, true)
   } else accept(result.initialization, true)
   failed.current = false; setFieldFailure(null); setConflict(false); setUncertain(null)
   return result
  } catch (failure) { fail(failure, recover ? 'recover' : 'confirm'); return null }
  finally { if (current()) { commandBusy.current = false; setBusy(false) } }
 }
 useEffect(() => {
  const leave = (event: Event) => { if (!dirtyNow() && !commandBusy.current && !pending.current) return; event.preventDefault(); setPendingLeave(() => (event as CustomEvent<{ proceed: () => unknown }>).detail.proceed) }
  const unload = (event: BeforeUnloadEvent) => { if (dirtyNow() || commandBusy.current || pending.current) { event.preventDefault(); event.returnValue = '' } }
  window.addEventListener('ledger:leave', leave); window.addEventListener('beforeunload', unload)
  return () => { window.removeEventListener('ledger:leave', leave); window.removeEventListener('beforeunload', unload) }
 }, [context])
 const discardAndLeave = () => { const go = pendingLeave; if (stateRef.current) accept(stateRef.current, true); setPendingLeave(null); go?.() }
 const saveAndLeave = async () => { try { await save(); if (dirtyNow()) return; const go = pendingLeave; setPendingLeave(null); go?.() } catch {   } }
 return { server: owner.current === context ? server : null, draft: owner.current === context ? draft : null, catalog, loading: owner.current !== context || loading, saving, busy, error, fieldFailure, conflict, uncertain, dirty: dirtyNow(), change, save, commit, reload: load, pendingLeave, stay: () => setPendingLeave(null), discardAndLeave, saveAndLeave }
}
