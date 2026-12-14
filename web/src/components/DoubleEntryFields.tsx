import { CakeWait } from './CakeWait'
import { useI18n } from "../i18n"
import { useEffect, useRef, useState } from 'react'
import { correctionOptionsPath, corrections } from '../api/corrections'
import { entriesApi } from '../api/entries'
import { readContext } from '../api/readCache'
import { useRead } from '../api/useRead'
import type { DoubleEntryInput, DoubleEntryPreview, DoubleEntryTarget, LedgerAccountChoice, LedgerRole, LedgerSide } from '../api/doubleEntry'
import { formatSourceAmount } from '../lib/presentation/amount'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'
import { Banner } from './layout/Banner'
import { Field } from './Field'
import { DateInput } from './DateInput'
import { localDate } from '../lib/datePeriod'
import { TransactionForm, TransactionFormGrid } from './TransactionForm'

const scenarioEnglish = {
  advance: ['I paid on their behalf', 'Counterparty', 'Account I paid from'],
  receive: ['I received money from them', 'Account I received into', 'Counterparty'],
  paidForMe: ['They paid on my behalf', 'My expense account', 'Counterparty'],
  repay: ['I paid them', 'Counterparty', 'Account I paid from'],
  accounts: ['Select debit and credit accounts', 'Debit account', 'Credit account'],
} as const

const scenarios = {
  advance: { label: '我替对方付', debit: 'counterparty', debitLabel: '往来对象', credit: 'funding', creditLabel: '我付款的账户' },
  receive: { label: '收到对方的钱', debit: 'funding', debitLabel: '我收款的账户', credit: 'counterparty', creditLabel: '往来对象' },
  paidForMe: { label: '对方替我付', debit: 'expense', debitLabel: '我的费用科目', credit: 'counterparty', creditLabel: '往来对象' },
  repay: { label: '我付给对方', debit: 'counterparty', debitLabel: '往来对象', credit: 'funding', creditLabel: '我付款的账户' },
  accounts: { label: '直接选借贷科目', debit: null, debitLabel: '借方科目', credit: null, creditLabel: '贷方科目' },
} as const
type Scenario = keyof typeof scenarios

const positiveAmount = (value?: string) => /^(?:\d+(?:\.\d*)?|\.\d+)$/.test(value?.trim() ?? '') && /[1-9]/.test(value ?? '')
const withoutPreview = ({ preview_token: _token, ...value }: DoubleEntryInput) => value
const financialFields = ({ date, debit, credit, amount, currency }: DoubleEntryInput) =>
  JSON.stringify([date, debit.account, credit.account, amount, currency])
const cash = (amount: string, currency: string) => `${formatSourceAmount(amount, currency)} ${currency}`
const sideLabels = { debit: ['借方', 'Debit'], credit: ['贷方', 'Credit'] } as const satisfies Record<LedgerSide, readonly [string, string]>
const balanceLabels = { debit: ['对方欠我', 'They owe me'], credit: ['我欠对方', 'I owe them'], zero: ['已结清', 'Settled'] } as const

function accountLabel(row: { name: string; account: string }, choices: LedgerAccountChoice[]) {
  const choice = choices.find(candidate => candidate.account === row.account)
  if (choice?.role === 'counterparty') return choice.counter_label ?? choice.name
  const peers = choices.filter(choice => choice.name === row.name)
  if (peers.length < 2) return row.name
  const leaf = row.account.split(':').at(-1)
  return `${row.name}（${peers.filter(choice => choice.account.split(':').at(-1) === leaf).length === 1 ? leaf : row.account}）`
}

export function blankDoubleEntry(date: string): DoubleEntryInput {
  return { kind: 'double_entry', date, debit: { account: '' }, credit: { account: '' }, amount: '', currency: '' }
}

export function useDoubleEntryOptions(value: DoubleEntryInput | undefined, enabled = true, canRead?: () => boolean, targetLocator?: string) {
  const query = { kind: 'double_entry' as const, currency: value?.currency, target_locator: targetLocator }
  return useRead(enabled && value?.date ? correctionOptionsPath(value.date, undefined, query) : null,
    () => corrections.options(value?.date, undefined, query), canRead)
}

