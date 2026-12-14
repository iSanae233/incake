import { correctionLabel } from '../lib/correctionLabels'
import { useI18n } from "../i18n"
import { archiveVersionLabel } from '../lib/archivePresentation'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { corrections, correctionSaveInput, correctionListPath, correctionOptionsPath } from '../api/corrections'
import { readContext, readPath, saveView } from '../api/readCache'
import { useRead, useViewState } from '../api/useRead'
import { useCorrectionRead } from '../hooks/useCorrectionRead'
import { useCorrectionExecutionIntent } from '../hooks/useCorrectionExecutionIntent'
import type { Correction, CorrectionOperation, CorrectionOptions, CorrectionSave, SourceCandidate, CorrectionExecution, CorrectionReason, HistoryEvent, VoucherSnapshot } from '../api/correctionTypes'
import { emptyReason } from '../api/correctionTypes'
import type { RunMeta } from '../api/types'
import { CORRECTION_STATE, goCorrection, operationTitle, sameJson } from '../lib/correctionUi'
import { useScrollToFirstError } from '../lib/form'
import { localDate } from '../lib/datePeriod'
import { BASE, navigate, useQueryParam } from '../router'
import { Section, SectionHead, SectionBody, SECTION_GAP } from '../components/layout/Section'
import { Banner } from '../components/layout/Banner'
import { ReadNotice } from '../components/ReadNotice'
import { Button } from '../components/ui/button'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '../components/ui/table'
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem } from '../components/ui/dropdown-menu'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '../components/ui/dialog'
import { confirmedCorrectionReason, ReasonPicker } from '../components/corrections/ReasonPicker'
import { OperationEditor, operationErrorIsInline } from '../components/corrections/OperationEditor'
import { validAccountingEffect, correctionFinancialChange } from '../api/correctionDecode'
import { CorrectionPreview } from '../components/corrections/CorrectionPreview'
import { CorrectionTask } from '../components/corrections/CorrectionTask'
import { CorrectionTimestamp } from '../components/corrections/CorrectionTimestamp'
import { VersionManager } from '../components/corrections/VersionManager'
import { SourceSummaryText } from '../components/corrections/SourceSummaryText'
import { SourceReviewPanel, type SourceReviewOperation } from '../components/corrections/SourceReviewPanel'
import { VoucherPostings } from '../components/corrections/VoucherPostings'

