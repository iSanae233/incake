import { useI18n } from "../../i18n"
import { useEffect, useId, useRef, useState } from 'react'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { entriesApi } from '../../api/entries'
import type { DoubleEntryInput } from '../../api/doubleEntry'
import { DoubleEntryFields, useDoubleEntryOptions } from '../DoubleEntryFields'
import { correctionRequired, useCorrectionIntent } from '../../hooks/useCorrectionIntent'
import { corrections, voucherPath, voucherIdentityPath, type VoucherProjectionQuery } from '../../api/corrections'
import { useRead } from '../../api/useRead'
import type { VoucherAdjustmentChanges, VoucherView } from '../../api/correctionTypes'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import { goCorrection } from '../../lib/correctionUi'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'
import { DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../ui/dialog'
import { VoucherPostings } from './VoucherPostings'
import { VoucherAdjustmentFields } from './VoucherAdjustmentFields'
import { useVoucherAdjustment } from './useVoucherAdjustment'
import { CorrectionTimestamp } from './CorrectionTimestamp'
import { readContext } from '../../api/readCache'
import { enterSubmits } from '../../lib/form'
import { BASE, navigate } from '../../router'
import { TransactionMoney } from '../TransactionMoney'
import { ApprovedPurposeDetails, isApprovedPurpose } from '../ApprovedPurpose'
import { isSecurityTrade } from '../../lib/transactionDisplay'
import { TRANSACTION_KIND_CN } from '../../api/labels'

export function VoucherAdjustmentDialog({ reference, entryId, month, source, projection, onClose, onChanged, onBusy, closeRequest }: {
  reference?: VoucherRef; entryId?: string; month?: string; source?: string; projection?: VoucherProjectionQuery
  onClose: () => void; onChanged?: () => void; onBusy: (busy: boolean) => void
  closeRequest: React.RefObject<(() => void) | null>
}) {
  const { t: uiText } = useI18n()
  const [current, setCurrent] = useState(reference)
  const path = current ? voucherPath(current.locator, projection) : entryId ? voucherIdentityPath(entryId, { month, source }) : null
  const read = useRead(path, () => current ? corrections.voucher(current.locator, projection) : corrections.voucherByEntry(entryId!, { month, source }))
  const [changes, setChanges] = useState<VoucherAdjustmentChanges>({})
  const [doubleEdit, setDoubleEdit] = useState<DoubleEntryInput | null>(null)
  const [doubleReady, setDoubleReady] = useState(false)
  const [doubleError, setDoubleError] = useState<string | null>(null)
  const [doubleSaving, setDoubleSaving] = useState(false)
  const saveCorrection = useCorrectionIntent()
  const basis = useRef<VoucherView | null>(null)
  const ledger = readContext(), basisLedger = useRef(ledger)
  if (basisLedger.current !== ledger) {
    basisLedger.current = ledger; basis.current = null
    if (Object.keys(changes).length) setChanges({})
    if (doubleEdit) setDoubleEdit(null)
  }
  const dirty = Object.keys(changes).length > 0 || Boolean(doubleEdit)
  if (read.data && (!basis.current || !dirty)) basis.current = read.data
  const data = basis.current
  const currentAfterReadError = read.failure instanceof ApiError ? (read.failure.body as { current_ref?: VoucherRef } | null)?.current_ref : undefined
  const stale = Boolean(data && read.data && data.edit_form?.version !== read.data.edit_form?.version)
  const [ready, setReady] = useState(false), [discarding, setDiscarding] = useState(false)
  const pendingLeave = useRef<(() => void) | null>(null)
  const restoreEditingFocus = useRef(false)
  const savedNavigation = useRef(false)
  const adjustment = useVoucherAdjustment({ voucher: data, changes, projection,
    onSaved: onClose, onDraft: (id, next) => {
      savedNavigation.current = true
      onClose()
      if (next === 'none') navigate(BASE + '/books/corrections')
      else if (!projection) goCorrection(id)
    } })
  const currentSeen = Boolean(data && !data.as_issued && !data.current_changes.length)
  const entry = data?.entry_view
  const security = Boolean(entry && isSecurityTrade(entry))
  const doubleOriginal = data?.edit_values?.kind === 'double_entry' ? data.edit_values : entry?.double_entry
  const double = doubleEdit ?? doubleOriginal
  const doubleRef = data?.current_ref
  const entryVersion = entry?.version ?? data?.transaction.version
  const doubleTarget = doubleRef?.entry_id && entryVersion ? { entry_id: doubleRef.entry_id, version: entryVersion } : undefined
  const doubleOptions = useDoubleEntryOptions(double, Boolean(doubleTarget && !projection), undefined, doubleRef?.locator)
  const canEditDouble = Boolean(currentSeen && doubleTarget && doubleRef && !projection
    && data?.capabilities.actions.includes('manual_update') && data.capabilities.save_mode !== 'readonly')
  const available = doubleOriginal ? canEditDouble : Boolean(currentSeen && data?.edit_form?.available)
  const saving = doubleSaving || adjustment.busy
  const saveDouble = async () => {
    if (!double || !double.preview_token || !doubleTarget || !doubleRef || !data || !canEditDouble || !doubleReady || saving) return
    setDoubleSaving(true)
    setDoubleError(null)
    const toDraft = async () => {
      const result = await saveCorrection({ type: 'manual_update', target: doubleRef, patch: double, version: doubleTarget.version })
      savedNavigation.current = true
      onClose()
      goCorrection(result.id)
    }
    try {
      if (data.capabilities.save_mode === 'correction' || doubleOptions.data?.capabilities.manual_create_mode === 'correction') await toDraft()
      else {
        try {
          await entriesApi.updateEntry(doubleTarget.entry_id, { ...double, version: doubleTarget.version })
          onChanged?.()
          onClose()
        } catch (error) {
          if (!correctionRequired(error)) throw error
          await toDraft()
        }
      }
    } catch (error) {
      if (readContext() !== ledger) return
      const { preview_token: _token, ...unconfirmed } = double
      setDoubleEdit(unconfirmed)
      setDoubleError(publicErrorMessage(error, '修改未保存，请重新试算。'))
      if (error instanceof ApiError && error.status === 409) read.retry()
    } finally { setDoubleSaving(false) }
  }
  const noteOnly = Boolean(available && data?.edit_form.business_mode === 'none' && data.edit_form.note.editable)
  const popup = useRef<HTMLDivElement>(null)
  const focusHandled = useRef(false)
   
   
  const focusNote = () => {
    if (!noteOnly || read.busy || focusHandled.current || !popup.current) return
    const active = document.activeElement
    if (active !== popup.current && active !== document.body) return
    const input = popup.current?.querySelector<HTMLInputElement>('[data-voucher-note]')
    if (input) {
      focusHandled.current = true
      input.focus()
    }
  }
  useEffect(focusNote, [noteOnly, read.busy])
  const formId = useId()
  const blocked = stale || read.busy || Boolean(read.error) || discarding || saving
  const submitBlocked = blocked || !dirty || (double ? !doubleReady || !double.preview_token : !ready)
  const decisionForm = data?.edit_form?.business_mode === 'decision' && data.business_edit?.available && data.business_edit.group && data.business_edit.queue_revision
  const formSubmit = { id: formId, submit: () => { void (double ? saveDouble() : adjustment.save()) }, blocked: submitBlocked }
  const fields = available && data && (double && doubleTarget
    ? <DoubleEntryFields key={doubleTarget.version} value={double} onChange={next => { setDoubleEdit(next); setDoubleError(null) }}
      optionsRead={doubleOptions} target={doubleTarget} disabled={blocked} onReadyChange={setDoubleReady}/>
    : <VoucherAdjustmentFields key={data.edit_form.version} voucher={data} value={changes}
      disabled={blocked} projection={projection} formSubmit={formSubmit}
      failure={adjustment.failure} onReadyChange={setReady} onChange={value => { setChanges(value); adjustment.clearError() }}/>)
  useEffect(() => { onBusy(saving); return () => onBusy(false) }, [saving, onBusy])
  useEffect(() => {
    closeRequest.current = () => {
      if (doubleSaving || adjustment.isSaving()) return
      pendingLeave.current = null
      if (dirty) setDiscarding(true); else onClose()
    }
    return () => { closeRequest.current = null }
  }, [dirty, adjustment, closeRequest, onClose, doubleSaving])
  useEffect(() => {
    const leave = (event: Event) => {
      if (savedNavigation.current) return
      if (doubleSaving || adjustment.isSaving()) { event.preventDefault(); return }
      if (!dirty) return
      event.preventDefault()
      pendingLeave.current = (event as CustomEvent<{ proceed: () => unknown }>).detail.proceed
      setDiscarding(true)
    }
    window.addEventListener('ledger:leave', leave)
    return () => window.removeEventListener('ledger:leave', leave)
  }, [dirty, adjustment, doubleSaving])
  useEffect(() => {
    if (!discarding && restoreEditingFocus.current && !read.busy && !adjustment.busy) {
      restoreEditingFocus.current = false
      const target = popup.current?.querySelector<HTMLElement>('[data-voucher-note]')
        ?? popup.current?.querySelector<HTMLElement>('[data-voucher-adjustment-fields] input, [data-voucher-adjustment-fields] button')
      target?.focus()
    }
  }, [discarding, read.busy, adjustment.busy])
  return <DialogContent ref={popup} onFocus={event => {
    if (event.target === popup.current) focusNote()
    else focusHandled.current = true
  }} initialFocus={() => noteOnly
    ? popup.current?.querySelector<HTMLInputElement>('[data-voucher-note]') ?? popup.current
    : data ? true : popup.current}
    className={'max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] ' + (data?.edit_form.business_mode === 'adjustment' ? 'sm:max-w-3xl' : noteOnly ? 'sm:max-w-lg' : 'sm:max-w-[40rem]')} showCloseButton={!saving}>
    <DialogHeader><DialogTitle>{uiText("调整该笔凭证", "Edit journal entry")}</DialogTitle></DialogHeader>
    <div className="min-h-0 space-y-4 overflow-auto scrollbar-thin" data-voucher-body>
      {!data && !read.error && <p role="status">{uiText("正在读取这笔凭证…", "Loading entry…")}</p>}
      {data && read.busy && <p role="status" className="m-0 text-min text-ink-3">{uiText("正在读取当前内容…", "Loading current details…")}</p>}
      {read.error && <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={() => { if (currentAfterReadError) setCurrent(currentAfterReadError); else read.retry() }}>{currentAfterReadError ? uiText("查看当前记录", "View current entry") : uiText("重试读取", "Retry")}</Button></Banner>}
      {discarding && <Banner tone="warn">{uiText("还有未保存的更改。", "You have unsaved changes.")}</Banner>}
      {data && <>
        <VoucherPostings snapshot={data} compact labelNarration/>
        {entry?.display_title && entry.display_title !== data.transaction.payee && <p className="m-0 text-sm font-bold">{entry.display_title}</p>}
        {entry && security && <p className="m-0 text-sm">{TRANSACTION_KIND_CN[entry.transaction_kind]}
          {entry.category_cn && <span className="ml-2 text-ink-3">{uiText("费用／收益类别", "Expense or income category")} {entry.category_cn}</span>}
        </p>}
        {entry && isApprovedPurpose(entry) && <ApprovedPurposeDetails value={entry.approved_purpose}/>}
        {entry && <TransactionMoney value={entry} fallback={null} details align="left" nature={security ? 'security' : 'cash'}/>}
        {!currentSeen && <Banner tone="warn">{uiText("请先查看当前记录，再进行调整。", "Review the current entry before adjusting it.")}
          {data.current_ref && <Button variant="outline" size="sm" onClick={() => { setCurrent(data.current_ref!); basis.current = null; setChanges({}); setDoubleEdit(null) }}>{uiText("查看当前记录", "View current entry")}</Button>}
        </Banner>}
        {currentSeen && !available && <Banner tone="warn">{data.edit_form?.reason ?? uiText("这笔凭证暂不支持调整。", "This entry cannot be adjusted.")}</Banner>}
        {stale && <Banner tone="warn">{uiText("凭证已变化，未保存的修改仍保留。", "Entry changed. Your edits are retained.")}
          <Button variant="outline" size="sm" onClick={() => { basis.current = read.data; setChanges({}); setDoubleEdit(null); setDoubleError(null); adjustment.clearError() }}>{uiText("放弃修改，采用当前内容", "Discard edits and use current version")}</Button>
        </Banner>}
        {stale && read.data && <details open><summary className="cursor-pointer text-sm">{uiText("查看最新凭证", "View latest entry")}</summary><div className="mt-3"><VoucherPostings snapshot={read.data}/></div></details>}
        {doubleError && <Banner tone="bad">{doubleError}</Banner>}
        {adjustment.failure && !adjustment.failure.field?.startsWith('changes.') && <Banner tone="bad">{adjustment.failure.detail}
          {adjustment.failure.status === 409 && !stale && <Button variant="outline" size="sm" onClick={() => { if (adjustment.failure?.current_ref) setCurrent(adjustment.failure.current_ref); else read.retry() }}>{uiText("查看当前记录", "View current entry")}</Button>}
        </Banner>}
        {available && (decisionForm ? fields : <form id={formId} {...enterSubmits(formSubmit.submit, submitBlocked)}>{fields}</form>)}
        <details data-voucher-original><summary className="cursor-pointer text-sm text-ink-2">{uiText("查看原凭证", "View original entry")}</summary><div className="mt-3"><VoucherPostings snapshot={data}/></div></details>
        {Boolean(data.annotation_history?.length) && <details><summary className="cursor-pointer text-sm text-ink-2">{uiText("备注记录", "Note history")}</summary><ul className="space-y-3 pl-4">{data.annotation_history.map(row => <li key={row.id} className="text-sm">
          <CorrectionTimestamp value={row.recorded_at}/><p className="whitespace-pre-wrap">{row.before || uiText("（空）", "(empty)")} → {row.after || uiText("（空）", "(empty)")}</p>
        </li>)}</ul></details>}
      </>}
    </div>
    <DialogFooter>
      {discarding ? <><Button onClick={() => {
        pendingLeave.current = null; restoreEditingFocus.current = true; setDiscarding(false)
      }}>{uiText("继续编辑", "Keep editing")}</Button><Button variant="outline" onClick={() => {
        const proceed = pendingLeave.current
        pendingLeave.current = null
        onClose()
        proceed?.()
      }}>{uiText("放弃未保存修改", "Discard changes")}</Button></>
        : <><Button variant="outline" disabled={saving} onClick={() => closeRequest.current?.()}>{uiText("关闭", "Close")}</Button>
          {available && <Button type="submit" form={formId} loading={saving} disabled={submitBlocked}>{double && (data?.capabilities.save_mode === 'correction' || doubleOptions.data?.capabilities.manual_create_mode === 'correction') ? uiText("保存更正草稿", "Save correction draft") : uiText("保存修改", "Save changes")}</Button>}</>}
    </DialogFooter>
  </DialogContent>
}
