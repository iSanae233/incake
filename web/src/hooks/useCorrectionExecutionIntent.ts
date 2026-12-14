import { useEffect, useRef, useState } from 'react'
import { corrections } from '../api/corrections'
import { ApiError, publicErrorMessage } from '../api/errors'
import type { CorrectionPreview } from '../api/correctionTypes'
import type { WriteReceipt } from '../api/contracts/writeReceipt'
import { checkedReceipt, checkedScope, EXECUTE, invalidateVoucherMetadataReads, requirePresentReadback, unverifiedReceipt,
  type ReceiptScope } from '../api/ownedReceipt'
import { invalidateReadPaths, invalidateReads, readContext, savedView, setFinancialReadThrough } from '../api/readCache'
import { useViewState } from '../api/useRead'

interface ExecutionIntent {
  context: number
  binding: ReceiptScope
  key: string
  revision: string
  preview: CorrectionPreview
  executionId: string | null
  canRetry: boolean
}

export function useCorrectionExecutionIntent(id: string | null, settled: (result: WriteReceipt) => void,
  state?: string) {
  const storage = 'correction.execute:' + (id ?? '')
  const [pending, setPending] = useViewState<ExecutionIntent | null>(storage, null)
  const [checking, setChecking] = useState(false)
  const [readError, setReadError] = useState<string | null>(null)
  const checkingNow = useRef(false)
  const afterRead = useRef(settled); afterRead.current = settled
  const current = (op: ExecutionIntent) =>
    op.context === readContext() && savedView<ExecutionIntent | null>(storage, null)?.key === op.key
  const owner = (op: ExecutionIntent) => 'receipt:' + op.binding.target.id + ':' + op.key

  function resultOf(op: ExecutionIntent, raw: unknown) {
    const result = checkedReceipt(raw, op.binding, EXECUTE, op.key, op.executionId)
    if (result.outcome !== 'rejected' && (!result.execution_id ||
        result.effect !== 'financial' && result.effect !== 'metadata')) throw unverifiedReceipt()
    return result
  }

  function finish(op: ExecutionIntent, result: WriteReceipt) {
    setFinancialReadThrough(false, owner(op))
    setPending(null)
    if (result.outcome === 'committed') {
      if (result.effect === 'financial') invalidateReads()
      else {
        invalidateReadPaths('/api/corrections')
        invalidateVoucherMetadataReads()
      }
    }
    setReadError(result.error?.detail ?? null)
    afterRead.current(result)
  }

  async function check() {
    const active = savedView<ExecutionIntent | null>(storage, null)
    if (!id || !active || !current(active) || checkingNow.current) return
    checkingNow.current = true; setChecking(true)
    try {
      const value = await corrections.executionObservation(id, active.key)
      if (!current(active)) return
      const observed = checkedScope(value.receipt_scope, 'correction', id)
      const latest = savedView<ExecutionIntent | null>(storage, null)!
      if (observed.ledger !== latest.binding.ledger) throw unverifiedReceipt()
      if (value.receipt === null) {
        if (!latest.executionId && !latest.canRetry) setPending({ ...latest, canRetry: true })
        return
      }
      const receipt = resultOf(latest, value.receipt)
      if (receipt.outcome === 'accepted') {
        if (latest.executionId !== receipt.execution_id || latest.canRetry) {
          setPending({ ...latest, executionId: receipt.execution_id, canRetry: false })
        }
        setReadError(null)
        return
      }
      if (receipt.outcome === 'committed') {
        const required = receipt.effect === 'financial' ? ['all'] : ['corrections', 'vouchers']
        if (receipt.invalidations.length !== required.length ||
            !required.every(domain => receipt.invalidations.some(tag => tag.domain === domain &&
              tag.scope === latest.binding.ledger && tag.revision === receipt.revision))) throw unverifiedReceipt()
        requirePresentReadback(receipt, value.observation, latest.binding)
      }
      finish(latest, receipt)
    } catch (error) {
      if (current(active)) setReadError(publicErrorMessage(error, unverifiedReceipt().detail))
    } finally { checkingNow.current = false; setChecking(false) }
  }

  const checkNow = useRef(check); checkNow.current = check
  useEffect(() => {
    if (!pending) return
    const timer = window.setInterval(() => { void checkNow.current() }, 1100)
    return () => window.clearInterval(timer)
  }, [pending?.key])
  useEffect(() => {
    if (pending && (state === 'completed' || state === 'failed' || state === 'recovery_required')) void checkNow.current()
  }, [pending?.key, state])

  async function send(op: ExecutionIntent) {
    if (!id || !current(op)) return
    const reply = await corrections.execute(id, op.revision, op.preview, op.key, op.binding)
    if (!current(op)) return
    const latest = savedView<ExecutionIntent | null>(storage, null)!
    const receipt = resultOf(latest, reply.receipt)
    if (receipt.outcome === 'rejected') finish(latest, receipt)
    else setPending({ ...latest, executionId: receipt.execution_id, canRetry: false })
    return reply
  }

  async function start(revision: string, preview: CorrectionPreview, key: string) {
    if (!id || savedView(storage, null)) throw unverifiedReceipt()
    const context = readContext()
    const status = await corrections.executionObservation(id)
    if (context !== readContext()) return
    const binding = checkedScope(status.receipt_scope, 'correction', id)
    if (status.correction?.id !== id || status.correction.revision !== revision ||
        status.preview?.preview_id !== preview.preview_id) throw unverifiedReceipt()
    const active = { context, binding, key, revision, preview, executionId: null, canRetry: false }
    setPending(active)
    setFinancialReadThrough(preview.accounting_effect?.financial_changed !== false, owner(active))
    return sendAndVerify(active)
  }

  async function sendAndVerify(active: ExecutionIntent) {
    try { return await send(active) }
    catch (error) {
      if (!current(active)) return
      const body = error instanceof ApiError ? error.body as { receipt?: unknown } | null : null
      if (body?.receipt) {
        try {
          const latest = savedView<ExecutionIntent | null>(storage, null)!
          const rejected = resultOf(latest, body.receipt)
          if (rejected.outcome === 'rejected' && rejected.execution_id === null) {
            finish(latest, rejected)
            return
          }
        } catch {   }
      }
      setReadError(publicErrorMessage(error, unverifiedReceipt().detail))
    } finally { void check() }
  }

  async function retrySame() {
    const active = savedView<ExecutionIntent | null>(storage, null)
    if (!active || !active.canRetry || active.executionId) return
    setPending({ ...active, canRetry: false })
    return sendAndVerify(active)
  }

  return { pending, readError, checking, check, start, retrySame }
}
