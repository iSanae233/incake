import type {SelectedAsset,CatalogChannel,CredField,FundingAccount} from '../../api/types'
const READONLY_KEYS = new Set([
  'display_name', 'name', 'kind', 'accounts', 'secrets',
])

export const payloadOf = (a: SelectedAsset): Record<string, unknown> =>
  Object.fromEntries(Object.entries(a).filter(
    ([k, v]) => !READONLY_KEYS.has(k) && v !== null && v !== undefined))

export const instanceNeeds = (c: CatalogChannel): CredField[] =>
  (c.needs ?? []).filter(field => field.key !== 'funding_sub_account')

export function validFunding(candidates: FundingAccount[] | undefined, parent: string, child: string) {
  if (!parent) return !child
  const selected = candidates?.find(account => account.account_id === parent)
  return Boolean(selected && (child ? selected.sub_accounts.some(account => account.account === child) : selected.sub_accounts.length === 1))
}

 
export const fieldLabel = (n: CredField): string =>
  n.optional ? `${n.label}（选填）` : n.label
