import { CakeWait } from '../components/CakeWait'

import { reportLanguage, reportTableTitle } from '../lib/reportLanguage'
import { useI18n } from "../i18n"
import { useId } from 'react'
import { reportsApi, reportViewPath } from '../api/reports'
import { reportingCurrencyFailure } from '../api/reportingCurrency'
import { ReportingCurrencyIssue } from '../components/ReportingCurrencyIssue'
import { useReportingRateRecovery } from '../hooks/useReportingRateRecovery'
import { monthStepHref } from '../lib/monthNavigation'
import type { NoteSection, Statements } from '../api/types'
import { noteSectionsForReading, readReportNotes } from '../api/reportNotes'
import type { DrillCapability, ReportColumn } from '../api/reportTypes'
import { useRead, useViewState } from '../api/useRead'
import { reclaimedArchive } from '../components/corrections/ArchiveReclaimed'
import { readPath } from '../api/readCache'
import { BASE, navigate } from '../router'
import { useReportReadingPosition } from '../hooks/useReportReadingPosition'
import { useReportSelection } from '../hooks/useReportSelection'
import { MonthHistory } from '../components/MonthHistory'
import { closingContext, type MonthIndexRead } from '../lib/monthNavigation'
import { Collapse, CollapseChevron } from '../components/Collapse'
import { Banner } from '../components/layout/Banner'
import { ReportSummary } from '../components/ReportSummary'
import { ReportRates } from '../components/ReportRates'
import { ReportCompleteness } from '../components/ReportCompleteness'
import { ReadNotice } from '../components/ReadNotice'
import { ExportButton } from '../components/ExportDialog'
import { ReportPeriodControls } from '../components/ReportPeriodControls'
import { busyFade, Section, SectionBody, SectionHead, SECTION_GAP } from '../components/layout/Section'
import { STMT_ANCHORS } from '../components/layout/Sidebar'
import { Skeleton } from '../components/ui/skeleton'
import { Button } from '../components/ui/button'
type AnchorId = (typeof STMT_ANCHORS)[number]['id']
const anchor = (id: AnchorId) => id
const NUM_COL = 'min-w-28'

function TableSkeleton({ rows, cols = 3 }: { rows: number; cols?: number }) {
  return (
    <div>
      <div className="flex h-9 items-center gap-3 px-4">
        <Skeleton className="h-3 w-20" />
        <span className="flex-1" />
        {Array.from({ length: cols - 1 }, (_, i) => (
          <Skeleton key={i} className={`h-3 ${NUM_COL}`} />
        ))}
      </div>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-3 px-4 py-2.5">
          <Skeleton className="h-4 w-40" />
          <span className="flex-1" />
          {Array.from({ length: cols - 1 }, (_, j) => (
            <Skeleton key={j} className={`h-4 ${NUM_COL}`} />
          ))}
        </div>
      ))}
    </div>
  )
}

function SectionSkeleton({ rows, cols }: { rows: number; cols?: number }) {
  return (
    <div>
      <Skeleton className="h-4 w-28" />
      <div className="mt-3"><TableSkeleton rows={rows} cols={cols} /></div>
    </div>
  )
}

function StatementsSkeleton() {
  return (
    <div className={SECTION_GAP} aria-busy>
      <SectionSkeleton rows={14} />
      <SectionSkeleton rows={9} />
      <SectionSkeleton rows={7} />
      <SectionSkeleton rows={4} cols={3} />
      <div>
        <Skeleton className="h-4 w-20" />
        <Skeleton className="mt-3 h-4 w-full" />
        <Skeleton className="mt-2 h-4 w-4/5" />
      </div>
    </div>
  )
}

const ENGLISH_MONTH = /(\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?) \d{4}\b)/g

function NoteHeading({ heading, english }: { heading: string; english: boolean }) {
  return <h4 className="m-0 whitespace-pre-wrap text-sm font-bold text-ink-2">
    {english ? heading.split(ENGLISH_MONTH).map((part, i) =>
      i % 2 ? <span key={i} className="whitespace-nowrap">{part}</span> : part) : heading}
  </h4>
}

