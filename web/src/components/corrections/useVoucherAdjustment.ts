import { useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { voucherAdjustments, voucherPath, type VoucherProjectionQuery } from '../../api/corrections'
import type { VoucherAdjustmentChanges, VoucherAdjustmentInspection, VoucherAdjustmentIntent, VoucherView } from '../../api/correctionTypes'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import type { WriteReceipt } from '../../api/contracts/writeReceipt'
import { ANNOTATE, checkedReceipt, checkedScope, invalidateVoucherMetadataReads, requirePresentReadback, unverifiedReceipt,
  type ReceiptScope } from '../../api/ownedReceipt'
import { acceptRead, invalidateReadPaths, readContext, readRefreshActive } from '../../api/readCache'

interface Attempt {
  context: number
  signature: string
  intent: VoucherAdjustmentIntent
  inspection: VoucherAdjustmentInspection
  key: string
  binding?: ReceiptScope
  sent?: boolean
  receipt?: WriteReceipt
}

function noteReceipt(raw: unknown, active: Attempt, binding: ReceiptScope) {
  const result = checkedReceipt(raw, binding, ANNOTATE, active.key, null)
  if (result.outcome !== 'committed' || result.effect !== 'metadata' || result.execution_id !== null ||
      result.invalidations.some(tag => tag.domain !== 'vouchers' || tag.scope !== binding.target.id ||
        tag.revision !== result.revision)) throw unverifiedReceipt()
  return result
}

export function useVoucherAdjustment({ voucher, changes, projection, onSaved, onDraft }: {
  voucher: VoucherView | null; changes: VoucherAdjustmentChanges; projection?: VoucherProjectionQuery
  onSaved: () => void; onDraft: (id: string, next: 'preview' | 'none') => void
}) {
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<{ field?: string; detail: string; status?: number; current_ref?: VoucherRef } | undefined>()
  const writing = useRef(false)
  const attempt = useRef<Attempt | null>(null)
  const save = async () => {
    if (!voucher?.edit_form.available || writing.current || readRefreshActive()) return
    const context = readContext()
    const intent: VoucherAdjustmentIntent = { target: voucher.voucher_ref, version: voucher.edit_form.version, changes, ...projection }
    const signature = JSON.stringify({ context, intent })
    writing.current = true; setBusy(true); setFailure(undefined)
    try {
      const prior = attempt.current
      if (prior && (prior.context !== context || prior.signature !== signature && !(prior.binding && prior.sent))) attempt.current = null
      if (!attempt.current) {
        const inspection = await voucherAdjustments.inspect(intent, !projection)
        if (context !== readContext()) return
        if (inspection.outcome === 'noop' && inspection.next_action === 'none') { onSaved(); return }
        const metadata = inspection.outcome === 'metadata_only' && inspection.next_action === 'save'
          && inspection.impact.status === 'known' && inspection.impact.notice === null
        const preview = inspection.outcome === 'preview_required' && inspection.next_action === 'preview'
        const draftOnly = inspection.outcome === 'draft_only' && Boolean(projection) && inspection.next_action === 'save'
          && inspection.impact.status === 'known' && inspection.impact.notice === null
        if ((!metadata && !preview && !draftOnly) || metadata && projection || !inspection.plan_token) throw new ApiError(409, '未能确认保存方式，请重新核对这笔凭证。')
        attempt.current = { context, signature, intent, inspection, key: crypto.randomUUID(),
          binding: metadata ? checkedScope(inspection.receipt_scope, 'voucher_annotation') : undefined }
      }
      const active = attempt.current
      if (active.binding) {
        const binding = active.binding
         
         
         
        let view = active.sent ? await voucherAdjustments.observe(active.intent.target.locator, active.key) : null
        if (context !== readContext()) return
        if (view?.receipt) active.receipt = noteReceipt(view.receipt, active, binding)
        if (!active.receipt) {
          if (active.signature !== signature) throw unverifiedReceipt()
          active.sent = true
          const reply = await voucherAdjustments.save(active.intent, active.inspection.plan_token, active.key, binding)
          if (context !== readContext()) return
          active.receipt = noteReceipt(reply.receipt, active, binding)
          view = null
        }
        view ??= await voucherAdjustments.observe(active.intent.target.locator, active.key)
        if (context !== readContext()) return
        requirePresentReadback(active.receipt, view.observation, binding)
        if (!view.voucher_ref || view.voucher_ref.entry_id !== active.intent.target.entry_id ||
            view.voucher_ref.source !== active.intent.target.source || view.as_issued) throw unverifiedReceipt()
        invalidateVoucherMetadataReads()
        acceptRead(voucherPath(active.intent.target.locator), view)
        acceptRead(voucherPath(view.voucher_ref.locator), view)
        attempt.current = null
        if (active.signature === signature) onSaved()
        else throw new ApiError(409, '上一笔备注已核实，请重新打开凭证后保存新的修改。')
        return
      }

      const result = await voucherAdjustments.save(active.intent, active.inspection.plan_token, active.key)
      if (context !== readContext()) return
      if (result.outcome === 'unchanged') onSaved()
      else if (result.outcome === 'draft' && (result.next_action === 'preview' || result.next_action === 'none')) {
        if (projection && result.correction_id !== projection.correction_id) throw new ApiError(409, '保存结果不属于当前更正，请重新核对。')
        invalidateReadPaths('/api/corrections')
        onDraft(result.correction_id, result.next_action)
      } else throw new ApiError(0, '保存结果尚未核实，请重试读取处理结果。')
    } catch (e) {
      if (context !== readContext()) return
      const error = e instanceof ApiError ? e : unverifiedReceipt()
      const body = error.body as { field?: string; current_ref?: VoucherRef } | null
      setFailure({ field: body?.field, detail: error.detail, status: error.status, current_ref: body?.current_ref })
      if (error.status >= 400 && error.status < 500 && !attempt.current?.binding) attempt.current = null
    } finally { writing.current = false; setBusy(false) }
  }
  return { busy, failure, save, isSaving: () => writing.current, clearError: () => setFailure(undefined) }
}
