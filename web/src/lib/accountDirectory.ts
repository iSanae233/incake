import type { RegistryAccount } from '../api/types'

export function isDirectoryProduct(account: RegistryAccount) {
  return account.status !== 'deleted' && account.directory?.kind === 'product'
}

export function isManageableSubject(account: RegistryAccount) {
  return account.directory?.kind === 'counterparty' || account.directory?.kind === 'category'
}
