import { useI18n } from "../../i18n"
import { useEffect, useState } from 'react'
import type { CreateEntryInput } from '../../api/types'
import type { VoucherAdjustmentChanges, VoucherView } from '../../api/correctionTypes'
import { corrections, correctionOptionsPath, type VoucherProjectionQuery } from '../../api/corrections'
import { useRead } from '../../api/useRead'
import { Field } from '../Field'
import { TransactionForm } from '../TransactionForm'
import { Input } from '../ui/input'
import { Banner } from '../layout/Banner'
import { ManualTransactionFields } from '../ManualTransactionFields'
import { VoucherDecisionEditor } from '../transactions/VoucherDecisionEditor'
import { AdjustmentEditor } from './AdjustmentEditor'
import { manualEntryPatch, sameJson } from '../../lib/correctionUi'

 
export function VoucherAdjustmentFields({ voucher, value, onChange, disabled, failure, onReadyChange, projection, formSubmit }: {
  voucher: VoucherView; value: VoucherAdjustmentChanges
  onChange: (value: VoucherAdjustmentChanges) => void
  disabled?: boolean; failure?: { field?: string; detail: string }
  onReadyChange: (ready: boolean) => void; projection?: VoucherProjectionQuery
  formSubmit?: { id: string; submit: () => void; blocked: boolean }
}) {
  const { t: uiText } = useI18n()
  const form = voucher.edit_form
  const fields = form.business_fields.filter(field => field !== 'note')
  const [ready, setReady] = useState(form.business_mode === 'none')
  const changedBusiness = Boolean(value.manual && Object.keys(value.manual).length || value.decision || value.adjustment)
  const adjustmentOptions = useRead(form.business_mode === 'adjustment' ? correctionOptionsPath(voucher.transaction.date) : null,
    () => corrections.options(voucher.transaction.date))
  useEffect(() => {
    const adjustmentReady = Boolean(voucher.adjustment_value && adjustmentOptions.data && !adjustmentOptions.busy && !adjustmentOptions.error)
    onReadyChange(form.available && (!changedBusiness || form.business_mode === 'none' || (form.business_mode === 'adjustment' ? adjustmentReady : ready)))
  }, [form.available, form.business_mode, changedBusiness, ready, voucher.adjustment_value, adjustmentOptions.data, adjustmentOptions.busy, adjustmentOptions.error, onReadyChange])
  const error = failure?.field?.startsWith('changes.') ? { ...failure, field: failure.field.replace(/^changes\.(?:manual|decision|adjustment)\./, '') } : failure
  const note = value.note ?? form.note.value
  const initial = voucher.edit_values?.kind === 'double_entry' ? null : voucher.edit_values
  const initialKind = initial?.kind
  const business = voucher.business_edit
  const decisionForm = form.business_mode === 'decision' && business?.available && business.group && business.queue_revision
  const noteField = form.note.editable && <Field label={uiText("备注", "Note")} error={failure?.field === 'changes.note' ? failure.detail : undefined}>
    <Input data-voucher-note value={note} form={formSubmit?.id} disabled={disabled} onChange={event => {
      const { note: _note, ...businessChanges } = value
      onChange({ ...businessChanges, ...(event.target.value !== form.note.value ? { note: event.target.value } : {}) } as VoucherAdjustmentChanges)
    }}/>
  </Field>
  return <TransactionForm data-voucher-adjustment-fields className={form.business_mode === 'adjustment' ? 'max-w-none' : undefined}>
    {form.business_mode === 'manual' && (initialKind ? <ManualTransactionFields
      value={{ ...initial, ...value.manual, kind: value.manual?.kind ?? initialKind,
        date: value.manual?.date ?? initial!.date, amount: value.manual?.amount ?? initial!.amount ?? '',
        account_id: value.manual?.account_id ?? initial!.account_id ?? '' } as CreateEntryInput}
      fields={fields} original={initial} targetLocator={voucher.voucher_ref.locator} disabled={disabled} failure={error} onReadyChange={setReady}
      onChange={next => {
        const manual = manualEntryPatch(next, initial, fields)
        onChange({ ...(Object.hasOwn(value, 'note') ? { note: value.note } : {}), ...(Object.keys(manual).length ? { manual } : {}) })
      }}/>
      : <Banner tone="warn">{uiText("未取得这笔记录的可改字段，请重新读取。", "Could not load editable fields. Try again.")}</Banner>)}
    {form.business_mode === 'decision' && (decisionForm ? <VoucherDecisionEditor
      business={business} reference={voucher.voucher_ref} value={value.decision ?? business.decision}
      disabled={disabled} error={error} onReadyChange={setReady} projection={projection} allowSavedDecision formSubmit={formSubmit} formTail={noteField}
      currentCategoryName={voucher.entry_view?.category_cn ?? undefined}
      onChange={decision => {
         
         
        const { note: _legacyNote, ...choice } = decision
        const { note: _previousNote, ...previous } = business.decision ?? {}
        const annotation = Object.hasOwn(value, 'note') ? { note: value.note } : {}
        onChange(sameJson(choice, previous) ? annotation : { ...annotation, decision: choice })
      }}/>
      : <Banner tone="warn">{uiText("未取得这笔记录的记账内容，请重新读取。", "Could not load posting details. Try again.")}</Banner>)}
    {form.business_mode === 'adjustment' && (adjustmentOptions.data && voucher.adjustment_value ? <AdjustmentEditor
      value={value.adjustment ?? voucher.adjustment_value} options={adjustmentOptions.data} disabled={disabled} fieldError={error}
      onChange={adjustment => { const note = Object.hasOwn(value, 'note') ? { note: value.note } : {}; onChange(sameJson(adjustment, voucher.adjustment_value) ? note : { ...note, adjustment }) }}/>
      : <Banner tone="warn">{adjustmentOptions.error ?? uiText("正在读取可改的凭证内容…", "Loading editable fields…")}</Banner>)}
    {!decisionForm && noteField}
  </TransactionForm>
}
