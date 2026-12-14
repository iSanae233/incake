import { useI18n } from "../i18n"
import { TransactionFormGrid, TransactionFormAction } from './TransactionForm'
 

import type { CardRepaymentCandidate, QueueActions, RepaymentDecision } from '../api/types'
import { formatSourceAmount } from '../lib/presentation/amount'
import { FilterSelect } from './layout/FilterSelect'
import { Amount } from './Amount'
import { Field } from './Field'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

type RepaymentMode = RepaymentDecision['mode']
type RepaymentField = 'liability_account' | 'interest_account' | 'principal' | 'interest' | 'card_entry_id'

function withoutCardReceipt({ card_entry_id: _prior, ...repayment }: RepaymentDecision): RepaymentDecision {
  return repayment
}

export function RepaymentFields({
  value, onChange, actions, disabled = false, fieldError, onAddInterest, candidates,
}: {
  value: RepaymentDecision | null
  onChange: (value: RepaymentDecision) => void
  actions: QueueActions
  candidates?: CardRepaymentCandidate[]
  disabled?: boolean
  fieldError?: (field: RepaymentField) => string | null | undefined
  onAddInterest: () => void
}) {
  const { t: uiText } = useI18n()
  const receipts = candidates?.filter(row => row.account === value?.liability_account) ?? []
  const selectMode = (mode: RepaymentMode) => {
    if (value?.mode === mode) return
    const liability_account = value?.liability_account ?? ''
    if (mode === 'principal') {
      onChange({ mode, liability_account })
      return
    }

    const interest_account = value && 'interest_account' in value
      ? value.interest_account : ''
    if (mode === 'interest') {
      onChange({ mode, liability_account, interest_account })
      return
    }

    onChange({
      mode,
      liability_account,
      principal: value?.mode === 'mixed' ? value.principal : '',
      interest: value?.mode === 'mixed' ? value.interest : '',
      interest_account,
    })
  }

  const setLiability = (account: string) => {
    if (!value || value.liability_account === account) return
    onChange({ ...withoutCardReceipt(value), liability_account: account })
  }
  const setInterestAccount = (account: string) => {
    if (!value || value.mode === 'principal') return
    onChange({ ...value, interest_account: account })
  }

  return (
    <TransactionFormGrid>
      {(actions.amount !== null || actions.currency !== null) && (
        <p className="col-span-full m-0 text-tiny text-ink-3">
          {uiText("原始支出：", "Original expense: ")}<Amount raw={actions.amount} ccy={actions.currency ?? undefined} tone="none" align="none" weight="normal" />
        </p>
      )}

      <div className="col-span-full grid grid-cols-2 gap-2 @min-[28rem]/transaction:grid-cols-3" aria-label={uiText("还款方式", "Repayment method")}>
        {([
          ['principal', '还本金'],
          ['interest', '付利息'],
          ['mixed', '本息合并'],
        ] as const).map(([mode, label]) => (
          <Button key={mode} type="button" size="compact" className="w-full"
                  variant={value?.mode === mode ? 'default' : 'outline'}
                  aria-pressed={value?.mode === mode} disabled={disabled}
                  onClick={() => selectMode(mode)}>
            {label}
          </Button>
        ))}
      </div>

      {value && (
        <>
          <Select items={actions.repayment_accounts.map((candidate) => ({
            value: candidate.account, label: candidate.name,
          }))}
                  value={value.liability_account || null}
                  onValueChange={(next) => setLiability(typeof next === 'string' ? next : '')}
                  disabled={disabled}>
            <Field label={uiText("偿还哪个负债", "Liability to repay")} error={fieldError?.('liability_account') ?? undefined}>
              <SelectTrigger className="w-full">
                <SelectValue placeholder={uiText("选择负债账户", "Select a liability account")} />
              </SelectTrigger>
            </Field>
            <SelectContent>
              {actions.repayment_accounts.map((candidate) => (
                <SelectItem key={candidate.account} value={candidate.account}
                            title={candidate.account}>
                  {candidate.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {value.mode !== 'principal' && (
            <>
              <Select items={actions.interest_accounts.map((candidate) => ({
                value: candidate.account, label: candidate.name,
              }))}
                      value={value.interest_account || null}
                      onValueChange={(next) => setInterestAccount(typeof next === 'string' ? next : '')}
                      disabled={disabled}>
                <Field label={uiText("利息记入类别", "Interest category")} error={fieldError?.('interest_account') ?? undefined}
                  action={<TransactionFormAction type="button" disabled={disabled} aria-label={uiText("新建利息类别", "New interest category")} onClick={onAddInterest}>{uiText("＋ 新建", "+ New")}</TransactionFormAction>}>
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder={uiText("选择利息类别", "Choose an interest category")} />
                  </SelectTrigger>
                </Field>
                <SelectContent>
                  {actions.interest_accounts.map((candidate) => (
                    <SelectItem key={candidate.account} value={candidate.account}
                                title={candidate.account}>
                      {candidate.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

            </>
          )}
          {value.mode === 'mixed' && (
            <TransactionFormGrid className="col-span-full">
              <Field label={uiText("本金金额", "Principal")} error={fieldError?.('principal') ?? undefined}>
                <Input type="text" inputMode="decimal" value={value.principal}
                       disabled={disabled}
                       onChange={(event) => onChange({ ...value, principal: event.target.value, card_entry_id: undefined })} />
              </Field>
              <Field label={uiText("利息金额", "Interest")} error={fieldError?.('interest') ?? undefined}>
                <Input type="text" inputMode="decimal" value={value.interest}
                       disabled={disabled}
                       onChange={(event) => onChange({ ...value, interest: event.target.value })} />
              </Field>
            </TransactionFormGrid>
          )}
          {value.mode !== 'interest' && (receipts.length > 0 || value.card_entry_id) && <div className="col-span-full">
            {receipts.length > 0 ? <Field label={uiText('信用卡到账流水', 'Credit card payment')}
              error={fieldError?.('card_entry_id') ?? undefined}>
              <FilterSelect className="w-full" size="default" wrapLabels label={uiText('信用卡到账流水', 'Credit card payment')}
                placeholder={uiText('选择对应流水', 'Choose the matching transaction')}
                value={receipts.some(row => row.id === value.card_entry_id) ? value.card_entry_id! : ''}
                items={receipts.map(row => ({
                  value: row.id,
                  label: [row.date, formatSourceAmount(row.amount, row.currency) + ' ' + row.currency,
                    row.row != null && uiText(`原件第 ${row.row} 行`, `Source row ${row.row}`), row.description].filter(Boolean).join('　'),
                }))} disabled={disabled} onChange={id => onChange(id ? { ...value, card_entry_id: id } : withoutCardReceipt(value))} />
            </Field> : <div className="flex flex-wrap items-center gap-2 text-sm">
              {uiText('已选择信用卡到账流水', 'Credit card payment selected')}
              <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => onChange(withoutCardReceipt(value))}>
                {uiText('取消选择', 'Clear selection')}
              </Button>
            </div>}
          </div>}
        </>
      )}
    </TransactionFormGrid>
  )
}
