import { useI18n } from "../../i18n"
import { Fragment, useRef, useState } from 'react'
import type { InitDraft, Initialization, InitPolicy } from '../../api/initializationTypes'
import { Amount } from '../Amount'
import { Collapse, CollapseChevron } from '../Collapse'
import { Field, fieldInvalidProps } from '../Field'
import { MonthInput } from '../MonthInput'
import { Banner } from '../layout/Banner'
import { Section } from '../layout/Section'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'
import { MONTH_RE, monthDates, shiftMonth } from '../../lib/datePeriod'
import { policyChoiceLabel, policyItemLabel } from '../../lib/policyLanguage'
import { formErrorAttrs } from '../../lib/form'

const LEGACY_LABELS = {
  fixed_assets_treatment: '固定资产购置处理', capitalize_min: '固定资产确认门槛', crypto_measurement: '加密资产计量',
}
const LEGACY_CHOICES: Record<string, string> = {
  capitalize: '按期折旧', expense: '一次性计入费用', fair_value: '公允价值法', cost: '成本法',
}
type ChoiceField = Exclude<keyof InitPolicy, 'capitalize_min'>
type Props = {
  draft: InitDraft
  server: Initialization
  issues: Initialization['issues']
  onChange: (update: (old: InitDraft) => InitDraft) => void
}
function policyField(server: Initialization, field: keyof InitPolicy) {
  return server.policy_overview?.editable.find(row => row.field === field)
}
function fieldLabel(server: Initialization, field: keyof InitPolicy) {
  return policyField(server, field)?.label ?? LEGACY_LABELS[field]
}
function choices(server: Initialization, field: ChoiceField) {
  return policyField(server, field)?.options ?? server.limits.policy_options[field].map(value => ({
    value, label: LEGACY_CHOICES[value] ?? '未识别的选项',
  }))
}

export function openingDate(month: string) {
  return MONTH_RE.test(month) ? monthDates(shiftMonth(month, -1)).to : ''
}

const categoryNames: Record<string, string> = {
  '餐饮': 'Dining', '商超便利': 'Groceries', '交通出行': 'Transport',
  '通讯缴费': 'Utilities', '订阅与数字服务': 'Subscriptions',
}

const rowClass = 'grid min-h-[4.625rem] w-full min-w-0 grid-cols-[minmax(0,1fr)_auto] content-center items-center gap-x-3 gap-y-1 text-left text-table text-ink-2 @min-[28rem]/settings:min-h-[3.875rem] @min-[28rem]/settings:grid-cols-[min(15rem,37%)_minmax(0,1fr)_auto] @min-[28rem]/settings:text-body'
const actionClass = rowClass + ' cursor-pointer rounded-input hover:text-forest focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright'
const detailGrid = 'grid min-w-0 items-start gap-x-6 gap-y-5 pt-2 pb-4 @min-[28rem]/settings:grid-cols-2'

function RowText({ label, value, open }: { label: string; value: string; open?: boolean }) {
  return <>
    <span className="min-w-0 text-body font-bold text-ink">{label}</span>
    <span className="col-start-1 row-start-2 min-w-0 wrap-anywhere @min-[28rem]/settings:col-start-2 @min-[28rem]/settings:row-start-1">{value}</span>
    {open !== undefined && <CollapseChevron open={open} className="col-start-2 row-span-2 row-start-1 size-4.5 justify-self-end @min-[28rem]/settings:col-start-3 @min-[28rem]/settings:row-span-1"/>}
  </>
}

function StartMonth({ value, max, error, onChange }: {
  value: string; max: string; error?: string; onChange: (month: string) => void
}) {
  const { t } = useI18n()
  const label = t('开始月份', 'First month')
  return <Section>
    <div className={rowClass}>
      <span className="text-body font-bold text-ink">{label}</span>
      <div className="col-start-1 row-start-2 w-fit @min-[28rem]/settings:col-start-2 @min-[28rem]/settings:row-start-1">
        <MonthInput label={label} value={value} max={max} invalid={Boolean(error)} onChange={onChange}/>
      </div>
    </div>
    {error && <p {...formErrorAttrs} id="init-month-error" tabIndex={-1} className="m-0 text-table text-neg">{error}</p>}
  </Section>
}

