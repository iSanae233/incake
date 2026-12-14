import { useI18n } from "../../i18n"
import type { ReviewWriteGuard } from '../../lib/reviewWriteGuard'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { corrections, correctionOptionsPath, sourceReviewPath, voucherPath } from '../../api/corrections'
import { entriesApi } from '../../api/entries'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import { useRead } from '../../api/useRead'
import { readContext } from '../../api/readCache'
import { ApiError } from '../../api/errors'
import { emptyReason, isDraftManualRef, type CorrectionOperation, type CorrectionReason, type SourceReviewManualRef } from '../../api/correctionTypes'
import type { LinkCandidate, SourceReviewItem, SourceReviewQuery, SourceReviewContext } from '../../api/sourceReviewTypes'
import { formatSourceAmount } from '../../lib/presentation/amount'
import { appHref, goCorrection } from '../../lib/correctionUi'
import { navigate } from '../../router'
import { Section, SectionHead, SectionBody } from '../layout/Section'
import { PeriodBar } from '../layout/PeriodBar'
import { monthSpanLength, rangeError, shiftMonth } from '../../lib/datePeriod'
import { Banner } from '../layout/Banner'
import { confirmedCorrectionReason, ReasonPicker } from './ReasonPicker'
import { Field } from '../Field'
import { Input } from '../ui/input'
import { Button } from '../ui/button'
import { Checkbox } from '../ui/checkbox'
import { Dialog, DialogContent, DialogTitle, DialogHeader, DialogDescription, DialogFooter } from '../ui/dialog'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '../ui/table'
import { Pager, usePaged, DEFAULT_PAGE_SIZE } from '../Pager'
import { JournalText } from '../JournalText'
import { ChoiceGroup } from '../ChoiceGroup'
import { Collapse, CollapseChevron } from '../Collapse'

type ManualVoid = { type: 'manual_void'; target: VoucherRef; version: string }
export type SourceReviewOperation = Extract<CorrectionOperation, { type: 'source_link' }> | ManualVoid

function useManualVoid(manual?: SourceReviewManualRef, canRead?: () => boolean) {
  const ref = manual && !isDraftManualRef(manual) && manual.source === 'manual' && manual.stage === 'posted'
    && !manual.archive && manual.entry_id ? manual : null
  const read = useRead(ref ? voucherPath(ref.locator) : null, () => corrections.voucher(ref!.locator), canRead)
  const data = read.data, mode = data?.capabilities.save_mode
  const current = data?.current_ref
  const operation: ManualVoid | null = ref && data && current && !read.busy && !read.error
    && data.as_issued === null && current.locator === ref.locator && data.voucher_ref.locator === ref.locator
    && !data.current_changes.length && data.capabilities.actions.includes('manual_void')
    && (mode === 'direct' || mode === 'correction') && data.transaction.version
    ? { type: 'manual_void', target: current, version: data.transaction.version } : null
  return { read, mode, operation }
}

