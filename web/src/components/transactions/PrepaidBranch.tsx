import { CakeWait } from '../CakeWait'
import { useI18n } from "../../i18n"
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useFinancialPreview } from '../../hooks/useFinancialPreview'
import { previewPrepaid, type PrepaidSource, type PrepaidPlan } from '../../api/prepaid'
import { Button } from '../ui/button'
import { scrollElementIntoView } from '../../lib/scroll'
import type { PrepaidPreview, PrepaidTerms } from '../../api/types'
import { AccountPicker, type AccountPickerGroup } from '../AccountPicker'
import { Amount } from '../Amount'
import { Field } from '../Field'
import { Input } from '../ui/input'
import { MonthInput } from '../MonthInput'
import { TransactionFormGrid } from '../TransactionForm'

const MIN_MONTHS = 1
const MAX_MONTHS = 1200
type PrepaidAccount = { account: string; name: string; cn_l1?: string }

export function prepaidReady(value: PrepaidTerms | null | undefined, minimum: string, accounts: PrepaidAccount[]): boolean {
  return Boolean(value && /^(?!0000)\d{4}-(0[1-9]|1[0-2])$/.test(value.start_month) &&
    value.start_month >= minimum && Number.isInteger(value.months) &&
    value.months >= MIN_MONTHS && value.months <= MAX_MONTHS &&
    accounts.some(account => account.account === value.expense_account))
}

export function PrepaidBranch({ accounts, minimumMonth, value, disabled, rawMonths, fieldError, onChange, onMonths,
  issue, saved = false, preview, separateFee = false, amountField, source }: {
  accounts: PrepaidAccount[]
  minimumMonth: string
  value: PrepaidTerms
  disabled: boolean
  rawMonths: string | null
  fieldError: (field: string) => string | null
  onChange: (value: PrepaidTerms) => void
  onMonths: (months: string) => void
  issue?: { code: string; detail: string } | null
  saved?: boolean
  preview?: PrepaidPreview | null
  separateFee?: boolean
  amountField?: ReactNode
  source?: PrepaidSource
}) {
  const { t: uiText } = useI18n()
  const categories = new Map<string, AccountPickerGroup>()
  for (const account of accounts) {
    const cn_l1 = account.cn_l1 || '费用科目'
    const bucket = categories.get(cn_l1) ?? { side: 'exp', cn_l1, rows: [] }
    bucket.rows.push({ account: account.account, cn_l2: account.name })
    categories.set(cn_l1, bucket)
  }
  const invalidMonths = Boolean(rawMonths && (!/^\d+$/.test(rawMonths) ||
    value.months < MIN_MONTHS || value.months > MAX_MONTHS))
  const input = source && !disabled && !saved && prepaidReady(value, minimumMonth, accounts)
    ? { source, terms: value } : null
  const trial = useFinancialPreview(input ? { key: JSON.stringify(input), input } : null, previewPrepaid)
  const plan = trial.ready?.value
  return (
    <div className="space-y-3" data-prepaid-fields>
      {separateFee && <p className="m-0 text-min text-ink-2">{uiText("只将消费本金登记为预付，手续费仍单列。", "Only the purchase amount is prepaid. Fees are recorded separately.")}</p>}
      <Field label={uiText("费用类别", "Expense category")} error={fieldError('expense_account') ?? undefined}>
        <AccountPicker groups={[...categories.values()]} value={value.expense_account} disabled={disabled}
          onPick={expense_account => {
            if (expense_account) onChange({ ...value, expense_account })
          }} />
      </Field>
      <TransactionFormGrid>
        <Field label={uiText("从哪个月开始使用？", "First month of service")} error={fieldError('start_month') ?? undefined}>
          <MonthInput label={uiText("从哪个月开始使用？", "First month of service")} min={minimumMonth} disabled={disabled} value={value.start_month}
            onChange={start_month => onChange({ ...value, start_month })}/>
        </Field>
        <Field label={uiText("分摊月数", "Number of months")} error={fieldError('months') ??
          (invalidMonths ? `请输入 ${MIN_MONTHS} 至 ${MAX_MONTHS} 的整数。` : undefined)}>
          <Input inputMode="numeric" disabled={disabled} value={rawMonths ?? (value.months ? String(value.months) : '')}
            onChange={event => onMonths(event.target.value)} />
        </Field>
      </TransactionFormGrid>
      <div className="flex flex-wrap gap-2" role="group" aria-label={uiText("常用期限", "Common periods")}>
        {[3, 6, 12].map(months => <Button key={months} type="button" size="compact"
          disabled={disabled} aria-pressed={value.months === months}
          variant={value.months === months ? 'secondary' : 'outline'}
          onClick={() => onMonths(String(months))}>{uiText(`${months} 个月`, `${months} months`)}</Button>)}
      </div>
      {amountField}
      {issue && (saved || issue.code === 'missing_rate') && <p className="m-0 text-min text-warn">
        {issue.code === 'missing_rate' && saved ? uiText("预付用途已保存，摊销金额按正式计价后确定。", "Prepayment saved. Amortization will be finalized at valuation.") : issue.detail}
      </p>}
      {plan ? <Plan key={trial.ready?.scope.key} plan={plan}/>
        : trial.pending ? <CakeWait compact label={uiText("正在试算…", "Calculating…")} />
        : trial.error ? <div className="flex flex-wrap items-center gap-2 text-min text-warn" role="status">
          {trial.error}
          <Button type="button" size="compact" variant="outline" onClick={trial.retry}>{uiText("重试试算", "Retry preview")}</Button>
        </div>
        : preview ? (
        <div className="space-y-1 text-min text-ink-2" data-prepaid-preview>
          <p className="m-0">{preview.estimated ? uiText("预付金额估算", "Estimated prepayment") : uiText("预付金额", "Prepaid amount")}{' '}
            <Amount raw={preview.cost} ccy={preview.currency} tone="none" align="none" />
          </p>
          <p className="m-0">{uiText("摊销期间", "Amortization period")} {preview.start_month}
            {preview.end_month !== preview.start_month && <> {uiText("至", "to")} {preview.end_month}</>}
          </p>
          <p className="m-0 flex flex-wrap gap-x-3 gap-y-1">
            <span>{uiText("首期", "First period")} <Amount raw={preview.first_amount} ccy={preview.currency} tone="none" align="none" /></span>
            {value.months > 1 && <span>{uiText("末期", "Final period")} <Amount raw={preview.last_amount} ccy={preview.currency} tone="none" align="none" /></span>}
          </p>
        </div>
      ) : !issue && !saved && value.start_month < minimumMonth &&
        <p className="m-0 text-min text-neg">{uiText("开始使用的月份不能早于付款月。", "The service cannot start before the payment month.")}</p>}
    </div>
  )
}

