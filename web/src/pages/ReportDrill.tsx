import { reportLanguage, reportTableTitle } from '../lib/reportLanguage'
import { useI18n } from "../i18n"
import { archiveVersionLabel } from '../lib/archivePresentation'
import { useLayoutEffect, useMemo, useRef } from 'react'
import { reportsApi, reportViewPath, reportDrillPath } from '../api/reports'
import { ApiError } from '../api/errors'
import { expireRead, readPath } from '../api/readCache'
import type { ReportDrillQuery, ReportQuery } from '../api/reportTypes'
import { useRead, useViewState } from '../api/useRead'
import { BASE, navigate, useQueryParam } from '../router'
import { focusNavigationAnchor } from '../lib/scroll'
import { closingContext } from '../lib/monthNavigation'
import { Amount } from '../components/Amount'
import { Journal } from '../components/Journal'
import { Collapse } from '../components/Collapse'
import { ReadNotice } from '../components/ReadNotice'
import { ReportCompleteness } from '../components/ReportCompleteness'
import { REPORT_ITEM_WIDTH, reportHierarchy, useReportOutline } from '../components/ReportOutline'
import { Banner } from '../components/layout/Banner'
import { Section, SectionBody, SectionHead, SECTION_GAP } from '../components/layout/Section'
import { STICKY_CELL, STICKY_HEAD } from '../components/layout/StickyCell'
import { Button } from '../components/ui/button'
import { Skeleton } from '../components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table'

