import { ApiError } from './errors'
import { writeJson } from './transport'

export type ManagedProduct = 'deposit' | 'credit_card'
export type FormatChoice = Pick<import('./statementFormats').StatementFormat, 'provider' | 'revision' | 'mapping_sha256'>
export type ManagedInstitution = Pick<import('./statementFormats').StatementFormat,
  'provider' | 'revision' | 'mapping_sha256' | 'institution_id' | 'name' | 'name_en' | 'export_name' | 'export_name_en' | 'region' | 'aliases' | 'product'>
export interface ManagedAccountDraft {
  statement_format?: FormatChoice | null
  draft_id: string
  product: ManagedProduct
  name: string
  currency: string
  start_date: string
  opened_on?: string | null
  opening_balance?: string | null
}
export type ManagedAccount = Omit<ManagedAccountDraft, 'draft_id'> & { pending_format?: FormatChoice; currencies?: string[]; opening_balances?: Record<string,string|null>; account_id: string; closed_date?: string | null; can_set_opening?: boolean }
export interface ManagedAccountOptions {
  rev: string
  institutions?: ManagedInstitution[]
  products: ManagedProduct[]
  currencies: string[]
  accounts: ManagedAccount[]
}
export type AccountRegistration = Omit<ManagedAccountDraft, 'draft_id'> & {
  note?: string
  rev: string
  request_id: string
}

export type OpeningRegistration = Pick<AccountRegistration, 'rev' | 'request_id' | 'currency'> & {
  account_id: string
  opening_balance: string
}

export async function registerAccount(request: AccountRegistration | OpeningRegistration) {
  const opening = 'account_id' in request
  const record = await writeJson<ManagedAccount>(opening ? '/api/setup/managed-accounts/opening' : '/api/setup/managed-accounts',
    { method: opening ? 'PUT' : 'POST', body: JSON.stringify(request) }, 'all')
  const wanted = opening ? undefined : request.statement_format
  const pending = record?.pending_format
  const balanceMatches = opening && record?.opening_balances
    ? record.currencies?.includes(request.currency) && record.opening_balances[request.currency] === request.opening_balance
    : record?.currency === request.currency && record.opening_balance === (request.opening_balance ?? null)
  const formatMismatch = !opening && (wanted
    ? wanted.provider !== pending?.provider || wanted.revision !== pending.revision || wanted.mapping_sha256 !== pending.mapping_sha256
    : pending != null)
  if (formatMismatch || !record || typeof record.account_id !== 'string' || !record.account_id.trim()
    || !balanceMatches
    || (opening
      ? record.account_id !== request.account_id
      : record.product !== request.product || record.start_date !== request.start_date)) {
    throw new ApiError(502, '登记结果未确认，请核对账户。')
  }
  return record
}
