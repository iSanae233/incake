import { ApiError } from './errors'
import { writePath, observationPath, type NamedRead, type ReceiptScope } from './ownedReceipt'
import { cachedJson, requestJson } from './transport'
import { decodeCorrectionPreview, PREVIEW_INCOMPLETE, validAccountingEffect } from './correctionDecode'
import { invalidateReadPaths, invalidateReads, setFinancialReadThrough, readContext } from './readCache'
import type { Correction, CorrectionDetail, CorrectionOptions, CorrectionPreview, CorrectionSave, CorrectionStarted, CorrectionSummary, VoucherView, VersionCatalog, RetentionStatus, CorrectionOperation, VoucherAdjustmentIntent, VoucherAdjustmentInspection, VoucherAdjustmentSaved } from './correctionTypes'
import type { EntryKind } from './types'
import type { SourceReview, SourceReviewQuery } from './sourceReviewTypes'
import { isDraftManualRef } from './correctionTypes'

interface ManualOptionsQuery { kind?: EntryKind | 'double_entry'; account_id?: string; sub_account?: string; currency?: string; target_locator?: string }
export interface VoucherProjectionQuery { correction_id: string; draft_revision: string }
export function voucherPath(locator: string, projection?: VoucherProjectionQuery) {
  if (projection && (!projection.correction_id || !projection.draft_revision)) throw new ApiError(409, '请先保存完整草稿，再核对本批原业务。')
  return '/api/vouchers?' + new URLSearchParams({ locator, ...projection })
}
export function voucherIdentityPath(entryId: string, hint?: { month?: string; source?: string }) {
  if (!entryId) throw new ApiError(409, '请重新读取这笔凭证。')
  return '/api/vouchers?' + new URLSearchParams({ entry_id: entryId, ...hint })
}
function adjustmentInput(intent: VoucherAdjustmentIntent) {
  if (Boolean(intent.correction_id) !== Boolean(intent.draft_revision)) throw new ApiError(409, '请先保存完整草稿，再调整该笔凭证。')
  return { target: intent.target, version: intent.version, changes: intent.changes,
    ...(intent.correction_id ? { correction_id: intent.correction_id, draft_revision: intent.draft_revision } : {}) }
}


const adjustmentPath = '/api/vouchers/adjust'

export const voucherAdjustments = {
  inspect: (intent: VoucherAdjustmentIntent, named = false) =>
    requestJson<VoucherAdjustmentInspection & { receipt_scope?: unknown }>(named ? writePath(adjustmentPath) : adjustmentPath,
      { method: 'POST', body: JSON.stringify({ phase: 'inspect', ...adjustmentInput(intent) }) }),
  save: (intent: VoucherAdjustmentIntent, planToken: string, key: string, binding?: ReceiptScope) =>
    requestJson<VoucherAdjustmentSaved & { receipt?: unknown }>(binding ? writePath(adjustmentPath, binding) : adjustmentPath,
      { method: 'POST', body: JSON.stringify({ phase: 'save', ...adjustmentInput(intent), plan_token: planToken, idempotency_key: key }) }),
  observe: (locator: string, intent: string) =>
    requestJson<VoucherView & NamedRead>(observationPath(voucherPath(locator), intent)),
}
export function correctionOptionsPath(date?: string, months?: string[], query: ManualOptionsQuery = {}) {
  const params = new URLSearchParams({ ...(date ? { date } : {}), ...(months?.length ? { months: months.join(',') } : {}), ...Object.fromEntries(Object.entries(query).filter(([, v]) => v !== undefined && v !== '')) })
  return '/api/corrections/options' + (params.size ? '?' + params : '')
}
export function sourceReviewPath(month: string, query: SourceReviewQuery = {}) {
  const params = new URLSearchParams()
  for (const key of ['manual_locator', 'search', 'correction_id', 'draft_revision'] as const) if (query[key]) params.set(key, query[key]!)
  if (query.include_nonexact) params.set('include_nonexact', 'true')
  for (const value of query.months ?? []) params.append('months', value)
  return '/api/source-review/' + encodeURIComponent(month) + (params.size ? '?' + params : '')
}

const correctionsPath = '/api/corrections'
const closesPath = '/api/closes'

export const correctionPath = (id: string) => correctionsPath + '/' + encodeURIComponent(id)
export const correctionListPath = (cursor?: string) => correctionsPath + (cursor ? '?' + new URLSearchParams({ cursor }) : '')
export const versionCatalogPath = (month: string) => closesPath + '?' + new URLSearchParams({ ...(month ? { month } : {}), include_reclaimed: 'true' })

const command = <T>(path: string, method: string, body: unknown, affected: string = correctionsPath) =>
  requestJson<T>(path, { method, body: JSON.stringify(body) }, () => invalidateReadPaths(affected))

