import { manualKindLabel } from '../lib/ledgerLanguage'
import { useI18n } from "../i18n"
import { useEffect, useRef, useState } from 'react'
import { corrections, correctionOptionsPath } from '../api/corrections'
import { useRead } from '../api/useRead'
import { readContext } from '../api/readCache'
import { ApiError } from '../api/errors'
import type { CreateEntryInput, EntryOption, Vocab } from '../api/types'
import type { AccountChoice, EntryEditValues, ManualOptions } from '../api/correctionTypes'
import { TransactionForm, TransactionFormGrid } from './TransactionForm'
import { Field, fieldInvalidProps } from './Field'
import { Input } from './ui/input'
import { DateInput } from './DateInput'
import { Select, SelectTrigger, SelectContent, SelectItem, SelectValue } from './ui/select'
import { ChoiceGroup } from './ChoiceGroup'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { NewCategoryDialog } from './NewCategoryDialog'
import { AccountCreationAction, type AccountCreationChoice } from './AccountCreationAction'
import { AccountPicker, groupCounterAccounts, type AccountPickerGroup } from './AccountPicker'
import { PrepaidBranch, prepaidReady } from './transactions/PrepaidBranch'
import { sameManualPrepaid } from '../lib/correctionUi'

type Failure = { field?: string; detail: string; options?: EntryOption[] }
function manualAccountGroups(options: ManualOptions) {
  const categoryGroups = new Map<string, AccountPickerGroup>()
  const personal: Parameters<typeof groupCounterAccounts>[0] = []
  const side = options.kind === 'income' ? 'inc' : 'exp'
  for (const choice of options.categories) {
    if (choice.kind === 'counter') {
      personal.push(choice)
      continue
    }
    const cn_l1 = choice.cn_l1 || (side === 'inc' ? '收入科目' : '支出科目')
    const group = categoryGroups.get(cn_l1) ?? { cn_l1, side, rows: [] }
    group.rows.push({ account: choice.account, cn_l2: choice.name })
    categoryGroups.set(cn_l1, group)
  }
  return [...categoryGroups.values(), ...groupCounterAccounts(personal)]
}





interface ManualFieldsProps {
  value: CreateEntryInput; onChange: (value: CreateEntryInput) => void; targetLocator?: string
  original?: EntryEditValues | null
  noteLabel?: '摘要' | '备注'
  onSelectDoubleEntry?: () => void
  fields?: string[]; disabled?: boolean; failure?: Failure; canRead?: () => boolean; onReadyChange?: (ready: boolean) => void
  vocab?: Vocab | null; onCreated?: () => void
}

export function useManualTransactionOptions(value: CreateEntryInput, targetLocator?: string, canRead?: () => boolean, enabled = true) {
  const query = { kind: value.kind, account_id: value.account_id, sub_account: value.sub_account, currency: value.currency, target_locator: targetLocator }
  const path = enabled && value.date ? correctionOptionsPath(value.date, undefined, query) : null
  return { ...useRead(path, () => corrections.options(value.date, undefined, query), canRead), path }
}

export function ManualTransactionFields(props: ManualFieldsProps) {
  const optionsRead = useManualTransactionOptions(props.value, props.targetLocator, props.canRead)
  return <ManualTransactionControls {...props} optionsRead={optionsRead}/>
}