function NoteSectionBlock({ sec, idPrefix = 'note' }: { sec: NoteSection; idPrefix?: string }) {
  const { t: uiText, locale } = useI18n()
  return (
    <section data-report-note-section={sec.key} id={`${idPrefix}-${sec.key}`} className="min-w-0 space-y-2 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="m-0 text-sm font-bold text-ink">{uiText(`附注${sec.no} ${sec.title}`, `Note ${sec.no} ${sec.title}`)}</h3>
        {sec.standard && <span className="text-min text-ink-3">{sec.standard}</span>}
      </div>
      {sec.empty ? (
        <p className="m-0 text-sm text-ink-3">{sec.note}</p>
      ) : (
        <div className="space-y-4">
          {sec.items.map((item, index) => {
            const fingerprint = item.kind === 'basis' && typeof item.fields?.sha256 === 'string'
              ? item.fields.sha256 : ''
            return <div key={`${item.id ?? ''}:${index}`} data-report-note-kind={item.kind} className="space-y-1">
              <NoteHeading heading={item.heading} english={locale === 'en'}/>
              {item.paragraphs.map((paragraph, i) => (
                <p key={i} className="m-0 whitespace-pre-wrap text-sm leading-notes text-ink-2">{paragraph}</p>
              ))}
              {locale === 'en' && fingerprint && <details className="pt-1 text-min text-ink-3">
                <summary className="w-fit cursor-pointer">Accounting policy baseline fingerprint</summary>
                <code className="mt-1 block [overflow-wrap:anywhere]">{fingerprint}</code>
              </details>}
            </div>
          })}
        </div>
      )}
    </section>
  )
}

function NotesBody({ notes, month, viewingArchive, idPrefix }: {
  notes: Statements['notes']; month: string; viewingArchive: boolean; idPrefix?: string
}) {
  const { t: uiText, locale } = useI18n()
  const reading = readReportNotes(notes, month)
  if (reading.status === 'absent') {
    return <p className="m-0 text-sm text-ink-3">{viewingArchive ? uiText("此版本不含自动附注。", "This version has no automatic notes.") : uiText("本期无附注。", "No notes for this period.")}</p>
  }
  if (reading.status === 'invalid') return <Banner tone="warn">{uiText("本期附注不完整。", "Notes incomplete for this period.")}</Banner>
  return <div className="max-w-[76ch] space-y-5" data-report-notes-version={reading.notes.version}>
    {noteSectionsForReading(reading.notes, locale === 'en').map(section =>
      <NoteSectionBlock key={section.key} sec={section} idPrefix={idPrefix} />)}
  </div>
}

function MonthNotes({ column }: {column: ReportColumn}) {
  const { t: uiText, locale } = useI18n()
  const unavailable=column.source==='unavailable'||(column.source==='as_issued'&&!column.archive)
  const query = { month: column.month, ...(column.source === 'as_issued' && column.archive ? { asof: column.archive } : {}), ...reportLanguage(locale) }
  const contextKey = readPath(reportViewPath(query))
  const read=useRead(unavailable?null:contextKey,()=>reportsApi.reportView(query))
  if(unavailable)return <Banner>{uiText("本月无附注。", "No notes for this month.")}</Banner>
  const view = reclaimedArchive(read.failure) ? null : read.data
  return <div className="py-3">
    <ReportReadFailure failure={read.failure} error={read.error} retained={Boolean(view)} retry={read.retry}
      readKey={contextKey} settled={Boolean(view) && !read.busy && !read.failure} />
    {view?<><ReportCompleteness value={view.completeness} onRetry={read.retry}/>
      <NotesBody notes={(view.legacy as Statements).notes} month={column.month}
        viewingArchive={column.source === 'as_issued'} idPrefix={'note-' + column.month} /></>
      :!read.error?<Skeleton className="h-20 w-full"/>:null}
  </div>
}
function RangeMonthNotes({ column, selectionKey }: { column: ReportColumn; selectionKey: string }) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useViewState(`${selectionKey}:notes:${column.month}:${column.source}:${column.archive ?? ''}`, false)
  const id = useId()
  return <div className="min-w-0 py-2">
    <Button variant="outline" className="text-ink-2" size="compact" aria-expanded={open} aria-controls={id} onClick={()=>setOpen(!open)}>
      <CollapseChevron open={open}/>{column.month} {uiText("附注", "Notes")}
    </Button>
    <div id={id}><Collapse open={open}><MonthNotes column={column}/></Collapse></div>
  </div>
}
function NotesSection({ single, issued, columns, rates, retry, selectionKey }: {
  single: Statements | null; issued: boolean; columns: ReportColumn[]; rates: React.ReactNode; retry: () => void; selectionKey: string
}) {
  const { t: uiText } = useI18n()
  return <Section id={anchor('stmt-notes')}>
    <SectionHead title={uiText("附注", "Notes")} />
    <SectionBody className="min-w-0 [overflow-wrap:anywhere]">
      {single?<NotesBody notes={single.notes} month={single.month} viewingArchive={issued} />
        :columns.map(column=><RangeMonthNotes key={column.month+':'+column.source+':'+column.archive} column={column} selectionKey={selectionKey}/>)}
      {!single&&!columns.length&&<Banner>{uiText("本期附注不可用。", "Notes unavailable for this period.")}<Button variant="outline" className="text-ink-2" size="sm" onClick={retry}>{uiText("刷新", "Refresh")}</Button></Banner>}
      <div id="stmt-rates" className="mt-6"><h3 className="text-sm font-bold">{uiText("汇率参考", "Exchange rates")}</h3>{rates}</div>
    </SectionBody>
  </Section>
}

