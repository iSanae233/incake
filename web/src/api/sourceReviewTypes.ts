import type { SourceCandidate, SourceReviewManualRef } from './correctionTypes'

interface SourceCoverage {
  source_id: string; label: string; coverage_kind: 'declared' | 'observed' | 'unknown'
  from: string | null; to: string | null; observed_from: string | null; observed_to: string | null
  review_from: string; review_to: string; accounts: { account: string; name: string }[]
  revision: string; evidence: string[]
}
export interface LinkCandidate extends Omit<SourceCandidate, 'manual'> {
  manual: SourceReviewManualRef
  scope_revision: string; recommended: boolean; manual_label: string; imported_label: string
  differences: { field: string; label: string; before: string | null; after: string | null }[]
  blocked_reason: string | null; use_source_decision_allowed: boolean
}
export interface SourceReviewItem {
  review_id: string; revision: string; manual: SourceReviewManualRef; manual_summary: string
  required: boolean; status: 'unreviewed' | 'resolved' | 'stale' | 'unsupported'; scope_reason: string
  candidates: LinkCandidate[]; allowed_decisions: 'not_in_statement'[]
  can_search: boolean; search_reason: string | null
}
interface IdentityConflict {
  code: string; detail: string; source_name: string; blocking: boolean
  entries: { id: string | null; summary: string }[]; action: { label: string; href: string } | null
}
export interface SourceReview {
  revision: string; scope: { sources: SourceCoverage[]; revision: string }
  items: SourceReviewItem[]; identity_conflicts: IdentityConflict[]
  review_context: SourceReviewContext | null
}
export interface SourceReviewContext { token: string; correction_id: string; business_revision: string }
export interface SourceReviewQuery {
  manual_locator?: string; search?: string; include_nonexact?: boolean; months?: string[]
  correction_id?: string; draft_revision?: string
}