type Selection = { item: SourceReviewItem; candidate: LinkCandidate | null; decision: 'same_transaction' | 'keep_both' | 'not_in_statement' | 'manual_void' | null; scope: string; context: number; reviewContext: SourceReviewContext | null; draftRevision: string | null }
interface SourceReviewDraft { correction_id: string; draft_revision: string }

 
export function SourceReviewPanel({ month, disabled, draftContext, initialReason, onAppend, canRead, compact = false, onWriteGuard, onWriteIssue, onDeleted, hasDraftLink }: {
  month: string; disabled?: boolean; draftContext?: SourceReviewDraft; initialReason?: CorrectionReason
  onAppend?: (operation: SourceReviewOperation, reason: CorrectionReason, revision: string) => Promise<void>
  onWriteGuard?: (guard: ReviewWriteGuard | null) => void
  onWriteIssue?: () => void
  onDeleted?: () => void
  hasDraftLink?: (locator: string) => boolean
  canRead?: () => boolean; compact?: boolean
}) {
  const { t: uiText } = useI18n()
  const [search, setSearch] = useState<{ manual: string; query: SourceReviewQuery } | null>(null)
  const [searchText, setSearchText] = useState(''), [from, setFrom] = useState(month), [to, setTo] = useState(month)
  const query = { ...search?.query, ...draftContext }
  const read = useRead(sourceReviewPath(month, query), () => corrections.sourceReview(month, query), canRead)
  const panelId = useId(), keyword = useRef<HTMLInputElement>(null)
  const [panelOpen, setPanelOpen] = useState(!compact)
  const [searchTarget, setSearchTarget] = useState<SourceReviewItem | null>(null), [expanded, setExpanded] = useState<string | null>(null)
  const items = usePaged(read.data?.items ?? [])
  const searchItem = read.data?.items.find(item => item.review_id === searchTarget?.review_id && item.manual.locator === searchTarget.manual.locator)
  const [selected, setSelected] = useState<Selection | null>(null), [reason, setReason] = useState<CorrectionReason>(emptyReason)
  const [useSource, setUseSource] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('')
  const writing = useRef(false), keys = useRef(new Map<string, string>())
  const selectionNow = useRef(selected)
  selectionNow.current = selected
  const issueCallback = useRef(onWriteIssue)
  issueCallback.current = onWriteIssue
  const setSelection = (next: Selection | null) => {
    selectionNow.current = next
    setSelected(next)
    issueCallback.current?.()
  }
  const localGuard = useRef<ReviewWriteGuard>({
    read: () =>
      writing.current
        ? { kind: 'saving', message: '正在保存手工记录核对结果，请稍候。' }
        : selectionNow.current
          ? { kind: 'dirty', message: '请先保存或取消当前手工记录核对。' }
          : null,
    focus: () => {
      const dialog = document.querySelector<HTMLElement>('[data-source-review-dialog]')
      dialog?.focus()
    },
    discard: () => {
      setSelection(null)
    }
  })
  useEffect(() => {
    onWriteGuard?.(localGuard.current)
    return () => onWriteGuard?.(null)
  }, [onWriteGuard])
  useEffect(() => {
    issueCallback.current?.()
  })
  const manualContextValid = (item: SourceReviewItem) => !isDraftManualRef(item.manual) || Boolean(draftContext && item.manual.correction_id === draftContext.correction_id && read.data?.review_context?.correction_id === draftContext.correction_id && read.data.review_context.token)
  const open = (item: SourceReviewItem, candidate: LinkCandidate | null, decision: Selection['decision']) => {
    setSelection({ item, candidate, decision, scope: read.data!.scope.revision, context: readContext(), reviewContext: read.data!.review_context ?? null, draftRevision: draftContext?.draft_revision ?? null }); setReason(initialReason ?? emptyReason()); setUseSource(false); setError('')
  }
  const rangeIssue = rangeError(from, to)
  const pickSearch = (item: SourceReviewItem) => {
    setSearchTarget(item)
    if (search && search.manual !== item.manual.locator) { setSearch(null); items.reset() }
  }
  const beginSearch = () => {
    const item = searchItem
    if (!item || disabled || busy || read.busy || rangeIssue || !item.can_search || !manualContextValid(item)) return
    const months = Array.from({ length: monthSpanLength(from, to) }, (_, index) => shiftMonth(from, index))
    setSearch({ manual: item.manual.locator, query: { manual_locator: item.manual.locator, search: searchText, include_nonexact: true, months } })
    items.reset()
  }
  const projected = draftContext ? Boolean(read.data?.review_context?.token && read.data.review_context.correction_id === draftContext.correction_id && read.data.review_context.business_revision) : read.data?.review_context == null
  const stale = Boolean(selected && (selected.context !== readContext() || selected.draftRevision !== (draftContext?.draft_revision ?? null) || selected.reviewContext?.token !== read.data?.review_context?.token || selected.scope !== read.data?.scope.revision || !read.data.items.some(item => item.review_id === selected.item.review_id && item.revision === selected.item.revision && (!selected.candidate || item.candidates.some(candidate => candidate.candidate_id === selected.candidate!.candidate_id && candidate.revision === selected.candidate!.revision)))))
  const deleting = selected?.decision === 'manual_void'
  const canReadVoucher = () => !writing.current && (canRead?.() ?? true)
  const deletion = useManualVoid(deleting ? selected.item.manual : undefined, canReadVoucher)
  const directDelete = deleting && !draftContext && deletion.mode === 'direct'
  const needsReason = !deleting || Boolean(draftContext) || deletion.mode === 'correction'
  const options = useRead(selected && needsReason ? correctionOptionsPath(undefined, [month]) : null, () => corrections.options(undefined, [month]))
  const saveLabel = deleting ? (directDelete ? '确认删除' : '保存更正草稿') : '保存核对结果'
  const ready = Boolean(selected?.decision && manualContextValid(selected.item) && projected && !stale && !disabled && (!draftContext || onAppend) && !read.busy && !read.error && (!deleting || deletion.operation)
    && (!needsReason || options.data && !options.busy && !options.error && confirmedCorrectionReason(reason, options.data))
    && !(selected.decision === 'same_transaction' && selected.candidate?.blocked_reason && !(useSource && selected.candidate.use_source_decision_allowed)))
  const save = async () => {
    if (!selected || !selected.decision || !ready || writing.current) return
    const projection = selected.reviewContext ? { review_context: selected.reviewContext.token } : {}
    const operation: SourceReviewOperation = deleting ? deletion.operation! : selected.candidate ? {
      type: 'source_link', manual: selected.item.manual, imported: selected.candidate.imported,
      ...projection,
      candidate_id: selected.candidate.candidate_id, revision: selected.candidate.revision, scope_revision: selected.candidate.scope_revision,
      decision: selected.decision === 'same_transaction' ? 'same_transaction' : 'keep_both',
      ...(selected.decision === 'same_transaction' && selected.candidate.use_source_decision_allowed ? { use_source_decision: useSource } : {}),
    } : { type: 'source_link', manual: selected.item.manual, imported: null, review_id: selected.item.review_id, revision: selected.item.revision, scope_revision: selected.scope, decision: 'not_in_statement', ...projection }
    const value = { reason, operations: [operation] }, intent = JSON.stringify([selected.context, value])
    if (!keys.current.has(intent)) keys.current.set(intent, crypto.randomUUID())
    writing.current = true; issueCallback.current?.(); setBusy(true); setError('')
    try {
      if (operation.type === 'manual_void' && directDelete) {
        await entriesApi.deleteEntry(operation.target.entry_id!, operation.version)
        if (readContext() === selected.context) {
          setSelection(null); setExpanded(null); setSearch(null); setSearchTarget(null)
          onDeleted?.()
        }
      } else if (selected.draftRevision && onAppend) { await onAppend(operation, reason, selected.draftRevision); if (readContext() === selected.context) setSelection(null) }
      else { const result = await corrections.create(value, keys.current.get(intent)!); if (readContext() === selected.context) { writing.current = false; setSelection(null); goCorrection(result.correction.id) } }
    }
    catch (failure) {
      if (readContext() === selected.context) {
        setError(failure instanceof ApiError ? failure.detail : '请求未完成，请重新核对。')
        if (deleting) { writing.current = false; read.retry(); deletion.read.retry() }
      }
    }
    finally { writing.current = false; setBusy(false) }
  }
  if (projected && read.data && !read.data.items.length && !read.data.identity_conflicts.length && !read.error && !search && !selected) return null
  const blocked = Boolean(disabled || busy || read.busy || read.error || !projected)
  const pending = read.data?.items.filter(item => item.required && item.status !== 'resolved').length ?? 0
  if (compact && !panelOpen && !read.data?.identity_conflicts.some(conflict => conflict.blocking)) return <div data-source-review-entry>
    {read.error ? <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重新检查", "Check again")}</Button></Banner>
      : read.busy && !read.data ? <p role="status" className="text-min text-ink-3">{uiText("正在检查手工记录…", "Checking manual entries…")}</p>
        : read.data && <Button variant="outline" size="sm" onClick={() => setPanelOpen(true)}>{pending ? `${month} 有 ${pending} 条手工记录待核对` : `查看 ${month} 手工记录核对`}</Button>}
  </div>
  const searchControls = <details data-source-search-controls className="sticky top-[calc(var(--month-chrome-top,3.5rem)+var(--month-compact-height,0px))] z-sticky min-w-0 bg-bg text-sm">
    <summary className="cursor-pointer text-ink-2">{uiText("查找账单", "Find statement transaction")}
      {search && <span className="ml-2 text-min text-ink-3">{search.query.months?.[0] ?? month} {uiText("至", "to")} {search.query.months?.at(-1) ?? month}</span>}
    </summary>
    <div className="mt-3 space-y-3">
      <Field label={uiText("关键词", "Keywords")}><Input ref={keyword} value={searchText} onChange={event => setSearchText(event.target.value)}/></Field>
      <PeriodBar from={from} to={to} onRange={(first, last) => { setFrom(first); setTo(last) }}/>
      <div className="flex flex-wrap gap-2"><Button variant="outline" size="sm" disabled={blocked || !searchItem?.can_search || !searchItem || !manualContextValid(searchItem) || Boolean(rangeIssue)} onClick={beginSearch}>{uiText("查找", "Find")}</Button>
        {search && <Button variant="outline" size="sm" disabled={busy} onClick={() => { setSearch(null); items.reset() }}>{uiText("返回本月记录", "Back to monthly entries")}</Button>}</div>
    </div>
  </details>
  return <Section id={panelId}><SectionHead title={uiText("核对手工记录", "Review manual entries")} meta={<span className="inline-flex flex-wrap gap-x-3"><span>{month}</span>{items.total > 0 && <span>{items.total} {uiText("条", "items")}</span>}</span>}>{compact && <Button variant="outline" size="sm" onClick={() => setPanelOpen(false)}>{uiText("收起", "Collapse")}</Button>}</SectionHead><SectionBody><div data-source-review>
    {read.data && !projected && <Banner tone="warn">{uiText("暂时无法核对这些记录。", "These entries cannot be checked right now.")}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重新读取", "Reload")}</Button></Banner>}
    {read.error && <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重试", "Retry")}</Button></Banner>}
    {!read.data && !read.error && <p role="status" className="text-min text-ink-3">{uiText("正在读取手工记录…", "Loading manual entries…")}</p>}
    {read.data && <div className="space-y-5" id={panelId + '-items'}>
      {search && !read.data.items.length && <p className="text-sm text-ink-3">{uiText("没有找到记录，请调整查找条件。", "No results. Try different search criteria.")}</p>}
      {read.data.identity_conflicts.map((conflict, index) => <Banner key={index} tone={conflict.blocking ? 'bad' : 'warn'}>{conflict.source_name}：{conflict.detail}
        <details><summary className="cursor-pointer">{uiText("查看相关记录", "View related entries")}</summary><ul>{conflict.entries.map((entry, i) => <li key={i}>{entry.summary}</li>)}</ul></details>
        {conflict.action && appHref(conflict.action.href) && <Button variant="outline" size="sm" onClick={() => navigate(appHref(conflict.action!.href)!)}>{conflict.action.label}</Button>}
      </Banner>)}
      {items.rows.map(item => <ReviewItem key={item.review_id} item={item} expanded={expanded === item.review_id} blocked={blocked} valid={manualContextValid(item)}
        onToggle={() => { setExpanded(expanded === item.review_id ? null : item.review_id); pickSearch(item) }} searchControls={searchControls}
        canReadVoucher={canReadVoucher} onDelete={() => open(item, null, 'manual_void')} onCandidate={candidate => open(item, candidate, null)} onNotIncluded={() => open(item, null, 'not_in_statement')}/>)}
      {items.total > 0 && <Pager {...items.pager} showTotal={false} unit="manualEntry" topId={panelId + '-items'} className="pt-3"/>}
      <details><summary className="cursor-pointer text-min text-ink-3">{uiText("账单范围与核对依据", "Statement coverage and supporting records")}</summary><div className="mt-3 space-y-3">
        {read.data.scope.sources.map(source => <div key={source.source_id} className="text-sm"><p className="flex flex-wrap gap-x-3"><span>{source.label}</span><span>{source.accounts.map(account => account.name).join('、')}</span></p>
          <p>{uiText("核对期间：", "Review period: ")}{source.review_from} {uiText("至", "to")} {source.review_to}</p><p>{source.coverage_kind === 'declared' ? uiText("账单声明期间：", "Statement period: ") : source.coverage_kind === 'observed' ? uiText("已观察到的记录：", "Observed transactions: ") : uiText("账单期间未知：", "Unknown statement period: ")}{(source.coverage_kind === 'observed' ? source.observed_from : source.from) ?? '—'} {uiText("至", "to")} {(source.coverage_kind === 'observed' ? source.observed_to : source.to) ?? '—'}</p>
          <ul>{source.evidence.map((line, index) => <li key={index}>{line}</li>)}</ul></div>)}
      </div></details>
    </div>}
    <Dialog open={Boolean(selected)} onOpenChange={open => { if (!open && !busy) setSelection(null) }}><DialogContent data-source-review-dialog tabIndex={-1} className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-3xl">
      <DialogHeader><DialogTitle>{deleting ? uiText("删除手工记录", "Delete manual entry") : uiText("核对手工记录与账单", "Compare manual entry with statement")}</DialogTitle><DialogDescription className="sr-only">{deleting ? uiText("核对此次删除的记录。", "Check the entry to delete.") : uiText("确认两条记录是否为同一笔。", "Confirm whether these are the same transaction.")}</DialogDescription></DialogHeader>
      <div className="min-h-0 space-y-4 overflow-auto scrollbar-thin" data-source-review-dialog-body>
        {selected && <><div className="grid gap-3 sm:grid-cols-2"><div><p className="mb-1 mt-0 text-min text-ink-3">{uiText("手工记录", "Manual entry")}</p><JournalText label={uiText("手工记录", "Manual entry")} preview={selected.item.manual_summary}>{selected.item.manual_summary}</JournalText></div>{selected.candidate && <div><p className="mb-1 mt-0 text-min text-ink-3">{uiText("账单记录", "Statement transaction")}</p><JournalText label={uiText("账单记录", "Statement transaction")} preview={selected.candidate.imported_label}>{selected.candidate.imported_label}</JournalText></div>}</div>
          {selected.candidate && <><CandidateDifferences value={selected.candidate}/><ChoiceGroup size="default" label={uiText("核对结果", "Review result")} value={selected.decision ?? ''} options={selected.candidate.allowed_decisions.flatMap<{ value: string; label: string }>(decision => decision === 'same_transaction' ? [{ value: decision, label: '同一笔，关联账单' }] : decision === 'keep_both' ? [{ value: decision, label: '两笔记录，分别保留' }] : [])}
            onChange={decision => { if ((decision === 'same_transaction' || decision === 'keep_both') && selected.candidate?.allowed_decisions.includes(decision)) { setSelected({ ...selected, decision }); setUseSource(false) } }}/></>}
          {selected.decision === 'not_in_statement' && <p className="text-sm font-bold">{uiText("本次账单未包含这笔", "Missing from this statement")}</p>}
          {selected.decision === 'same_transaction' && selected.candidate?.use_source_decision_allowed && <label className="flex items-center gap-2 text-body"><Checkbox checked={useSource} onCheckedChange={checked => setUseSource(checked === true)} disabled={busy}/>{uiText("采用账单的记账方式", "Use statement treatment")}</label>}
          {selected.candidate?.blocked_reason && <Banner tone="warn">{selected.candidate.blocked_reason}</Banner>}
          {deleting && deletion.operation && <p className="text-sm text-ink-2">{directDelete ? uiText("确认后，这笔手工记录会从账本移除。", "Confirming removes the manual entry from the ledger.") : uiText("保存撤销操作后，可在更正草稿中预览影响。", "Save the reversal to preview its impact in the correction draft.")}</p>}
          {deleting && draftContext && hasDraftLink?.(selected.item.manual.locator) && <p className="text-sm text-ink-2">{uiText("此草稿中这笔记录的核对选择将由撤销操作取代。", "This reversal replaces the previous match in this draft.")}</p>}
          {deleting && deletion.read.error && <Banner tone="warn">{deletion.read.error}<Button variant="outline" size="sm" onClick={deletion.read.retry}>{uiText("重试读取凭证", "Reload entry")}</Button></Banner>}
          {needsReason && options.data && !(draftContext && initialReason?.confirmed && initialReason.code) && <ReasonPicker value={reason} onChange={setReason} options={options.data} disabled={busy}/>}</>}
        {needsReason && options.error && <Banner tone="warn">{options.error}<Button variant="outline" size="sm" onClick={options.retry}>{uiText("重试读取原因", "Reload reasons")}</Button></Banner>}
        {stale && <Banner tone="warn">{uiText("记录已变化，请重新选择。当前输入仍保留。", "Entry changed. Select again. Your input is retained.")}</Banner>}
        {error && <Banner tone="bad">{error}</Banner>}
      </div><DialogFooter><Button variant="outline" disabled={busy} onClick={() => setSelection(null)}>{uiText("取消", "Cancel")}</Button><Button variant={directDelete ? 'danger-solid' : 'default'} loading={busy} disabled={!ready || busy} onClick={() => { void save() }}>{saveLabel}</Button></DialogFooter>
    </DialogContent></Dialog>
  </div></SectionBody></Section>
}

function ReviewItem({ item, expanded, blocked, valid, onToggle, searchControls, onCandidate, onNotIncluded, onDelete, canReadVoucher }: {
  item: SourceReviewItem; expanded: boolean; blocked: boolean; valid: boolean; onToggle: () => void; searchControls: ReactNode
  onCandidate: (candidate: LinkCandidate) => void; onNotIncluded: () => void; onDelete: () => void; canReadVoucher: () => boolean
}) {
  const { t: uiText } = useI18n()
  const candidates = usePaged(item.candidates), topId = useId()
  const deletion = useManualVoid(expanded ? item.manual : undefined, canReadVoucher)
  return <div className="min-w-0 space-y-2 pl-3" data-source-review-item={item.review_id}>
    <JournalText label={uiText("手工记录", "Manual entry")} preview={item.manual_summary}>{item.manual_summary}</JournalText>
    {!valid && <Banner tone="warn">{uiText("这条记录已变化，请保存修改后重新核对。", "Entry changed. Save your edits and review again.")}</Banner>}
    <div className="flex flex-wrap items-center gap-2"><span className="text-min text-ink-3">{item.status === 'resolved' ? uiText("已核对", "Reviewed") : item.status === 'stale' ? uiText("记录有变，需重新核对", "Changed, review again") : item.required ? uiText("待核对", "Needs review") : uiText("可选核对", "Optional review")}</span>
      <Button variant="outline" size="sm" data-source-review-toggle aria-expanded={expanded} onClick={onToggle}><CollapseChevron open={expanded}/>{uiText("核对记录", "Review entries")}</Button>
      {expanded && deletion.operation && <Button variant="danger" size="sm" disabled={blocked || !valid} onClick={onDelete}>{uiText("删除手工记录", "Delete manual entry")}</Button>}</div>
    <Collapse open={expanded} overflow="clip"><div className="min-w-0 space-y-3 pt-2" id={topId} data-source-candidates>
      {deletion.read.error && <Banner tone="warn">{deletion.read.error}<Button variant="outline" size="sm" onClick={deletion.read.retry}>{uiText("重试读取凭证", "Reload entry")}</Button></Banner>}
      {item.can_search && searchControls}
      {item.allowed_decisions.includes('not_in_statement') && <Button variant="outline" size="sm" disabled={blocked || !valid} onClick={onNotIncluded}>{uiText("本次账单未包含", "Missing from statement")}</Button>}
      {!item.can_search && item.search_reason && <p className="text-min text-ink-3">{item.search_reason}</p>}
      {candidates.rows.map(candidate => <div key={candidate.candidate_id} className="min-w-0 space-y-1 py-2" data-source-candidate={candidate.candidate_id}>
        <JournalText label={uiText("账单记录", "Statement transaction")} preview={candidate.imported_label}>{candidate.imported_label}</JournalText>
        <div className="flex flex-wrap items-center gap-2 text-min text-ink-3">{candidate.recommended && <span>{uiText("推荐核对", "Suggested review")}</span>}{candidate.differences.length > 0 && <span>{uiText("存在差异", "Differences found")}</span>}
          <Button variant="outline" size="sm" data-source-candidate-action disabled={blocked || !valid || !candidate.allowed_decisions.some(decision => decision === 'same_transaction' || decision === 'keep_both')} onClick={() => onCandidate(candidate)}>{uiText("核对这笔", "Review entry")}</Button></div>
        {candidate.blocked_reason && <JournalText label={uiText("当前限制", "Current limits")} preview={candidate.blocked_reason}>{candidate.blocked_reason}</JournalText>}
      </div>)}
      {!candidates.total && <p className="text-min text-ink-3">{item.can_search ? uiText("没有建议配对，可查找其他账单。", "No suggested match. Search other statements.") : uiText("没有可配对的账单。", "No matching statement transactions.")}</p>}
      {candidates.total > 0 && <Pager {...candidates.pager} showTotal={candidates.total > DEFAULT_PAGE_SIZE} unit="statementEntry" topId={topId} className="pt-2"/>}
      <details className="text-min text-ink-3"><summary className="cursor-pointer">{uiText("为什么需要核对", "Why review is needed")}</summary><p>{item.scope_reason}</p></details>
    </div></Collapse>
  </div>
}

function comparisonText(field: string, value: string | null): string {
  if (value === null) return '—'
  if (field !== 'amount') return value
  return value.split('；').map(leg => {
    const money = /^([+-]?\d+(?:\.\d+)?) ([A-Z][A-Z0-9._'-]*)$/.exec(leg)
    return money ? formatSourceAmount(money[1]!, money[2]) + ' ' + money[2] : leg
  }).join('；')
}

export function CandidateDifferences({ value }: { value: LinkCandidate }) {
  const { t: uiText } = useI18n()
  const [showText, setShowText] = useState(false)
  const textFields = new Set(['payee', 'narration', 'note', 'description'])
  const primary = value.differences.filter(row => !textFields.has(row.field)), descriptions = value.differences.filter(row => textFields.has(row.field))
  const rows = (values: LinkCandidate['differences'], long = false) => <Table height="content" scrollLabel={uiText("手工与账单对照", "Manual entry and statement")}><TableHeader><TableRow><TableHead className="text-left">{uiText("项目", "Item")}</TableHead><TableHead className="text-left">{uiText("手工记录", "Manual entry")}</TableHead><TableHead className="text-left">{uiText("账单记录", "Statement transaction")}</TableHead></TableRow></TableHeader><TableBody>{values.map(row => <TableRow key={row.field}><TableCell className="text-left">{row.label}</TableCell><TableCell className="text-left whitespace-normal [overflow-wrap:anywhere]">{long ? <JournalText label={'手工记录'+row.label} preview={row.before ?? '—'}>{row.before ?? '—'}</JournalText> : comparisonText(row.field, row.before)}</TableCell><TableCell className="text-left whitespace-normal [overflow-wrap:anywhere]">{long ? <JournalText label={'账单记录'+row.label} preview={row.after ?? '—'}>{row.after ?? '—'}</JournalText> : comparisonText(row.field, row.after)}</TableCell></TableRow>)}</TableBody></Table>
  return <div className="space-y-3">{primary.length > 0 && rows(primary)}
    {descriptions.length > 0 && <details onToggle={event => setShowText(event.currentTarget.open)}><summary className="cursor-pointer text-min text-ink-3">{uiText("查看文字描述对照", "Compare descriptions")}</summary>{showText && rows(descriptions, true)}</details>}
    {value.evidence.length > 0 && <details><summary className="cursor-pointer text-min text-ink-3">{uiText("核对依据", "Supporting evidence")}</summary><ul>{value.evidence.map((line, index) => <li key={index}>{line}</li>)}</ul></details>}
  </div>
}
