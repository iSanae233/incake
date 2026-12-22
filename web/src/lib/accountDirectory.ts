import type { BankIdentity, RegistryAccount } from '../api/types'
import type { Translate } from '../i18n'

// The title can be a nickname, the original label in either language, or both.
export function bankCaption(account: { name: string; bank?: BankIdentity }, t: Translate, fallbackTail?: string | null) {
  const { bank, name } = account
  if (!bank && !fallbackTail) return ''
  const normalize = (value: string) => value.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
  const title = normalize(name)
  const showBank = bank && ![bank.name, bank.name_en].some(value => value && title.includes(normalize(value)))
  const tail = bank?.tail || fallbackTail
  const hasTail = tail && name.normalize('NFKC').toLowerCase().split(/[^a-z0-9]+/).includes(tail.toLowerCase())
  return [
    showBank ? t(bank.name, bank.name_en || bank.name) : '',
    tail && !hasTail ? t('尾号', 'Ending in') + ' ' + tail : '',
  ].filter(Boolean).join('　')
}

export function isDirectoryProduct(account: RegistryAccount) {
  return account.status !== 'deleted' && account.directory?.kind === 'product'
}

export function isManageableSubject(account: RegistryAccount) {
  return account.directory?.kind === 'counterparty' || account.directory?.kind === 'category'
}
