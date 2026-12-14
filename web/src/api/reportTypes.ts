 
import type { JournalLine, Statements, StatementsRange } from './types'
interface ReportIssue { code: string; message: string; accounts?: string[]; currencies?: string[]; severity?: 'info' | 'warning' | 'error' }
export interface ReportCompleteness { complete: boolean; issues: ReportIssue[] }
export interface ReportColumn {
  key: string; month: string; label: string; as_of: string | null
  source: 'current' | 'as_issued' | 'unavailable'; archive: string | null
}
export interface ReportDrilldown { root?: string; group?: string; accounts?: string[] }
export interface DrillCapability {
  enabled: boolean; kind: 'balance' | 'flow'; row_id: string; column: string
  table: 'bs' | 'is' | 'equity'; revision: string; title: string; reason_code?: string
}
export interface ReportViewRow {
  id: string; parent_id: string | null; label: string
  role: 'section' | 'total' | 'subtotal' | 'detail' | 'check'
  cells: Record<string, number | null>; cumulative: number | null
  drilldown: null
  drilldowns: Record<string, DrillCapability | null>
  review_issues?: Record<string, string[]>
  cumulative_drilldown: DrillCapability | null
}
export interface ReportRateRow {
  id: string; currency: string; quote_currency: string
  period: string; period_label: string; as_of: string; rate: string | null
  quote_date: string | null; source: string | null; status: 'ok' | 'missing'
  legs: { from: string; to: string; rate: string; date: string | null; source: string | null }[]
}
export interface ReportView {
  schema_version: 1; mode: 'month' | 'range'; currency: string
  month: string | null; from: string | null; to: string | null
  legacy: Statements | StatementsRange; columns: ReportColumn[]
  bs_rows: ReportViewRow[]; is_rows: ReportViewRow[]; cf_rows: ReportViewRow[]; equity_rows: ReportViewRow[]
  rates: ReportRateRow[]; completeness: ReportCompleteness
  monthly_rates: ReportRateRow[]
}
interface BalanceMovement {
  opening: number | null; debit: number | null; credit: number | null
  closing: number | null; bridge: number | null
}
interface BalanceDebitCredit {
  opening_debit: number | null; opening_credit: number | null
  debit: number | null; credit: number | null
  closing_debit: number | null; closing_credit: number | null
  bridge: number | null
}
export interface BalanceNode {
  id: string; parent_id: string | null; depth: number; label: string
  kind: 'category' | 'l1' | 'l2' | 'l3' | 'attr' | 'currency' | 'unallocated'
  root: string; account: string | null; currency: string | null
  native: BalanceMovement | null; cny: BalanceMovement; complete: boolean
  display: { cny: BalanceDebitCredit; native: BalanceDebitCredit | null }
  accounts: string[]; closed: boolean; issues: ReportIssue[]
}
export interface AccountBalancesView {
  schema_version: 1; start: string; end: string; as_of: string
  source: 'current' | 'as_issued'; archive: string | null; source_label: string
  currency: string; currency_options: string[]; rows: BalanceNode[]
  completeness: ReportCompleteness
  journal?: { months: { m: string; rows: JournalLine[] }[] }
}
export type ReportQuery = { month?: string; asof?: string; from?: string; to?: string }
export type ReportReadQuery = ReportQuery & { locale?: 'en' }
export type ReportDrillQuery = ReportReadQuery & Pick<DrillCapability, 'table' | 'row_id' | 'column' | 'revision'>
interface DrillNode {
  id: string; parent_id: string | null; depth: number; label: string
  kind: 'scope' | 'category' | 'l1' | 'l2' | 'l3' | 'attr' | 'currency' | 'component' | 'rounding'
  account: string | null; component_kind?: 'fiat' | 'cost' | 'fair_value'; symbol?: string
  value_cny: number | null; native?: { currency: string; amount: string } | null
  movement_cny?: BalanceMovement | null
}
export interface ReportDrill {
  schema_version: 1
  origin: { table: DrillCapability['table']; row_id: string; title: string; column: string; period_label: string
    as_of: string; source: 'current' | 'as_issued'; archive: string | null; revision: string }
  measure: 'closing_balance' | 'period_flow'; currency: 'CNY'
  reconcile: { expected: number; actual: number; rounding: number; difference: number; complete: boolean }
  rows: DrillNode[]; journal?: { months: { m: string; rows: JournalLine[] }[] }
  completeness: ReportCompleteness
}
