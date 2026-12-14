import { ApiError } from './errors'
import type { PolicyBasisOption, PolicyCatalog, PolicyCatalogItem, PolicyChangeTreatment, PolicyDecisionItem, PolicyDecisionReceipt, PolicyDisclosureNote, PolicyEditorSpec, PolicyNoteField, PolicyProposal, PolicyProposalPreview } from './policyTypes'

const record = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string'
const number = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const list = <T>(value: unknown, valid: (item: unknown) => item is T): value is T[] => Array.isArray(value) && value.every(valid)
const month = (value: unknown): value is string => text(value) && /^\d{4}-(0[1-9]|1[0-2])$/.test(value)
const nullableMonth = (value: unknown) => value === null || month(value)
const plainText = (value: unknown) => value === null || text(value)
const label = (value: unknown): value is { key: string; label: string } => record(value) && text(value.key) && text(value.label)
const noteField = (value: unknown): value is PolicyNoteField => record(value) && text(value.key) && text(value.label) && text(value.type)
const basisOption = (value: unknown): value is PolicyBasisOption => record(value) && text(value.code)
  && text(value.label) && list(value.required_fields, text)
const treatment = (value: unknown): value is PolicyChangeTreatment => record(value) && text(value.code)
  && text(value.label) && text(value.application) && text(value.reference) && text(value.explanation)
  && list(value.disclosure_fields, label)
const tier = (value: unknown) => value === 'immutable' || value === 'policy' || value === 'estimate' || value === 'technical'
const validDecisionItem = (value: unknown): value is PolicyDecisionItem => record(value)
  && text(value.key) && tier(value.tier) && text(value.standard)
  && Object.hasOwn(value, 'before') && Object.hasOwn(value, 'after')
const disclosureNote = (value: unknown): value is PolicyDisclosureNote => record(value) && text(value.kind)
  && text(value.heading) && list(value.paragraphs, text) && (value.fields === undefined || (record(value.fields)
    && (value.fields.decision_items === undefined || list(value.fields.decision_items, validDecisionItem))))

function editor(value: unknown): PolicyEditorSpec | null {
  if (!record(value)) return null
  switch (value.type) {
    case 'choice': return list(value.options, (item): item is { value: string; label: string } =>
      record(item) && text(item.value) && text(item.label)) && value.options.length
      ? { type: 'choice', options: value.options } : null
    case 'integer':
    case 'decimal': return number(value.min) && number(value.max) && text(value.unit)
      ? { type: value.type, min: value.min, max: value.max, unit: value.unit } : null
    case 'currency_amounts': return list(value.currencies, text) && text(value.required_currency)
      && value.currencies.includes(value.required_currency) && number(value.min) && Number.isSafeInteger(value.integer_digits)
      && Number.isSafeInteger(value.fraction_digits)
      ? { type: 'currency_amounts', currencies: value.currencies, required_currency: value.required_currency,
        min: value.min, integer_digits: value.integer_digits as number, fraction_digits: value.fraction_digits as number } : null
    case 'symbol': return typeof value.nullable === 'boolean' ? { type: 'symbol', nullable: value.nullable } : null
    default: return null
  }
}

function catalogItem(value: unknown): value is PolicyCatalogItem {
  return record(value) && text(value.key) && text(value.label) && text(value.group) && text(value.mode)
    && tier(value.tier) && text(value.tier_cn) && text(value.basis) && plainText(value.effect)
    && typeof value.editable === 'boolean' && typeof value.configured === 'boolean' && Object.hasOwn(value, 'effective_value')
    && record(value.availability) && Array.isArray(value.availability.apply_modes)
    && value.availability.apply_modes.every(mode => mode === 'prospective' || mode === 'retrospective')
    && plainText(value.availability.message)
    && (value.availability.application_basis === undefined || (record(value.availability.application_basis)
      && typeof value.availability.application_basis.required === 'boolean' && list(value.availability.application_basis.options, basisOption)))
}

