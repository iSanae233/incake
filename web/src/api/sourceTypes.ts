type SourceRecovery = string | null
type SourceStage = 'review' | 'apply' | 'close'

export interface SourceCompleteness {
  manual_only?: boolean
  can_review: boolean
  can_apply: boolean
  can_close: boolean
  blockers: { code: string; source_id: string | null; detail: string; stages: SourceStage[] }[]
  advisories?: { code: string; source_id: string; detail: string }[]
}

export interface N26StatementSummary {
  opening_date: string
  closing_date: string
  iban_tail: string
  currency: string
  transaction_count: number
  incoming: string | null
  outgoing: string | null
}

export interface StatementInterval { start: string; end: string }
export type StatementProduct = 'credit_card' | 'deposit'

export interface CommunityFormat {
  id: string
  local_mapping?: boolean
  format_id?: string
  name: string
  name_en?: string
  mapping_revision?: number
  mapping_sha256?: string
  product?: StatementProduct
  identity_required?: boolean
  currency_required?: boolean
  accounts: {
    account_id: string
    product?: StatementProduct
    name: string
    bound: boolean
    currencies: string[]
    currency?: string
  }[]
}

export interface StatementSummary {
  binding_digest?: string
  product?: StatementProduct
  inflow?: string
  outflow?: string
  format_id: string
  mapping_revision?: number
  mapping_sha256?: string
  file_sha256?: string
  reader_version?: number
  schema_version?: string
  currency: string | null
  currency_totals?: (import('./firstStatement').FirstTotal & { closing?: string | null })[]
  transaction_count: number
  outside_month_count?: number
  declared: (StatementInterval & { opening: string | null; closing: string | null })[]
  observed: StatementInterval | null
  gaps: StatementInterval[]
  complete: boolean
  opening: string | null
  closing: string | null
}

export interface StatementPreview {
  currency_mode?: 'single' | 'multi'
  currencies?: string[]
  entries?: import('./firstStatement').StatementLine[]
  identity_hint?: string | null
  replace_version?: string
  account_name?: string
  account_id?: string | null
  product?: StatementProduct
  identity_required?: boolean
  currency_required?: boolean
  can_save?: boolean
  detail?: string
  preview_rows?: { row: number; booking_date: string; account_delta: string }[]
  previous_statement_summary?: StatementSummary | null
  statement_summary: StatementSummary
  preview_token?: string
}

export interface ExtractionSource {
  id: string
  channel_id: string
  account_id: string | null
  label: string
  kind: 'file' | 'online' | 'supplement'
  files: string[]
  selectable: boolean
  disabled_reason: string | null
  required_for_close: boolean
  status: 'missing' | 'ready' | 'current' | 'stale'
  last_success: {
    n26_statement_summary?: N26StatementSummary
    statement_summary?: StatementSummary | null
    coverage: { from: string | null; to: string | null; kind: 'declared' | 'observed' | 'unknown' }
    published: boolean
    historical_declaration?: { from: string | null; to: string | null; recorded_at: string | null }
  } | null
  last_attempt: { outcome: 'success' | 'failed'; code: string | null; detail: string | null } | null
  recovery_action: SourceRecovery
}

export interface SourceDirectory {
  month: string
  revision: string
  default_source_ids: string[]
  sources: ExtractionSource[]
  completeness: SourceCompleteness
}

export interface ExtractionScope { source_ids: string[]; revision: string }

interface ExtractionResult {
  source_id: string
  label: string
  outcome: 'success' | 'failed' | 'not_selected'
  retained_previous: boolean
  published: boolean
  code: string | null
  detail: string | null
  recovery_action: SourceRecovery
}

export interface ExtractionOutcome {
  extract_outcome?: 'complete' | 'partial' | 'failed' | 'blocked' | null
  source_results?: ExtractionResult[]
}