function ReportReadFailure({ failure, error, retained, retry, closeMonth, readKey, settled }: {
  failure: unknown; error: string | null; retained: boolean; retry: () => void; closeMonth?: string
  readKey: string; settled: boolean
}) {
  const { t: uiText } = useI18n()
  const rates = reportingCurrencyFailure(failure)
  const issues = rates?.issues.flatMap(issue => issue.uses.map(use =>
    ({ code: issue.code, use, month: rates.month, archive: rates.archive }))) ?? []
  const recovery = useReportingRateRecovery({
    ledger: rates?.rate_scope, issues, enabled: Boolean(rates), readKey, settled,
  })
  if (!rates) return <ReadNotice error={failure ?? error} retained={retained} retry={retry} />
  const visible = issues.filter(recovery.visible)
  if (!visible.length) return <CakeWait label={uiText("正在读取报表…", "Loading reports…")} />
  return <Banner tone="bad" className="space-y-3">
    <p className="m-0 font-bold">{rates.month} {uiText("报表折算未完成", "Report conversion incomplete")}</p>
    {retained && <p className="m-0">{uiText("当前显示上次加载的报表。", "Showing the last available reports.")}</p>}
    {visible.map(issue => {
      const attempt = recovery.state(issue)
      return <ReportingCurrencyIssue key={issue.code + ':' + issue.use.currency} issue={issue}
        failure={attempt?.kind === 'failed' ? attempt.message : undefined}
        completed={attempt?.kind === 'complete'} locked={recovery.pending}
        onRetry={attempt?.kind === 'failed' ? () => recovery.retry(issue) : undefined} />
    })}
    {closeMonth && !rates.archive && <Button type="button" size="sm" variant="outline" className="text-ink-2"
      onClick={() => navigate(monthStepHref(closeMonth, 3) + '#month-review-issues')}>{uiText("返回月结", "Back to close")}</Button>}
    <Button type="button" size="sm" variant="outline" className="text-ink-2" onClick={retry}>{uiText("重新读取报表", "Reload reports")}</Button>
  </Banner>
}

