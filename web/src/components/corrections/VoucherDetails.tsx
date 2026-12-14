import { useI18n } from "../../i18n"
import { useEffect, useRef, useState } from 'react'
import { entriesApi } from '../../api/entries'
import { ApiError } from '../../api/errors'
import { corrections, correctionOptionsPath, voucherPath } from '../../api/corrections'
import { readContext } from '../../api/readCache'
import { useRead } from '../../api/useRead'
import type { CorrectionOperation, OperationType, VoucherView } from '../../api/correctionTypes'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import { emptyReason } from '../../api/correctionTypes'
import { OPERATION_CN, SOURCE_RESET_LABEL, appHref, goCorrection } from '../../lib/correctionUi'
import { navigate } from '../../router'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'
import { DialogContent, DialogTitle, DialogHeader, DialogDescription, DialogFooter } from '../ui/dialog'
import { VoucherPostings } from './VoucherPostings'
import { OperationEditor, operationErrorIsInline } from './OperationEditor'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '../ui/table'
import { Badge } from '../ui/badge'
import type { EntryOption } from '../../api/types'
import { VoucherEntryButton, type VoucherEntryProps, type VoucherDetailsProps } from './VoucherEntry'
import { archiveVersionLabel } from '../../lib/archivePresentation'

 
export function VoucherButton(props: VoucherEntryProps) {
  return <VoucherEntryButton {...props} renderDetails={details => <VoucherDialog {...details}/>}/>
}
function VoucherDialog({ reference, initialEdit, initialAction, onChanged, onClose, onBusy, closeRequest, onAdjust }: VoucherDetailsProps) {
  const { t: uiText } = useI18n()
  const [current, setCurrent] = useState<VoucherRef>(reference), [editing, setEditing] = useState(initialEdit && !reference.archive)
  const [operation, setOperation] = useState<CorrectionOperation | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState('')
  const retired = useRef(false), writing = useRef(false)
  const canRead = () => !retired.current && !writing.current
  const original = useRead(busy || retired.current ? null : voucherPath(reference.locator), () => corrections.voucher(reference.locator), canRead)
  const read = useRead(busy || retired.current ? null : voucherPath(current.locator), () => corrections.voucher(current.locator), canRead)
  const held = useRef<{ context: number; locator: string; data: VoucherView } | null>(null)
  if (read.data) held.current = { context: readContext(), locator: current.locator, data: read.data }
  const [fieldError, setFieldError] = useState<{ field?: string; detail: string; options?: EntryOption[] } | undefined>(), keys = useRef(new Map<string, string>())
  const [discarding, setDiscarding] = useState(false)
  const [editorReady, setEditorReady] = useState(false)
  const pendingAction = useRef<(() => void) | null>(null)
  const dirty = Boolean(operation && ('patch' in operation ? Object.keys(operation.patch).length : operation.type === 'queue_decisions' ? JSON.stringify(operation.decisions) !== JSON.stringify({ [read.data?.business_edit?.entry_id ?? '']: read.data?.business_edit?.decision }) : 'voucher' in operation ? operation.type === 'adjustment_create' ? operation.voucher.lines.some(line => line.account || line.debit || line.credit) || operation.voucher.narration : JSON.stringify(operation.voucher) !== JSON.stringify(read.data?.adjustment_value) : false))
  const requestAction = (action: () => void) => { if (dirty) { pendingAction.current = action; setDiscarding(true) } else action() }
  useEffect(() => { closeRequest.current = () => requestAction(onClose); return () => { closeRequest.current = null } }, [dirty, onClose])
  const data = read.data ?? ((busy || retired.current) && held.current?.context === readContext() && held.current.locator === current.locator ? held.current.data : null)
  const currentSeen = Boolean(data && !data.as_issued && !data.current_changes.length)
  const actions = data?.capabilities.actions ?? []
  const businessAvailable = Boolean(data?.business_edit?.available && data.business_edit.group && data.business_edit.queue_revision)
  const recordActions = actions.filter(type => type === 'manual_void' || type === 'adjustment_void')
  const hasOriginalConfirmation = Boolean(data?.entry_view?.confirmation_target && data.entry_view.allowed_actions?.includes('return_to_confirmation'))
   
   
  const sourceHref = data?.capabilities.source_action && !hasOriginalConfirmation
    && (!data.edit_form?.available || data.edit_form.business_mode === 'none')
    ? appHref(data.capabilities.source_action.href) : null
  const noteOnly = data?.capabilities.editable_fields.length === 1 && data.capabilities.editable_fields[0] === 'note'
  const actionTitle = (type: OperationType) => type === 'source_correct' && operation?.type === 'source_correct' && operation.reset ? SOURCE_RESET_LABEL : type === 'queue_decisions' ? '修改记账方式' : noteOnly && (type === 'manual_update' || type === 'bill_override') ? '修改备注' : OPERATION_CN[type]
  const choose = (type: OperationType, reset = false) => { if (data) { try { setEditorReady(false); setFieldError(undefined); setOperation(operationOf(type, data, reset)) } catch (e) { setError(e instanceof ApiError ? e.detail : '无法打开此更正操作。') } } }
  useEffect(() => { setOperation(null); setError('') }, [current.locator])
  useEffect(() => { if (editing && data && currentSeen && !operation) { if (initialAction && initialAction !== 'bill_undo' && actions.includes(initialAction)) choose(initialAction); else if (recordActions.length === 1) choose(recordActions[0]!) } }, [editing, data?.voucher_ref.locator, currentSeen])
  const prospectiveDate = operation && 'patch' in operation ? operation.patch.date || data?.transaction.date : data?.transaction.date
  const disposition = useRead(operation && prospectiveDate ? correctionOptionsPath(prospectiveDate) : null, () => corrections.options(prospectiveDate), canRead)
  const needsDisposition = Boolean(operation && !operation.type.startsWith('adjustment_'))
  const dispositionBlocked = needsDisposition && (!disposition.data || disposition.busy || Boolean(disposition.error))
  const direct = data?.capabilities.save_mode === 'direct' && disposition.data?.capabilities.manual_create_mode === 'direct' && operation && ['manual_update', 'bill_override', 'manual_void', 'bill_undo'].includes(operation.type)
  const safeSource = currentSeen || operation?.type === 'adjustment_create'
  const needsEditorReady = operation?.type === 'queue_decisions' || operation?.type === 'source_correct' || operation?.type === 'manual_update' && Boolean(data?.capabilities.editable_fields.includes('kind'))
  const save = async () => {
    if (!operation || !data || !safeSource || dispositionBlocked || needsEditorReady && !editorReady) return
    writing.current = true; setBusy(true); onBusy(true); setError(''); setFieldError(undefined); const context = readContext()
    const draft = async (value: CorrectionOperation) => {
      const body = { reason: emptyReason(), operations: [value] }, intent = JSON.stringify(body)
      if (!keys.current.has(intent)) keys.current.set(intent, crypto.randomUUID())
      const result = await corrections.create(body, keys.current.get(intent)!)
      if (context === readContext()) { retired.current = true; onClose(); goCorrection(result.correction.id) }
    }
    try {
      if (!direct) { await draft(operation); return }
      if (!('target' in operation) || !operation.target.entry_id) throw new ApiError(409, '当前凭证未提供可修改身份，请重新读取。')
      try {
        if (operation.type === 'manual_update' || operation.type === 'bill_override') await entriesApi.updateEntry(operation.target.entry_id, { version: operation.version, ...operation.patch })
        else if (operation.type === 'bill_undo') await entriesApi.undoEntryOverride(operation.target.entry_id, operation.version)
        else if (operation.type === 'manual_void' || operation.type === 'adjustment_void') await entriesApi.deleteEntry(operation.target.entry_id, operation.version)
        else throw new ApiError(409, '请从当前凭证统一调整入口修改。')
      } catch (e) {
        const body = e instanceof ApiError ? e.body as { code?: string; current_ref?: VoucherRef } | null : null
        if (body?.code !== 'correction_required') throw e
        if (body.current_ref && body.current_ref.content_revision !== operation.target.content_revision) throw new ApiError(409, '当前凭证已变化，请重新核对。')
        await draft(body.current_ref ? { ...operation, target: body.current_ref } : operation); return
      }
       
       
      // The original locator no longer identifies the updated voucher.
      if (context === readContext()) { retired.current = true; onClose(); onChanged?.() }
    } catch (e) {
      const failure = e instanceof ApiError ? e : new ApiError(0, '请求未完成，请重新核实处理结果。')
      const body = failure.body as { field?: string; options?: EntryOption[] } | null
      setError(failure.detail); setFieldError({ field: body?.field, detail: failure.detail, options: body?.options })
    } finally { writing.current = false; setBusy(false); onBusy(false) }
  }
  return <DialogContent className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-3xl" showCloseButton={!busy}>
    <DialogHeader><DialogTitle>{editing && operation ? actionTitle(operation.type) : editing ? uiText("修改原记录", "Edit original entry") : uiText("凭证详情", "Entry details")}</DialogTitle>
      {data?.as_issued && <DialogDescription>{data.as_issued.month} {archiveVersionLabel(data.as_issued.archive, uiText)}</DialogDescription>}
    </DialogHeader>
    <div className="min-h-0 space-y-4 overflow-auto scrollbar-thin" data-voucher-body>
      {disposition.error && operation && <Banner tone="warn">{disposition.error}<Button variant="outline" size="sm" onClick={disposition.retry}>{uiText("重试读取保存方式", "Reload save options")}</Button></Banner>}
      {read.error && <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重试读取", "Retry")}</Button></Banner>}
      {!data && !read.error && <p role="status">{uiText("正在读取整张凭证…", "Loading full entry…")}</p>}
      {error && (!operation || !operationErrorIsInline(operation, fieldError?.field)) && <Banner tone="bad">{error}</Banner>}
      {discarding && <Banner tone="warn">{uiText("还有未保存的更改。", "You have unsaved changes.")}<Button variant="outline" size="sm" onClick={() => { pendingAction.current = null; setDiscarding(false) }}>{uiText("继续编辑", "Keep editing")}</Button><Button variant="outline" size="sm" onClick={() => { const action = pendingAction.current ?? onClose; pendingAction.current = null; setDiscarding(false); action() }}>{uiText("放弃未保存修改", "Discard changes")}</Button></Banner>}
      {data && <>
        {data.voucher_ref.stage === 'extracted' && <Badge variant="warn">{uiText("尚未入账的来源", "Unposted source")}</Badge>}
        {(data.as_issued || data.current_changes.length > 0) && <Banner tone="warn">
          {data.current_changes.length ? uiText("当前记录已变化，须查看当前内容再更正。", "Review the latest version before correcting this entry.") : uiText("历史版本只读，更正操作针对当前记录。", "Previous versions are read-only. Corrections apply to the current entry.")}
          {data.current_ref && <Button variant="outline" size="sm" className="ml-2" onClick={() => requestAction(() => { setCurrent(data.current_ref!); setEditing(false) })}>{uiText("查看当前记录", "View current entry")}</Button>}
        </Banner>}
        {current.locator !== reference.locator && original.data && <details><summary className="cursor-pointer text-sm">{uiText("查看原来阅读的凭证版本", "View the version originally opened")}</summary><div className="mt-3"><VoucherPostings snapshot={original.data}/></div></details>}
        {data.current_changes.length > 0 && <Table height="content" scrollLabel={uiText("历史与当前记录差异", "Changes since this version")}><TableHeader><TableRow><TableHead className="text-left">{uiText("字段", "Field")}</TableHead><TableHead className="text-left">{uiText("阅读时", "When opened")}</TableHead><TableHead className="text-left">{uiText("当前", "Current")}</TableHead></TableRow></TableHeader><TableBody>{data.current_changes.map(change => <TableRow key={change.field}><TableCell className="text-left">{change.label}</TableCell><TableCell className="text-left whitespace-normal">{changeText(change.before)}</TableCell><TableCell className="text-left whitespace-normal">{changeText(change.after)}</TableCell></TableRow>)}</TableBody></Table>}
        <VoucherPostings snapshot={data} compact={editing}/>
        {!editing && data.entry_view?.category_cn && <p className="text-sm text-ink-2">{uiText("当前类别：", "Current category: ")}{data.entry_view.category_cn}</p>}
        {data.capabilities.blockers.map((blocker, index) => <Banner key={index} tone="warn">{blocker.detail}</Banner>)}
        {!editing && currentSeen && (sourceHref || recordActions.length > 0 || actions.includes('adjustment_create') || businessAvailable || data.source_edit || data.business_edit && !data.business_edit.available) && <details><summary className="cursor-pointer text-sm text-ink-2">{uiText("其他更正", "Other corrections")}</summary><div className="mt-2 space-y-2">
          {data.business_edit && !data.business_edit.available && <p className="text-sm text-ink-3">{data.business_edit.reason}</p>}
          <div className="flex flex-wrap gap-2">{recordActions.map(type => <Button key={type} variant="outline" size="sm" disabled={read.busy || Boolean(read.error)} onClick={() => { choose(type); setEditing(true) }}>{actionTitle(type)}</Button>)}
          {data.source_edit?.available && <Button variant="outline" size="sm" disabled={read.busy || Boolean(read.error)} onClick={() => { choose('source_correct'); setEditing(true) }}>{OPERATION_CN.source_correct}</Button>}
          {data.source_edit?.reset_available && data.source_edit.correction_revision && <Button variant="outline" size="sm" disabled={read.busy || Boolean(read.error)} onClick={() => { choose('source_correct', true); setEditing(true) }}>{SOURCE_RESET_LABEL}</Button>}</div>
          {actions.includes('adjustment_create') && <Button variant="outline" size="sm" disabled={read.busy || Boolean(read.error)} onClick={() => { choose('adjustment_create'); setEditing(true) }}>{uiText("新增调整凭证", "New adjusting entry")}</Button>}
          {sourceHref && <Button variant="outline" size="sm" disabled={read.busy || Boolean(read.error)} onClick={() => { onClose(); navigate(sourceHref) }}>{data.capabilities.source_action!.label}</Button>}
          {data.source_edit && !data.source_edit.available && <p className="text-sm text-ink-3">{data.source_edit.reason}</p>}
          {data.source_edit?.correction_revision && !data.source_edit.reset_available && data.source_edit.reset_reason && <p className="text-sm text-ink-3">{data.source_edit.reset_reason}</p>}
        </div></details>}
        {editing && safeSource && <>
          {!operation && <div className="flex flex-wrap gap-2">{recordActions.map(type => <Button key={type} data-voucher-action={type} variant="outline" size="sm" onClick={() => choose(type)}>{actionTitle(type)}</Button>)}</div>}
          {operation && <>{operation.type === 'adjustment_create' && <Banner tone="warn">{uiText("原凭证仅作关联，不改写其内容。", "The original entry is linked and remains unchanged.")}</Banner>}<OperationEditor value={operation} disabled={busy || read.busy || Boolean(read.error)} error={fieldError} onChange={setOperation} canRead={canRead} showOriginal={false} onReadyChange={setEditorReady}/></>}
        </>}
        {editing && <details data-voucher-original><summary className="cursor-pointer text-sm text-ink-2">{uiText("查看原凭证", "View original entry")}</summary><div className="mt-3"><VoucherPostings snapshot={data}/></div></details>}
        {data.correction_history.length > 0 && <details><summary className="cursor-pointer text-sm">{uiText("更正记录", "Corrections")}</summary><ul className="space-y-2 pl-4">{data.correction_history.map(record => <li key={record.id}><div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-sm"><span>{record.summary}</span><span className="text-min text-ink-3">{record.updated_at}</span></div><Button variant="outline" size="sm" onClick={() => requestAction(() => { onClose(); goCorrection(record.id) })}>{uiText("查看更正记录", "View corrections")}</Button></li>)}</ul></details>}
      </>}
    </div>
    <DialogFooter>
      {editing ? <>
        <Button variant="outline" disabled={busy} onClick={() => requestAction(() => { setEditing(false); setOperation(null) })}>{uiText("返回凭证", "Back to entry")}</Button>
        {operation && <Button variant={direct && operation.type.endsWith('_void') ? 'danger-solid' : 'default'} loading={busy} disabled={busy || dispositionBlocked || !safeSource || read.busy || Boolean(read.error) || needsEditorReady && !editorReady || 'patch' in operation && !Object.keys(operation.patch).length} onClick={() => { void save() }}>{direct ? uiText("确认保存更改", "Confirm changes") : uiText("保存更正草稿", "Save correction draft")}</Button>}
      </> : <>
        <Button variant="outline" disabled={busy} onClick={onClose}>{uiText("关闭", "Close")}</Button>
        {data && currentSeen && data.edit_form?.available && <Button disabled={read.busy || Boolean(read.error)} onClick={() => onAdjust(data.voucher_ref)}>{uiText("调整该笔凭证", "Edit journal entry")}</Button>}
      </>}
    </DialogFooter>
  </DialogContent>
}
function operationOf(type: OperationType, data: VoucherView, reset = false): CorrectionOperation {
  const target = data.current_ref ?? data.voucher_ref, version = data.transaction.version
  if (type === 'manual_update' || type === 'bill_override') return { type, target, version, patch: {} }
  if (type === 'queue_decisions' && data.business_edit?.available && data.business_edit.group && data.business_edit.queue_revision) return { type, related_original: target, month: data.business_edit.month, queue_revision: data.business_edit.queue_revision, decisions: { [data.business_edit.entry_id]: data.business_edit.decision } }
  if (type === 'source_correct' && reset && data.source_edit?.reset_available && data.source_edit.correction_revision) return { type, target, version: data.source_edit.version, reset: true, correction_revision: data.source_edit.correction_revision }
  if (type === 'source_correct' && data.source_edit?.available && data.source_edit.source_ref && data.source_edit.source_revision) return { type, target, version: data.source_edit.version, source: data.source_edit.source_ref, source_revision: data.source_edit.source_revision, patch: {} }
  if (type === 'adjustment_update' && data.adjustment_value) return { type, target, version, voucher: data.adjustment_value }
  if (type === 'adjustment_create') return { type, voucher: { date: data.transaction.date, narration: '', related_original: data.voucher_ref, lines: [{ account: '', debit: null, credit: null, currency: '' }, { account: '', debit: null, credit: null, currency: '' }] } }
  if (type === 'manual_void' || type === 'bill_undo' || type === 'adjustment_void') return { type, target, version }
  throw new ApiError(400, '该操作缺少合法编辑内容，请重新读取凭证。')
}

function changeText(value: unknown): string {
  return value == null ? '—' : typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' ? String(value) : Array.isArray(value) && value.every(item => typeof item === 'string') ? value.join('、') : '请核对整张凭证'
}
