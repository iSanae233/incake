import type { Recon, Summary, Transactions } from './types'

export interface DailyPeriod {
  mode: 'default' | 'dates' | 'all'; from: string | null; to: string | null; days: number
  label: string; today: string; empty: boolean; has_activity: boolean
  data_bounds: { first: string | null; last: string | null }
}
export type DailyQuery = { date_from?: string; date_to?: string; period?: 'all'
  basis?: 'actual_cash'
  include_transactions?: 1; kind?: string; account?: string; account_id?: string; q?: string; page?: number; size?: number }
export interface DailyView {
  schema_version: 1; currency: string; period: DailyPeriod
  source: { kind: 'current_ledger'; revision: string }
  stock: { as_of: string | null; status: 'available' | 'unavailable'; assets: number | null
    liabilities: number | null; net: number | null; change: number | null; debt: number | null; check: number | null
    pools: Summary['pools'] | null; expo: Summary['expo'] | null; holdings: Summary['holdings'] | null; registers: Summary['registers'] | null
    valuation: { status: 'available' | 'unavailable'; reason_code: string | null; missing_symbols: string[] } }
  flow: { basis?: 'actual_cash'; actual_cash_complete?: boolean
    reconciliation?: { unresolved_transactions: number }
    income: number; expense: number; surplus: number; saving: number | null; daily: number | null
    profit: number; fv: number; fx: number; remeasure: number; spend_cats: Summary['spend_cats']
    income_cats: Summary['income_cats']; sankey: Summary['sankey'] | null }
  comparison: { status: 'available' | 'unavailable' | 'not_applicable'; from: string | null; to: string | null
    reason_code: string | null; metrics: Record<'income' | 'expense' | 'surplus' | 'profit',
      { previous: number | null; delta: number | null; pct: number | null }> }
  trend: Summary['hero']['trend'] | null
  diagnostics: { bal_errs: number; checked_through: string | null
    nonnegative: { checked_through: string; scope: 'through'; neg: number; neg_blocking: number; neg_derived: number; neg_details: NonNullable<Recon['neg_details']>; explained_opening?: Recon['explained_opening'] } | null }
  transactions?: Transactions
}