export function decodePolicyCatalog(value: unknown, expectedMonth?: string): PolicyCatalog {
  if (!record(value) || !text(value.rev) || !value.rev || !month(value.value_month)
      || (expectedMonth && value.value_month !== expectedMonth)
      || !nullableMonth(value.last_closed_month) || !nullableMonth(value.last_issued_month)
      || !nullableMonth(value.archived_through) || !nullableMonth(value.earliest_effective)
      || !list(value.keys, catalogItem) || !Array.isArray(value.amendments) || !Array.isArray(value.fixed_reporting_rules)
      || (value.change_treatments !== undefined && !list(value.change_treatments, treatment))
      || (value.note_formats !== undefined && (!record(value.note_formats) || !Object.values(value.note_formats).every(fields => list(fields, noteField))))
      || (value.policy_restatement !== undefined && (!record(value.policy_restatement)
        || value.policy_restatement.method !== 'POST' || value.policy_restatement.path !== '/api/corrections'
        || value.policy_restatement.operation_type !== 'policy_restatement' || !list(value.policy_restatement.available_months, month)
        || (value.policy_restatement.eligible_keys !== undefined && !list(value.policy_restatement.eligible_keys, text)))))
    throw new ApiError(0, '政策目录未读取完整，请重新读取。')
  const keys = value.keys.map(row => {
    const specification = editor(row.editor)
    return { ...row, editor: specification, editable: row.editable && specification !== null }
  })
  return { ...value, keys, change_treatments: value.change_treatments ?? [], note_formats: value.note_formats ?? {} } as PolicyCatalog
}

function sameProposalValue(left: unknown, right: unknown): boolean {
  return record(right) ? record(left) && Object.keys(left).length === Object.keys(right).length
    && Object.entries(right).every(([key, value]) => Object.hasOwn(left, key) && sameProposalValue(left[key], value)) : left === right
}

function matchingOffer(value: unknown, rev: string, proposal: PolicyProposal): boolean {
  if (!record(value) || value.method !== 'POST' || value.path !== '/api/corrections'
      || !record(value.operation) || value.operation.type !== 'policy_restatement' || value.operation.rev !== rev
      || !sameProposalValue(value.operation.amendment, proposal) || proposal.apply !== 'retrospective'
      || (value.operation.month !== undefined && value.operation.month !== proposal.effective_from)) return false
  return list(value.affected_months, month) && value.affected_months.length > 0
    && value.affected_months.every((item, index, all) => item >= proposal.effective_from && (index === 0 || item > all[index - 1]!))
}

export function decodePolicyPreview(value: unknown, proposal: PolicyProposal): PolicyProposalPreview {
  if (!record(value) || !text(value.rev) || !value.rev || value.effective_from !== proposal.effective_from || !text(value.digest) || !value.digest
      || !list(value.items, validDecisionItem) || !Array.isArray(value.periods) || !record(value.entries) || !record(value.deltas)
      || !Array.isArray(value.notes) || !Array.isArray(value.blocking)
      || !value.blocking.every(item => record(item) && text(item.code) && text(item.msg))
      || (value.disclosure_notes !== undefined && (!Array.isArray(value.disclosure_notes) || !value.disclosure_notes.every(row =>
        record(row) && month(row.month) && list(row.items, disclosureNote))))
      || !(value.restate === null || (record(value.restate) && typeof value.restate.ok === 'boolean'
        && Array.isArray(value.restate.months) && Array.isArray(value.restate.unavailable))))
    throw new ApiError(0, '试算结果未读取完整，请重新试算。')
  const offer = value.correction
  const hasOffer = offer !== undefined && offer !== null
  if (hasOffer && (!matchingOffer(offer, value.rev, proposal)
      || !value.blocking.length || value.blocking.some(item => item.code !== 'issued_policy_restatement')))
    throw new ApiError(0, '更正草稿与当前试算不一致，请重新试算。')
  if ((hasOffer || value.blocking.length === 0) && (value.items.length !== Object.keys(proposal.set).length
      || new Set(value.items.map(item => item.key)).size !== value.items.length
      || value.items.some(item => {
        if (!Object.hasOwn(proposal.set, item.key)) return true
        return !sameProposalValue(item.after, proposal.set[item.key])
      }))) throw new ApiError(0, '试算结果与当前草案不一致，请重新试算。')
  return { ...value, correction: offer ?? null, disclosure_notes: value.disclosure_notes ?? [] } as unknown as PolicyProposalPreview
}

export function decodePolicyReceipt(value: unknown): PolicyDecisionReceipt {
  if (!record(value) || !text(value.id) || !text(value.rev) || !record(value.amendment) || value.amendment.id !== value.id
      || !month(value.amendment.effective_from) || !Array.isArray(value.affected_months) || typeof value.restated !== 'boolean')
    throw new ApiError(0, '未能确认登记结果，请重新读取政策。')
  return value as unknown as PolicyDecisionReceipt
}
