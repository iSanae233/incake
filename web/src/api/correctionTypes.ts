 
import type { CounterAccountDisplay, CreateEntryInput, UpdateEntryInput, RunMeta, EntryWriteResult, EntryKind, CloseArchive, Decision, FeedRow, QueueGroup, ManualPrepaidTerms, PrepaidPreview, NoteItem } from './types'
import type { VoucherRef } from './contracts/voucherReference'
import type { PolicyRestatementOperation } from './policyTypes'
import type { DoubleEntryInput, LedgerAccountChoice } from './doubleEntry'

export type CorrectionState = 'draft' | 'previewing' | 'ready' | 'executing' | 'completed' | 'failed' | 'recovery_required' | 'cancelled'
type CorrectionAction = 'edit' | 'preview' | 'execute' | 'cancel' | 'recover' | 'retry_retention'
export type ReasonCode = 'omitted' | 'wrong_category' | 'wrong_manual_value' | 'duplicate' | 'adjustment' | 'other' | 'material_prior_error'
export type CorrectionReason = { code: ReasonCode | null; text: string; confirmed: boolean; evidence?: string }
 
interface DraftManualRef {
  month: string; entry_id: string; source: 'manual'; stage: 'draft'; archive: null
  locator: string; content_revision: string; correction_id: string; operation_id: string
}
export type SourceReviewManualRef = VoucherRef | DraftManualRef
export const isDraftManualRef = (value: SourceReviewManualRef): value is DraftManualRef => value.stage === 'draft'
export type CorrectionError = { code: string; detail: string; phase?: string; field?: string; operation_id?: string
  confirmation_target?: { month: string; group_id: string }
  href?: string | null; source_id?: string | null; action?: string | null; issue_id?: string | null }
export interface VoucherSnapshot {
  transaction: { id: string | null; date: string; payee: string; narration: string; note: string | null; source: VoucherRef['source']; version: string }
  postings: { line: number; account: string; account_name: string; units: string; unit: string; debit: string | null; credit: string | null; cost?: string; price?: string }[]
}
export interface EntryEditValues {
  date: string; payee: string; note: string | null; kind?: EntryKind
  account_id?: string; sub_account?: string; amount?: string; currency?: string; category?: string
  prepaid?: ManualPrepaidTerms | null
  prepaid_preview?: PrepaidPreview | null
  to_account_id?: string; to_sub_account?: string; transfer_account_id?: string; transfer_sub_account?: string; add_rule?: string[]
}
 
interface VoucherEntryView extends EntryWriteResult {
  transaction_kind: FeedRow['transaction_kind']
  allowed_actions: FeedRow['allowed_actions']
  confirmation_target: FeedRow['confirmation_target']
  repayment_breakdown: FeedRow['repayment_breakdown']
}
export interface VoucherView extends VoucherSnapshot {
  voucher_ref: VoucherRef
  current_ref: VoucherRef | null
  as_issued: { month: string; archive: string; created_at: string | null } | null
  entry_view: VoucherEntryView | null
  business_edit: BusinessEdit | null
  source_edit: SourceEdit | null
  edit_values: EntryEditValues | DoubleEntryInput | null
  adjustment_value: AdjustmentVoucher | null
  current_changes: { field: string; label: string; before: unknown; after: unknown }[]
  capabilities: { actions: OperationType[]; editable_fields: string[]; save_mode: 'direct' | 'correction' | 'readonly'; blockers: { code: string; detail: string }[]; source_action?: { label: string; href: string } }
  correction_history: CorrectionSummary[]
  edit_form: VoucherEditForm
  annotation_history: { id: string; recorded_at: string; before: string; after: string }[]
}
 
