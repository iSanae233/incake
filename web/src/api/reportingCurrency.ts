import { ApiError } from './errors'
import { invalidateReadPaths } from './readCache'
import { cachedJson, requestJson } from './transport'
import type { JournalLine } from './types'

export type CurrencyIssueCode = 'missing_exchange_rate' | 'unconfigured_currency' | 'unvalued_commodity'

type HistoricalRate = { month: string; date: string; quote_currency: string }

export interface ReportingCurrencyUse {
  currency: string
  accounts: string[]
  roles: ('units' | 'cost' | 'quote' | 'balance')[]
  first_used: string
  fetch: HistoricalRate | null
  fetch_blocked?: 'issued' | 'month_open'
}

export interface ReportingCurrencyIssue {
  code: CurrencyIssueCode
  month: string
  archive: string | null
  use: ReportingCurrencyUse
}

export interface ReportingCurrencyFailure {
  month: string
  archive: string | null
  as_of: string
  rate_scope?: string
  issues: { code: CurrencyIssueCode; uses: ReportingCurrencyUse[] }[]
}

export function reportingCurrencyFailure(error: unknown): ReportingCurrencyFailure | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null
  const body = error.body as (ReportingCurrencyFailure & { code?: string }) | null
  return body?.code === 'incomplete_reporting_currency' && Boolean(body.month)
    && body.issues?.length && body.issues.every(issue => Array.isArray(issue.uses)) ? body : null
}

type RateResult = { month: string; currency: string; base: string; date: string; rate: string }

const priceAffectedReads = new Set(['/api/report-view', '/api/report-drill', '/api/statements',
  '/api/account-balances', '/api/summary', '/api/daily-view', '/api/balances', '/api/invest', '/api/months'])

export async function fetchReportingRate(issue: ReportingCurrencyIssue, ledger: string) {
  const { month, use: { currency, fetch: fixing } } = issue
  if (!fixing) throw new ApiError(409, '本期汇率依据已变化，请重新读取。')
  const reporting = { ledger, month, date: fixing.date, base: fixing.quote_currency }
  const result = await requestJson<RateResult>('/api/prices/month-end-fx/' + encodeURIComponent(fixing.month), {
    method: 'POST', body: JSON.stringify({ currency, reporting }),
  })
  if (result?.currency !== currency || result.month !== fixing.month || result.base !== fixing.quote_currency
      || typeof result.rate !== 'string' || !/^\d+(?:\.\d+)?$/.test(result.rate) || /^[0.]+$/.test(result.rate) || !/^\d{4}-\d{2}-\d{2}$/.test(result.date)
      || result.date.slice(0, 7) !== fixing.month || result.date > fixing.date) {
    throw new ApiError(502, '汇率处理结果未确认，请重新读取。')
  }
  return result
}

export function refreshReportingReads() {
  invalidateReadPaths('/api', path => priceAffectedReads.has(path.split(/[/?]/, 3).join('/')))
}

export function reportingJournalPath(period: URLSearchParams) {
  const params = new URLSearchParams({ journal_only: '1', month: period.get('month') ?? '' })
  for (const field of ['asof', 'journal_from', 'journal_currency']) {
    const value = period.get(field)
    if (value) params.set(field, value)
  }
  for (const account of period.getAll('journal_account')) params.append('journal_account', account)
  return '/api/account-balances?' + params
}

export function readReportingJournal(path: string) {
  return cachedJson<{ journal: { months: { m: string; rows: JournalLine[] }[] } }>(path)
}