export function CorrectionsPage() {
  const id = useQueryParam('correction'), compose = useQueryParam('compose'), candidateId = useQueryParam('candidate'), month = useQueryParam('month')
  if (id || compose === 'adjustment') return <CorrectionWork key={id ?? 'new-adjustment'} id={id}/>
  return <CorrectionIndex candidateId={candidateId} month={month}/>
}
function CorrectionIndex({ candidateId, month }: { candidateId: string | null; month: string | null }) {
  const { t: uiText } = useI18n()
  const [cursors, setCursors] = useState<string[]>([]), cursor = cursors.at(-1)
  const read = useRead(readPath(correctionListPath(cursor)), () => corrections.list(cursor))
  const options = useRead(correctionOptionsPath(undefined, month ? [month] : undefined), () => corrections.options(undefined, month ? [month] : undefined))
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), keys = useRef(new Map<string, string>())
  const key = (intent: unknown) => { const value = JSON.stringify(intent); if (!keys.current.has(value)) keys.current.set(value, crypto.randomUUID()); return keys.current.get(value)! }
  const create = async (candidate: SourceCandidate, decision: 'same_transaction' | 'keep_both') => {
    setBusy(true); setError(''); const context = readContext()
    const operation: CorrectionOperation = { type: 'source_link', candidate_id: candidate.candidate_id, revision: candidate.revision, manual: candidate.manual, imported: candidate.imported, decision }
    try { const value = { reason: emptyReason(), operations: [operation] }; const result = await corrections.create(value, key(value)); if (readContext() === context) goCorrection(result.correction.id) }
    catch (e) { setError(e instanceof ApiError ? e.detail : '草稿没有保存，请重试。') } finally { setBusy(false) }
  }
  const candidateBlocked = busy || options.busy || Boolean(options.error)
  const candidates = options.data?.manual_source_candidates.filter(candidate => !candidateId || candidate.candidate_id === candidateId) ?? []
  const accountNames = Object.fromEntries((options.data?.accounts ?? []).map(account => [account.account, account.name]))
  const records = read.data?.items.filter(item => !month || item.months.includes(month)) ?? []
  const canPage = Boolean(cursors.length || read.data?.next_cursor)
  return <div className={SECTION_GAP}>
    {error && <Banner tone="bad">{error}</Banner>}
    <ReadNotice error={options.error} retained={Boolean(options.data)} retry={options.retry}/>
    {candidateId && options.data && !options.error && !options.busy && !candidates.length && <Banner tone="warn">{uiText("该来源候选已变化，请重新读取后核对。", "Source changed. Reload before reviewing.")}</Banner>}
    {candidates.length > 0 && <Section><SectionHead title={uiText("核对疑似重复流水", "Review possible duplicates")}/><SectionBody><div className="space-y-5">{candidates.map(candidate => <div key={candidate.candidate_id} className="space-y-2 text-sm">
      <div className="grid gap-4 sm:grid-cols-2">
        <SourceSummaryText label={uiText("手工记录", "Manual entry")} value={candidate.manual_summary} accountNames={accountNames}/>
        <SourceSummaryText label={uiText("原始流水", "Original transactions")} value={candidate.imported_summary} accountNames={accountNames}/>
      </div>
      <ul>{candidate.evidence.map((evidence, index) => <li key={index}>{evidence}</li>)}</ul>
      <div className="flex flex-wrap gap-2">{candidate.allowed_decisions.includes('same_transaction') && <Button variant="outline" size="sm" disabled={candidateBlocked} onClick={() => { void create(candidate, 'same_transaction') }}>{uiText("同一笔，建立关联", "Same transaction, link them")}</Button>}{candidate.allowed_decisions.includes('keep_both') && <Button variant="outline" size="sm" disabled={candidateBlocked} onClick={() => { void create(candidate, 'keep_both') }}>{uiText("确为两笔，分别保留", "Separate transactions, keep both")}</Button>}</div>
    </div>)}</div></SectionBody></Section>}
    <Section>
      {records.length > 0 ? <SectionHead title={uiText("更正记录", "Corrections")} meta={month ?? undefined}/> : <h2 className="sr-only">{uiText("更正记录", "Corrections")}</h2>}
      <div className={records.length ? 'mt-3' : undefined}>
      <ReadNotice error={read.error} retained={Boolean(read.data)} retry={read.retry}/>
      {records.length > 0 && <Table className="max-md:block" density="reading" scrollLabel={uiText("更正记录", "Corrections")}><TableHeader className="max-md:sr-only"><TableRow><TableHead className="text-left">{uiText("记录", "Record")}</TableHead><TableHead className="text-left">{uiText("时间", "Time")}</TableHead><TableHead className="text-left">{uiText("月份", "Month")}</TableHead><TableHead className="text-left">{uiText("状态", "Status")}</TableHead><TableHead>{uiText("操作", "Actions")}</TableHead></TableRow></TableHeader>
        <TableBody className="max-md:grid max-md:gap-5">{records.map(item => <TableRow key={item.id} className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:items-center max-md:gap-x-2 max-md:[&>td]:px-0 max-md:[&>td]:py-0.5"><TableCell className="text-left whitespace-normal wrap-anywhere max-md:first:pl-0 max-md:font-bold md:min-w-44">{correctionLabel(item.summary, uiText)}</TableCell><TableCell className="text-left max-md:col-span-2 max-md:row-start-3 max-md:text-min max-md:text-ink-3"><CorrectionTimestamp value={item.updated_at}/></TableCell><TableCell className="text-left whitespace-normal max-md:col-start-1 max-md:row-start-2 max-md:text-min">{item.months.join(uiText("、", ", "))}</TableCell><TableCell className="text-left max-md:col-start-2 max-md:row-start-1 max-md:text-right max-md:text-min max-md:text-ink-3">{correctionLabel(CORRECTION_STATE[item.state], uiText)}</TableCell><TableCell className="max-md:col-start-2 max-md:row-start-2 max-md:last:pr-0"><Button variant="outline" size="sm" onClick={() => goCorrection(item.id)}>{uiText("查看", "View")}</Button></TableCell></TableRow>)}</TableBody></Table>}
      {!read.data && !read.error && <p role="status">{uiText("正在读取更正记录…", "Loading corrections…")}</p>}
      {read.data && !read.error && records.length === 0 && <p className="m-0 text-sm text-ink-3">
        {month && canPage ? uiText(`本页没有 ${month} 的更正记录。`, `No corrections for ${month} on this page.`) : month ? uiText(`${month} 没有更正记录。`, `No corrections for ${month}.`) : uiText("还没有更正记录。", "No corrections yet.")}
      </p>}
      {read.data && canPage && <div className="mt-3 flex gap-2"><Button variant="outline" size="sm" disabled={!cursors.length} onClick={() => setCursors(old => old.slice(0, -1))}>{uiText("上一页", "Previous")}</Button><Button variant="outline" size="sm" disabled={!read.data.next_cursor || read.busy} onClick={() => setCursors(old => [...old, read.data!.next_cursor!])}>{uiText("下一页", "Next")}</Button></div>}
      </div>
    </Section>
  </div>
}

type WorkingDraft = CorrectionSave & { revision: string }
function CorrectionWork({ id }: { id: string | null }) {
  const { t: uiText } = useI18n()
  const read = useCorrectionRead(id), context = readContext()
  const [draft, setDraft] = useViewState<WorkingDraft>('correction.draft:' + (id ?? 'new-adjustment'), { reason: emptyReason(), operations: [], revision: '' })
  const [editing, setEditing] = useState(!id), [busy, setBusy] = useState(false), [error, setError] = useState(''), [errorField, setErrorField] = useState<{ field?: string; detail: string; operation_id?: string; code?: string; confirmation_target?: { month: string; group_id: string } } | undefined>()
  const [run, setRun] = useState<RunMeta | null>(null), [invalidPreview, setInvalidPreview] = useState<string | null>(null)
  const [unknown, setUnknown] = useState(false), applied = useRef<string | null>(null), keys = useRef(new Map<string, string>())
  const commandBusy = useRef(false), permitLeave = useRef(false), [pendingLeave, setPendingLeave] = useState<(() => unknown) | null>(null)
  const attempts = useRef(new Map<string, { key: string; uncertain: boolean; beforePreview: string | null }>())
  const errorBody = useScrollToFirstError(errorField)
  const executionIntent = useCorrectionExecutionIntent(id, result => {
    if (result.error?.code === 'preview_stale') setInvalidPreview(read.data?.preview?.preview_id ?? null)
    setUnknown(false)
    read.retry()
  }, read.receiptCurrent ? read.data?.correction.state : undefined)
  const unknownRead = useRef(false)
  const operationKeys = useRef<string[]>([])
  const [editorReadiness, setEditorReadiness] = useState<Record<string, boolean>>({})
  const lastSaved = useRef<{ context: number; value: string } | null>(null)
  while (operationKeys.current.length < draft.operations.length) operationKeys.current.push(crypto.randomUUID())
  const fieldsBlocked = draft.operations.some((operation, index) => editorReadiness[operation.operation_id ?? operationKeys.current[index]!] === false)
  const editorReady = (key: string, valid: boolean) => setEditorReadiness(old => old[key] === valid ? old : { ...old, [key]: valid })
  const options = useRead(correctionOptionsPath(), () => corrections.options())
  const addableOperations = options.data?.operation_types.filter(type => type.enabled && ['adjustment_create', 'manual_create'].includes(type.type)) ?? []
  const server = (read.data ?? read.displayData)?.correction
  const receiptBlocked = Boolean(id && (!read.receiptCurrent || unknown || executionIntent.pending))
   
  const needsBusinessEdit = server?.error?.code === 'source_correction_business_review_required'
    && server.allowed_actions.includes('edit')
  const savedPreviewFailed = server?.state === 'failed' && server.error?.phase === 'preview' && !needsBusinessEdit
  const draftValue = JSON.stringify({ reason: draft.reason, operations: draft.operations })
  const knownSaved = lastSaved.current?.context === context && lastSaved.current.value === draftValue
  const meaningful = Boolean(draft.reason.code || draft.reason.text || draft.operations.some(operation => {
    if ('entry' in operation) return Boolean(operation.entry.amount || (operation.entry.kind === 'double_entry' ? operation.entry.debit.account || operation.entry.credit.account : operation.entry.account_id) || operation.entry.payee || operation.entry.note)
    if ('voucher' in operation) return Boolean(operation.voucher.narration || operation.voucher.related_original || operation.voucher.lines.some(line => line.account || line.debit || line.credit || line.currency))
    return true
  }))
  const dirty = !knownSaved && Boolean(server ? !sameJson({ reason: draft.reason, operations: draft.operations }, { reason: server.reason, operations: server.operations }) : meaningful)
   
   
  const businessDirty = Boolean(server && !sameJson(draft.operations.filter(operation => operation.type !== 'source_link'), server.operations.filter(operation => operation.type !== 'source_link')))
  const sourceDirty = Boolean(server && !sameJson(draft.operations.filter(operation => operation.type === 'source_correct'), server.operations.filter(operation => operation.type === 'source_correct')))
  const businessReviewError = errorField?.code === 'source_correction_business_review_required' ? errorField : server?.error?.code === 'source_correction_business_review_required' ? server.error : null
  const projectsBusiness = (operation: CorrectionOperation) => {
    const reference = operation.type === 'source_correct' ? operation.target : operation.type === 'queue_decisions' ? operation.related_original : null
    return Boolean(reference && server?.operations.some(item => item.type === 'source_correct' && item.target.locator === reference.locator))
  }
  const hasBusinessReview = (locator: string) => draft.operations.some(item => item.type === 'queue_decisions' && item.related_original?.locator === locator)
  const conflict = Boolean(server && !read.busy && draft.revision && draft.revision !== server.revision && dirty)
  useEffect(() => {
    if (!read.receiptCurrent || !server || applied.current === server.revision) return
    if (!draft.revision || !dirty) { setDraft({ reason: server.reason, operations: server.operations, revision: server.revision }); applied.current = server.revision; setEditing(server.state === 'draft' || server.state === 'failed' && !savedPreviewFailed) }
  }, [server?.revision, read.receiptCurrent])
  useEffect(() => {
    if (!id && !draft.operations.length) setDraft(old => ({ ...old, operations: [newAdjustment(options.data)] }))
  }, [id, options.data])
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty && !permitLeave.current) { event.preventDefault(); event.returnValue = '' } }
    const leave = (event: Event) => {
      if (permitLeave.current) { permitLeave.current = false; return }
      if (!dirty || context !== readContext()) {
        if (!id && !dirty) saveView('correction.draft:new-adjustment', { reason: emptyReason(), operations: [], revision: '' })
        return
      }
      event.preventDefault(); setPendingLeave(() => (event as CustomEvent<{ proceed: () => unknown }>).detail.proceed)
    }
    window.addEventListener('beforeunload', warn); window.addEventListener('ledger:leave', leave)
    return () => { window.removeEventListener('beforeunload', warn); window.removeEventListener('ledger:leave', leave) }
  }, [dirty])
  useEffect(() => { setBusy(false); commandBusy.current = false; setError(''); setUnknown(false); setRun(null); setPendingLeave(null) }, [context])
  useEffect(() => {
    for (const attempt of attempts.current.values()) if (read.receiptCurrent && attempt.uncertain && read.data?.preview && read.data.preview.preview_id !== attempt.beforePreview) attempt.uncertain = false
  }, [read.data?.preview?.preview_id, read.receiptCurrent])
  useEffect(() => { if (!executionIntent.pending && unknownRead.current && read.receiptCurrent && read.data) { unknownRead.current = false; setUnknown(false) } }, [read.data, read.receiptCurrent, executionIntent.pending])
  const key = (intent: unknown) => { const name = JSON.stringify([context, intent]); if (!keys.current.has(name)) keys.current.set(name, crypto.randomUUID()); return keys.current.get(name)! }
  const freshCommand = async (intent: unknown, fn: (key: string) => Promise<import('../api/correctionTypes').CorrectionStarted>) => {
    const name = JSON.stringify(intent); let attempt = attempts.current.get(name)
    if (!attempt?.uncertain) { attempt = { key: crypto.randomUUID(), uncertain: true, beforePreview: read.data?.preview?.preview_id ?? null }; attempts.current.set(name, attempt) }
    try { const result = await fn(attempt.key); attempt.uncertain = false; return result }
    catch (e) { if (e instanceof ApiError && e.status > 0 && e.status < 500) attempt.uncertain = false; throw e }
  }
  const command = async (fn: () => Promise<unknown>, sameExecution = false) => {
    if (commandBusy.current || receiptBlocked && !sameExecution) return
    commandBusy.current = true
    setBusy(true); setError(''); setErrorField(undefined)
    try { await fn() } catch (e) {
      if (context !== readContext()) return
      const failure = e instanceof ApiError ? e : new ApiError(0, '请求结果尚未核实，请重新读取处理状态。')
      const body = failure.body as { code?: string; field?: string; detail?: string; operation_id?: string; confirmation_target?: { month: string; group_id: string } } | null
      setError(failure.detail); setErrorField({ field: body?.field, detail: failure.detail, operation_id: body?.operation_id, code: body?.code, confirmation_target: body?.confirmation_target })
      if (body?.code === 'preview_stale') setInvalidPreview(read.data?.preview?.preview_id ?? null)
      if (!failure.status || failure.status >= 500) setUnknown(true)
      read.retry()
    } finally { if (context === readContext()) { setBusy(false); commandBusy.current = false } }
  }
  const save = async (redirect = true): Promise<Correction> => {
    if (receiptBlocked) throw new ApiError(409, '处理结果尚待核实，请先重新读取。')
    if (fieldsBlocked) throw new ApiError(400, '请先修正标记的更正字段。')
    const value = correctionSaveInput({ reason: draft.reason, operations: draft.operations })
    const result = id ? await corrections.save(id, draft.revision, value) : await corrections.create(value, key(value))
    if (context !== readContext()) throw new ApiError(409, '账本已切换，请重新进入更正记录。')
    setDraft({ reason: result.correction.reason, revision: result.correction.revision, operations: result.correction.operations }); applied.current = result.correction.revision
    lastSaved.current = { context, value: JSON.stringify({ reason: result.correction.reason, operations: result.correction.operations }) }
    if (!id) {
      saveView('correction.draft:new-adjustment', { reason: emptyReason(), operations: [], revision: '' })
      if (redirect) { permitLeave.current = true; goCorrection(result.correction.id) }
    }
    return result.correction
  }
  const savePreview = () => command(async () => {
    const fixedPolicyDraft = id && server?.operations.some(operation => operation.type === 'policy_restatement')
    const correction = !fixedPolicyDraft && (dirty || !id) ? await save() : server!
    const result = await freshCommand(['preview', correction.id, correction.revision], key => corrections.preview(correction.id, correction.revision, key)); setRun(result.run ?? null)
    if (context !== readContext()) return
    setEditing(false); setUnknown(false); read.retry()
  })
  const allow = (action: string) => read.receiptCurrent && (read.data?.allowed_actions.includes(action as never) ?? false)
   
  const editingAllowed = !id || Boolean(server?.allowed_actions.includes('edit'))
  const ready = read.receiptCurrent && !unknown && !executionIntent.pending && server?.state === 'ready' && !read.previewError && read.data?.preview && validAccountingEffect(read.data.preview.accounting_effect) && read.data.preview.can_execute && read.data.preview.retention.complete && allow('execute') && !dirty && !conflict && !read.error && !read.busy && invalidPreview !== read.data.preview.preview_id
  const inlineError = errorField?.field === 'reason.text' || errorField?.field === 'reason.evidence' || draft.operations.some((operation, index) => (!errorField?.operation_id || errorField.operation_id === operation.operation_id) && (!errorField?.field?.startsWith('operations.') || errorField.field.startsWith('operations.' + index + '.')) && operationErrorIsInline(operation, errorField?.field))
  const previewInvalid = Boolean(read.data?.preview && invalidPreview === read.data.preview.preview_id)
  const failedPreview = !editing && !dirty && !read.data?.preview && savedPreviewFailed && allow('preview')
  const reasonLabel = correctionLabel(options.data?.reason_options.find(option => option.code === server?.reason.code)?.label ?? uiText("原因未提供", "Reason unavailable"), uiText)
  const policyOperation = server?.operations.find(operation => operation.type === 'policy_restatement')
  const material = server?.reason.code === 'material_prior_error'
  const historicalIssue = Boolean(policyOperation || material)
  const allowMaterial = !draft.operations.some(operation => operation.type === 'policy_restatement' ||
    operation.type === 'voucher_update' && Object.keys(operation.changes).length === 1 && 'note' in operation.changes)
  const materialFieldsReady = draft.reason.code !== 'material_prior_error' ||
    Boolean(allowMaterial && draft.reason.text.trim() && draft.reason.evidence?.trim())
  const reasonReady = materialFieldsReady && confirmedCorrectionReason(draft.reason, options.data)
  const appendSourceReview = async (operation: SourceReviewOperation, reason: CorrectionReason, revision: string) => {
    if (!id || receiptBlocked || commandBusy.current || fieldsBlocked || dirty || conflict || !editingAllowed || revision !== draft.revision) throw new ApiError(409, '草稿已变化或字段待修正，请保存后重新核对。')
    commandBusy.current = true; setBusy(true); setError(''); setErrorField(undefined)
    try {
      const retained = operation.type === 'manual_void'
        ? draft.operations.filter(existing => !(existing.type === 'source_link' && existing.manual.locator === operation.target.locator))
        : draft.operations
      const result = await corrections.save(id, revision, { reason, operations: [...retained, operation] })
      if (context !== readContext()) throw new ApiError(409, '账本已切换，请重新进入更正记录。')
      const correction = result.correction
      setDraft({ reason: correction.reason, operations: correction.operations, revision: correction.revision }); applied.current = correction.revision
      lastSaved.current = { context, value: JSON.stringify({ reason: correction.reason, operations: correction.operations }) }
      read.retry()
    } catch (failure) { if (context === readContext()) read.retry(); throw failure }
    finally { if (context === readContext()) { commandBusy.current = false; setBusy(false) } }
  }
  const completed = !executionIntent.pending && read.receiptCurrent && Boolean(server?.state === 'completed' && read.data?.execution?.committed && read.data.execution.result)
   
   
  const checkingStatus = Boolean(id && (!server || read.error || unknown || executionIntent.pending))
  const header = checkingStatus ? uiText('正在核实处理状态', 'Checking status')
    : server?.state === 'previewing' || server?.state === 'executing' ? uiText('更正记录', 'Correction')
    : server?.state === 'completed' ? historicalIssue ? uiText('已发行新版报表', 'New reports issued') : uiText('修改已完成', 'Changes applied')
      : server ? historicalIssue && server.state === 'ready' ? uiText('待确认发行', 'Ready to issue') : correctionLabel(CORRECTION_STATE[server.state], uiText) : uiText('更正草稿', 'Correction draft')
  const showDraftStatus = !checkingStatus && editing && editingAllowed
  const draftStatus = showDraftStatus && dirty && (!id || draft.revision) ? uiText('尚未保存', 'Unsaved')
    : showDraftStatus && !dirty && server?.state === 'draft' ? uiText('已保存', 'Saved') : undefined
  return <div ref={errorBody} className={SECTION_GAP + ' mx-auto w-full min-w-0 max-w-3xl'} data-correction-work>
    <Section><SectionHead title={header} meta={draftStatus}><Button variant="outline" size="sm" onClick={() => goCorrection()}>{uiText("返回更正记录", "Back to corrections")}</Button></SectionHead>
      <SectionBody>{!completed && server?.summary && <details className="text-min text-ink-3"><summary className="cursor-pointer">{uiText("修改说明", "Change details")}</summary><p>{correctionLabel(server.summary, uiText)}</p></details>}
        {server && !editing && !completed && !read.data?.preview?.material_prior_error && <p className="text-sm text-ink-2">{uiText("更正原因：", "Reason for correction: ")}{reasonLabel}{server.reason.text ? ' ' + server.reason.text : ''}</p>}
        {error && !inlineError && !businessReviewError && <Banner tone="bad">{error}</Banner>}<ReadNotice error={read.error} retained={Boolean(read.data)} retry={read.retry}/>
        {executionIntent.pending && <Banner tone="warn">{uiText("正在核实本次确认的结果。", "Verifying confirmation…")}
          <Button variant="outline" size="sm" disabled={executionIntent.checking} onClick={() => { void executionIntent.check() }}>{uiText("读取处理状态", "Check status")}</Button>
          {executionIntent.pending.canRetry && <Button variant="outline" size="sm" disabled={busy} onClick={() => {
            void command(async () => { await executionIntent.retrySame() }, true)
          }}>{uiText("重试同一确认", "Retry this confirmation")}</Button>}
        </Banner>}
        {executionIntent.readError && <Banner tone="warn">{executionIntent.readError}</Banner>}
        {unknown && !executionIntent.pending && <Banner tone="warn">{uiText("请求结果尚未核实，不会自动重新更新。", "The outcome is unverified. No changes will be resubmitted automatically.")}<Button variant="outline" size="sm" onClick={() => {
          if (id) { unknownRead.current = true; read.retry() } else void command(async () => { await save() })
        }}>{id ? uiText("读取处理状态", "Check status") : uiText("重试保存同一草稿", "Retry saving this draft")}</Button></Banner>}
        {conflict && <Banner tone="warn">{uiText("服务器草稿已变化，本地输入仍保留。", "The saved draft changed. Your local edits are retained.")}<Button variant="outline" size="sm" onClick={() => { if (server) { setDraft({ reason: server.reason, operations: server.operations, revision: server.revision }); applied.current = server.revision } }}>{uiText("放弃本地修改并载入当前草稿", "Discard local edits and reload draft")}</Button></Banner>}
        {server?.error && server.error.detail !== error && (!businessReviewError || !editing || !editingAllowed) && <Banner tone="warn">
          {server.error.code === 'correction_task_failed' ? uiText("报表更新未完成，可以重新预览。", "Reports were not updated. Preview again.") : server.error.detail}
        </Banner>}
        <ReadNotice error={options.error} retained={Boolean(options.data)} retry={options.retry}/>
      </SectionBody>
    </Section>
    {completed && read.data && <>
      <CompletedResult execution={read.data.execution!} reason={read.data.correction.reason} reasonLabel={reasonLabel} summary={server?.summary} subject={completedSubject(server!, read.data.preview)}>
        {read.data.history.length > 0 && <div data-correction-history-details><CorrectionHistory events={read.data.history} collapsed={false}/></div>}
        {read.data.preview && <div data-completed-impact><CorrectionPreview completed value={read.data.preview} onRetentionChanged={() => { setInvalidPreview(read.data!.preview!.preview_id); read.retry() }}/></div>}
      </CompletedResult>
    </>}
    {policyOperation && id && !completed && !read.data?.preview && allow('preview') && <Section>
      <SectionHead title={uiText("追溯调整会计政策", "Apply policy retrospectively")} meta={uiText(policyOperation.amendment.effective_from + ' 起', 'From ' + policyOperation.amendment.effective_from)} />
      <SectionBody>
        <p className="m-0 whitespace-pre-wrap text-sm text-ink-2">{policyOperation.amendment.reason}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button disabled={busy || unknown || receiptBlocked || !server?.reason.confirmed}
            loading={busy} onClick={() => { void savePreview() }}>{uiText("预览发行影响", "Preview report impact")}</Button>
          {allow('cancel') && <Button variant="outline" disabled={busy || receiptBlocked}
            onClick={() => { void command(async () => { await corrections.cancel(id, server!.revision); read.retry() }) }}>{uiText("放弃草稿", "Discard draft")}</Button>}
        </div>
      </SectionBody>
    </Section>}
    {!policyOperation && (!id || editing && editingAllowed) && options.data && <Section><SectionHead title={uiText("修改内容", "Changes")}>
      {addableOperations.length > 0 && <DropdownMenu><DropdownMenuTrigger render={<Button variant="outline" size="sm" disabled={busy || Boolean(options.error) || options.busy}/>}>{uiText("添加事项", "Add change")}</DropdownMenuTrigger><DropdownMenuContent>
        {addableOperations.map(type => <DropdownMenuItem key={type.type} disabled={draft.operations.length >= options.data!.limits.max_operations} onClick={() => {
          operationKeys.current.push(crypto.randomUUID()); setDraft(old => ({ ...old, operations: [...old.operations, type.type === 'manual_create' ? { type: 'manual_create', entry: { kind: 'expense', date: localDate(), account_id: '', amount: '' } } : newAdjustment(options.data)] }))
        }}>{correctionLabel(type.label, uiText)}</DropdownMenuItem>)}
      </DropdownMenuContent></DropdownMenu>}
    </SectionHead><SectionBody><div className="space-y-5">{draft.operations.map((operation, index) => <details key={operation.operation_id ?? operationKeys.current[index]} open={draft.operations.length === 1 || operation.type === 'queue_decisions' && projectsBusiness(operation) || operation.type === 'source_link' && Boolean(operation.review_context) || Boolean(errorField?.field?.startsWith('operations.' + index + '.') && operationErrorIsInline(operation, errorField.field)) || undefined}>
      <summary className="cursor-pointer text-sm font-bold">{correctionLabel(operationTitle(operation), uiText)}</summary><div className="mt-3 space-y-3">
        <OperationEditor value={operation} savedOperation={Boolean(server?.operations.some(saved => saved.operation_id === operation.operation_id && sameJson(saved, operation)))} correctionId={id ?? undefined} draftRevision={draft.revision || undefined} draftBusinessDirty={businessDirty} draftSourceDirty={sourceDirty} projectBusiness={projectsBusiness(operation)} businessReviewTarget={businessReviewError?.confirmation_target}
          businessReviewExists={operation.type === 'source_correct' && hasBusinessReview(operation.target.locator)} onBusinessReview={value => {
            if (!id || busy || conflict || sourceDirty || !editingAllowed) return
            setDraft(old => old.operations.some(item => item.type === 'queue_decisions' && item.related_original?.locator === value.related_original?.locator) ? old : { ...old, operations: [...old.operations, value] })
          }} disabled={busy || conflict} onReadyChange={['manual_create', 'manual_update', 'source_correct', 'queue_decisions'].includes(operation.type) ? valid => editorReady(operation.operation_id ?? operationKeys.current[index]!, valid) : undefined} error={errorField?.operation_id && errorField.operation_id !== operation.operation_id || errorField?.field?.startsWith('operations.') && !errorField.field.startsWith('operations.' + index + '.') ? undefined : errorField} onChange={value => setDraft(old => ({ ...old, operations: old.operations.map((item, i) => i === index ? value : item) }))}/>
        <Button variant="outline" size="sm" disabled={busy} onClick={() => { operationKeys.current.splice(index, 1); setErrorField(undefined); setDraft(old => ({ ...old, operations: old.operations.filter((_, i) => i !== index) })) }}>{uiText("移出草稿", "Remove from draft")}</Button>
      </div></details>)}</div><div className="mt-5"><ReasonPicker allowMaterial={allowMaterial} error={errorField} value={draft.reason} options={options.data} disabled={busy || conflict} onChange={reason => setDraft(old => ({ ...old, reason }))}/></div>
      <div className="mt-5" data-draft-source-review>
        {!id || fieldsBlocked || dirty || draft.revision !== server?.revision || read.busy || read.error ? <details className="text-min text-ink-3"><summary className="cursor-pointer">{uiText("核对手工记录", "Review manual entries")}</summary><Button variant="outline" size="sm" disabled={busy || conflict || fieldsBlocked || Boolean(read.error) || !draft.operations.length} onClick={() => { void command(async () => { await save(); read.retry() }) }}>{uiText("保存草稿后核对", "Save draft and review")}</Button></details>
          : server.months.map(month => <SourceReviewPanel key={id + ':' + month} compact month={month} draftContext={{ correction_id: id, draft_revision: draft.revision }} initialReason={draft.reason} disabled={busy || conflict} canRead={() => !commandBusy.current && context === readContext()} hasDraftLink={locator => draft.operations.some(operation => operation.type === 'source_link' && operation.manual.locator === locator)} onAppend={appendSourceReview}/>)}
      </div>
      <div className="mt-5 flex flex-wrap gap-2"><Button disabled={busy || receiptBlocked || conflict || fieldsBlocked || !draft.operations.length || !reasonReady} loading={busy} onClick={() => { void savePreview() }}>{uiText("保存并预览影响", "Save and preview")}</Button>
        <DropdownMenu><DropdownMenuTrigger render={<Button variant="outline" disabled={busy || receiptBlocked || conflict}/>}>{uiText("更多", "More")}</DropdownMenuTrigger><DropdownMenuContent>
          <DropdownMenuItem disabled={receiptBlocked || fieldsBlocked || !materialFieldsReady || !draft.operations.length} onClick={() => { void command(async () => { await save(); read.retry() }) }}>{uiText("仅保存草稿", "Save draft only")}</DropdownMenuItem>
          {allow('cancel') && <DropdownMenuItem onClick={() => { void command(async () => { await corrections.cancel(id!, server!.revision); read.retry() }) }}>{uiText("放弃整批草稿", "Discard entire draft")}</DropdownMenuItem>}
        </DropdownMenuContent></DropdownMenu>
      </div>
    </SectionBody></Section>}
    {id && read.data && <>
      {read.previewError && <div className="space-y-3"><Banner tone="warn">{server?.state === 'completed' ? uiText("无法完整读取本次影响预览。", "Could not load the full preview.") : read.previewError} {uiText("已保存的记录仍保留。", "Saved entries are retained.")}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重新读取预览", "Reload preview")}</Button></Banner>{allow('execute') && <Button disabled>{uiText("确认更新", "Confirm update")}</Button>}</div>}
      {!policyOperation && !editing && !read.data.preview && (failedPreview || allow('edit')) && <div className="flex flex-wrap gap-2">
        {failedPreview && <Button loading={busy} disabled={busy || unknown || receiptBlocked || !server?.reason.confirmed}
          onClick={() => { void savePreview() }}>{uiText("重新预览", "Preview again")}</Button>}
        {allow('edit') && <Button variant="outline" disabled={busy || unknown} onClick={() => setEditing(true)}>{uiText("继续编辑更正草稿", "Continue editing draft")}</Button>}
      </div>}
      {['previewing', 'executing', 'recovery_required'].includes(read.data.correction.state) && <CorrectionTask detail={read.data} startedRun={run} reload={read.retry}/>}
      {read.data.preview && !editing && !completed && <>
        {invalidPreview === read.data.preview.preview_id && <Banner tone="warn">{uiText("上次预览已失效，请重新预览。", "Preview expired. Generate a new preview.")}</Banner>}
        <CorrectionPreview completed={read.data.correction.state === 'completed'} value={read.data.preview} onRetentionChanged={() => { setInvalidPreview(read.data!.preview!.preview_id); read.retry() }}/>
        {read.data.correction.state !== 'completed' && <div className="flex flex-wrap gap-2">
          {allow('execute') && !previewInvalid && !read.data.preview.no_changes && <Button loading={busy} disabled={!ready || busy || unknown} onClick={() => { void command(async () => {
            const value = read.data!; const result = await executionIntent.start(value.correction.revision, value.preview!, key(['execute', id, value.correction.revision, value.preview!.preview_id])); setRun(result?.run ?? null); read.retry()
          }) }}>{historicalIssue ? uiText("确认发行新版", "Confirm new version") : uiText("确认更新", "Confirm update")}</Button>}
          {allow('preview') && (!ready || previewInvalid) && <Button variant={previewInvalid ? 'default' : 'outline'} disabled={busy || read.busy} onClick={() => { void command(async () => { const result = await freshCommand(['preview', id, server!.revision], key => corrections.preview(id, server!.revision, key)); setRun(result.run ?? null); read.retry() }) }}>{uiText("重新预览", "Preview again")}</Button>}
          {!policyOperation && allow('edit') && <Button variant="outline" disabled={busy} onClick={() => setEditing(true)}>{uiText("返回修改", "Back to editing")}</Button>}
        </div>}
      </>}
      {allow('recover') && read.data.execution && <Button loading={busy} disabled={busy || read.busy} onClick={() => { void command(async () => { const result = await freshCommand(['recover', id, read.data!.execution!.execution_id], key => corrections.recover(id, read.data!.execution!.execution_id, key, correctionFinancialChange(read.data, id))); setRun(result.run ?? null); read.retry() }, read.receiptCurrent && executionIntent.pending?.executionId === read.data?.execution?.execution_id) }}>{uiText("恢复更正", "Resume correction")}</Button>}
      {!completed && read.data.history.length > 0 && <CorrectionHistory events={read.data.history}/>}

    </>}
    {!options.data && !options.error && <p role="status">{uiText("正在读取可用更正操作…", "Loading correction options…")}</p>}
    <Dialog open={Boolean(pendingLeave)} onOpenChange={next => { if (!next) setPendingLeave(null) }}><DialogContent>
      <DialogHeader><DialogTitle>{uiText("保存未提交的更改？", "Save changes?")}</DialogTitle><DialogDescription>{uiText("草稿保存不会更新正式账本。", "Saving a draft leaves the official ledger unchanged.")}</DialogDescription></DialogHeader>
      <DialogFooter><Button variant="outline" disabled={busy} onClick={() => setPendingLeave(null)}>{uiText("继续编辑", "Keep editing")}</Button>
        <Button variant="outline" disabled={busy} onClick={() => { const proceed = pendingLeave; setPendingLeave(null); setDraft(server ? { reason: server.reason, operations: server.operations, revision: server.revision } : { reason: emptyReason(), operations: [], revision: '' }); permitLeave.current = true; proceed?.() }}>{uiText("放弃未保存修改", "Discard changes")}</Button>
        <Button loading={busy} onClick={() => { void command(async () => { await save(false); const proceed = pendingLeave; setPendingLeave(null); permitLeave.current = true; proceed?.() }) }}>{uiText("保存草稿并离开", "Save draft and leave")}</Button></DialogFooter>
    </DialogContent></Dialog>
  </div>
}
function newAdjustment(options: CorrectionOptions | null): CorrectionOperation {
  return { type: 'adjustment_create', voucher: { date: localDate(), narration: '', lines: Array.from({ length: options?.limits.min_adjustment_lines ?? 2 }, () => ({ account: '', debit: null, credit: null, currency: '' })) } }
}

