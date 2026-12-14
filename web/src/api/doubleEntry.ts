export type LedgerSide = 'debit' | 'credit'
export type LedgerRole = 'funding' | 'counterparty' | 'expense' | 'income'

export interface LedgerAccountChoice {
  account: string
  name: string
  role: LedgerRole
  currencies: string[]
  normal_side: LedgerSide
  counter_label?: string
  retained_side?: LedgerSide
}

export interface EntrySettlement {
  currency: string
  basis: 'agreed' | 'historical'
  amount?: string
  equivalent?: string
  source?: string
}

export interface DoubleEntryInput {
  kind: 'double_entry'
  date: string
  debit: { account: string }
  credit: { account: string }
  amount: string
  currency: string
  payee?: string
  note?: string
  settlements?: EntrySettlement[]
  preview_token?: string
}

export interface DoubleEntryTarget {
  entry_id: string
  version: string
}

export interface DoubleEntryPreview {
  preview_token: string
  postings: {
    account: string
    name: string
    side: LedgerSide
    amount: string
    currency: string
    price_total?: { amount: string; currency: string } | null
  }[]
  balances: {
    account: string
    name: string
    currency: string
    before: string
    after: string
    normal_side: LedgerSide
    before_side: LedgerSide | 'zero'
    balance_side: LedgerSide | 'zero'
    settleable: boolean
  }[]
  cash_effects: { account: string; name: string; currency: string; amount: string }[]
  settlements: {
    currency: string
    amount: string
    equivalent: string
    basis: 'agreed' | 'historical'
    source: string
    observed_on?: string | null
    requested_on?: string | null
    rate: string
  }[]
}
