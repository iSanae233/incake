import { useI18n } from "../i18n"
import { useRef } from 'react'
import type { AccountCreationSide } from '../api/types'
import { TransactionFormAction } from './TransactionForm'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from './ui/dropdown-menu'

export type AccountCreationChoice = AccountCreationSide | 'both'
const CATEGORY_LABELS = { inc: '新建收入类别', exp: '新建支出类别', both: '新建类别' }

export function AccountCreationAction({ category, counter, disabled, onCreate }: {
  category?: Exclude<AccountCreationChoice, 'counter'>
  counter?: boolean
  disabled?: boolean
  onCreate(choice: AccountCreationChoice, trigger: HTMLElement): void
}) {
  const { t: uiText } = useI18n()
  const trigger = useRef<HTMLButtonElement>(null)
  const pending = useRef<AccountCreationChoice | null>(null)
  const categoryLabel = category && CATEGORY_LABELS[category]
  const counterLabel = uiText('新建往来对象', 'New counterparty')

  if (category && counter) return (
    <DropdownMenu size="compact" onOpenChangeComplete={open => {
      if (open) return
      const choice = pending.current
      pending.current = null
      if (choice && trigger.current) onCreate(choice, trigger.current)
    }}>
      <DropdownMenuTrigger ref={trigger} aria-label={uiText("新建科目", "New account")}
        render={<TransactionFormAction type="button" disabled={disabled}>{uiText("＋ 新建", "+ New")}</TransactionFormAction>} />
      <DropdownMenuContent align="end" className="w-max">
        <DropdownMenuItem onClick={() => { pending.current = category }}>{categoryLabel}</DropdownMenuItem>
        <DropdownMenuItem onClick={() => { pending.current = 'counter' }}>{counterLabel}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )

  const choice = counter ? 'counter' : category
  if (!choice) return null
  return (
    <TransactionFormAction type="button" disabled={disabled} aria-label={counter ? counterLabel : categoryLabel}
      onClick={event => onCreate(choice, event.currentTarget)}>
      {uiText("＋ 新建", "+ New")}
    </TransactionFormAction>
  )
}
