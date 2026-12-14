import { useI18n } from "../../i18n"
import { useRef } from 'react'
import { TransactionForm } from '../TransactionForm'
import type { AdjustmentVoucher, CorrectionOptions } from '../../api/correctionTypes'
import { Field } from '../Field'
import { Input } from '../ui/input'
import { DateInput } from '../DateInput'
import { Button } from '../ui/button'
import { FilterSelect } from '../layout/FilterSelect'
import { Combobox, ComboboxContent, ComboboxInput, ComboboxList, ComboboxCollection, ComboboxItem, ComboboxEmpty } from '../ui/combobox'
import { Trash2 } from 'lucide-react'

export function AdjustmentEditor({ value, options, onChange, disabled, fieldError }: {
  value: AdjustmentVoucher; options: CorrectionOptions; onChange: (next: AdjustmentVoucher) => void
  disabled?: boolean; fieldError?: { field?: string; detail: string }
}) {
  const { t: uiText } = useI18n()
  const keys = useRef<string[]>([])
  while (keys.current.length < value.lines.length) keys.current.push(crypto.randomUUID())
  const setLine = (index: number, patch: Partial<AdjustmentVoucher['lines'][number]>) => onChange({ ...value, lines: value.lines.map((line, i) => i === index ? { ...line, ...patch } : line) })
  const unit = value.lines[0]?.currency ?? ''
  const error = (field: string) => fieldError?.field?.endsWith(field) ? fieldError.detail : undefined
  const accounts = new Map(options.accounts.map(account => [account.account, account]))
  const label = (account: string) => {
    const choice = accounts.get(account)
    return choice?.counter_label ?? choice?.name ?? uiText('科目名称未提供', 'Account name unavailable')
  }
  const currencyLabel = uiText('币种', 'Currency')
  return <TransactionForm className="@container/adjustment max-w-none" data-adjustment-editor inert={disabled}>
    <div className="grid min-w-0 grid-cols-1 gap-3 @min-[22rem]/adjustment:grid-cols-2 @min-[36rem]/adjustment:grid-cols-[10rem_10rem_minmax(0,1fr)]">
      <Field label={uiText('日期', 'Date')} error={error('date')}>
        <DateInput size="compact" label={uiText('日期', 'Date')} value={value.date} disabled={disabled}
          onChange={date => onChange({ ...value, date })}/>
      </Field>
      <Field label={currencyLabel}>
        <FilterSelect size="compact" label={currencyLabel} value={unit} placeholder={uiText('选择币种', 'Choose currency')}
          className="w-full max-w-44" disabled={disabled}
          items={options.limits.currencies.map(currency => ({ value: currency, label: currency }))}
          onChange={currency => onChange({ ...value, lines: value.lines.map(line => ({ ...line, currency })) })}/>
      </Field>
      <div className="col-span-full min-w-0 @min-[36rem]/adjustment:col-span-1">
        <Field label={uiText('摘要', 'Memo')} error={error('narration')}>
          <Input value={value.narration} disabled={disabled} onChange={event => onChange({ ...value, narration: event.target.value })}/>
        </Field>
      </div>
    </div>
    {value.related_original && <p className="text-min text-ink-2">
      {uiText('原凭证月份', 'Original entry month')} {value.related_original.month}
    </p>}
    <div className="space-y-5 pt-2">
      {value.lines.map((line, index) => {
        const n = index + 1
        const accountLabel = uiText('第' + n + '行科目', 'Line ' + n + ' account')
        return <div key={keys.current[index]} data-adjustment-line role="group"
          aria-label={uiText('第' + n + '条分录', 'Line ' + n)}
          className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-3 gap-y-2 @min-[45rem]/adjustment:grid-cols-[minmax(0,1fr)_minmax(29rem,2fr)_auto]">
          <div className="min-w-0">
            <Combobox items={options.accounts.map(account => account.account)} value={line.account || null} disabled={disabled}
              itemToStringLabel={label}
              filter={(account, query) => label(account).toLocaleLowerCase().includes(query.toLocaleLowerCase())}
              onValueChange={account => setLine(index, { account: typeof account === 'string' ? account : '' })}>
              <Field label={accountLabel} error={error('lines.' + index + '.account')}>
                <ComboboxInput aria-label={accountLabel} placeholder={uiText('选择科目', 'Choose an account')}/>
              </Field>
              <ComboboxContent>
                <ComboboxEmpty>{uiText('没有可选科目', 'No accounts available')}</ComboboxEmpty>
                <ComboboxList><ComboboxCollection>{(account: string) => {
                  const item = accounts.get(account)!
                  return <ComboboxItem key={account} value={account} disabled={!item.allowed}>
                    <span className="min-w-0 wrap-anywhere">{label(account)}
                      {!item.allowed && item.reason && <span className="block text-tiny text-ink-3">{item.reason}</span>}
                    </span>
                  </ComboboxItem>
                }}</ComboboxCollection></ComboboxList>
              </ComboboxContent>
            </Combobox>
          </div>
          <div className="col-span-full grid min-w-0 gap-x-3 gap-y-2 @min-[29rem]/adjustment:grid-cols-2 @min-[45rem]/adjustment:col-span-1">
            {(['debit', 'credit'] as const).map(side => {
              const title = side === 'debit' ? uiText('借方', 'Debit') : uiText('贷方', 'Credit')
              return <Field key={side} label={line.currency && line.currency !== unit ? title + ' ' + line.currency : title}
                error={error('lines.' + index + '.' + side)}>
                <Input value={line[side] ?? ''} className="tnum px-2 text-right" inputMode="decimal" disabled={disabled}
                  aria-label={uiText('第' + n + '行' + title, 'Line ' + n + ' ' + side)}
                  onChange={event => setLine(index, { [side]: event.target.value || null })}/>
              </Field>
            })}
          </div>
          <Button type="button" variant="ghost" size="icon-sm"
            className="col-start-2 row-start-1 mt-6 @min-[45rem]/adjustment:col-start-3"
            aria-label={uiText('移除第' + n + '条分录', 'Remove line ' + n)}
            disabled={disabled || value.lines.length <= options.limits.min_adjustment_lines} onClick={() => {
              keys.current.splice(index, 1)
              onChange({ ...value, lines: value.lines.filter((_, i) => i !== index) })
            }}><Trash2 aria-hidden="true"/></Button>
        </div>
      })}
    </div>
    <Button type="button" size="sm" variant="outline" disabled={disabled || value.lines.length >= options.limits.max_adjustment_lines} onClick={() => {
      keys.current.push(crypto.randomUUID()); onChange({ ...value, lines: [...value.lines, { account: '', debit: null, credit: null, currency: unit }] })
    }}>{uiText("添加分录", "Add line")}</Button>
  </TransactionForm>
}
