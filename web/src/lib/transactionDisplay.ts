import type { TransactionDisplayFields } from '../api/types'

 
export function isSecurityTrade(fields: { transaction_kind?: string }) {
  return fields.transaction_kind === 'security_buy' || fields.transaction_kind === 'security_sell'
}

 
export function transactionTitle(fields: TransactionDisplayFields, legacy: string): string {
  return fields.display_title ?? legacy
}

 
export function firstSuggestedKeyword(fields: TransactionDisplayFields, legacy: string): string {
  return fields.suggested_keywords === undefined ? legacy : fields.suggested_keywords[0] ?? ''
}