export function DoubleEntryFields({ value, onChange, optionsRead, target, disabled, savedPreview = false, onReadyChange }: {
  value: DoubleEntryInput
  onChange: (value: DoubleEntryInput) => void
  optionsRead: ReturnType<typeof useDoubleEntryOptions>
  target?: DoubleEntryTarget
  disabled?: boolean
  savedPreview?: boolean
  onReadyChange?: (ready: boolean) => void
}) {
  const { t: uiText } = useI18n()
  const editing = Boolean(target || value.debit.account || value.credit.account)
  const [scenario, setScenario] = useState<Scenario>(editing ? 'accounts' : 'advance')
  const [original] = useState(() => value.settlements?.length ? value : null)
  const [pendingKey, setPendingKey] = useState<string | null>(null)
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null)
  const [snapshot, setSnapshot] = useState<{ key: string; result: DoubleEntryPreview } | null>(null)
  const [retry, retryPreview] = useState(0)
  const latest = useRef({ value, onChange })
  latest.current = { value, onChange }
  const options = optionsRead.data?.manual_options
  const accounts = options?.ledger_accounts
  const labelFor = (row: { name: string; account: string }) => accountLabel(row, accounts ?? [])
  const selected = scenarios[scenario]
  const [scenarioLabel, debitLabel, creditLabel] = scenarioEnglish[scenario]
  const currency = value.currency || options?.currency || ''
  const choicesFor = (side: LedgerSide, role: LedgerRole | null) => (accounts ?? []).filter(account =>
    (!role || account.role === role) && account.currencies.includes(currency)
    && (!account.retained_side || account.retained_side === side)
    && account.account !== value[side === 'debit' ? 'credit' : 'debit'].account)
  const change = (patch: Partial<DoubleEntryInput>) => {
    setFailure(null)
    const next = { ...value, ...patch }
    if (financialFields(next) === financialFields(value)) {
      onChange(next)
      return
    }
    onChange({ ...withoutPreview(next), settlements: original && financialFields(next) === financialFields(original) ? original.settlements : undefined })
  }
  useEffect(() => {
    if (!disabled && !value.currency && options?.currency) onChange({ ...withoutPreview(value), currency: options.currency })
  }, [disabled, value.currency, options?.currency])

  const ledger = readContext()
  const key = JSON.stringify([ledger, target?.entry_id, target?.version, financialFields(value), value.settlements])
  const latestKey = useRef(key)
  latestKey.current = key
  const busy = pendingKey === key
  const current = snapshot?.key === key && snapshot.result.preview_token === value.preview_token ? snapshot.result : null
  const enabled = Boolean(value.date && value.currency && positiveAmount(value.amount)
    && choicesFor('debit', selected.debit).some(account => account.account === value.debit.account)
    && choicesFor('credit', selected.credit).some(account => account.account === value.credit.account)
    && !optionsRead.error && !optionsRead.busy)
  const ready = Boolean(savedPreview || enabled && current)
  useEffect(() => onReadyChange?.(ready), [onReadyChange, ready])

  useEffect(() => {
    if (!enabled || disabled || savedPreview || current) return
    let active = true
    const timer = window.setTimeout(async () => {
      setPendingKey(key)
      setFailure(null)
      try {
        const result = await entriesApi.previewDoubleEntry(withoutPreview(value), target)
        if (!active || latestKey.current !== key || ledger !== readContext()) return
        setSnapshot({ key, result })
        latest.current.onChange({ ...latest.current.value, preview_token: result.preview_token })
      } catch (error) {
        if (active && latestKey.current === key && ledger === readContext()) {
          setFailure({ key, message: (error as Error).message })
        }
      } finally {
        if (active) setPendingKey(null)
      }
    }, 350)
    return () => {
      active = false
      window.clearTimeout(timer)
      setPendingKey(null)
    }
  }, [key, enabled, disabled, savedPreview, current, retry])

  const locked = Boolean(disabled)
  return <TransactionForm data-double-entry-fields aria-busy={busy || optionsRead.busy}>
    <Field label={uiText("往来方式", "Who paid?")}>
      <Select value={scenario} disabled={locked} onValueChange={next => {
        if (!next) return
        setScenario(next as Scenario)
        change({ debit: { account: '' }, credit: { account: '' } })
      }}>
        <SelectTrigger aria-label={uiText("往来方式", "Who paid?")}><SelectValue>{uiText(selected.label, scenarioLabel)}</SelectValue></SelectTrigger>
        <SelectContent>{Object.entries(scenarios).map(([id, choice]) => <SelectItem key={id} value={id}>{uiText(choice.label, scenarioEnglish[id as Scenario][0])}</SelectItem>)}</SelectContent>
      </Select>
    </Field>
    <TransactionFormGrid>
      <Field label={uiText("日期", "Date")}><DateInput label={uiText("日期", "Date")} value={value.date} onChange={date => change({ date })} max={localDate()} size="compact" disabled={locked}/></Field>
      <Field label={uiText("金额", "Amount")}><Input inputMode="decimal" value={value.amount} disabled={locked} onChange={event => change({ amount: event.target.value })}/></Field>
    </TransactionFormGrid>
    <Field label={uiText("币种", "Currency")}>
      <Select value={currency} disabled={locked || !options} onValueChange={next => { if (next) change({ currency: next }) }}>
        <SelectTrigger aria-label={uiText("币种", "Currency")}><SelectValue placeholder={uiText("选择币种", "Select currency")}/></SelectTrigger>
        <SelectContent>{[...new Set([currency, ...(options?.currencies ?? [])].filter(Boolean))].map(unit => <SelectItem key={unit} value={unit}>{unit}</SelectItem>)}</SelectContent>
      </Select>
    </Field>
    {optionsRead.error && <Banner tone="warn">{optionsRead.error}<Button type="button" variant="outline" size="sm" onClick={optionsRead.retry}>{uiText("重试读取科目", "Reload accounts")}</Button></Banner>}
    {optionsRead.busy && <p role="status" className="m-0 text-min text-ink-3">{uiText("正在读取可用科目…", "Loading accounts…")}</p>}
    {accounts && !accounts.length && <Banner tone="warn">{uiText("当前没有可用的往来记账科目。可在建账登记中维护科目。", "No eligible counterparty accounts. Add one under Opening balances.")}</Banner>}
    {optionsRead.data && !accounts && <Banner tone="warn">{uiText("没有读取到可用的往来科目。", "Could not load counterparty accounts.")}<Button variant="outline" size="sm" onClick={optionsRead.retry}>{uiText("重试读取科目", "Reload accounts")}</Button></Banner>}
    <TransactionFormGrid>
      <LedgerChoice label={uiText(selected.debitLabel, debitLabel)} accountLabel={labelFor} choices={choicesFor('debit', selected.debit)} value={value.debit.account}
        disabled={locked || !accounts} onChange={account => change({ debit: { account } })}/>
      <LedgerChoice label={uiText(selected.creditLabel, creditLabel)} accountLabel={labelFor} choices={choicesFor('credit', selected.credit)} value={value.credit.account}
        disabled={locked || !accounts} onChange={account => change({ credit: { account } })}/>
    </TransactionFormGrid>
    <Field label={uiText("凭证对方", "Payee")}><Input value={value.payee ?? ''} disabled={locked} onChange={event => change({ payee: event.target.value })}/></Field>
    <Field label={uiText("摘要", "Memo")}><Input value={value.note ?? ''} disabled={locked} onChange={event => change({ note: event.target.value })}/></Field>
    {original && !value.settlements?.length && <p role="status" className="m-0 text-min text-ink-2">
      {uiText("保存后将按本笔原币重新记账，替代原凭证的跨币抵扣。", "Saving will replace the original currency offset with an entry in the transaction currency.")}
    </p>}
    {failure?.key === key && <Banner tone="bad">{failure.message}
      <Button type="button" size="sm" variant="outline" disabled={locked || busy} onClick={() => retryPreview(retry + 1)}>{uiText("重新核对", "Review again")}</Button>
    </Banner>}
    {busy && <CakeWait compact label={uiText("正在核对分录…", "Checking entries…")} />}
    {(current || value.settlements?.length) ? <EntryDetails result={current} entry={value} accountLabel={labelFor}/> : null}
  </TransactionForm>
}

