import type { CorrectionPreview, CorrectionDetail, CorrectionExecution, MaterialPriorErrorOpening } from './correctionTypes'
import type { PolicyRestatementOperation } from './policyTypes'
import { reportNoteItem } from './reportNotes.ts'

type Row = Record<string, unknown>
const record = (value: unknown): value is Row => value !== null && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown) => typeof value === 'string'
const nullableText = (value: unknown) => value === null || text(value)
const metrics = (value: unknown) => record(value) && ['assets', 'liabilities', 'equity', 'net_profit', 'cash'].every(key => Object.hasOwn(value, key) && nullableText(value[key]))
const strings = (value: unknown) => Array.isArray(value) && value.every(text)
export function validAccountingEffect(value: unknown): value is CorrectionPreview['accounting_effect'] {
  return record(value) && strings(value.reapply_months) && strings(value.reissue_months) && nullableText(value.notice)
    && (!Object.hasOwn(value, 'financial_changed') || typeof value.financial_changed === 'boolean')
}
const nonempty = (value: unknown): value is string => text(value) && value.trim().length > 0
 
export function matchesCorrectionRead(value: unknown, expectedId: string | null): boolean {
  return nonempty(expectedId) && record(value) && record(value.correction)
    && value.correction.id === expectedId && nonempty(value.correction.revision)
    && ['draft','previewing','ready','executing','completed','failed','recovery_required','cancelled'].includes(value.correction.state as string)
    && text(value.correction.created_at) && text(value.correction.updated_at) && text(value.correction.summary)
    && strings(value.correction.months) && strings(value.correction.allowed_actions)
    && record(value.correction.reason) && nullableText(value.correction.reason.code) && text(value.correction.reason.text) && typeof value.correction.reason.confirmed === 'boolean'
    && (value.correction.reason.code !== 'material_prior_error' || nonempty(value.correction.reason.text) && nonempty(value.correction.reason.evidence))
    && Array.isArray(value.correction.operations) && value.correction.operations.every(op => record(op) && nonempty(op.type))
    && (!value.correction.operations.some(op => op.type === 'policy_restatement') ||
      value.correction.operations.length === 1 && validPolicyRestatementOperation(value.correction.operations[0]) &&
      value.correction.reason.code !== 'material_prior_error')
    && (value.correction.error === null || record(value.correction.error) && text(value.correction.error.code) && text(value.correction.error.detail))
    && Object.hasOwn(value, 'preview') && (value.preview === null || record(value.preview))
    && Object.hasOwn(value, 'execution') && (value.execution === null || record(value.execution))
    && Array.isArray(value.history) && strings(value.allowed_actions)
}


export function validCommittedCorrectionExecution(value: unknown): value is CorrectionExecution {
  return record(value) && nonempty(value.execution_id) && (value.run_id === null || nonempty(value.run_id))
    && value.state === 'completed' && value.committed === true && nonempty(value.phase)
    && nonempty(value.started_at) && (value.finished_at === null || nonempty(value.finished_at))
    && value.error === null && record(value.result) && strings(value.result.months)
    && Array.isArray(value.result.archives) && value.result.archives.every(item => record(item) && nonempty(item.month) && nonempty(item.archive))
    && typeof value.result.retention_pending === 'boolean' && record(value.result.retention)
    && (!Object.hasOwn(value, 'accounting_effect') || validAccountingEffect(value.accounting_effect))
}
/* shrink */

export function correctionFinancialChange(detail: CorrectionDetail | null | undefined, expectedId?: string | null): boolean | undefined {
  if (!detail || !matchesCorrectionRead(detail, expectedId ?? detail.correction?.id)) return undefined
  if (detail.correction.state === 'completed') {
    const execution = detail.execution
    return validCommittedCorrectionExecution(execution) && typeof execution.accounting_effect?.financial_changed === 'boolean'
      ? execution.accounting_effect.financial_changed : undefined
  }
   
   
  if (detail.correction.state === 'executing' || detail.correction.state === 'recovery_required' || detail.execution !== null) return undefined
  const preview = detail.preview
  return preview?.correction_id === detail.correction.id && nonempty(preview.draft_revision) && preview.draft_revision === detail.correction.revision && validAccountingEffect(preview.accounting_effect)
    ? preview.accounting_effect.financial_changed : undefined
}
const rows = (value: unknown, valid: (row: Row) => boolean) => Array.isArray(value) && value.every(item => record(item) && valid(item))
const checks = (value: unknown) => rows(value, item => text(item.code) && text(item.label) && text(item.detail) && ['passed', 'blocked'].includes(item.status as string))
const reference = (value: unknown) => record(value) && text(value.month) && text(value.archive)
const snapshot = (value: unknown) => value === null || record(value) && record(value.transaction) && text(value.transaction.date) && text(value.transaction.payee) && text(value.transaction.narration)
  && nullableText(value.transaction.note) && rows(value.postings, item => text(item.account) && text(item.account_name) && text(item.units) && text(item.unit) && nullableText(item.debit) && nullableText(item.credit))

