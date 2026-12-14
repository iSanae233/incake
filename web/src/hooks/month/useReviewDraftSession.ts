import { useRef, useEffect, useCallback, useState } from 'react'
import { isApprovedPurpose } from '../../components/ApprovedPurpose'
import { equalValue,newDraft,projection,reconcileDraft,refundNeedsReview, type ReviewDraft } from '../../components/transactions/reviewDraft'
import type { QueueGroup } from '../../api/types'
import type { ReviewWriteGuard, ReviewWriteIssue } from '../../lib/reviewWriteGuard'
import { scrollElementIntoView } from '../../lib/scroll'
import { useQueue } from '../useQueue'
import type { BridgePreview } from '../../api/transferBridges'




export function useReviewDraftSession({q,formScope,onChanged,onWriteGuard,onWriteIssue,onOpen,onReveal}: {
  q: ReturnType<typeof useQueue>; formScope: string; onChanged?:()=>void;
  onWriteGuard?:(guard:ReviewWriteGuard|null)=>void; onWriteIssue?:(issue:ReviewWriteIssue|null)=>void;
  onOpen:(id:string)=>void; onReveal:(id:string)=>boolean
}) {
  const drafts = useRef(new Map<string, Map<string, ReviewDraft>>())
  const activation = useRef({ month: formScope, token: {} })
  if (activation.current.month !== formScope) activation.current = { month: formScope, token: {} }
  const pageMounted = useRef(true)
  useEffect(() => { pageMounted.current = true; return () => { pageMounted.current = false } }, [])
  const activeToken = activation.current.token
  if (!drafts.current.has(formScope)) drafts.current.set(formScope, new Map())
  const monthDrafts = drafts.current.get(formScope)!
  const notifiedReceipts = useRef(new Set<object>())
  const notifyReadback = (receipt: object | null, token: object) => {
    if (!pageMounted.current || activation.current.token !== token || !receipt || notifiedReceipts.current.has(receipt)) return
    notifiedReceipts.current.add(receipt)
    onChanged?.()
  }
  const submission = useRef<{ id: string; epoch: number; token: object } | null>(null)
  const formGroup = (group: QueueGroup): QueueGroup => q.stagedDecisions && Object.hasOwn(q.stagedDecisions, group.id) ? { ...group, decision: q.stagedDecisions[group.id] ?? {} } : group
  for (const sourceGroup of q.doc?.groups ?? []) {
    const group = formGroup(sourceGroup)
    const entry = monthDrafts.get(group.id)
    if (entry && q.draftMode && q.stagedDecisions && Object.hasOwn(q.stagedDecisions, group.id) && equalValue(entry.draft, group.decision)) {
      entry.baseline = projection(group); entry.dirty = false; entry.saved = true; entry.acceptedEpoch = null
    }
    if (entry && isApprovedPurpose(group) && (entry.dirty || entry.picked || entry.teach || entry.conflict || entry.acceptedEpoch !== null))
      monthDrafts.set(group.id, newDraft(group, entry.epoch + 1))
    else if (entry) reconcileDraft(entry, group, !q.refreshRequired && !q.err)
    else monthDrafts.set(group.id, newDraft(group))
  }
  const busy = q.save === 'saving' || q.save === 'refreshing'
  const revealGroup = useRef(onReveal)
  revealGroup.current = onReveal
  const balanceGuard = useRef<ReviewWriteGuard | null>(null)
  const sourceGuard = useRef<ReviewWriteGuard | null>(null)
  const bridgeGuard = useRef<ReviewWriteGuard | null>(null)
  const localWrites = useRef(0)
  const writeState = useRef({ q, monthDrafts })
  writeState.current = { q, monthDrafts }
  const publishCallback = useRef(onWriteIssue)
  publishCallback.current = onWriteIssue
  const lastPublished = useRef('')
  const readOrdinary = (bridgeReadback = false): ReviewWriteIssue | null => {
      const { q: queue, monthDrafts: drafts } = writeState.current
      if (localWrites.current || queue.save === 'saving' || queue.save === 'refreshing')
        return { kind: 'saving', message: '正在保存本页修改，请稍候。' }
      if (queue.refreshRequired || queue.save === 'refresh_error')
        return { kind: 'readback', message: '保存结果尚待核实，请先重新读取核对记录。' }
      const entry = [...drafts].find(
        ([, draft]) => draft.dirty || draft.conflict || draft.readbackMissing
      )
      if (entry)
        return {
          kind: entry[1].conflict ? 'conflict' : 'dirty',
          message: '先保存本页修改。',
          target: entry[0]
        }
      const balance = balanceGuard.current?.read()
      if (balance) return balance
      const source = sourceGuard.current?.read()
      if (source) return source
      if (queue.err || (queue.save === 'conflict' && !(bridgeReadback && queue.currentDoc())))
        return { kind: 'readback', message: '请先核对最新记录，再继续入账。' }
      if (!queue.doc || queue.readState !== 'ready')
        return { kind: 'loading', message: '正在读取核对记录，请稍候。' }
      return null
  }
  const guard = useRef<ReviewWriteGuard>({
    read: () => readOrdinary() ?? bridgeGuard.current?.read() ?? null,
    focus: () => {
      const issue = guard.current.read()
      if (issue?.target && writeState.current.monthDrafts.has(issue.target)) {
        const orphan = [...document.querySelectorAll<HTMLElement>('[data-local-orphan]')].find(
          (n) => n.dataset.localOrphan === issue.target
        )
        if (orphan) {
          scrollElementIntoView(orphan)
          orphan.focus({ preventScroll: true })
        } else revealGroup.current(issue.target)
      } else if (sourceGuard.current?.read()) sourceGuard.current.focus()
      else if (balanceGuard.current?.read()) balanceGuard.current.focus()
      else if (bridgeGuard.current?.read()) bridgeGuard.current.focus()
      else {
        const host = document.getElementById('rv-head')
        if (host) {
          scrollElementIntoView(host)
          host.focus({ preventScroll: true })
        }
      }
    },
    discard: () => {
      for (const [id, draft] of writeState.current.monthDrafts) {
        const current = writeState.current.q.currentDoc()?.groups.find((g) => g.id === id)
        if (current) Object.assign(draft, newDraft(current, draft.epoch + 1))
        else writeState.current.monthDrafts.delete(id)
      }
      balanceGuard.current?.discard()
      sourceGuard.current?.discard()
      bridgeGuard.current?.discard()
    }
  })
  const publishWriteIssue = useCallback(() => {
    const issue = guard.current.read(),
      signature = JSON.stringify(issue)
    if (signature !== lastPublished.current) {
      lastPublished.current = signature
      publishCallback.current?.(issue)
    }
  }, [])
  const registerSourceGuard = useCallback(
    (next: ReviewWriteGuard | null) => {
      sourceGuard.current = next
      publishWriteIssue()
    },
    [publishWriteIssue]
  )
  const registerBalanceGuard = useCallback(
    (next: ReviewWriteGuard | null) => {
      balanceGuard.current = next
      publishWriteIssue()
    },
    [publishWriteIssue]
  )
  const registerBridgeGuard = useCallback((next: ReviewWriteGuard | null) => {
    bridgeGuard.current = next
    publishWriteIssue()
  }, [publishWriteIssue])
  useEffect(() => {
    onWriteGuard?.(guard.current)
    return () => {
      onWriteGuard?.(null)
      publishCallback.current?.(null)
    }
  }, [onWriteGuard])
  useEffect(publishWriteIssue)
  const currentError = (id: string) => submission.current?.id === id
    && submission.current.token === activeToken
    && submission.current.epoch === monthDrafts.get(id)?.epoch ? q.saveErr : null
  const undoGroup = (id: string) => {
    const entry = monthDrafts.get(id)
    if (!entry) return
    const epoch = entry.epoch
    submission.current = { id, epoch, token: activeToken }
    onOpen(id)
    localWrites.current++; publishWriteIssue()
    void q.patch(id, null, () => {
      if (activation.current.token === activeToken && entry.epoch === epoch)
        entry.acceptedEpoch = epoch
    }).then((ok) => { if (ok) notifyReadback(q.currentReceipt(), activeToken) }).finally(() => { localWrites.current--; publishWriteIssue() })
  }
  const [queueReloadPending, setQueueReloadPending] = useState(false)
  const queueReloadCount = useRef(0)
  const reloadQueue = useCallback(async () => {
    const receipt = q.pendingReceipt()
    const token = activeToken
    queueReloadCount.current++
    setQueueReloadPending(true)
    try {
      const fresh = await q.reload()
      if (fresh && receipt) notifyReadback(receipt, token)
      return fresh
    } finally {
      queueReloadCount.current--
      if (queueReloadCount.current === 0) setQueueReloadPending(false)
    }
  }, [q.reload, q.pendingReceipt, activeToken, onChanged])
  const editingGroup = (id: string) => {
    onOpen(id); publishWriteIssue(); if (submission.current?.id === id) q.clearSaveError()
  }
  const decideGroup = (id: string, decision: import('../../api/types').Decision) => {
    onOpen(id)
    const entry = monthDrafts.get(id)!, epoch = entry.epoch
    submission.current = {id, epoch, token:activeToken}
    localWrites.current++; publishWriteIssue()
    return q.patch(id, decision, () => {
      if (activation.current.token === activeToken && entry.epoch === epoch) entry.acceptedEpoch = epoch
    }).then(ok => {
      if (activation.current.token !== activeToken) return null
      const saved = ok ? q.currentDoc()?.groups.find(item => item.id === id) ?? null : null
      if (saved) reconcileDraft(entry,saved,true)
      if (ok) notifyReadback(q.currentReceipt(),activeToken)
      return saved
    }).finally(() => {localWrites.current--; publishWriteIssue()})
  }
  const saveBridge = async (preview: BridgePreview) => {
    if (readOrdinary(true) || q.draftMode) return false
    submission.current = null
    localWrites.current++; publishWriteIssue()
    try {
      const ok = await q.saveBridge(preview)
      if (ok) notifyReadback(q.currentReceipt(), activeToken)
      return ok
    } finally { localWrites.current--; publishWriteIssue() }
  }
  const saveBalances = (values: Record<string,string|string[]>) => {
    submission.current = null
    return q.putBalances(values).then(ok => {if(ok) notifyReadback(q.currentReceipt(),activeToken); return ok})
  }
  const submittedId = submission.current?.token === activeToken ? submission.current.id : null
  const submittedGroup = submittedId ? q.doc?.groups.find(group => group.id === submittedId) : null
  const refundSaveStatus = submittedId && monthDrafts.get(submittedId)?.readbackMissing
    ? 'readback' : submittedGroup && refundNeedsReview(submittedGroup) ? 'unresolved' : null
  const identityStillNeedsReview = Boolean(submittedGroup?.identity_recheck && !submittedGroup.resolved)
  return {entries:monthDrafts,formGroup,busy,hasSubmission:Boolean(submission.current),currentError,refundSaveStatus,identityStillNeedsReview,
    undoGroup,decideGroup,editingGroup,saveBalances,saveBridge,bridgeBlocked: Boolean(readOrdinary(true)),queueReloadPending,reloadQueue,
    registerSourceGuard,registerBalanceGuard,registerBridgeGuard,publishWriteIssue}
}