function completedSubject(correction: Correction, preview: import('../api/correctionTypes').CorrectionPreview | null): VoucherSnapshot | null {
  const references = correction.operations.map(operation => 'target' in operation ? operation.target : operation.related_original)
  const first = references[0]
  if (!first || !references.every(reference => reference?.locator === first.locator)) return null
  return preview?.operations.find(operation => operation.before?.transaction.id === first.entry_id)?.before ?? null
}
function CompletedResult({ execution, reason, reasonLabel, summary, subject, children }: { execution: CorrectionExecution; reason: CorrectionReason; reasonLabel: string; summary?: string; subject: VoucherSnapshot | null; children?: ReactNode }) {
  const { t: uiText } = useI18n()
  const result = execution.result!
  const reportMonths = [...new Set(result.archives.map(archive => archive.month))].sort()
  const [opening, setOpening] = useState<string | null>(null)
  const [reportError, setReportError] = useState<{ month: string; error: unknown } | null>(null)
  const request = useRef<string | null>(null)
  useEffect(() => () => { request.current = null }, [])
  const openReport = async (month: string) => {
    if (request.current) return
    const context = readContext(), origin = window.location.pathname + window.location.search
    const current = () => request.current === month && readContext() === context &&
      window.location.pathname + window.location.search === origin
    request.current = month
    setOpening(month); setReportError(null)
    try {
      const archive = await corrections.currentReportArchive(month)
      if (current()) navigate(BASE + '/statements?' + new URLSearchParams({ month, asof: archive }))
    } catch (error) {
      if (current()) setReportError({ month, error })
    } finally {
      if (current()) setOpening(null)
      if (request.current === month) request.current = null
    }
  }
  return <div data-completed-result className="space-y-4">
    {subject && <VoucherPostings snapshot={subject} compact/>}
    <p className="m-0 text-min text-ink-3"><CorrectionTimestamp value={execution.finished_at}/></p>
    {result.retention_pending && <Banner tone="warn">{uiText("部分旧报表尚未清理。", "Some older reports are awaiting removal.")}<VersionManager month={reportMonths[0] ?? result.months[0] ?? ''}/></Banner>}
    <div className="flex flex-wrap items-center gap-2" data-current-reports>{reportMonths.length ? reportMonths.map((month, index) =>
      <Button key={month} variant={index === 0 ? 'default' : 'outline'} disabled={opening !== null}
        loading={opening === month} onClick={() => { void openReport(month) }}>
        {reportMonths.length === 1 ? uiText("查看修改后的报表", "View updated reports") : uiText(`查看 ${month} 报表`, `View ${month} reports`)}
      </Button>) : <>
        <Button onClick={() => navigate(BASE + '/books/journal' + (result.months.length === 1 ? '?' + new URLSearchParams({ month: result.months[0]! }) : ''))}>{uiText("返回账簿", "Back to books")}</Button>
        <p className="m-0 text-sm text-ink-3">{uiText("未发行新版报表。", "No new report was issued.")}</p>
      </>}
    </div>
    {reportError && <ReadNotice error={reportError.error} retry={() => { void openReport(reportError.month) }} />}
    <details data-completed-details className="text-sm"><summary className="cursor-pointer text-ink-2">{uiText("查看详情", "View details")}</summary><div className="mt-3 space-y-3">
      {summary && <p>{correctionLabel(summary, uiText)}</p>}<p>{uiText("更正原因：", "Reason for correction: ")}{reason.confirmed ? reasonLabel : uiText("原因尚未确认", "Reason unconfirmed")}{reason.confirmed && reason.text ? ' ' + reason.text : ''}</p>
      {result.archives.length > 0 && <ul className="m-0 mb-2 list-none space-y-1 p-0" data-issued-versions aria-label={uiText("本次发行的报表版本", "Report versions issued")}>{result.archives.map(archive => <li key={archive.month + ':' + archive.archive}>{archive.month} {archiveVersionLabel(archive.archive, uiText)}</li>)}</ul>}
      {!result.retention_pending && <VersionManager month={reportMonths[0] ?? result.months[0] ?? ''}/>}
      {children}
    </div></details>
  </div>
}

function CorrectionHistory({ events, collapsed = true }: { events: HistoryEvent[]; collapsed?: boolean }) {
  const { t: uiText } = useI18n()
  const rows = <ol className="list-none space-y-3 pl-0">{events.map(event => <li key={event.event_id} className="text-sm"><span className="text-ink-3"><CorrectionTimestamp value={event.at}/></span><p className="mt-1 mb-0 whitespace-pre-wrap wrap-anywhere">{correctionLabel(event.detail, uiText)}</p>{Boolean(event.months?.length) && <p className="mt-1 mb-0 text-ink-2">{event.months!.join(uiText("、", ", "))}</p>}</li>)}</ol>
  return collapsed ? <details data-correction-history-details className="text-sm"><summary className="cursor-pointer text-ink-2">{uiText("查看操作记录", "View activity log")}</summary>{rows}</details> : <Section><SectionHead title={uiText("操作记录", "Activity log")}/><SectionBody>{rows}</SectionBody></Section>
}