export const corrections = {
  options: (date?: string, months?: string[], query?: ManualOptionsQuery) => cachedJson<CorrectionOptions>(correctionOptionsPath(date, months, query)),
  sourceReview: (month: string, query?: SourceReviewQuery) => requestJson<SourceReview>(sourceReviewPath(month, query)),
  voucher: (locator: string, projection?: VoucherProjectionQuery) => cachedJson<VoucherView>(voucherPath(locator, projection)),
  voucherByEntry: (entryId: string, hint?: { month?: string; source?: string }) => cachedJson<VoucherView>(voucherIdentityPath(entryId, hint)),
  list: (cursor?: string) => cachedJson<{ items: CorrectionSummary[]; next_cursor: string | null }>(correctionListPath(cursor)),
  get: (id: string) => cachedJson<CorrectionDetail>(correctionPath(id)),
  create: (value: CorrectionSave, key: string, adoptMonth?: string) => {
    requireDraftManualContext(value)
    return command<{ correction: Correction }>('/api/corrections', 'POST', {
      ...correctionSaveInput(value), idempotency_key: key,
      ...(adoptMonth ? { adopt_legacy: { months: [adoptMonth] } } : {}),
    })
  },
  adopt: (months: string[], reason: CorrectionSave['reason'], key: string) => command<{ correction: Correction }>('/api/corrections', 'POST', { adopt_legacy: { months }, reason, idempotency_key: key }),
  save: (id: string, revision: string, value: CorrectionSave) => { requireDraftManualContext(value, id); return command<{ correction: Correction }>(correctionPath(id), 'PUT', { revision, ...correctionSaveInput(value) }) },
  preview: (id: string, revision: string, key: string) => command<CorrectionStarted>(correctionPath(id) + '/preview', 'POST', { revision, idempotency_key: key }),
  previewStatus: (id: string) => cachedJson<{ state: string; preview: CorrectionPreview | null; run_id?: string; error?: { code: string; detail: string } }>(correctionPath(id) + '/preview'),
  executionObservation: (id: string, intent?: string) =>
    requestJson<CorrectionDetail & NamedRead>(observationPath(correctionPath(id), intent)),
  execute: (id: string, revision: string, preview: CorrectionPreview, key: string, binding?: ReceiptScope) => {
    if (preview.no_changes === true) throw new ApiError(409, '报表没有变化，继续沿用当前版本。')
    const decoded = decodeCorrectionPreview(preview)
    if (!decoded.ok) throw new ApiError(409, PREVIEW_INCOMPLETE, { code: 'invalid_preview_payload', fields: decoded.issues })
    if (preview.correction_id !== id || preview.draft_revision !== revision) throw new ApiError(409, '预览不属于当前修改版本，请重新预览。', { code: 'invalid_preview_payload' })
    if (!preview.can_execute || preview.blockers.length || !preview.retention.complete) throw new ApiError(409, '本次预览尚不能确认发行。')
    if (!validAccountingEffect(preview.accounting_effect)) throw new ApiError(409, '请重新预览，核对入账和报表影响后再确认。', { code: 'invalid_preview_payload' })
    setFinancialReadThrough(preview.accounting_effect.financial_changed !== false, 'correction:' + id)
    const path = correctionPath(id) + '/execute'
    return command<CorrectionStarted & { receipt?: unknown }>(binding ? writePath(path, binding) : path, 'POST',
      { revision, preview_id: preview.preview_id, preview_token: preview.preview_token, confirmed: true, idempotency_key: key })
  },
  recover: (id: string, executionId: string, key: string, financialChanged?: boolean) => { setFinancialReadThrough(financialChanged !== false, 'correction:' + id); return command<CorrectionStarted>(correctionPath(id) + '/recover', 'POST', { execution_id: executionId, idempotency_key: key }) },
  cancel: (id: string, revision: string) => command<{ correction: Correction }>(correctionPath(id) + '/cancel', 'POST', { revision }),
  versions: (month: string) => cachedJson<VersionCatalog>(versionCatalogPath(month)),
  currentReportArchive: async (month: string) => {
    const catalog = await requestJson<VersionCatalog>(versionCatalogPath(month), { cache: 'no-store' })
    const current = catalog.archives?.filter(row => row.month === month && row.current === true)
    const version = current?.length === 1 ? current[0] : undefined
    if (version?.reclaimed !== false || !version.allowed_actions?.includes('view') || !/^v[1-9]\d*$/.test(version.archive)) {
      throw new ApiError(404, '暂时无法读取这个月的现行正式报表，请重试。')
    }
    return version.archive
  },
  pin: (month: string, archive: string, revision: string, pinned: boolean) => command<{ month: string; archive: string; pinned: boolean; revision: string; retention: RetentionStatus }>('/api/closes/' + encodeURIComponent(month) + '/' + encodeURIComponent(archive), 'PATCH', { revision, pinned }, closesPath),
  retryRetention: async (months: string[], revision: string, key: string) => {
    const context = readContext(); setFinancialReadThrough(true, 'retention:' + key)
    try { const result = await command<{ retention: RetentionStatus }>('/api/closes/retention/retry', 'POST', { months, revision, idempotency_key: key }, closesPath); if (context === readContext()) setFinancialReadThrough(false, 'retention:' + key); return result }
    finally { if (context === readContext()) invalidateReads() }
  },
}
export function correctionSaveInput(value: CorrectionSave): CorrectionSave {
  const { code, text, confirmed, evidence } = value.reason
  return { reason: { code, text, confirmed, ...(code === 'material_prior_error' ? { evidence } : {}) },
    operations: value.operations.map(operationInput) }
}
function requireDraftManualContext(value: CorrectionSave, id?: string) {
  for (const operation of value.operations) if (operation.type === 'source_link' && isDraftManualRef(operation.manual)) {
    if (!id || operation.manual.correction_id !== id || !operation.review_context) throw new ApiError(409, '本批补记只能在所属草稿中核对。', { code: 'source_review_stale' })
  }
}
function operationInput(value: CorrectionOperation): CorrectionOperation {
  const base = { ...(value.operation_id ? { operation_id: value.operation_id } : {}), ...(value.related_original ? { related_original: value.related_original } : {}) }
  if (value.type === 'policy_restatement') {
    const { operation_id, type, rev, amendment, month } = value
    return { type, rev, amendment, ...(month ? { month } : {}), ...(operation_id ? { operation_id } : {}) }
  }
  if (value.type === 'manual_create') return { ...base, type: value.type, entry: value.entry }
  if (value.type === 'manual_update') return { ...base, type: value.type, target: value.target, patch: value.patch, version: value.version }
  if (value.type === 'bill_override') return { ...base, type: value.type, target: value.target, patch: value.patch, version: value.version }
   
   
  if (value.type === 'voucher_update') return { ...base, type: value.type, target: value.target, edit_version: value.edit_version, annotation_revision: value.annotation_revision, changes: value.changes }
  if (value.type === 'adjustment_create') return { ...base, type: value.type, voucher: value.voucher }
  if (value.type === 'adjustment_update') return { ...base, type: value.type, target: value.target, voucher: value.voucher, version: value.version }
  if (value.type === 'source_correct') {
    if (value.reset) {
      if (Object.hasOwn(value, 'patch') || Object.hasOwn(value, 'decision')) throw new ApiError(400, '撤回来源纠正不能同时修改字段或决定。')
      return { ...base, type: value.type, target: value.target, version: value.version, reset: true, correction_revision: value.correction_revision }
    }
    return { ...base, type: value.type, target: value.target, version: value.version, source: value.source, source_revision: value.source_revision, patch: value.patch, ...(value.decision !== undefined ? { decision: value.decision } : {}) }
  }
  if (value.type === 'source_link') return value.decision === 'not_in_statement'
    ? { ...base, type: value.type, manual: value.manual, imported: null, decision: value.decision, review_id: value.review_id, revision: value.revision, scope_revision: value.scope_revision, ...(value.review_context !== undefined ? { review_context: value.review_context } : {}) }
    : { ...base, type: value.type, manual: value.manual, imported: value.imported, decision: value.decision, candidate_id: value.candidate_id, revision: value.revision, ...(value.scope_revision !== undefined ? { scope_revision: value.scope_revision } : {}), ...(value.use_source_decision !== undefined ? { use_source_decision: value.use_source_decision } : {}), ...(value.review_context !== undefined ? { review_context: value.review_context } : {}) }
  if (value.type === 'queue_decisions') return { ...base, type: value.type, month: value.month, queue_revision: value.queue_revision, decisions: value.decisions }
  if (value.type === 'market_review') return { ...base, type: value.type, month: value.month }
  if (value.type === 'queue_balances') return { ...base, type: value.type, month: value.month, queue_revision: value.queue_revision, balances: value.balances, ...(value.snapshot_currency ? { snapshot_currency: value.snapshot_currency } : {}) }
  if (value.type === 'reporting_fact') return { ...base, type: value.type, month: value.month, issue_id: value.issue_id,
    account: value.account, as_of: value.as_of, source: value.source,
    ...(value.kind === 'liquidity' ? { kind: value.kind, classification: value.classification }
      : { kind: value.kind, current_principal: value.current_principal, currency: value.currency }) }
  return { ...base, type: value.type, target: value.target, version: value.version }
}
