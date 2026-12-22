import { bankCaption } from '../lib/accountDirectory'
import { useI18n } from "../i18n"
import type { EntryOption, FundingAccount, RegistryAccount } from '../api/types'
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from './ui/select'
import { Button } from './ui/button'

export const postableAccounts = (all: RegistryAccount[]) => all.filter(account => account.capabilities.can_book)

type AccountSelectSource = { accounts: RegistryAccount[]; fundingAccounts?: never }
  | { accounts?: never; fundingAccounts: FundingAccount[] }

export function AccountSelect({ accounts, fundingAccounts, value, onChange, placeholder, disabled,
                         clearable = false, selectedName, options, subAccount = '', subAccountName, onSubAccountChange, ...fieldProps }: AccountSelectSource & {
  value: string
  onChange: (id: string) => void
  placeholder: string

  disabled?: boolean
  clearable?: boolean

  selectedName?: string

  options?: EntryOption[]
  subAccount?: string
  subAccountName?: string
  onSubAccountChange?: (account: string) => void

  'aria-invalid'?: boolean
}) {
  const { t: uiText } = useI18n()
  const funding = fundingAccounts !== undefined
  const parents = funding ? fundingAccounts.map(a => ({ id: a.account_id, name: a.name, identity: bankCaption(a, uiText), currency: '', disabled: false }))
    : accounts.map(a => ({ id: a.id, name: a.name, identity: bankCaption(a, uiText, a.source?.tail), currency: a.currency, disabled: a.capabilities.can_book === false }))
  const currentParent = fundingAccounts?.find(account => account.account_id === value)
  const currentChild = currentParent?.sub_accounts.find(account => account.account === subAccount)
  const children = funding ? currentParent?.sub_accounts : options
  const showChoices = funding ? (children?.length ?? 0) > 1 : Boolean(children?.length)
  const historicalParent = funding && Boolean(value) && !currentParent
  const unknownParent = Boolean(value) && !parents.some(parent => parent.id === value)
  const historicalChild = funding && Boolean(subAccount) && !currentChild
  const items = [...(clearable ? [{ label: placeholder, value: '' }] : []), ...parents.map((a) => ({ label: [a.name, a.identity].filter(Boolean).join('　'), value: a.id }))]
  return (
    <><Select wrapLabels items={items} value={unknownParent ? null : value || null} disabled={disabled}
            onValueChange={(v) => onChange(typeof v === 'string' ? v : '')}>
      <SelectTrigger className="w-full" disabled={disabled} {...fieldProps}>
        <SelectValue placeholder={placeholder}>{unknownParent ? selectedName || (funding ? uiText("原资金账户不可选", "Original funding account unavailable") : uiText("原账户（名称未提供）", "Original account (name unavailable)")) : undefined}</SelectValue>
      </SelectTrigger>
      <SelectContent>
        {clearable && <SelectItem value="">{placeholder}</SelectItem>}
        {parents.map((a) => (
          <SelectItem key={a.id} value={a.id} disabled={a.disabled}>
            <span className="min-w-0 wrap-anywhere">{a.name}
              {a.identity && <span className="block text-min text-ink-3">{a.identity}</span>}
            </span>
            {a.currency && <span className="text-tiny text-ink-3">{a.currency}</span>}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
    {showChoices && children && onSubAccountChange ? <div className="mt-1.5">
      <span className="text-tiny text-ink-3">{uiText("选择出资余额", "Select funding balance")}</span>
      <AccountOptionPicker options={children} value={subAccount} onPick={onSubAccountChange} disabled={disabled}/>
    </div> : null}
    {subAccount && (!showChoices || historicalChild) && <span className={`mt-1.5 block text-tiny ${historicalChild ? 'text-warn' : 'text-ink-3'}`}>
      {historicalChild ? uiText("原出资余额：", "Original funding balance") : uiText("出资余额：", "Funding balance")}{currentChild?.name || subAccountName || uiText("名称未提供", "Name unavailable")}{historicalChild ? uiText("（当前不可选）", "(unavailable)") : ''}
    </span>}
    {historicalParent && <span className="mt-1.5 block text-tiny text-warn">{uiText("原账户不可选，可改选或稍后设置。", "Choose another account or set it later.")}</span>}
    {funding && !parents.length && !value && <span className="mt-1.5 block text-tiny text-ink-3">{uiText("暂无资金账户，可稍后设置。", "No funding accounts yet. Set one later.")}</span>}</>
  )
}

export function AccountOptionPicker({ options, value, onPick, disabled }: {
  options: EntryOption[]; value: string; onPick: (account: string) => void; disabled?: boolean
}) {
  return <div className="mt-1.5 flex flex-wrap gap-1.5">
    {options.map(option => <Button key={option.account} type="button" size="sm" disabled={disabled}
      aria-pressed={value === option.account} variant={value === option.account ? 'default' : 'outline'}
      onClick={() => onPick(option.account)}>{option.name}</Button>)}
  </div>
}
