import type { IdentifyResult, MonthDetail, MonthStatus, RunMeta, RunReceipt, Stage, UploadResult, UploadMonthState } from './types'
import type { ExtractionScope, SourceDirectory, StatementPreview } from './sourceTypes'
import type { ReportingFact } from './correctionTypes'
import type { ReportingCurrencyIssue } from './reportingCurrency'
import { ApiError } from './errors'
import { cachedJson, requestJson, writeJson, postForm } from './transport'
import { invalidateReadPaths, invalidateReads } from './readCache'
import { directoryPath } from './statementFormats'

type RegisteredStatement = { month: string; channel: string; accountId: string; file: File }
type RegisteredReply = StatementPreview & { name: string; month: string }

function registeredForm({ month, channel, accountId, file }: RegisteredStatement) {
  const body = new FormData()
  body.set('month', month)
  body.set('channel', channel)
  body.set('account_id', accountId)
  body.set('file', file)
  return body
}

export type StatementFields = { currency?: string; identity?: string; mapping?: File }

function addStatementFields(form: FormData, fields?: StatementFields) {
  if (fields?.currency) form.append('currency', fields.currency)
  if (fields?.identity) form.append('identity', fields.identity)
  if (fields?.mapping) form.append('mapping', fields.mapping)
}

export const monthsPath = '/api/months'
export const monthNavigationPath = monthsPath + '?view=navigation'
export type MonthListing = MonthStatus | {
  month: string; state: MonthStatus['state']; label: string; href: string; issued_archive: string | null
}
export const monthPath = (month: string) => monthsPath + '/' + month
export const monthReviewIssuesPath = (month: string) => monthPath(month) + '/review-issues'

export interface MonthReviewIssue {
  id?: string
  month?: string
  action_mode?: 'save' | 'correction'
  code: string
  object: string
  severity: 'review' | 'blocking'
  amount: string | null
  currency: string | null
  detail: string
  action: string | null
  href: string | null
  reporting_issue?: ReportingCurrencyIssue
  input?: {
    kind: 'liquidity' | 'maturity'
    account: string
    as_of: string
    symbol?: string
    currency?: string
    remainder?: boolean
  } | null
}
interface MonthReviewIssuesResult {
  month: string
  items: MonthReviewIssue[]
  rate_scope?: string
}
export type MonthReviewFact = (ReportingFact | {
  kind: 'maturity'
  account: string
  as_of: string
  source: string
  currency: string
  no_principal_before: string
}) & { symbol?: string; remainder?: boolean }

