import type { CloseArchive, ExportDownloaded, ExportInput, ExportSaved, InvestRange, InvestSummary, PricesRefreshResult, QuoteReview, Statements, StatementsRange, Summary, Transactions } from './types'
import type { AccountBalancesView, ReportDrill, ReportDrillQuery, ReportQuery, ReportReadQuery, ReportView } from './reportTypes'
import type { DailyQuery, DailyView } from './dailyTypes'
import { cachedJson, downloadBlob, requestJson, requireReadContext, writeJson } from './transport'
import { readContext } from './readCache'
import { CHART_SCHEMA } from './contracts/chart'
import { decodeDailyCharts, decodeReturnChart, decodeSummaryCharts,
  type ChartDailyView, type ChartInvestRange, type ChartInvestSummary, type ChartSummary } from './chartViews'

type BalanceQuery = ReportQuery & { currency?: string; q?: string; include_journal?: 1 }
type InvestQuery = { month?: string; months?: number; chart_schema?: typeof CHART_SCHEMA }
type ChartDailyQuery = DailyQuery & { chart_schema: typeof CHART_SCHEMA }

function reportQuery(path: string, query: object) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  return path + '?' + params
}

export const dailyViewPath = (query: DailyQuery | ChartDailyQuery = {}) => reportQuery('/api/daily-view', query)
export const reportDrillPath = (query: ReportDrillQuery) => reportQuery('/api/report-drill', query)
export const reportViewPath = (query: ReportReadQuery = {}) => reportQuery('/api/report-view', query)
export const accountBalancesPath = (query: BalanceQuery = {}) => reportQuery('/api/account-balances', query)
export function summaryPath(month?: string, schema?: typeof CHART_SCHEMA) {
  const search = month ? `?month=${encodeURIComponent(month)}` : ''
  return '/api/summary' + search + (schema ? `${search ? '&' : '?'}chart_schema=${schema}` : '')
}
export const closesPath = (month?: string) => '/api/closes' + (month ? `?month=${month}` : '')
export const investRangePath = (from: string, to: string, schema?: typeof CHART_SCHEMA) =>
  '/api/invest?' + new URLSearchParams({ from, to, ...(schema ? { chart_schema: schema } : {}) })

export function investPath(query?: InvestQuery) {
  const params = new URLSearchParams()
  if (query?.month) params.set('month', query.month)
  if (query?.months) params.set('months', String(query.months))
  if (query?.chart_schema) params.set('chart_schema', query.chart_schema)
  const suffix = params.toString()
  return '/api/invest' + (suffix ? '?' + suffix : '')
}

function dailyView(query: ChartDailyQuery): Promise<ChartDailyView>
function dailyView(query?: DailyQuery): Promise<DailyView>
function dailyView(query: DailyQuery | ChartDailyQuery = {}) {
  const path = dailyViewPath(query)
  return 'chart_schema' in query ? cachedJson(path, decodeDailyCharts) : cachedJson<DailyView>(path)
}

function summary(month: string | undefined, schema: typeof CHART_SCHEMA): Promise<ChartSummary>
function summary(month?: string): Promise<Summary>
function summary(month?: string, schema?: typeof CHART_SCHEMA) {
  const path = summaryPath(month, schema)
  return schema ? cachedJson(path, decodeSummaryCharts) : cachedJson<Summary>(path)
}

function invest(query: InvestQuery & { chart_schema: typeof CHART_SCHEMA }): Promise<ChartInvestSummary>
function invest(query?: InvestQuery): Promise<InvestSummary>
function invest(query?: InvestQuery) {
  const path = investPath(query)
  return query?.chart_schema ? cachedJson(path, decodeReturnChart<InvestSummary>) : cachedJson<InvestSummary>(path)
}

function investRange(from: string, to: string, schema: typeof CHART_SCHEMA): Promise<ChartInvestRange>
function investRange(from: string, to: string): Promise<InvestRange>
function investRange(from: string, to: string, schema?: typeof CHART_SCHEMA) {
  const path = investRangePath(from, to, schema)
  return schema ? cachedJson(path, decodeReturnChart<InvestRange>) : cachedJson<InvestRange>(path)
}

export const reportsApi = {
  dailyView,
  reportDrill: (query: ReportDrillQuery) => cachedJson<ReportDrill>(reportDrillPath(query)),
  reportView: (query: ReportReadQuery = {}) => cachedJson<ReportView>(reportViewPath(query)),
  accountBalances: (query: BalanceQuery = {}) => cachedJson<AccountBalancesView>(accountBalancesPath(query)),

  





  summary,

  







  invest,

  

  investRange,

  

  quoteReviews: () => cachedJson<{ reviews: QuoteReview[] }>('/api/prices/reviews'),
  resolveQuoteReview: (review_id: string, decision: 'accept' | 'keep') =>
    writeJson<{ review_id: string; decision: 'accept' | 'keep' }>('/api/prices/reviews',
      { method: 'POST', body: JSON.stringify({ review_id, decision }) }, 'all'),
  pricesRefresh: () => writeJson<PricesRefreshResult>('/api/prices/refresh', { method: 'POST' }, 'all'),

  transactions: (q: Record<string, string | number>) =>
    cachedJson<Transactions>('/api/transactions?' + new URLSearchParams(
      Object.entries(q).map(([k, v]) => [k, String(v)]))),

   
  statements: (month?: string, asof?: string) =>
    cachedJson<Statements>('/api/statements' + (month || asof
      ? '?' + new URLSearchParams({
          ...(month ? { month } : {}),
          ...(asof ? { asof } : {}),
        }).toString()
      : '')),

   
  closes: (month?: string) =>
    cachedJson<{ archives: CloseArchive[] }>(closesPath(month)),

  

  statementsRange: (from: string, to: string) =>
    cachedJson<StatementsRange>('/api/statements/range?'
      + new URLSearchParams({ from, to })),

  





  exportReports: (payload: ExportInput & { save_to: string }) =>
    requestJson<ExportSaved>('/api/reports/export',
      { method: 'POST', body: JSON.stringify(payload) }),
}






function filenameOf(disposition: string, fallback: string): string {
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition)
  if (star?.[1]) {
    try { return decodeURIComponent(star[1].trim()) } catch {   }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition)
  return plain?.[1]?.trim() || fallback
}








export async function exportReportsDownload(
  payload: ExportInput,
): Promise<ExportDownloaded> {
  const ticket = readContext()
  const { blob, headers } = await downloadBlob('/api/reports/export', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  requireReadContext(ticket)
  const filename = filenameOf(headers.get('Content-Disposition') ?? '',
                              payload.locale === 'en' ? 'Reports.xlsx' : '报表.xlsx')
  const months = (headers.get('X-Ledger-Export-Months') ?? '')
    .split(',').map((s) => s.trim()).filter(Boolean)
  const sheets = Number(headers.get('X-Ledger-Export-Sheets') ?? 0)

  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
   
  setTimeout(() => URL.revokeObjectURL(url), 60_000)

  return { saved: false, filename, sheets, months }
}

