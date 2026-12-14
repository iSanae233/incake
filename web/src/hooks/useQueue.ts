 

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { useCorrectionRead } from './useCorrectionRead'
import { useCorrectionIntent, correctionRequired } from './useCorrectionIntent'
import { corrections } from '../api/corrections'
import type { Correction, CorrectionOperation } from '../api/correctionTypes'
import { readContext, subscribeReads } from '../api/readCache'

import { useReadRefresh } from '../api/useRead'
import { queueApi } from '../api/queue'
import { transferBridges, type BridgePreview } from '../api/transferBridges'
import { ApiError, publicErrorMessage } from '../api/errors'
import type { BalanceWriteResult, Decision, QueueDoc, RuleEffect } from '../api/types'

type SaveState = 'idle' | 'saving' | 'saved' | 'error' | 'conflict' | 'refreshing' | 'refresh_error'
type ReadState = 'loading' | 'ready' | 'error'

function readableError(error: unknown) {
  return publicErrorMessage(error, '暂时无法读取待核对记录，请重试。')
}

interface QueueWriteEcho {
  cleared: string[]
  needsReapply: boolean
  queue?: QueueDoc
  committedView?: QueueDoc
  ruleEffects?: RuleEffect[]
  rule?: boolean
}

function applyBalanceReceipt(doc: QueueDoc, values: Record<string, string | string[]>, saved: BalanceWriteResult): QueueDoc | null {
  const view = saved?.balance_view
  if (!view || view.month !== doc.month || view.base_rev !== doc.rev || !saved.rev || view.rev !== saved.rev
      || !Array.isArray(view.rows) || view.rows.length !== Object.keys(values).length
      || !Array.isArray(saved.pending_balances) || saved.counts?.pending_balances !== saved.pending_balances.length) return null
  const updated = new Map<string, typeof view.rows[number]>()
  for (const row of view.rows) {
    if (!row || !Object.hasOwn(values, row.account) || updated.has(row.account) || !row.verification
        || !['missing', 'interim_unconfirmed', 'needs_confirmation', 'period_end_confirmed'].includes(row.verification.status)) return null
    const prior = doc.manual_rows.find(item => item.account === row.account)
    if (!prior || prior.multi !== Array.isArray(row.value)
        || !(typeof row.value === 'string' || Array.isArray(row.value) && row.value.every(item => typeof item === 'string'))) return null
    updated.set(row.account, row)
  }
  return { ...doc, rev: saved.rev, counts: { ...doc.counts, pending_balances: saved.pending_balances.length },
    manual_rows: doc.manual_rows.map(row => {
      const next = updated.get(row.account)
      return next ? { ...row, value: next.value, verification: next.verification } : row
    }) }
}