export function StarterRules({ server, compact = false }: { server: Initialization; compact?: boolean }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const groups = server.starter_rules ?? []
  const count = groups.reduce((total, group) => total + group.names.length, 0)
  if (compact) return count ? <p className="m-0 text-sm text-ink-2">{t(`${count} 条默认分类规则`, `${count} default categorization rules`)}</p> : null
  const label = t('分类规则', 'Categorization rules')
  if (!count) return <div className={rowClass}><RowText label={label} value={t('无默认规则', 'No default rules')}/></div>
  return <Section>
    <button type="button" data-starter-rules className={actionClass} aria-expanded={open}
      aria-controls="init-rules" onClick={() => setOpen(!open)}>
      <RowText label={label} value={t(`${count} 条默认规则`, count === 1 ? '1 default rule' : `${count} default rules`)} open={open}/>
    </button>
    <div id="init-rules"><Collapse open={open}>
      <dl className={factsGrid + ' pt-1 pb-4'}>{groups.map(group => <Fragment key={group.category}>
        <dt className="text-ink-3">{t(group.category, categoryNames[group.category] ?? group.category)}</dt>
        <dd className="m-0 min-w-0 wrap-anywhere">{group.names.join(t('、', ', '))}</dd>
      </Fragment>)}</dl>
    </Collapse></div>
  </Section>
}

export const factsGrid = 'm-0 grid grid-cols-[fit-content(45%)_minmax(0,1fr)] items-baseline gap-x-4 gap-y-2 text-table sm:gap-x-8'
function Thresholds({ rows }: { rows: {currency: string; amount: string}[] }) {
  return <span className="inline-flex flex-wrap gap-x-4 gap-y-1">{rows.map(row =>
    <Amount key={row.currency} raw={row.amount} ccy={row.currency} weight="normal" align="none"/>)}</span>
}
function otherThresholds(server: Initialization, currency: string) {
  const amounts = server.limits.capitalize_min
  if (!amounts) return server.policy_overview?.other_capitalize_min ?? []
  return Object.entries(amounts).filter(([code]) => code !== currency).map(([currency, amount]) => ({ currency, amount }))
}

export function PolicyFacts({ server, draft }: Pick<Props, 'server' | 'draft'>) {
  const { t } = useI18n()
  const currency = draft.functional_currency ?? server.limits.functional_currency
  const policy = draft.policy
  const valueLabel = (field: ChoiceField) => policyChoiceLabel(policy[field],
    choices(server, field).find(row => row.value === policy[field])?.label ?? t('待核对', 'Check value'), t)
  return <dl className={factsGrid}>
    <dt className="text-ink-3">{policyItemLabel('fixed_assets.treatment', fieldLabel(server, 'fixed_assets_treatment'), t)}</dt><dd className="m-0">{valueLabel('fixed_assets_treatment')}</dd>
    {policy.fixed_assets_treatment === 'capitalize' && <>
      <dt className="text-ink-3">{policyItemLabel('fixed_assets.capitalize_min', fieldLabel(server, 'capitalize_min'), t)}</dt>
      <dd className="m-0"><Thresholds rows={[{ currency, amount: policy.capitalize_min }, ...otherThresholds(server, currency)]}/></dd>
    </>}
    <dt className="text-ink-3">{policyItemLabel('crypto.measurement', fieldLabel(server, 'crypto_measurement'), t)}</dt><dd className="m-0">{valueLabel('crypto_measurement')}</dd>
  </dl>
}

