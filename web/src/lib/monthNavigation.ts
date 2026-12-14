import type { MouseEvent } from 'react'
import type { monthApi, MonthListing } from '../api/months'
import type { MonthStep } from '../api/types'
import { MONTH_RE } from './datePeriod'
import { BASE } from '../router'
import { appHref } from './correctionUi'

type MonthIndex = Awaited<ReturnType<typeof monthApi.months>>
export type MonthIndexRead = {
  data: MonthIndex | null
  busy: boolean
  error: string | null
  retry: () => void
}

export type MonthView = MonthStep
export const STEP_PARAM = 'step'
export function monthViewForStage(stage: string | null | undefined): MonthView | null {
  return stage === 'extract' ? 1 : stage === 'apply' ? 2 : stage === 'close' ? 3 : null
}
export const monthStepHref = (month: string, view: MonthView) =>
  `${BASE}/month/${month}?${STEP_PARAM}=${view}`
export function parseView(raw: string | null): MonthView | null {
  return raw === '1' || raw === '2' || raw === '3' ? (Number(raw) as MonthView) : null
}

export const closingEntryPath = BASE + '/months'
export const closingContext = 'closing'

export function issuedReportHref(month: string, archive?: string | null) {
  const query = new URLSearchParams({ month, [closingContext]: '1' })
  if (archive) query.set('asof', archive)
  return BASE + '/statements?' + query
}

 
export function monthListEntry(month: MonthListing) {
  if ('href' in month) {
    const href = appHref(month.href) ?? BASE + '/month/' + month.month
    return { href, label: href.startsWith(BASE + '/statements?') ? '查看本月报表' : '打开月份',
      status: month.label, archive: month.issued_archive }
  }
  const workflow = month.workflow
  if (workflow?.financial.has_issued || (!workflow && month.state === 'closed')) {
    return { href: issuedReportHref(month.month, workflow?.financial.issued_archive), label: '查看本月报表', status: '已结账', archive: workflow?.financial.issued_archive }
  }

  const monthHref = BASE + '/month/' + month.month
  const step = workflow?.steps.find(item => item.step === workflow.recommended_step && item.viewable)
  if (!step) return { href: monthHref, label: '查看月份', status: '待读取', archive: null }
  const href = appHref(step.href)
  return {
    href: href && new URL(href, window.location.origin).pathname === monthHref
      ? href : monthStepHref(month.month, step.step),
    label: step.label,
    status: workflow?.label ?? '待处理', archive: null,
  }
}

 
export function currentClosingMonth(data: MonthIndex | null) {
  const month = data?.current_month
  if (!month || !MONTH_RE.test(month)) return null
  const summary = data.current?.month === month ? data.current : data.months.find(item => item.month === month) ?? null
  return { month, summary, href: summary ? monthListEntry(summary).href : BASE + '/month/' + month }
}

export function followClosingLink(event: MouseEvent<HTMLElement>, follow: () => void) {
  if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  event.preventDefault()
  follow()
}