export function ReportDrillPage() {
  const { t: uiText, locale } = useI18n()
  const monthlyReport = useQueryParam(closingContext) === '1'
  const month = useQueryParam('month'), from = useQueryParam('from'), to = useQueryParam('to'), asof = useQueryParam('asof')
  const table = useQueryParam('table'), row_id = useQueryParam('row_id'), column = useQueryParam('column'), revision = useQueryParam('revision')
  const period: ReportQuery = { ...(month ? {month} : {}), ...(from ? {from} : {}), ...(to ? {to} : {}), ...(asof ? {asof} : {}) }
  const valid = Boolean(table && ['bs','is','equity'].includes(table) && row_id && column && revision)
  const query = { ...period, table, row_id, column, revision } as ReportDrillQuery
  const localized = { ...query, ...reportLanguage(locale) }
  const key = readPath(reportDrillPath(query))
  const read = useRead(valid ? readPath(reportDrillPath(localized)) : null, () => reportsApi.reportDrill(localized))
  const invalid = read.failure instanceof ApiError && [400,404,409,410,422].includes(read.failure.status)
  const data = invalid ? null : read.data
  const rows = (data?.rows ?? []).filter(row => row.kind !== 'rounding')
  const structure = useMemo(() => reportHierarchy(rows), [rows])
  const outline = useReportOutline(2, 'report-project:' + key, rows.map(row => structure.ancestors(row).length))
  const [journal, setJournal] = useViewState('report-project.journal:' + key, false)
  const openingJournal = useRef(false)
  useLayoutEffect(() => {
    if (!journal || !openingJournal.current) return
    openingJournal.current = false
    const target = document.getElementById('project-journal')
    if (!target) return
    target.focus({ preventScroll: true })
    // While the disclosure is growing the page cannot yet scroll to its heading.
    const transitions = target.closest('[aria-hidden]')?.getAnimations() ?? []
    if (!transitions.length) return focusNavigationAnchor(target)
    const start = window.scrollY
    let active = true
    void Promise.allSettled(transitions.map(animation => animation.finished)).then(() => {
      if (active && target === document.activeElement && window.scrollY === start) focusNavigationAnchor(target)
    })
    return () => { active = false }
  }, [journal])
  const sourceQuery = new URLSearchParams(Object.entries(period) as [string,string][]).toString()
  const reportQuery = new URLSearchParams(sourceQuery)
  if (monthlyReport) reportQuery.set(closingContext, '1')
  const sourceUrl = BASE + '/statements' + (reportQuery.size ? '?' + reportQuery : '') + '#stmt-' + (table === 'is' ? 'is' : table === 'equity' ? 'equity' : 'bs')
  const back = () => navigate(sourceUrl)
  const refreshSource = () => { expireRead(readPath(reportViewPath({ ...period, ...reportLanguage(locale) }))); back() }
  return <div className={SECTION_GAP} aria-busy={read.busy}
    data-project-ready={Boolean(data) && !read.busy && !read.error}
    data-project-revision={data?.origin.revision} data-project-column={data?.origin.column}
    data-project-source={data?.origin.source} data-project-archive={data?.origin.archive ?? undefined}>
    <div className="flex flex-wrap items-center gap-3">
      <Button autoFocus variant="outline" onClick={back}>{uiText("返回报表", "Back to reports")}</Button>
      {valid && <Button variant="outline" onClick={() => navigate(BASE + '/books/account-balances' + (sourceQuery ? '?' + sourceQuery : ''))}>{uiText("完整科目余额表", "Full trial balance")}</Button>}
    </div>
    {!valid && <Banner tone="warn">{uiText("请从报表重新打开明细。", "Reopen the breakdown from reports.")}</Banner>}
    <ReadNotice error={read.failure ?? read.error} retained={Boolean(data)} retry={invalid ? refreshSource : read.retry}/>
    {valid && !data && !read.error && <Skeleton className="h-48 w-full"/>}
    {data && <>
      <Section>
        <SectionHead title={uiText(data.origin.title + '构成', data.origin.title + ' breakdown')}
          meta={<span className="inline-flex flex-wrap gap-x-2">
            <span>{reportTableTitle(data.origin.table, uiText)}</span>
            <span>{data.origin.table === 'bs' ? uiText('截至', 'As of') + ' ' + data.origin.as_of : data.origin.period_label}</span>
            <span>{data.origin.source === 'as_issued' ? archiveVersionLabel(data.origin.archive, uiText) : uiText("现行口径", "Current basis")}</span>
          </span>}/>
        <SectionBody><span className="text-sm text-ink-2">{uiText("报表金额", "Reported amount")} </span><Amount value={data.reconcile.expected} ccy={data.currency} size="pool"/></SectionBody>
      </Section>
      <ReportCompleteness value={data.completeness} onRetry={read.retry}/>
      {data.completeness.complete && !data.reconcile.complete && <Banner tone="warn">{uiText("数据不完整，请刷新。", "Data incomplete. Refresh to retry.")}</Banner>}
      <Section id="report-project">
        <div className="mb-3 flex min-h-9 items-center">{outline.controls}</div>
        <SectionBody>
          <Table className="max-sm:block" density="reading" scrollLabel={uiText("项目构成", "Item breakdown")}>
            <TableHeader className="max-sm:sr-only"><TableRow><TableHead className={STICKY_HEAD}><span className={`block ${REPORT_ITEM_WIDTH}`}>{uiText("项目", "Item")}</span></TableHead><TableHead>{uiText("折算 " + data.currency, data.currency + " equivalent")}</TableHead><TableHead>{uiText("原币", "Original currency")}</TableHead></TableRow></TableHeader>
            <TableBody className="max-sm:grid max-sm:gap-3">{rows.map(row => {
              const ancestors = structure.ancestors(row)
              if (!ancestors.every((id,depth) => outline.open(id,depth))) return null
              return <TableRow key={row.id} data-project-node={row.id} className="max-sm:grid max-sm:grid-cols-2 max-sm:gap-x-2 max-sm:[&>td]:px-0 max-sm:[&>td]:py-1">
                <TableCell className={`${STICKY_CELL} max-sm:col-span-2 max-sm:static`}><span className={`block ${REPORT_ITEM_WIDTH} max-sm:w-full`} style={{paddingInlineStart: Math.min(ancestors.length, 4) * 0.75 + 'rem'}}>
                  {outline.label(row.id,row.label,ancestors.length,structure.parents.has(row.id),false)}
                </span></TableCell>
                <TableCell className="min-w-0"><span className="block text-min text-ink-3 sm:hidden" aria-hidden="true">{uiText("折算 " + data.currency, data.currency + " equivalent")}</span><Amount overflow="scroll" scrollLabel={data.currency} value={row.value_cny} weight={row.kind==='scope'?'strong':'normal'}/></TableCell>
                <TableCell className="min-w-0"><span className="block text-min text-ink-3 sm:hidden" aria-hidden="true">{uiText("原币", "Original currency")}</span>{row.native ? <Amount overflow="scroll" scrollLabel={uiText("原币", "Original currency")} raw={row.native.amount} ccy={row.native.currency} /> : '—'}</TableCell>
              </TableRow>
            })}</TableBody>
          </Table>
          {!rows.length && <p className="text-sm text-ink-3">{uiText("暂无明细。", "No breakdown available.")}</p>}
        </SectionBody>
      </Section>
      {data.journal && <>
        <div><Button variant="outline" aria-expanded={journal} aria-controls="project-journal" onClick={() => {
          openingJournal.current = !journal
          setJournal(!journal)
        }}>{journal ? uiText("收起相关分录", "Hide related entries") : uiText("查看相关分录", "View related entries")}</Button></div>
        <Collapse open={journal} overflow="clip"><Journal id="project-journal" months={data.journal.months} contextKey={key}/></Collapse>
      </>}
    </>}
  </div>
}
