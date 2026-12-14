import type { DailyPeriod } from '../api/dailyTypes'
import { FEED_KIND_CN, SOURCE_CN, TRANSACTION_KIND_CN } from '../api/labels'
import type { Translate } from '../i18n'

const feedKindEn: Record<string, string> = { exp: 'Expense', inc: 'Income', mut: 'Internal transfer', fin: 'Investment or repayment' }
const sourceEn: Record<string, string> = { manual: 'Manual entry', bill: 'Imported statement', other: 'Month-end or historical entry' }
const transactionKindEn: Record<string, string> = {
  security_buy: 'Securities purchase', security_sell: 'Securities sale', repayment: 'Repayment', refund: 'Refund',
  borrowing: 'Borrowing or settlement', external_purpose: 'Recorded by purpose', legacy_liability_transfer: 'Historical liability transfer',
}
const manualKindEn: Record<string, string> = {
  expense: 'Expense', income: 'Income', transfer: 'Internal transfer', double_entry: 'Counterparty',
}

export function cashPeriodLabel(period: DailyPeriod, t: Translate) {
  return t(period.label, period.from && period.to ? `${period.from} to ${period.to}` : 'No booked activity')
}

export const feedKindLabel = (kind: string, t: Translate) =>
  t(FEED_KIND_CN[kind] ?? '资金记录', feedKindEn[kind] ?? 'Cash movement')
export const sourceLabel = (source: string, t: Translate) =>
  t(SOURCE_CN[source] ?? '其他记录', sourceEn[source] ?? 'Other entry')
export const transactionKindLabel = (kind: string, t: Translate) =>
  t(TRANSACTION_KIND_CN[kind] ?? kind, transactionKindEn[kind] ?? kind)
export const manualKindLabel = (value: string, label: string, t: Translate) =>
  t(label, manualKindEn[value] ?? label)

const accountRoots: Record<string, string> = {
  Assets: 'Assets', Liabilities: 'Liabilities', Equity: 'Equity', Income: 'Income', Expenses: 'Expenses',
}
export const accountRootLabel = (root: string, label: string, t: Translate) => t(label, accountRoots[root] ?? label)