export const monthApi = {
  months: () => cachedJson<{ months: MonthListing[]; active_run?: RunMeta | null

                      current_month: string | null

                      current: MonthListing | null }>(monthNavigationPath),

  month: (m: string) => requestJson<MonthDetail>(monthPath(m)),
  reviewIssues: (month: string) => cachedJson(monthReviewIssuesPath(month), raw => {
    const result = raw as MonthReviewIssuesResult | null
    if (result?.month !== month || !Array.isArray(result.items)) throw new ApiError(502, '本月待办不完整，请刷新。')
    return result
  }),
  saveReviewFact: async (month: string, fact: MonthReviewFact) => {
    const result = await requestJson<{ month: string; saved: boolean }>(
      monthPath(month) + '/review-facts', { method: 'POST', body: JSON.stringify(fact) })
    if (result?.month !== month || result.saved !== true) throw new ApiError(502, '保存结果未确认，请刷新待办。')
    invalidateReadPaths(monthsPath, path => path === monthsPath || path === monthNavigationPath || path === monthPath(month) || path === monthReviewIssuesPath(month))
    return result
  },

  sources: (month: string) => requestJson<SourceDirectory>(`/api/sources/${encodeURIComponent(month)}`),

  startRun: (month: string, stage: Stage, scope?: ExtractionScope) =>
    writeJson<RunMeta>('/api/runs', { method: 'POST', body: JSON.stringify({ month, stage, scope }) }, 'all'),

  runStatus: (runId: string) =>
    requestJson<RunReceipt>(`/api/runs/${encodeURIComponent(runId)}/status`, { cache: 'no-store' }),

  cancelRun: (runId: string, scope?: 'correction_preview') =>
    writeJson<RunMeta>(`/api/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' }, scope === 'correction_preview' ? 'none' : 'all'),

  uploads: (m: string) => requestJson<UploadMonthState>(`/api/uploads/${m}`),

  previewRegistered: async (data: RegisteredStatement): Promise<StatementPreview> => {
    const result = await postForm<RegisteredReply>(directoryPath + '/registration-preview', registeredForm(data), () => {})
    const summary = result?.statement_summary
    if (!summary || result.month !== data.month || summary.format_id !== data.channel || !summary.file_sha256
        || result.product !== 'deposit' || !result.can_save || !result.name || !result.entries
        || (result.account_id != null && result.account_id !== data.accountId)
        || (result.identity_hint != null && !/^\*{4}[^\r\n]{4}$/u.test(result.identity_hint)))
      throw new ApiError(502, '请核对账户及账单月份。')
    return { ...result, account_name: result.name, statement_summary: {
      ...summary, declared: summary.declared ?? [], gaps: summary.gaps ?? [],
    } }
  },

  confirmRegistered: async (data: RegisteredStatement, preview: StatementPreview) => {
    const body = registeredForm(data)
    if (!preview.preview_token) throw new ApiError(400, '请重新预览。')
    body.set('preview_token', preview.preview_token)
    if (preview.replace_version) body.set('replace_version', preview.replace_version)
    const result = await postForm<RegisteredReply>(directoryPath + '/registration-confirm', body, () => {})
    const receipt = result?.statement_summary, expected = preview.statement_summary
    if (!receipt || result.account_id !== data.accountId || result.month !== data.month
        || result.name !== preview.account_name || result.product !== preview.product
        || result.currency_mode !== preview.currency_mode || result.currencies?.join() !== preview.currencies?.join()
        || receipt.format_id !== data.channel || receipt.file_sha256 !== expected.file_sha256
        || receipt.transaction_count !== expected.transaction_count || receipt.currency !== expected.currency
        || receipt.inflow !== expected.inflow || receipt.outflow !== expected.outflow
        || JSON.stringify(receipt.currency_totals) !== JSON.stringify(expected.currency_totals))
      throw new ApiError(502, '请先核实上传结果。')
    invalidateReads()
  },

  previewStatement: (m: string, channel: string, accountId: string | undefined, file: File, fields?: StatementFields) => {
    const fd = new FormData()
    fd.append('preview_mode', 'review')
    fd.append('channel', channel)
    if (accountId) fd.append('account_id', accountId)
    addStatementFields(fd, fields)
    fd.append('file', file)
    return postForm<StatementPreview>(`/api/uploads/${m}/statement-preview`, fd, () => {})
  },

  putUpload: (m: string, channel: string, file: File, overwrite = false,
              slot?: string, accountId?: string, expectedVersion?: string, previewToken?: string, fields?: StatementFields) => {
    const fd = new FormData()
    fd.append('channel', channel)
    fd.append('file', file)
    if (slot) fd.append('slot', slot)
    if (accountId) fd.append('account_id', accountId)
    if (previewToken) fd.append('preview_token', previewToken)
    addStatementFields(fd, fields)
    if (overwrite) fd.append('overwrite', '1')
    if (expectedVersion !== undefined) fd.append('expected_version', expectedVersion)
    return postForm<UploadResult>(`/api/uploads/${m}`, fd, result => { if (result.unchanged !== true) invalidateReads() })
  },

  deleteUpload: (m: string, name: string, expectedVersion: string) =>
    writeJson<{ deleted: string }>(`/api/uploads/${m}/${encodeURIComponent(name)}?expected_version=${encodeURIComponent(expectedVersion)}`,
      { method: 'DELETE' }, 'all'),

  chooseFunding: (month: string, choice: string) =>
    writeJson<{saved: boolean}>(`/api/uploads/${month}/funding-choice`, {
      method: 'POST', body: JSON.stringify({ choice }),
    }, 'all'),
  identify: (m: string) =>
    requestJson<IdentifyResult>(`/api/uploads/${m}/identify`, { method: 'POST' }),
}