function LedgerChoice({ label, choices, value, disabled, onChange, accountLabel }: {
  label: string; choices: LedgerAccountChoice[]; value: string; disabled: boolean; onChange: (account: string) => void
  accountLabel: (row: LedgerAccountChoice) => string
}) {
  const { t: uiText } = useI18n()
  const selected = choices.find(choice => choice.account === value)
  return <Field label={label} error={value && !selected && !disabled ? uiText('此科目不在当前选项中，请重选。', 'This account is unavailable. Select a different account.') : undefined}>
    <Select items={choices.map(choice => ({ value: choice.account, label: accountLabel(choice) }))}
      value={selected ? value : null} disabled={disabled} onValueChange={account => { if (account) onChange(account) }}>
      <SelectTrigger aria-label={label} className="w-full">
        <SelectValue placeholder={choices.length || disabled ? uiText("请选择", "Select") : uiText("没有可选科目", "No accounts available")}/>
      </SelectTrigger>
      <SelectContent>{choices.map(choice => <SelectItem key={choice.account} value={choice.account}>
        {accountLabel(choice)}
      </SelectItem>)}</SelectContent>
    </Select>
  </Field>
}

function EntryDetails({ result, entry, accountLabel }: {
  result: DoubleEntryPreview | null
  entry: DoubleEntryInput
  accountLabel: (row: { name: string; account: string }) => string
}) {
  const { t: uiText } = useI18n()
  return <details data-double-entry-preview className="text-min text-ink-2">
    <summary className="cursor-pointer py-1 font-medium text-ink">{uiText("查看分录", "View postings")}</summary>
    {result && <div className="mt-1 space-y-2">
      <ul aria-label={uiText("借贷分录", "Debits and credits")} className="m-0 list-none space-y-1 p-0">
        {result.postings.map((row, index) => <li key={index} className="flex flex-wrap justify-between gap-x-3 gap-y-0.5">
          <span className="min-w-0 [overflow-wrap:anywhere]">{uiText(sideLabels[row.side][0], sideLabels[row.side][1])} {accountLabel(row)}</span>
          <span className="ml-auto tnum">{cash(row.amount, row.currency)}</span>
        </li>)}
      </ul>
      {result.balances.length > 0 && <div className="space-y-1">
        <p className="m-0 font-medium">{uiText("记后往来余额", "Balance after posting")}</p>
        {result.balances.map(row => <p key={`${row.account}:${row.currency}`} className="m-0">
          {accountLabel(row)} {cash(row.after, row.currency)}{uiText('（', ' (')}{uiText(balanceLabels[row.balance_side][0], balanceLabels[row.balance_side][1])}{uiText('）', ')')}
        </p>)}
      </div>}
    </div>}
    {entry.settlements?.length ? <div className="mt-2 space-y-1">
      <p className="m-0 font-medium">{uiText("原凭证的跨币抵扣", "Original currency offset")}</p>
      {result ? result.settlements.map(row => <p key={row.currency} className="m-0 [overflow-wrap:anywhere]">
        {cash(row.amount, row.currency)} {uiText("折合", "Equivalent to")} {cash(row.equivalent, entry.currency)}
        {row.source && <>，{row.source}</>}
        {row.observed_on && <>（{row.observed_on}）</>}
      </p>) : entry.settlements.map(row => <p key={row.currency} className="m-0 [overflow-wrap:anywhere]">
        {row.amount ? cash(row.amount, row.currency) : row.currency}
        {row.equivalent && <> {uiText("折合", "Equivalent to")} {cash(row.equivalent, entry.currency)}</>}
        {row.source && <>，{row.source}</>}
        {row.basis === 'historical' && uiText("，按历史汇率", "at the historical rate")}
      </p>)}
    </div> : null}
  </details>
}