interface VoucherEditForm {
  available: boolean; reason: string | null; version: string
  business_mode: 'manual' | 'decision' | 'adjustment' | 'none'
  business_fields: string[]
  note: { editable: boolean; value: string }
}
export type VoucherAdjustmentChanges = { note?: string } & (
  | { manual?: Omit<UpdateEntryInput, 'version' | 'note'>; decision?: never; adjustment?: never }
  | { manual?: never; decision: Decision; adjustment?: never }
  | { manual?: never; decision?: never; adjustment: AdjustmentVoucher }
)
export interface VoucherAdjustmentIntent {
  target: VoucherRef; version: string; changes: VoucherAdjustmentChanges
  correction_id?: string; draft_revision?: string
}
export interface VoucherAdjustmentInspection {
  outcome: 'noop' | 'metadata_only' | 'preview_required' | 'draft_only'; plan_token: string
  impact: { status: 'known' | 'requires_preview'; notice: string | null }
  next_action: 'none' | 'save' | 'preview'
}
export type VoucherAdjustmentSaved =
  | { outcome: 'unchanged' }
  | { outcome: 'saved'; voucher: VoucherView }
  | { outcome: 'draft'; correction_id: string; revision: string; next_action: 'preview' | 'none' }
export interface BusinessEdit {
  month: string; entry_id: string; queue_revision: string | null; decision: Decision | null
  group: QueueGroup | null; operation_type: 'queue_decisions'; available: boolean; reason: string | null
}
export interface AccountChoice extends CounterAccountDisplay {
  account: string; name: string; root: string; currencies: string[]; allowed: boolean; reason: string | null
}
export interface ManualOptions {
  kind: EntryKind; kinds: { value: EntryKind | 'double_entry'; label: string }[]
  ledger_accounts?: LedgerAccountChoice[]
  source_accounts: AccountChoice[]; target_accounts: AccountChoice[]
  categories: ({ account: string; name: string; cn_l1?: string; root?: string } & CounterAccountDisplay)[]
  can_create_counter_account?: boolean
  prepaid_accounts?: ManualOptions['categories']
  functional_currency?: string
  currencies: string[]; currency: string; required_fields: string[]
  validation_issues: { field: string; detail: string }[]
}
export interface SourceValues {
  date: string; amount: string; currency: string; account_id: string; sub_account: string | null
}
export interface SourceEdit {
  available: boolean; reason: string | null; source_ref: VoucherRef | null; source_revision: string | null; version: string
  original_values: SourceValues | null; effective_values: SourceValues | null
  direction: 'in' | 'out' | null; editable_fields: string[]; options: ManualOptions | null; decision: Decision | null
  correction_revision: string | null; reset_available: boolean; reset_reason: string | null
}
export interface AdjustmentVoucher {
  date: string
  narration: string
  related_original?: VoucherRef
  lines: { account: string; debit: string | null; credit: string | null; currency: string }[]
}
type Patch = Omit<UpdateEntryInput, 'version'>
type OperationBase = { operation_id?: string; related_original?: VoucherRef; summary?: string; display_changes?: { label: string; before: unknown; after: unknown }[] }
export type ReportingFact = { account: string; as_of: string; source: string } & (
  | { kind: 'liquidity'; classification: 'current' | 'noncurrent' }
  | { kind: 'maturity'; current_principal: string; currency: string }
)
export type CorrectionOperation = OperationBase & (
  | { type: 'manual_create'; entry: CreateEntryInput | DoubleEntryInput }
  | { type: 'manual_update'; target: VoucherRef; patch: Patch | DoubleEntryInput; version: string }
  | { type: 'bill_override'; target: VoucherRef; patch: Patch; version: string }
  | { type: 'voucher_update'; target: VoucherRef; edit_version: string; annotation_revision: string; changes: VoucherAdjustmentChanges }
  | { type: 'manual_void' | 'bill_undo' | 'adjustment_void'; target: VoucherRef; version: string }
  | { type: 'adjustment_create'; voucher: AdjustmentVoucher }
  | { type: 'adjustment_update'; target: VoucherRef; voucher: AdjustmentVoucher; version: string }
  | { type: 'source_link'; manual: SourceReviewManualRef; imported: VoucherRef; decision: 'same_transaction' | 'keep_both'; candidate_id: string; revision: string; scope_revision?: string; use_source_decision?: boolean; review_context?: string }
  | { type: 'source_link'; manual: SourceReviewManualRef; imported: null; decision: 'not_in_statement'; review_id: string; revision: string; scope_revision: string; review_context?: string }
  | { type: 'source_correct'; target: VoucherRef; version: string; source: VoucherRef; source_revision: string; patch: Partial<SourceValues>; decision?: Decision; reset?: false }
  | { type: 'source_correct'; target: VoucherRef; version: string; reset: true; correction_revision: string; source?: VoucherRef; source_revision?: string }
  | { type: 'queue_decisions'; month: string; queue_revision: string; decisions: Record<string, Decision | null> }
  | { type: 'queue_balances'; month: string; queue_revision: string; balances: Record<string, string | string[]>; snapshot_currency?: string }
  | ({ type: 'reporting_fact'; month: string; issue_id: string } & ReportingFact)
  | { type: 'market_review'; month: string }
  | PolicyRestatementOperation
)
export type OperationType = CorrectionOperation['type']
interface LegacyPending { month: string; changes: object[]; basis?: unknown; can_adopt: boolean; blockers: CorrectionError[] }
export interface SourceCandidate {
  candidate_id: string; revision: string; manual: VoucherRef; imported: VoucherRef
  manual_summary: string | SourceSummary; imported_summary: string | SourceSummary; evidence: string[]
  allowed_decisions: ('same_transaction' | 'keep_both')[]
}
 
