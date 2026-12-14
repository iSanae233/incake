import { useI18n } from "../i18n"
import { TransactionFormGrid } from './TransactionForm'
 

import type { AccountGroup, ExternalPurposeDecision } from '../api/types'
import { AccountPicker } from './AccountPicker'
import { Field } from './Field'
import { Input } from './ui/input'

type ExternalPurposeField = 'account' | 'note'

export function ExternalPurposeFields({
  value, onChange, groups, disabled = false, fieldError,
}: {
  value: ExternalPurposeDecision | null
  onChange: (value: ExternalPurposeDecision) => void
  groups: AccountGroup[]
  disabled?: boolean
  fieldError?: (field: ExternalPurposeField) => string | null | undefined
}) {
  const { t: uiText } = useI18n()
  const expenseGroups = groups.filter((group) => group.side === 'exp')
  const accountError = fieldError?.('account')

  return (
    <TransactionFormGrid><p className="col-span-full m-0 text-min text-ink-3">{uiText("按消费用途记费用，不登记中转账户。", "Record the expense by purpose without adding an intermediary account.")}</p>
      <Field label={uiText("费用类别", "Expense category")} error={accountError ?? undefined}>
        <AccountPicker groups={expenseGroups} value={value?.account ?? ''} disabled={disabled}
                       onPick={(account) => onChange({
                         account, note: value?.note ?? '',
                       })} />

      </Field>

      <Field label={uiText("用途说明", "Payment purpose")} error={fieldError?.('note') ?? undefined}>
        <Input value={value?.note ?? ''} disabled={disabled}
               onChange={(event) => onChange({
                 account: value?.account ?? '', note: event.target.value,
               })} />
      </Field>
    </TransactionFormGrid>
  )
}
