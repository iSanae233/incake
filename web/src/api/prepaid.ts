import type { CreateEntryInput, ManualPrepaidTerms, PrepaidPreview } from './types'
import type { DurablePreviewProjection } from './queue'
import { requestJson } from './transport'

export interface PrepaidPlan extends PrepaidPreview {
  payment_month: string
  payment_expense: string
  payment_remaining: string
  periods: { month: string; expense: string; remaining: string }[]
}

export type PrepaidSource =
  | { kind: 'bill'; month: string; entryId: string; revision: string; projection?: DurablePreviewProjection }
  | Pick<CreateEntryInput, 'date' | 'account_id' | 'sub_account' | 'amount' | 'currency'> & { kind: 'expense' }

export async function previewPrepaid({ source, terms }: { source: PrepaidSource; terms: ManualPrepaidTerms }) {
  const path = source.kind === 'bill'
    ? `/api/queue/${encodeURIComponent(source.month)}/prepaid-preview` +
      (source.projection ? '?' + new URLSearchParams({ ...source.projection }) : '')
    : '/api/entries/prepaid-preview'
  const body = source.kind === 'bill'
    ? { entry_id: source.entryId, decision: terms, revision: source.revision }
    : { ...source, prepaid: terms }
  const result = await requestJson<PrepaidPlan>(path, { method: 'POST', body: JSON.stringify(body) })
  if (!result || result.start_month !== terms.start_month || !Array.isArray(result.periods) ||
      result.periods.length !== terms.months || result.periods.at(-1)?.month !== result.end_month ||
      ![result.cost, result.currency, result.first_amount, result.last_amount, result.payment_month,
        result.payment_expense, result.payment_remaining].every(item => typeof item === 'string' && item) ||
      !result.periods.every(row => row && typeof row.month === 'string' && typeof row.expense === 'string' &&
        typeof row.remaining === 'string')) throw new Error('Incomplete prepayment preview')
  return result
}