function balanceName(account: string, target: string) {
  return target === account || target.startsWith(account + ' ') ? target : account + ' ' + target
}
function optionName(server: Initialization, row: InitDraft['opening_balances'][number]) {
  const option = server.account_options.find(item => item.draft_id === row.draft_id)
  const target = option?.balance_targets.find(item => item.key === row.target_key)
  return option && target ? balanceName(option.label, target.label) : '账户或余额项目待核对'
}
export function BalanceFacts({ server, draft }: Pick<Props, 'server' | 'draft'>) {
  const { t } = useI18n()
  return <ul className="m-0 grid list-none gap-3 p-0 text-table">
    {draft.managed_accounts?.map(account => <li key={account.draft_id} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
      <span className="min-w-0 wrap-anywhere">{account.name} {account.product === 'credit_card' ? t('欠款', 'Debt') : t('余额', 'Balance')}
        <span className="block text-ink-2">{t(`${account.start_date} 期初`, `At the start of ${account.start_date}`)}</span>
      </span>
      {account.opening_balance == null || account.opening_balance === ''
        ? <span>{t('待补', 'Pending')} ({account.currency})</span>
        : <Amount raw={account.opening_balance} ccy={account.currency} weight="normal" overflow="scroll"/>}
    </li>)}
    {draft.opening_balances.map((row, index) =>
      <li key={index} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="min-w-0 wrap-anywhere">{optionName(server, row)}</span>
        <Amount raw={row.amount} ccy={row.currency} weight="normal" overflow="scroll"/>
      </li>)}
  </ul>
}

function carriedValue(value: string) {
  const labels: Record<string, string> = {
    '直线法': 'Straight line', '双倍余额递减法': 'Double declining balance',
    '加权平均': 'Weighted average', '先进先出': 'FIFO', '未设置': 'Not set',
  }
  return labels[value] ?? value.replace(/ 个月$/, ' months')
}