export interface SourceSummary {
  date: string; payee: string; narration: string
  amounts: { account: string; currency: string; amount: string }[]
}
export interface CorrectionOptions {
  manual_options: ManualOptions | null
  revision: string
  reason_options: { code: ReasonCode; label: string; requires_text: boolean }[]
  operation_types: { type: OperationType; label: string; enabled: boolean; reason: string | null }[]
  accounts: AccountChoice[]
  limits: { max_operations: number; min_adjustment_lines: number; max_adjustment_lines: number; amount_integer_digits: number; amount_fraction_digits: number; single_currency_adjustment: boolean; currencies: string[] }
  capabilities: { manual_create_mode: 'direct' | 'correction'
    policy_restatement?: { type: 'policy_restatement'; eligibility_href: '/api/policy' }
    material_prior_error?: { reason_code: 'material_prior_error'; required_fields: string[]; eligibility: 'issued_financial_correction' }
  }
  manual_source_candidates: SourceCandidate[]
  legacy_pending: LegacyPending[]
}
export interface CorrectionSummary {
  id: string; revision: string; state: CorrectionState; created_at: string; updated_at: string
  months: string[]; summary: string; reason: CorrectionReason; allowed_actions: CorrectionAction[]
}
export interface Correction extends CorrectionSummary {
  operations: CorrectionOperation[]
  legacy_pending?: { months: string[]; changes: object[] }
  error: CorrectionError | null
}
export interface HistoryEvent {
  event_id: string; at: string; kind: string; detail: string; operation_id?: string
  before?: unknown; after?: unknown; months?: string[]; archives?: { month: string; archive: string }[]
}
type Metrics = Record<'assets' | 'liabilities' | 'equity' | 'net_profit' | 'cash', string | null>
interface AccountingEffect {
  reapply_months: string[]; reissue_months: string[]; notice: string | null
   
