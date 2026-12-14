import type { RestateReport } from './types'

export type PolicyTier = 'immutable' | 'policy' | 'estimate' | 'technical'
export type PolicyApply = 'prospective' | 'retrospective'

export interface PolicyBasisOption {
  code: string
  label: string
  required_fields: string[]
}

export interface PolicyApplicationBasis {
  code: string
  reason: string
  confirmed: true
  standard_reference?: string
  earliest_practicable_from?: string
}

export interface PolicyChangeTreatment {
  code: string
  label: string
  application: string
  reference: string
  explanation: string
  disclosure_fields: { key: string; label: string }[]
}

export interface PolicyNoteField {
  key: string
  label: string
  type: string
}

export interface PolicyDisclosureNote {
  kind: string
  id?: string
  heading: string
  paragraphs: string[]
  fields?: Record<string, unknown>
}

export type PolicyEditorSpec =
  | { type: 'choice'; options: { value: string; label: string }[] }
  | { type: 'integer' | 'decimal'; min: number; max: number; unit: string }
  | { type: 'currency_amounts'; currencies: string[]; required_currency: string; min: number; integer_digits: number; fraction_digits: number }
  | { type: 'symbol'; nullable: boolean }

export interface PolicyCatalogItem {
  key: string
  label: string
  group: string
  effect: string | null
  effective_value: unknown
  configured: boolean
  tier: PolicyTier
  tier_cn: string
  basis: string
  treatment_code?: string
  mode: 'effective_month' | 'opening_basis' | 'initialization' | 'fixed' | 'professional'
  editable: boolean
  editor: PolicyEditorSpec | null
  availability: {
    code: string | null
    message: string | null
    apply_modes: PolicyApply[]
    effective_from?: string | null
    preview_only_through?: string
    restatement_through?: string
    restatement_condition?: string
    application_basis?: { required: boolean; options: PolicyBasisOption[] }
  }
}

export interface PolicyDecisionItem {
  key: string
  before: unknown
  after: unknown
  tier: PolicyTier
  standard: string
}

export interface PolicyCurrencyImpact {
  currency: string
  before: string
  after: string
}

interface PolicyImpact {
  monthly_before?: number | null
  monthly_after?: number | null
  monthly_by_currency?: PolicyCurrencyImpact[]
  last_period_before?: string | null
  last_period_after?: string | null
  total_changed?: boolean
}

export interface PolicyDecision {
  id: string
  effective_from: string
  recorded_at?: string | null
  decided_on?: string | null
  basis?: string | null
  apply?: PolicyApply | null
  reason?: string | null
  standard?: string | null
  change_treatment?: string
  application_basis?: PolicyApplicationBasis
  issued_restatement?: { correction_id: string; months: string[]; before_archives: Record<string, string> }
  summary: string
  items?: PolicyDecisionItem[]
  changes: { key: string; from: unknown; to: unknown; affected_accounts?: string[] }[]
  effect?: PolicyImpact & {
    entries_rewritten?: number
    restatement?: Pick<RestateReport, 'affected_months' | 'months' | 'cumulative'>
  }
}

export interface PolicyCatalog {
  rev: string
  value_month: string
  last_closed_month: string | null
  last_issued_month: string | null
  archived_through: string | null
  earliest_effective: string | null
  genesis: { month: string | null; summary: string } | null
  keys: PolicyCatalogItem[]
  fixed_reporting_rules: { id: string; label: string; description: string }[]
  amendments: PolicyDecision[]
  change_treatments: PolicyChangeTreatment[]
  note_formats: Record<string, PolicyNoteField[]>
  policy_restatement?: {
    method: 'POST'; path: '/api/corrections'; operation_type: 'policy_restatement'; available_months: string[]; eligible_keys?: string[]
  }
}

export type PolicyInputValue = string | number | null | Record<string, string>
export interface PolicyProposal {
  set: Record<string, PolicyInputValue>
  effective_from: string
  apply: PolicyApply
  reason: string
  decided_on?: string
  application_basis?: PolicyApplicationBasis
}

export interface PolicyRestatementOperation {
  type: 'policy_restatement'
  rev: string
  amendment: PolicyProposal
  month?: string
}

export interface PolicyCorrectionOffer {
  method: 'POST'
  path: '/api/corrections'
  operation: PolicyRestatementOperation
  affected_months: string[]
}

export interface PolicyProposalPreview {
  rev: string
  effective_from: string
  items: PolicyDecisionItem[]
  periods: { month: string; state: string; closed: boolean; effect: string }[]
  entries: {
    rewritten: number
    unchanged: number
    restated_closed?: number
    samples: { month: string; name: string; currency?: string; before: number | null; after: number | null; closed: boolean }[]
  }
  deltas: PolicyImpact
  blocking: { code: string; key?: string; field?: string; month?: string; months?: string[]; msg: string }[]
  restate: RestateReport | null
  correction: PolicyCorrectionOffer | null
  disclosure_notes: { month: string; items: PolicyDisclosureNote[] }[]
  notes: { key: string; text: string }[]
  digest: string
}

export interface PolicyDecisionReceipt {
  rev: string
  id: string
  amendment: PolicyDecision
  affected_months: string[]
  restated: boolean
}