export function InitializationSettings({ draft, server, issues, onChange }: Props) {
  const { t: uiText, locale } = useI18n()
  const [editing, setEditing] = useState(false)
  const [balances, setBalances] = useState(false)
  const [carried, setCarried] = useState(false)
  const error = (field: string) => issues.find(row => row.field === field)?.detail
  const policyError = issues.some(row => row.field.startsWith('policy.'))
  const managed = draft.managed_accounts ?? []
  const balanceError = issues.some(row => row.field.startsWith('opening_balances') || /^managed_accounts\.\d+\.opening_balance$/.test(row.field))
  const showPolicy = editing || policyError, showBalances = balances || balanceError
  const currency = draft.functional_currency ?? server.limits.functional_currency
  const thresholds = useRef<Record<string, string>>({})
  const setCurrency = (next: string | null) => {
    if (!next || next === currency) return
    thresholds.current[currency] = draft.policy.capitalize_min
    const capitalize_min = thresholds.current[next] ?? server.limits.capitalize_min?.[next] ?? ''
    if (!capitalize_min && draft.policy.fixed_assets_treatment === 'capitalize') setEditing(true)
    onChange(old => ({ ...old, functional_currency: next, policy: { ...old.policy, capitalize_min } }))
  }
  const asOf = openingDate(draft.start_month)
  const other = otherThresholds(server, currency)
  const defaults = server.policy_overview?.carried_settings ?? []
  const legacyOptions = server.account_options.filter(option => !managed.some(row => row.draft_id === option.draft_id))
  const hasTargets = legacyOptions.some(option => option.balance_targets.some(target => target.currencies.length))
  const changePolicy = (patch: Partial<InitPolicy>) => onChange(old => ({ ...old, policy: { ...old.policy, ...patch } }))
  const choice = (field: ChoiceField) => {
    const key = field === 'fixed_assets_treatment' ? 'fixed_assets.treatment' : 'crypto.measurement'
    const label = policyItemLabel(key, fieldLabel(server, field), uiText)
    const items = choices(server, field).map(row => ({...row, label: policyChoiceLabel(row.value, row.label, uiText)}))
    return <Field label={label} error={error('policy.' + field)}>
      <Select items={items} value={draft.policy[field]} onValueChange={value => { if (value) changePolicy({ [field]: value }) }}>
        <SelectTrigger className="w-full" aria-label={label} {...fieldInvalidProps(Boolean(error('policy.' + field)) || undefined)}><SelectValue/></SelectTrigger>
        <SelectContent>{items.map(row => <SelectItem key={row.value} value={row.value}>{row.label}</SelectItem>)}</SelectContent>
      </Select>
    </Field>
  }
  const currencyLabel = uiText('记账本位币', 'Functional currency')
  const names = new Intl.DisplayNames(locale, { type: 'currency', fallback: 'none' })
  const currencies = server.limits.currencies.map(value => {
    const name = /^[A-Z]{3}$/.test(value) && names.of(value)
    return { value, label: name ? uiText(`${name}（${value}）`, `${name} (${value})`) : value }
  })
  const policy = draft.policy
  const baseline = server.defaults.policy
  const defaultThreshold = server.limits.capitalize_min ? server.limits.capitalize_min[currency] : baseline.capitalize_min
  const unchanged = policy.fixed_assets_treatment === baseline.fixed_assets_treatment
    && policy.crypto_measurement === baseline.crypto_measurement
    && (policy.fixed_assets_treatment !== 'capitalize' || policy.capitalize_min === defaultThreshold)
  const count = draft.opening_balances.length + managed.filter(account => account.opening_balance != null && account.opening_balance !== '').length
  const balanceLabel = uiText('期初余额', 'Opening balances')
  const balanceSummary = balanceError ? uiText('待核对', 'Check balances') : count
    ? uiText(`已填写 ${count} 项`, count === 1 ? '1 balance entered' : `${count} balances entered`)
    : uiText('选填', 'Optional')
  const policySummary = policyError ? uiText('待核对', 'Check policies') : unchanged
    ? uiText('使用默认设置', 'Using defaults') : uiText('已自定义', 'Customized')
  return <div data-initial-settings className="@container/settings min-w-0">
    <StartMonth value={draft.start_month} max={server.defaults.start_month} error={error('start_month')}
      onChange={start_month => onChange(old => ({ ...old, start_month }))}/>
    <Section>
      <div className={rowClass}>
        {server.limits.functional_currency_editable && currencies.length > 1 ? <>
          <span className="text-body font-bold text-ink">{currencyLabel}</span>
          <div className="col-start-1 row-start-2 min-w-0 @min-[28rem]/settings:col-start-2 @min-[28rem]/settings:row-start-1">
            <Select items={currencies} value={currency} onValueChange={setCurrency} wrapLabels>
              <SelectTrigger className="max-w-full" aria-label={currencyLabel} {...fieldInvalidProps(Boolean(error('functional_currency')) || undefined)}><SelectValue/></SelectTrigger>
              <SelectContent align="start" className="w-max max-w-(--available-width)">
                {currencies.map(row => <SelectItem key={row.value} value={row.value}>{row.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
        </> : <RowText label={currencyLabel} value={currencies.find(row => row.value === currency)?.label ?? currency}/>}
      </div>
      {error('functional_currency') && <p {...formErrorAttrs} className="m-0 text-table text-neg">{error('functional_currency')}</p>}
    </Section>
    {(hasTargets || managed.length > 0 || count > 0 || balanceError) && <Section>
      <button type="button" className={actionClass} aria-expanded={showBalances} aria-controls="init-balances"
        aria-disabled={balanceError} onClick={() => { if (!balanceError) setBalances(!showBalances) }}>
        <RowText label={balanceLabel} value={balanceSummary} open={showBalances}/>
      </button>
      <div id="init-balances"><Collapse open={showBalances}><div className="pt-2 pb-4">
        {managed.length > 0 && <div className={detailGrid}>{managed.map((account, index) => {
          const credit = account.product === 'credit_card'
          const label = `${account.name} ${credit ? uiText('期初欠款', 'Opening debt') : uiText('期初余额', 'Opening balance')} (${account.currency})`
          const hint = credit
            ? uiText(`${account.start_date} 期初（正数为欠款）`, `Start of ${account.start_date} (positive debt)`)
            : uiText(`${account.start_date} 期初`, `At the start of ${account.start_date}`)
          return <Field key={account.draft_id} label={label} hint={hint} error={error(`managed_accounts.${index}.opening_balance`)}>
            <Input inputMode="decimal" value={account.opening_balance ?? ''} placeholder={uiText('待补', 'Pending')} onChange={event => {
              const opening_balance = event.target.value || null
              onChange(old => ({ ...old, managed_accounts: old.managed_accounts?.map(row =>
                row.draft_id === account.draft_id ? { ...row, opening_balance } : row) }))
            }}/>
          </Field>
        })}</div>}
        {asOf && hasTargets && <p className="mt-0 mb-2 text-table text-ink-2">{uiText(`截至 ${asOf}`, `As of ${asOf}`)}</p>}
        {hasTargets && <div className={detailGrid}>{legacyOptions.flatMap(option => option.balance_targets.flatMap(target => target.currencies.map(ccy => {
          const matches = (row: InitDraft['opening_balances'][number]) => row.draft_id === option.draft_id && row.target_key === target.key && row.currency === ccy
          const index = draft.opening_balances.findIndex(matches)
          return <Field key={[option.draft_id, target.key, ccy].join('/')} label={balanceName(option.label, target.label) + uiText(`（${ccy}）`, ` (${ccy})`)} error={error('opening_balances.' + index + '.amount')}>
            <Input value={draft.opening_balances[index]?.amount ?? ''} inputMode="decimal" placeholder={uiText("未录入", "Not entered")} onChange={event => {
              const amount = event.target.value
              onChange(old => {
                const entries = old.opening_balances
                const next = !amount ? entries.filter(row => !matches(row)) : entries.some(matches)
                  ? entries.map(row => matches(row) ? { ...row, amount } : row)
                  : [...entries, { draft_id: option.draft_id, target_key: target.key, currency: ccy, amount }]
                return { ...old, opening_balances: next }
              })
            }}/>
          </Field>
        })))}</div>}
        {draft.opening_balances.map((row, index) => {
          const field = 'opening_balances.' + index
          const issue = issues.find(issue => issue.field === field || issue.field.startsWith(field + '.') && issue.field !== field + '.amount')
          const available = legacyOptions.some(option => option.draft_id === row.draft_id && option.balance_targets.some(target => target.key === row.target_key && target.currencies.includes(row.currency)))
          if (available && !issue) return null
          return <Banner tone="warn" key={index} {...formErrorAttrs}>{issue?.detail ?? uiText("期初余额的账户或币种已变更。", "Opening account or currency changed.")}{' '}
            <Button type="button" size="sm" variant="outline" onClick={() => onChange(old => ({ ...old, opening_balances: old.opening_balances.filter((_, at) => at !== index) }))}>{uiText("移除此项", "Remove item")}</Button>
          </Banner>
        })}
      </div></Collapse></div>
    </Section>}
    <Section className="mt-3 @min-[28rem]/settings:mt-[1.375rem]">
      <button type="button" className={actionClass} aria-expanded={showPolicy} aria-controls="init-policy"
        aria-disabled={policyError} onClick={() => { if (!policyError) setEditing(!showPolicy) }}>
        <RowText label={uiText('会计政策', 'Accounting policies')} value={policySummary} open={showPolicy}/>
      </button>
      <div id="init-policy"><Collapse open={showPolicy}>
        <div className={detailGrid}>
          {choice('fixed_assets_treatment')}
          {(draft.policy.fixed_assets_treatment === 'capitalize' || error('policy.capitalize_min')) && <Field label={policyItemLabel('fixed_assets.capitalize_min', fieldLabel(server, 'capitalize_min'), uiText) + uiText(`（${currency}）`, ` (${currency})`)} error={error('policy.capitalize_min')}>
            <Input inputMode="decimal" value={draft.policy.capitalize_min} onChange={event => changePolicy({ capitalize_min: event.target.value })}/>
          </Field>}
          {choice('crypto_measurement')}
          {draft.policy.fixed_assets_treatment === 'capitalize' && other.length > 0 &&
            <div className="grid content-start gap-2"><span className="text-min text-ink-3">{uiText("其他币种确认门槛", "Thresholds in other currencies")}</span><Thresholds rows={other}/></div>}
        </div>
        {defaults.length > 0 && <div className="pb-4">
          <Button type="button" size="sm" variant="link" className="h-auto min-h-9 max-w-full px-0 text-left text-table whitespace-normal" aria-expanded={carried} aria-controls="init-policy-defaults" onClick={() => setCarried(!carried)}>
            <CollapseChevron open={carried}/>{uiText("折旧与投资成本设置", "Depreciation and investment costs")}
          </Button>
          <div id="init-policy-defaults"><Collapse open={carried}><div className="pt-3">
            <dl className={factsGrid}>{defaults.map(row => <Fragment key={row.key}><dt className="text-ink-3">{policyItemLabel(row.key, row.label, uiText)}</dt><dd className="m-0">{uiText(row.display_value, carriedValue(row.display_value))}</dd></Fragment>)}</dl>
          </div></Collapse></div>
        </div>}
      </Collapse></div>
    </Section>
    <StarterRules server={server}/>
  </div>
}
