 
export interface PeriodEligibility {
  today: string
  as_of: string | null
  phase: 'future' | 'in_progress' | 'ended'
  earliest_close_on: string
  can_apply: boolean
  can_close: boolean
  reason: string | null
  early_issue: { archive: string; issued_at: string | null } | null
}