export function useQueue(month: string, draftScope?: { correctionId: string | null; operationId: string | null; includeClassified?: boolean }) {
  const context = useSyncExternalStore(subscribeReads, readContext)
  const [sessionCorrection, setSessionCorrection] = useState<{ context: number; month: string; id: string } | null>(null)
  const explicitId = draftScope?.correctionId ?? null
  const includeClassified = draftScope?.includeClassified === true
  const correctionId = explicitId ?? (sessionCorrection?.context === context && sessionCorrection.month === month ? sessionCorrection.id : null), operationId = draftScope?.operationId ?? null
  const correction = useCorrectionRead(correctionId)
  const receipt = useRef({id:correctionId,current:correction.receiptCurrent})
  receipt.current = {id:correctionId,current:correction.receiptCurrent}
  const currentCorrection = useRef<Correction | null>(null), seenCorrection = useRef<Correction | null>(null)
  const owner = useRef({ context, month })
  if (owner.current.context !== context || owner.current.month !== month || currentCorrection.current && currentCorrection.current.id !== correctionId) {
    currentCorrection.current = null; seenCorrection.current = null; owner.current = { context, month }
  }
  if (correction.data && correction.data.correction !== seenCorrection.current) { currentCorrection.current = correction.data.correction; seenCorrection.current = correction.data.correction }
  const currentQueueOperation = (kind: 'queue_decisions' | 'queue_balances' = 'queue_decisions') => {
    const matches = currentCorrection.current?.operations.filter(operation => operation.type === kind && operation.month === month && (!operationId || operation.operation_id === operationId)) ?? []
    return matches.length === 1 ? matches[0] : undefined
  }
  const staged = currentQueueOperation(), stagedBalances = currentQueueOperation('queue_balances')
  const saveCorrection = useCorrectionIntent()
  const [doc, setDoc] = useState<QueueDoc | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [save, setSave] = useState<SaveState>('idle')
  const [saveErr, setSaveErr] = useState<string | null>(null)
  const [saveField, setSaveField] = useState<string | null>(null)
  const [echo, setEcho] = useState<QueueWriteEcho | null>(null)
   
  const scope = useMemo(() => ({
    active: false,
    doc: null as QueueDoc | null,
    lastGood: null as QueueDoc | null,
    chain: Promise.resolve(),
    pending: 0,
    generation: 0,
    accepted: false,
    refreshFailed: false,
    receiptIdentity: null as object | null,
    receipt: null as QueueWriteEcho | null,
  }), [month, context, explicitId, operationId])
  const [readState, setReadState] = useState<{ scope: typeof scope; status: ReadState }>({ scope, status: 'loading' })

  const enqueue = useCallback((job: () => Promise<void>) => {
    scope.chain = scope.chain.then(async () => {
      if (scope.active) await job()
    })
    return scope.chain
  }, [scope])

  const adopt = useCallback((next: QueueDoc) => {
    if (!scope.active) return
    setReadState({ scope, status: 'ready' })
    scope.doc = next
    scope.lastGood = next
    setDoc(next)
    setErr(null)
    scope.refreshFailed = false
    if (scope.accepted) {
      scope.accepted = false
      setSave('saved')
    }
  }, [scope])

  const read = useCallback(async () => {
    setReadState((previous) => previous.scope === scope && previous.status === 'loading'
      ? previous : { scope, status: 'loading' })
    let next: QueueDoc
    try { next = await queueApi.queue(month, includeClassified) } catch (error) {
      if (scope.active) setReadState({ scope, status: 'error' })
      throw error
    }
    adopt(next)
  }, [month, scope, includeClassified, adopt])

   
  const reload = useCallback(() => {
    let resolveResult: (doc: QueueDoc | null) => void = () => {}
    const result = new Promise<QueueDoc | null>((resolve) => { resolveResult = resolve })
    scope.chain = scope.chain.then(async () => {
      if (!scope.active) {
        resolveResult(null)
        return
      }
      try {
        await read()
        resolveResult(scope.doc)
      } catch (e) {
        if (scope.active) {
          setErr(readableError(e))
          scope.refreshFailed = true
          scope.generation += 1
          if (scope.accepted) setSave('refresh_error')
        }
        resolveResult(null)
      }
    })
    return result
  }, [read, scope])
  useReadRefresh(reload)

  useEffect(() => {
    scope.active = true
    setEcho(null)
    setSave('idle')
    setSaveErr(null)
    setSaveField(null)
    setErr(null)
    void reload()
    return () => { scope.active = false }
  }, [reload, scope])

  const write = useCallback((send: (rev: string) => Promise<QueueWriteEcho | null>,
    accepted?: () => void) => {
    if (correctionId && (receipt.current.id !== correctionId || !receipt.current.current)) return Promise.resolve(false)
    if (explicitId && (!currentCorrection.current?.allowed_actions.includes('edit') || !currentQueueOperation() && !currentQueueOperation('queue_balances'))) {
      setSaveErr('该更正草稿目前不可修订，请返回更正记录核对。'); return Promise.resolve(false)
    }
    if (scope.refreshFailed) return Promise.resolve(false)
    const generation = scope.generation
    scope.pending += 1
    setSave('saving')
    setSaveErr(null)
    setSaveField(null)
    if (!scope.accepted) setEcho(null)
    let succeeded = false
    const operation = enqueue(async () => {
       
      if (generation !== scope.generation || scope.refreshFailed) {
        scope.pending -= 1
        return
      }
      if (correctionId && (receipt.current.id !== correctionId || !receipt.current.current)) {
         
         
        scope.pending -= 1
        scope.generation += 1
        setSave(scope.accepted ? 'refresh_error' : 'error')
        setSaveErr('更正结果尚待核实，请重新读取后再保存。')
        return
      }
      let writeAccepted = false
      try {
        setEcho(null)
        if (!scope.doc) await read()
        if (!scope.active || !scope.doc) return
        const receipt = await send(scope.doc.rev)
        if (!scope.active || readContext() !== context) return
        writeAccepted = true
        scope.accepted = true
        scope.receiptIdentity = {}
        scope.receipt = receipt
        accepted?.()
        setEcho(receipt)
        setSave('refreshing')
         
         
        if (receipt?.committedView) adopt(receipt.committedView)
        else await read()
        if (scope.active && scope.doc) {
          setSave(scope.pending > 1 ? 'saving' : 'saved')
          succeeded = true
        }
      } catch (e) {
        if (!scope.active) return
        const ae = e as ApiError
        if (correctionRequired(e)) {
          const suggested = (ae.body as { suggested_operation?: CorrectionOperation | null })?.suggested_operation
          if (!suggested) { setSave('error'); setSaveErr(ae.detail); return }
          try {
            if (currentCorrection.current) {
              const existing = currentCorrection.current
              const matching = existing.operations.filter(operation => operation.type === suggested.type && 'month' in operation && 'month' in suggested && operation.month === suggested.month && (!operationId || operation.operation_id === operationId))
              if (matching.length > 1) throw new ApiError(409, '本批有多个同月事项，请从更正记录选择要修订的项目。')
              const original = matching[0]
              let replacement = suggested
              if (original?.type === 'queue_balances' && suggested.type === 'queue_balances') replacement = { ...suggested, balances: { ...original.balances, ...suggested.balances } }
              if (original?.type === 'queue_decisions' && suggested.type === 'queue_decisions') replacement = { ...suggested, decisions: { ...original.decisions, ...suggested.decisions } }
              const operations = original ? existing.operations.map(operation => operation.operation_id === original.operation_id ? { ...replacement, operation_id: original.operation_id } : operation) : [...existing.operations, replacement]
              const result = await corrections.save(existing.id, existing.revision, { reason: existing.reason, operations })
              if (!scope.active) return
              currentCorrection.current = result.correction
            } else {
              const result = await saveCorrection(suggested)
              if (!scope.active) return
              currentCorrection.current = result; setSessionCorrection({ context, month, id: result.id })
            }
            setEcho(null); setSave(scope.pending > 1 ? 'saving' : 'saved'); setSaveErr(null); succeeded = true
          } catch (failure) { if (scope.active) { setSave('error'); setSaveErr(readableError(failure)) } }
          return
        }
        if (writeAccepted) {
          scope.generation += 1
          scope.refreshFailed = true
          setSave('refresh_error')
          setErr(readableError(e))
          return
        }
        scope.generation += 1
        scope.doc = null
        setEcho(null)
        const body = ae.body as { code?: string; reason?: string; detail?: string; field?: string } | null
        const conflict = ae.status === 409 && (body?.code === 'queue_revision_conflict'
          || (!body?.code && body?.reason === 'conflict'))
        setSave(conflict ? 'conflict' : 'error')
        setSaveErr(conflict && (typeof body?.detail !== 'string' || !body.detail.trim())
          ? '这条记录已更新，请核对最新内容后再保存。'
          : readableError(e))
        setSaveField((ae.body as { field?: string } | null)?.field ?? null)
        try { await read() } catch (failure) {
          if (scope.active) { scope.refreshFailed = true; setErr(readableError(failure)) }
        }
      } finally {
        scope.pending -= 1
      }
    })
     
     
    return operation.then(() => succeeded, () => false)
  }, [enqueue, read, adopt, scope, correctionId, explicitId, operationId, saveCorrection, context, month])

   
  const patch = useCallback((id: string, d: Decision | null, accepted?: () => void) => write(async (rev) => {
    const operation = currentQueueOperation()
    const decisions = operation?.type === 'queue_decisions' ? { ...operation.decisions, [id]: d } : { [id]: d }
    const out = await queueApi.patchQueue(month, rev, decisions, includeClassified)
    const view = out.queue
    const committedView = out.queue_view === (includeClassified ? 'classified' : 'review')
      && view?.month === month && Boolean(out.rev) && view.rev === out.rev
      && Array.isArray(view.groups) && Array.isArray(view.manual_rows) && Array.isArray(view.auto_rows)
      && typeof view.counts?.unresolved === 'number' && Array.isArray(view.transfer_accounts)
      && Object.keys(decisions).every(id => typeof out.resolved?.[id] === 'boolean'
        && view.groups.some(group => group.id === id && group.resolved === out.resolved[id]))
      ? view : undefined
    return { committedView, cleared: out.cleared, needsReapply: out.needs_reapply, queue: out.queue,
      ruleEffects: out.rule_effects, rule: Boolean(d?.add_rule?.length) }
  }, accepted), [month, write, correctionId, includeClassified])

   
   
  const saveBridge = useCallback((preview: BridgePreview) => {
    if (correctionId) return Promise.resolve(false)
    return write(async () => {
      const out = await transferBridges.save(month, preview, includeClassified)
      if ('replayed' in out) return null
      return { cleared: out.cleared, needsReapply: out.needs_reapply, queue: out.queue }
    })
  }, [month, write, correctionId, includeClassified])

  const putBalances = useCallback((balances: Record<string, string | string[]>) =>
    write(async (rev) => {
      const operation = currentQueueOperation('queue_balances')
      const values = operation?.type === 'queue_balances' ? { ...operation.balances, ...balances } : balances
      const before = scope.doc
      const saved = await queueApi.putBalances(month, rev, values)
      const view = before && before === scope.doc && before.rev === rev ? applyBalanceReceipt(before, values, saved) : null
      return view ? { committedView: view, cleared: [], needsReapply: false } : null
    }), [month, write, correctionId, scope])

  const pendingReceipt = useCallback(() => scope.active && scope.accepted ? scope.receiptIdentity : null, [scope])
  const currentReceipt = useCallback(() => scope.active && !currentCorrection.current ? scope.receiptIdentity : null, [scope])
  return { pendingReceipt, currentReceipt, doc: doc === scope.doc ? doc : scope.lastGood, err: err ?? (correctionId ? correction.error : null) ?? (explicitId && correction.data && !staged && !stagedBalances ? '当前草稿没有对应的确认或余额项目，请返回更正记录核对。' : null), save, saveErr, saveField, echo,
           staging: Boolean(explicitId), draftMode: Boolean(correctionId), stagedDecisions: staged?.type === 'queue_decisions' ? staged.decisions : null,
           stagedBalances: stagedBalances?.type === 'queue_balances' ? stagedBalances.balances : null, draftSaved: currentCorrection.current?.id === correctionId ? correctionId : null,
           readState: correctionId && correction.busy ? 'loading' : readState.scope === scope ? readState.status : 'loading',
           refreshRequired: scope.accepted,
           clearSaveError: () => { setSaveErr(null); setSaveField(null) },
           dismissEcho: () => setEcho(null), patch, putBalances, saveBridge, reload,
           currentDoc: () => scope.active ? scope.doc : null }
}