export function ManualTransactionControls({ value, onChange, original, fields, disabled, failure, onReadyChange, vocab, onCreated, noteLabel = '备注', onSelectDoubleEntry, optionsRead: read }: ManualFieldsProps & {
  optionsRead: ReturnType<typeof useManualTransactionOptions>
}) {
  const { t: uiText, locale } = useI18n()
  const path = read.path
  const last = useRef<{ context: number; options: ManualOptions } | null>(null)
  if (read.data?.manual_options) last.current = { context: readContext(), options: read.data.manual_options }
  const options = read.data?.manual_options ?? (last.current?.context === readContext() ? last.current.options : null)
  const current = read.data?.manual_options
  const [categoryDialog, setCategoryDialog] = useState<AccountCreationChoice | null>(null)
  const categoryReturnFocus = useRef<HTMLElement | null>(null)
  const categoryQuery = useRef('')
  const [pendingCounter, setPendingCounter] = useState<{ account: string; path: string | null; ledger: number; previous?: string } | null>(null)
  const [categoryFeedback, setCategoryFeedback] = useState<string | null>(null)
  const [rawMonths, setRawMonths] = useState<string | null>(null)
  const change = useRef(onChange); change.current = onChange
  useEffect(() => { if (current && !value.currency && !disabled) change.current({ ...value, currency: current.currency }) }, [current, value.currency, disabled])
  const currency = value.currency || current?.currency || ''
  const source = current?.source_accounts.find(row => row.account === value.account_id)
  const has = (key: string) => !fields || fields.includes(key)
  const prepaid = has('prepaid') && value.kind === 'expense' ? value.prepaid : null
  const minimumMonth = value.date.slice(0, 7)
  const functionalCurrency = options?.functional_currency
  const foreignPrepaid = Boolean(functionalCurrency && currency && currency !== functionalCurrency)
  const baseAmount = prepaid?.base_amount || ''
  const invalidBaseAmount = Boolean(baseAmount && (!/^\d+(?:\.\d+)?$/.test(baseAmount) || !/[1-9]/.test(baseAmount)))
  const targetReady = value.kind === 'transfer'
    ? !has('to_account_id') || current?.target_accounts.some(row => row.account === value.to_account_id && row.allowed)
    : prepaid ? prepaidReady(prepaid, minimumMonth, current?.prepaid_accounts ?? []) &&
        !invalidBaseAmount && (!baseAmount || foreignPrepaid)
      : !has('category') || current?.categories.some(row => row.account === value.category)
  const ready = Boolean(current && !read.busy && !read.error && source?.allowed && current.currencies.includes(currency)
    && Array.isArray(current.validation_issues) && current.validation_issues.length === 0
    && current.required_fields.filter(key => has(key) && !(prepaid && key === 'category'))
      .every(key => key === 'currency' ? currency : (value as unknown as Record<string, unknown>)[key])
    && targetReady)
  const notify = useRef(onReadyChange); notify.current = onReadyChange
  useEffect(() => { notify.current?.(ready) }, [ready])
  useEffect(() => () => { notify.current?.(false) }, [])
  useEffect(() => {
    if (!pendingCounter) return
    if (pendingCounter.path !== path || pendingCounter.ledger !== readContext() || pendingCounter.previous !== value.category || disabled || prepaid) {
      setPendingCounter(null)
      return
    }
    if (read.busy || read.error || !current) return
    setPendingCounter(null)
    if (current.categories.some(choice => choice.account === pendingCounter.account)) {
      change.current({ ...value, category: pendingCounter.account })
    } else {
      setCategoryFeedback('这个科目尚未出现在当前可用往来科目中。')
    }
  }, [pendingCounter, path, value, disabled, prepaid, read.busy, read.error, current])
  const matchesField = (field: string | undefined, key: string) => field === key || field?.endsWith('.' + key)
  const err = (key: string) => failure && matchesField(failure.field, key) ? failure.detail
    : current?.validation_issues?.find(issue => matchesField(issue.field, key))?.detail
  const recovery = read.failure instanceof ApiError ? read.failure.body as { field?: string; options?: unknown[] } | null : null
  const currencyRecovery = recovery?.field?.split('.').at(-1) === 'currency' && recovery.options?.every(item => typeof item === 'string') ? recovery.options as string[] : null
  const currencies = currencyRecovery ?? options?.currencies ?? []
  const set = (patch: Partial<CreateEntryInput>) => {
    const next = { ...value, ...patch }
    if (next.prepaid?.base_amount && (['date', 'amount', 'currency', 'account_id', 'sub_account'] as const)
      .some(key => Object.hasOwn(patch, key) && patch[key] !== value[key])) {
      const { base_amount: _stale, ...terms } = next.prepaid
      next.prepaid = terms
    }
    onChange(next)
  }
  const categoryGroups = options && has('category') ? manualAccountGroups(options) : []
  const category = categoryGroups.flatMap(group => group.rows).find(row => row.account === value.category)
  const categoryDisabled = disabled || read.busy || Boolean(read.error)
  const createCategory = options?.kind === 'income' ? 'inc' : 'exp'
  const canCreateCounter = current?.can_create_counter_account
  const showPurpose = value.kind === 'expense' && has('prepaid') && (Boolean(prepaid) || Boolean(options?.prepaid_accounts?.length))
  const showSavedPreview = Boolean(prepaid && original && sameManualPrepaid(prepaid, original.prepaid) &&
    value.date === original.date && value.amount === original.amount && currency === original.currency &&
    value.account_id === original.account_id && (value.sub_account || '') === (original.sub_account || ''))
  const categoryField = has('category') && !prepaid && (
    <Field label={uiText("科目", "Account")} error={err('category')} hint={categoryFeedback ?? category?.detail}
      action={vocab || canCreateCounter ? <AccountCreationAction category={vocab ? createCategory : undefined}
        counter={canCreateCounter} disabled={categoryDisabled} onCreate={(side, trigger) => {
          categoryReturnFocus.current = trigger
          setCategoryFeedback(null)
          setCategoryDialog(side)
        }} /> : null}>
      <AccountPicker groups={categoryGroups} value={category?.account ?? ''} disabled={categoryDisabled}
        placeholder={!category && value.category ? uiText("原科目当前不可选，请重新选择", "Original account unavailable. Select another.") : uiText("搜科目名或往来人名", "Search by account or person")}
        onSearchChange={query => { categoryQuery.current = query }}
        onPick={account => {
          if (!categoryDisabled && current?.categories.some(row => row.account === account)) {
            setCategoryFeedback(null)
            set({ category: account })
          }
        }} />
    </Field>
  )
  const choosePurpose = (purpose: string) => {
    if (categoryDisabled) return
    setRawMonths(null)
    if (purpose === 'prepaid' && !prepaid && current?.prepaid_accounts?.length) {
      const expense = current.prepaid_accounts.find(account => account.account === value.category)
      set({ category: undefined, prepaid: { expense_account: expense?.account ?? '', start_month: minimumMonth, months: 0 } })
    } else if (purpose === 'ordinary' && prepaid) {
      const expense = current?.categories.find(account => account.account === prepaid.expense_account)
      set({ category: expense?.account ?? '', prepaid: null })
    }
  }
  return <TransactionForm data-manual-transaction-fields aria-busy={read.busy}>
    {read.error && <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重试读取选项", "Reload options")}</Button></Banner>}
    {!options && !read.error && <p role="status" className="text-sm text-ink-3">{uiText("正在读取可用记账选项…", "Loading posting options…")}</p>}
    {read.data && !current && <Banner tone="warn">{uiText("当前未提供适用的记账选项，暂不能保存。", "No eligible posting options. Saving is unavailable.")}</Banner>}
    {current && !Array.isArray(current.validation_issues) && <Banner tone="warn">{uiText("字段校验结果未提供，暂不能保存。", "Validation results are missing. Saving is unavailable.")}</Banner>}
    {current?.validation_issues?.filter(issue => !['date', 'amount', 'currency', 'account_id', 'sub_account', 'category', 'to_account_id', 'to_sub_account', 'payee', 'note'].includes(issue.field.split('.').at(-1)!)).map((issue, index) => <Banner key={index} tone="warn">{issue.detail}</Banner>)}
      {options && has('kind') && <div inert={disabled}><ChoiceGroup wrap={locale === 'en' && onSelectDoubleEntry ? 'twoColumns' : false} label={uiText("记账类型", "Transaction type")} value={value.kind} options={(onSelectDoubleEntry ? [
        ...options.kinds.filter(option => option.value !== 'double_entry'), { value: 'double_entry', label: '往来' },
      ] : options.kinds.filter(option => option.value !== 'double_entry')).map(option =>
        ({ ...option, label: manualKindLabel(option.value, option.label, uiText) }))} onChange={kind => {
        if (kind === 'double_entry') { onSelectDoubleEntry?.(); return }
        setRawMonths(null)
        set({ kind: kind as CreateEntryInput['kind'], category: '', to_account_id: '', to_sub_account: '', ...(prepaid ? { prepaid: null } : {}) })
      }}/></div>}
      {
}
      <TransactionFormGrid>
        {has('date') && <Field label={uiText("日期", "Date")} error={err('date')}><DateInput label={uiText("日期", "Date")} value={value.date} disabled={disabled} onChange={date => set({ date })}/></Field>}
        {has('amount') && <Field label={uiText("金额", "Amount")} error={err('amount')}><Input inputMode="decimal" className="tnum" value={value.amount} disabled={disabled} onChange={event => set({ amount: event.target.value })}/></Field>}
        {has('currency') && <Field label={uiText("币种", "Currency")} error={err('currency')}>
          <Select items={currencies.map(code => ({ value: code, label: code }))} value={currencies.includes(currency) ? currency : null} disabled={disabled || !currencies.length} onValueChange={code => { if (typeof code === 'string' && code !== currency) set({ currency: code, amount: '' }) }}>
            <SelectTrigger className="w-full" {...fieldInvalidProps(Boolean(err('currency')))}><SelectValue placeholder={currency ? currency + '（待核对）' : uiText("选择币种", "Select currency")}/></SelectTrigger><SelectContent>{currencies.map(code => <SelectItem key={code} value={code}>{code}</SelectItem>)}</SelectContent>
          </Select>
        </Field>}
    {options && <>
      {has('account_id') && <Field label={value.kind === 'transfer' ? uiText("转出账户", "From") : uiText("资金账户", "Funding account")} error={err('account_id') ?? err('sub_account')}><AccountChoiceSelect choices={options.source_accounts} value={value.account_id} disabled={disabled} onChange={account_id => set({ account_id, sub_account: '', to_account_id: '', to_sub_account: '' })}/></Field>}
      {value.kind === 'transfer' ? has('to_account_id') && <Field label={uiText("转入账户", "To")} error={err('to_account_id') ?? err('to_sub_account')}><AccountChoiceSelect choices={options.target_accounts} value={value.to_account_id ?? ''} disabled={disabled || read.busy || Boolean(read.error)} onChange={to_account_id => set({ to_account_id, to_sub_account: '' })}/></Field>
        : !showPurpose && categoryField}
    </>}
      {has('payee') && <Field label={uiText("商户 / 对方", "Merchant or counterparty")} error={err('payee')}><Input value={value.payee ?? ''} disabled={disabled} onChange={event => set({ payee: event.target.value })}/></Field>}
      </TransactionFormGrid>
      {showPurpose && (
        <div className="min-w-0 space-y-2">
          <p className="m-0 text-min text-ink-3">{uiText("付款用途", "Payment purpose")}</p>
          <ChoiceGroup label={uiText("付款用途", "Payment purpose")} wrap value={prepaid ? 'prepaid' : 'ordinary'} disabled={categoryDisabled}
            options={[{ value: 'ordinary', label: uiText('普通付款', 'Ordinary payment') }, { value: 'prepaid', label: uiText('按月分摊', 'Spread over months') }]}
            onChange={choosePurpose} />
          {prepaid ? (
            <>
              {!options?.prepaid_accounts?.length && !read.busy && (
                <Banner tone="warn">{uiText("当前付款条件下无法登记预付。请核对付款日期、账户和币种。", "Check the payment date, account and currency before recording a prepayment.")}</Banner>
              )}
              {err('prepaid') && <Banner tone="warn">{err('prepaid')}</Banner>}
              <PrepaidBranch accounts={options?.prepaid_accounts ?? []} minimumMonth={minimumMonth}
                source={current && source?.allowed && value.amount && currency && !invalidBaseAmount ? {
                  kind: 'expense', date: value.date, account_id: value.account_id,
                  sub_account: value.sub_account, amount: value.amount, currency,
                } : undefined}
                value={prepaid} disabled={Boolean(categoryDisabled)} rawMonths={rawMonths}
                fieldError={field => err('prepaid.' + field) ?? null}
                onChange={terms => set({ prepaid: { ...prepaid, ...terms } })}
                onMonths={months => {
                  setRawMonths(months)
                  set({ prepaid: { ...prepaid, months: /^\d+$/.test(months) ? Number(months) : 0 } })
                }}
                saved={showSavedPreview} preview={showSavedPreview ? original?.prepaid_preview : null}
                amountField={foreignPrepaid && <Field label={`本位币实付金额（${functionalCurrency}）`}
                  hint={uiText("凭据注明了本位币实际扣款时可填写。", "Enter the actual charge if the receipt shows it in the functional currency.")}
                  error={err('prepaid.base_amount') ?? (invalidBaseAmount ? '请输入大于零的实际金额。' : undefined)}>
                  <Input inputMode="decimal" data-prepaid-base-amount value={baseAmount} disabled={categoryDisabled}
                    onChange={event => {
                      const { base_amount: _previous, ...terms } = prepaid
                      const text = event.target.value
                      set({ prepaid: text ? { ...terms, base_amount: text } : terms })
                    }} />
                </Field>}
              />
            </>
          ) : categoryField}
        </div>
      )}
      {has('note') && <Field label={noteLabel === '摘要' ? uiText("摘要", "Memo") : uiText("备注", "Note")} error={err('note')}><Input value={value.note ?? ''} disabled={disabled} onChange={event => set({ note: event.target.value })}/></Field>}
    {categoryDialog && <NewCategoryDialog open side={categoryDialog === 'both' ? null : categoryDialog}
      onOpenChange={open => { if (!open) setCategoryDialog(null) }} vocab={vocab ?? null}
      initialName={categoryDialog === 'counter' ? categoryQuery.current : undefined} returnFocus={categoryReturnFocus}
      onCreated={created => {
        if (categoryDialog === 'counter') setPendingCounter({
          account: created.account, path, ledger: readContext(), previous: value.category,
        })
        read.retry()
        onCreated?.()
      }} />}
  </TransactionForm>
}

export function AccountChoiceSelect({ choices, value, onChange, disabled, ...aria }: {
  choices: AccountChoice[]; value: string; onChange: (account: string) => void; disabled?: boolean; 'aria-invalid'?: boolean
}) {
  const { t: uiText } = useI18n()
  const visible = choices.filter(row => row.allowed || row.account === value)
  return <Select items={visible.map(row => ({ value: row.account, label: row.name }))} value={visible.some(row => row.account === value) ? value : null} disabled={disabled || !visible.length} onValueChange={account => { if (typeof account === 'string' && choices.some(row => row.account === account && row.allowed)) onChange(account) }}>
    <SelectTrigger className="w-full" {...aria}><SelectValue placeholder={value ? uiText("原账户当前不可选，请重新选择", "Original account unavailable. Select another.") : visible.length ? uiText("选择账户", "Select account") : uiText("暂无可用资金账户", "No funding accounts available")}/></SelectTrigger>
    <SelectContent>{visible.map(row => <SelectItem key={row.account} value={row.account} disabled={!row.allowed} title={row.reason ?? undefined}>{row.name}{row.reason && <span className="text-min text-ink-3">{row.reason}</span>}</SelectItem>)}</SelectContent>
  </Select>
}