const monthText = (value: unknown): value is string => typeof value === 'string' && /^\d{4}-(?:0[1-9]|1[0-2])$/.test(value)
const archiveText = (value: unknown): value is string => typeof value === 'string' && /^v[1-9]\d*$/.test(value)
const decimal = (value: unknown): value is string => typeof value === 'string' && /^[+-]?\d+(?:\.\d+)?$/.test(value)
const differenceRow = (row: Row) => text(row.key) && text(row.label) && text(row.unit) &&
  [row.before, row.after, row.delta].every(value => value === null || decimal(value))
const statementDiffs = (value: unknown) => rows(value,
  statement => ['bs', 'is', 'cf', 'sce'].includes(statement.kind as string) && text(statement.title) && rows(statement.rows, differenceRow))

export function validPolicyRestatementOperation(value: unknown): value is PolicyRestatementOperation {
  return record(value) && value.type === 'policy_restatement' && nonempty(value.rev)
    && record(value.amendment) && monthText(value.amendment.effective_from)
    && (value.month === undefined || value.month === value.amendment.effective_from)
    && value.amendment.apply === 'retrospective' && nonempty(value.amendment.reason)
    && record(value.amendment.set) && Object.keys(value.amendment.set).length > 0
}

export function validMaterialOpening(value: unknown): value is MaterialPriorErrorOpening {
  return record(value) && monthText(value.month) && value.as_of === value.month + '-01'
    && typeof value.available === 'boolean' && rows(value.rows, differenceRow)
    && (value.available || nonempty(value.reason))
}

const policyEvent = (event: Row) => event.type === 'policy_restatement' && text(event.operation_id)
  && monthText(event.month) && record(event.decision) && nonempty(event.decision.id)
  && event.decision.effective_from === event.month && nonempty(event.decision.reason) && record(event.decision.set)

function candidateNoteRows(value: unknown, decision: string, kind?: string) {
  return rows(value, item => monthText(item.month) && archiveText(item.before_archive) && archiveText(item.after_archive)
    && item.before_archive !== item.after_archive && Array.isArray(item.items) && item.items.length > 0 &&
    item.items.every(note => reportNoteItem(note) && note.id === decision && (!kind || note.kind === kind)))
}

function portfolioCosts(value: unknown) {
  return rows(value, row => [row.account, row.name, row.symbol, row.currency, row.method_before, row.method_after].every(nonempty)
    && [row.quantity, row.before, row.after, row.delta].every(decimal))
}

function capitalizationReview(value: unknown) {
  const item = (row: Row) => [row.asset_id, row.name, row.date, row.source_month, row.source_item, row.original_currency, row.cost_currency].every(nonempty)
    && [row.original_amount, row.cost, row.before_threshold, row.after_threshold].every(decimal)
  return record(value) && nonempty(value.currency) && decimal(value.before) && decimal(value.after)
    && rows(value.opening, item) && rows(value.purchases, item)
}

function policyPreview(value: Row, events: unknown[]) {
  const policy = value.policy_restatement
  if (!record(policy) || !nonempty(policy.decision_id) || policy.statements_unchanged !== true ||
    (policy.scope !== 'portfolio_costs' && policy.scope !== 'capitalization_threshold') || events.length !== 1 ||
    !record(events[0]) || !policyEvent(events[0]) || !record(events[0].decision) ||
    events[0].decision.id !== policy.decision_id || !Array.isArray(policy.notes) || !policy.notes.length ||
    !Array.isArray(value.closed_months) || !Array.isArray(value.months) ||
    !candidateNoteRows(policy.notes, policy.decision_id, policy.scope === 'portfolio_costs' ? 'supplemental_cost_basis' : 'policy_change')) return false
  if (value.months.length !== policy.notes.length || value.months.length !== value.closed_months.length ||
    new Set(policy.notes.map(note => note.month)).size !== policy.notes.length) return false
  const closedMonths = value.closed_months
  const notes = policy.notes
  return value.months.every(month => record(month) && month.closed === true && month.statements_unchanged === true
    && closedMonths.includes(month.month)
    && notes.some(note => note.month === month.month && note.before_archive === month.before_archive && note.after_archive === month.after_archive)
    && (policy.scope === 'capitalization_threshold' ? capitalizationReview(month.capitalization_review)
      : Array.isArray(month.portfolio_costs) && portfolioCosts(month.portfolio_costs)
        && (month.portfolio_cost_status === (month.portfolio_costs.length ? 'comparable' : 'no_applicable_positions'))))
}