  financial_changed?: boolean
}
export interface CorrectionStatementRow {
  key: string; label: string; before: string | null; after: string | null; delta: string | null; unit: string
}
export interface CorrectionStatementComparison {
  kind: 'bs' | 'is' | 'cf' | 'sce'; title: string; rows: CorrectionStatementRow[]
}
export interface MaterialPriorErrorOpening {
  month: string; as_of: string; available: boolean; reason?: string; rows: CorrectionStatementRow[]
}
export interface CandidateNotes {
  month: string; before_archive: string; after_archive: string; items: NoteItem[]
}
interface PortfolioCostComparison {
  account: string; name: string; symbol: string; quantity: string; currency: string
  method_before: string; method_after: string; before: string; after: string; delta: string
}
interface CapitalizationEvidence {
  asset_id: string; name: string; date: string; source_month: string; source_item: string
  original_amount: string; original_currency: string; cost: string; cost_currency: string
  before_threshold: string; after_threshold: string
}
interface CapitalizationReview {
  currency: string; before: string; after: string
  opening: CapitalizationEvidence[]; purchases: CapitalizationEvidence[]
}
interface PolicyDecisionPreviewEvent {
  operation_id: string; type: 'policy_restatement'; month: string
  decision: { id: string; effective_from: string; reason: string; set: Record<string, unknown> }
  before?: never; after?: never
}
type CorrectionPreviewEvent = { operation_id: string; type?: undefined; before: VoucherSnapshot | null; after: VoucherSnapshot | null } | PolicyDecisionPreviewEvent
export interface CorrectionPreview {
  preview_id: string; correction_id: string; draft_revision: string; preview_token: string
  basis: { root_revision: string; code_revision: string; runtime_revision: string; valuation_day: string }
  affected_months: string[]; closed_months: string[]; current_as_of: string
  accounting_effect: AccountingEffect
  operations: CorrectionPreviewEvent[]
  months: { month: string; closed: boolean; checks: { code: string; label: string; status: 'passed' | 'blocked'; detail: string }[]; before_archive: string | null; required_stages: ('apply' | 'close')[]; before: Metrics; after: Metrics; diff: Metrics; changed: boolean; unit: string
    statements: CorrectionStatementComparison[]
    after_archive?: string
    statements_unchanged?: boolean
    portfolio_cost_status?: 'comparable' | 'no_applicable_positions'
    portfolio_costs?: PortfolioCostComparison[]
    capitalization_review?: CapitalizationReview }[]
  policy_restatement?: { decision_id: string; scope: 'portfolio_costs' | 'capitalization_threshold'; statements_unchanged: true; notes: CandidateNotes[] }
  material_prior_error?: { decision_id: string; disclosure_month: string; notes: CandidateNotes[] }
  current_balance_effects: { account: string; name: string; currency: string; before: string | null; after: string | null; delta: string | null }[]
  blockers: { code: string; detail: string; operation_id?: string; month?: string; field?: string }[]
  warnings: (string | { code: string; detail: string })[]
  checks: { code: string; label: string; status: 'passed' | 'blocked'; detail: string }[]
  retention: { policy: { keep_recent: number }; complete: boolean
    keep: { month: string; archive: string; watermark: unknown; reason: 'current' | 'recent' | 'pinned' | 'dependency_blocked' }[]
    reclaim: { month: string; archive: string; watermark: unknown }[]
    dependency_actions: { kind: 'comparison' | 'refund_reference'; owner: { month: string; archive: string }; source: { month: string; archive: string }; status: 'ready' | 'blocked'; detail: string }[] }
  can_execute: boolean
  no_changes?: boolean
}
export interface CorrectionExecution {
   
  execution_id: string; run_id: string | null; state: string; phase: string; committed: boolean
  started_at: string; finished_at: string | null
  result: { months: string[]; archives: { month: string; archive: string }[]; retention_pending: boolean; retention: object } | null
  accounting_effect?: AccountingEffect
  error: { code: string; detail: string } | null
}
export interface CorrectionDetail {
  correction: Correction; preview: CorrectionPreview | null; execution: CorrectionExecution | null
  history: HistoryEvent[]; allowed_actions: CorrectionAction[]
}
export type CorrectionStarted = { correction_id: string; state: CorrectionState; execution_id?: string; run?: RunMeta | null; preview?: CorrectionPreview; execution?: CorrectionExecution }
export type CorrectionSave = { reason: CorrectionReason; operations: CorrectionOperation[] }
export const emptyReason = (): CorrectionReason => ({ code: null, text: '', confirmed: false })
export interface RetentionStatus {
  keep_recent: number; months: unknown[]
  pending: { month: string; revision: string; code: string; detail: string; can_retry: boolean }[]
  warnings: string[]
}
interface ManagedArchive extends CloseArchive {
  pinned: boolean; current: boolean; reclaimed: boolean; reclaimed_at: string | null
  retention_reason: 'current' | 'recent' | 'pinned' | 'dependency_blocked' | 'reclaimed'
  allowed_actions: ('view' | 'pin' | 'unpin' | 'view_history')[]
}
export interface VersionCatalog { archives: ManagedArchive[]; revision: string; retention: RetentionStatus }