function Plan({ plan }: { plan: PrepaidPlan }) {
  const { t } = useI18n()
  const [limit, setLimit] = useState(12)
  const summary = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const node = summary.current
    const fields = node?.closest('[data-prepaid-fields]')
    if (node && fields?.contains(document.activeElement)) scrollElementIntoView(node, { block: 'nearest' })
  }, [])
  const amount = (raw: string) => <Amount raw={raw} ccy={plan.currency} tone="none" align="none"/>
  return <div ref={summary} className="min-w-0 space-y-2 pt-1 text-sm" data-prepaid-preview aria-live="polite">
    <p className="m-0 font-bold">{plan.estimated ? t('分摊试算（估算汇率）', 'Preview at estimated rates') : t('分摊试算', 'Expense preview')}</p>
    <p className="m-0 flex flex-wrap items-baseline gap-x-4 gap-y-1">
      <span>{t('预付总额', 'Prepaid')} {amount(plan.cost)}</span>
      <span>{plan.first_amount === plan.last_amount ? t('每月费用', 'Monthly expense') : t('首月费用', 'First month')} {amount(plan.first_amount)}</span>
      {plan.first_amount !== plan.last_amount && <span>{t('末月费用', 'Last month')} {amount(plan.last_amount)}</span>}
    </p>
    <p className="m-0 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-ink-2">
      {plan.payment_month !== plan.start_month && <span>{t('付款月费用', 'Payment month expense')} {amount(plan.payment_expense)}</span>}
      <span>{plan.payment_month} {t('月末待摊', 'remaining at month-end')} {amount(plan.payment_remaining)}</span>
    </p>
    <details>
      <summary className="w-fit cursor-pointer font-bold text-forest">{t('逐月明细', 'Monthly breakdown')}　{plan.start_month}
        {plan.end_month !== plan.start_month && ' – ' + plan.end_month}</summary>
      <div className="mt-2 max-h-60 overflow-auto">
        <table className="w-full text-right text-min tnum">
          <thead className="sticky top-0 bg-bg text-ink-3">
            <tr><th className="py-1 text-left">{t('月份', 'Month')}</th><th>{t('当月费用', 'Expense')}</th>
              <th>{t('月末待摊', 'Remaining')} ({plan.currency})</th></tr>
          </thead>
          <tbody>{plan.periods.slice(0, limit).map(row => <tr key={row.month}>
            <td className="py-1 text-left">{row.month}</td>
            <td><Amount raw={row.expense} tone="none" weight="normal"/></td>
            <td><Amount raw={row.remaining} tone="none" weight="normal"/></td>
          </tr>)}</tbody>
        </table>
        {limit < plan.periods.length && <Button type="button" size="compact" variant="ghost"
          onClick={() => setLimit(old => old + 12)}>{t('查看更多月份', 'Show more months')}</Button>}
      </div>
    </details>
  </div>
}