function materialPreview(value: Row) {
  const material = value.material_prior_error
  if (!record(material) || !nonempty(material.decision_id) || !monthText(material.disclosure_month) ||
    !Array.isArray(material.notes) || !material.notes.length ||
    !candidateNoteRows(material.notes, material.decision_id, 'material_prior_error')) return false
  if (!Array.isArray(value.closed_months) || !Array.isArray(value.months) ||
    new Set(material.notes.map(note => note.month)).size !== material.notes.length ||
    material.notes.length !== value.closed_months.length) return false
  const closed = value.closed_months
  const months = value.months
  const opening = JSON.stringify(material.notes[0]?.items[0]?.fields?.opening)
  return material.notes.every(note => closed.includes(note.month) &&
    months.some(month => record(month) && month.month === note.month && month.before_archive === note.before_archive)
    && note.items.every((item: unknown) => reportNoteItem(item) && record(item.fields)
      && item.fields.attribution === 'restated_month' && nonempty(item.fields.nature) && nonempty(item.fields.evidence)
      && item.fields.before_archive === note.before_archive && item.fields.after_archive === note.after_archive
      && statementDiffs(item.fields.statements) && validMaterialOpening(item.fields.opening)
      && JSON.stringify(item.fields.opening) === opening
      && (value.can_execute !== true || item.fields.opening.available)))
}



export function matchesIssuancePreview(detail: CorrectionDetail): boolean {
  const preview = detail.preview
  if (!preview) return true
  const operation = detail.correction.operations[0]
  const policy = detail.correction.operations.length === 1 && operation?.type === 'policy_restatement'
  const reason = detail.correction.reason
  const material = reason.code === 'material_prior_error'
  if (policy !== Boolean(preview.policy_restatement) || preview.material_prior_error && !material) return false
  if (policy && !preview.operations.some(event => event.type === 'policy_restatement' &&
    event.operation_id === operation.operation_id && event.month === operation.amendment.effective_from)) return false
  if (preview.material_prior_error) return preview.material_prior_error.notes.every(month => month.items.every(item =>
    item.fields?.nature === reason.text && item.fields?.evidence === reason.evidence))
  return !material || preview.can_execute !== true
}

 
export function decodeCorrectionPreview(value: unknown): { ok: true; value: CorrectionPreview } | { ok: false; issues: string[] } {
  if (!record(value)) return { ok: false, issues: ['preview'] }
  const issues: string[] = []
  const require = (ok: unknown, field: string) => { if (!ok) issues.push(field) }
  for (const key of ['preview_id', 'correction_id', 'draft_revision', 'preview_token', 'current_as_of']) require(text(value[key]) && value[key] !== '', 'preview.' + key)
  require(record(value.basis), 'preview.basis')
  require(strings(value.affected_months), 'preview.affected_months'); require(strings(value.closed_months), 'preview.closed_months')
  require(checks(value.checks), 'preview.checks')
  require(rows(value.months, month => text(month.month) && typeof month.closed === 'boolean' && typeof month.changed === 'boolean' && text(month.unit)
    && metrics(month.before) && metrics(month.after) && metrics(month.diff) && checks(month.checks) && rows(month.statements, statement => text(statement.kind) && text(statement.title) && rows(statement.rows, row => text(row.key) && text(row.label) && text(row.unit) && nullableText(row.before) && nullableText(row.after) && nullableText(row.delta)))), 'preview.months')
  require(rows(value.operations, operation => operation.type === 'policy_restatement' ? policyEvent(operation)
    : text(operation.operation_id) && snapshot(operation.before) && snapshot(operation.after)), 'preview.operations')
  const events = Array.isArray(value.operations) ? value.operations : []
  if (value.policy_restatement !== undefined || events.some(event => record(event) && event.type === 'policy_restatement')) {
    require(policyPreview(value, events), 'preview.policy_restatement')
    require(value.material_prior_error === undefined, 'preview.material_prior_error')
  }
  if (value.material_prior_error !== undefined) require(materialPreview(value), 'preview.material_prior_error')
  require(rows(value.current_balance_effects, effect => text(effect.account) && text(effect.name) && text(effect.currency) && nullableText(effect.before) && nullableText(effect.after) && nullableText(effect.delta)), 'preview.current_balance_effects')
  require(rows(value.blockers, blocker => text(blocker.code) && text(blocker.detail)), 'preview.blockers')
  require(Array.isArray(value.warnings) && value.warnings.every(warning => text(warning) ||
    record(warning) && text(warning.code) && text(warning.detail)), 'preview.warnings')
  const retention = value.retention
  require(record(retention) && typeof retention.complete === 'boolean' && record(retention.policy) && typeof retention.policy.keep_recent === 'number'
    && rows(retention.keep, item => reference(item) && text(item.reason)) && rows(retention.reclaim, reference)
    && rows(retention.dependency_actions, item => reference(item.owner) && reference(item.source) && text(item.detail) && ['ready', 'blocked'].includes(item.status as string)), 'preview.retention')
  require(typeof value.can_execute === 'boolean', 'preview.can_execute')
  require(value.no_changes === undefined || typeof value.no_changes === 'boolean' &&
    (value.no_changes !== true || value.can_execute === false), 'preview.no_changes')
  return issues.length ? { ok: false, issues } : { ok: true, value: value as unknown as CorrectionPreview }
}
export const PREVIEW_INCOMPLETE = '预览读取不完整，暂不能确认更新。'

export const RECEIPT_INCOMPLETE = '执行结果尚未核实，请重新读取处理状态。'
