import { useI18n } from "../../i18n"
import type { AccountGroup, QueueActions, Vocab } from '../../api/types'
import { AccountCreationAction, type AccountCreationChoice } from '../AccountCreationAction'
import { AccountPicker, groupCounterAccounts } from '../AccountPicker'
import { Field } from '../Field'

 
export function CategoryBranch({ actions, vocab, accounts, value, currentLabel, disabled, error, onSearchChange, onPick, onCreate }: {
  actions: Pick<QueueActions, 'can_create_category' | 'category_sides' | 'can_create_counter_account' | 'counter_accounts'>
  vocab: Vocab | null
  accounts: AccountGroup[]
  value: string
  currentLabel?: string
  disabled: boolean
  error?: string
  onSearchChange: (query: string) => void
  onPick: (account: string) => void
  onCreate: (side: AccountCreationChoice, trigger: HTMLElement) => void
}) {
  const { t: uiText } = useI18n()
  const counters = groupCounterAccounts(actions.counter_accounts ?? [])
  const groups = [...accounts, ...counters]
  const selectedCounterDetail = counters.flatMap(group => group.rows).find(row => row.account === value)?.detail
  const category = vocab && actions.can_create_category && actions.category_sides.length > 0
    ? actions.category_sides.length === 1 ? actions.category_sides[0] : 'both'
    : undefined
  const action = category || actions.can_create_counter_account
    ? <AccountCreationAction category={category} counter={actions.can_create_counter_account}
        disabled={disabled} onCreate={onCreate} />
    : null

  return (
    <Field label={counters.some(group => group.rows.some(row => row.account === value))
      ? uiText("往来对象", "Counterparty") : uiText("科目", "Account")} error={error} hint={selectedCounterDetail} action={action}>
      <AccountPicker groups={groups} value={value} currentLabel={currentLabel} disabled={disabled} onSearchChange={onSearchChange}
        placeholder={counters.length || actions.can_create_counter_account ? uiText("搜科目名或往来人名", "Search by account or person") : undefined}
        onPick={onPick} />
    </Field>
  )
}