export function StatementsPage({ closingMonths }: { closingMonths?: MonthIndexRead } = {}) {
  const { t: uiText, locale } = useI18n()
  const state = useReportSelection(), { selection, query, error } = state
  const reportQuery = { ...query, ...reportLanguage(locale) }
  const selectionKey = readPath(reportViewPath(query))
  const contextKey = readPath(reportViewPath(reportQuery))
  const read = useRead(error ? null : contextKey, () => reportsApi.reportView(reportQuery))

  const view = error || reclaimedArchive(read.failure) ? null : read.data
  const currencyFailure = reportingCurrencyFailure(read.failure)
  const reading = useReportReadingPosition(contextKey, Boolean(view) && !read.busy, selectionKey)
  state.beforeChange.current = reading.capture
  const primaryColumn = view?.columns.find(column => column.month === view.month)
  const missingComparison = view?.mode === 'month' && primaryColumn
    ? view.columns.find(column => column.month !== view.month && column.source === 'unavailable') : undefined
  const visibleColumns = view?.columns.filter(column => column !== missingComparison) ?? []
  const archive = primaryColumn?.source === 'as_issued' ? primaryColumn.archive : null
  const canExport = Boolean(view && !read.busy && !read.failure && (
    view.mode === 'range' ? view.from && view.to
      : view.month && (primaryColumn?.source === 'current' || archive)
  ))
  const drill = read.busy || read.failure ? undefined : (value: DrillCapability, trigger: HTMLButtonElement) => {
    reading.saveReturn(trigger)
    const request = { ...query, table: value.table, row_id: value.row_id, column: value.column, revision: value.revision,
      ...(closingMonths ? { [closingContext]: '1' } : {}) }
    navigate(BASE + '/books/report-drill?' + new URLSearchParams(Object.entries(request).filter(([,v]) => v !== undefined) as [string,string][]))
  }
  const legacy = view?.legacy
  const single = view?.mode === 'month' ? legacy as Statements : null
  return <div ref={reading.root} className={SECTION_GAP + ' [overflow-anchor:none]'}>
    <ReportPeriodControls state={state} currency={view?.currency} currencyLabel={uiText("本位币", "Functional currency")}
      asOf={primaryColumn?.as_of ?? undefined} sources={view?.columns}
      fixedMonth={Boolean(closingMonths && selection.mode === 'month' && selection.month)}>
      {missingComparison && <span className="text-min text-ink-3">
        {uiText(missingComparison.month + ' 未提供比较数据', 'No comparison for ' + missingComparison.month)}
      </span>}
      {closingMonths && <MonthHistory selected={selection.mode === 'month' ? view?.month ?? selection.month : null}
        read={closingMonths} onPick={navigate} />}
      <ExportButton key={contextKey + ':' + canExport}
        mode={view?.mode ?? selection.mode} month={view?.month ?? ''} from={view?.from ?? ''} to={view?.to ?? ''}
        disabled={!canExport}
        view={{ layout: 'summary', basis: view?.mode === 'range' ? 'period_defaults' : archive ? 'as_issued' : 'current',
          ...(archive ? { asof: archive } : {}) }} />
    </ReportPeriodControls>
    {error && <p role="alert" className="text-neg">{error}</p>}
    <ReportReadFailure failure={read.failure} error={read.error} retained={Boolean(view)} retry={read.retry}
      closeMonth={closingMonths ? selection.month : undefined}
      readKey={contextKey} settled={Boolean(view) && !read.busy && !read.failure} />
    {read.error && !currencyFailure && <Button variant="outline" className="text-ink-2" size="sm" onClick={() => navigate(BASE + '/spending')}>{uiText("查看原始流水", "View original transactions")}</Button>}
    {!view ? !error && !read.error ? <StatementsSkeleton /> : null : <div className={SECTION_GAP + ' ' + busyFade(read.busy)} aria-busy={read.busy}>
      <ReportCompleteness value={view.completeness} onRetry={read.retry} />
      <ReportSummary id="stmt-bs" contextKey={selectionKey} title={reportTableTitle('bs', uiText)} rows={view.bs_rows} columns={visibleColumns} currency={view.currency} range={view.mode === 'range'} onDrill={drill} />
      <ReportSummary id="stmt-is" contextKey={selectionKey} title={reportTableTitle('is', uiText)} rows={view.is_rows} columns={visibleColumns} currency={view.currency} range={view.mode === 'range'} onDrill={drill} />
      <ReportSummary id="stmt-cf" contextKey={selectionKey} title={reportTableTitle('cf', uiText)} rows={view.cf_rows} columns={visibleColumns} currency={view.currency} range={view.mode === 'range'} onDrill={drill} />
      <div>
        <ReportSummary id="stmt-equity" contextKey={selectionKey} title={reportTableTitle('equity', uiText)} rows={view.equity_rows} columns={visibleColumns} currency={view.currency} range={view.mode === 'range'} onDrill={drill} /></div>
      <NotesSection selectionKey={selectionKey} single={single} issued={primaryColumn?.source === 'as_issued'} columns={view.columns} retry={read.retry}
        rates={<ReportRates currency={view.currency} rows={view.monthly_rates} onRetry={read.retry}/>}/>

    </div>}
  </div>
}
