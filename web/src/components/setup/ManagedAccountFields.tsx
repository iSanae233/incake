import { useLayoutEffect, useRef, useState } from 'react'
import type { AccountRegistration, ManagedAccountDraft, ManagedAccountOptions, ManagedProduct, OpeningRegistration } from '../../api/accountRegistration'
import { StatementFormats } from './StatementFormats'
import type { ManagedInstitution } from '../../api/accountRegistration'
import { registerAccount } from '../../api/accountRegistration'
import { ApiError } from '../../api/errors'
import { readContext, savedView, saveView } from '../../api/readCache'
import { useI18n } from '../../i18n'
import { localDate } from '../../lib/datePeriod'
import { DateInput } from '../DateInput'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { Input } from '../ui/input'

type Capabilities = Pick<ManagedAccountOptions, 'products' | 'currencies' | 'institutions'>
export type ManagedValues = Omit<ManagedAccountDraft, 'product' | 'draft_id'> & { product: ManagedProduct | ''; note?: string }
export function useOtherAccount(start: string) {
  const [manual, setManual] = useState<ManagedValues | null>(null)
  const [picked, setPicked] = useState<ManagedInstitution>()
  const { t } = useI18n()
  const bankKey = useRef<string | undefined>(undefined)
  const chooseFormat = (format: ManagedInstitution) => {
    bankKey.current = undefined
    setPicked(format)
    setManual({ product: format.product, name: t(format.name, format.name_en),
      currency: '', start_date: start, opening_balance: null, statement_format: choiceOf(format) })
  }
  const previous = useRef<{ values: ManagedValues; bankKey?: string } | null>(null)
  const choose = (name: string, bank?: Pick<ManagedValues, 'start_date' | 'note'> & { key: string }) => {
    const saved = previous.current
    const resume = bank ? bank.key === saved?.bankKey
      : !saved?.bankKey && (!name || name === saved?.values.name.trim())
    const defaults = { name, start_date: bank?.start_date ?? start, note: bank?.note }
    bankKey.current = bank?.key
    setPicked(undefined)
    setManual(saved && resume ? { ...saved.values, ...(bank ? defaults : {}), statement_format: null } :
      { ...defaults, product: '', currency: '', opening_balance: null })
  }
  return {
    manual, setManual, choose, chooseFormat, picked, bankKey: bankKey.current,
    back: () => { previous.current = manual && { values: manual, bankKey: bankKey.current }; setManual(null) },
    reset: () => { previous.current = null; bankKey.current = undefined; setManual(null); setPicked(undefined) },
  }
}

function choiceOf({ provider, revision, mapping_sha256 }: ManagedInstitution) {
  return { provider, revision, mapping_sha256 }
}

export function managedReady(value: ManagedValues, options: Capabilities | undefined) {
  return Boolean(value.product && options?.products.includes(value.product) &&
    options.currencies.includes(value.currency) && value.name.trim() && value.start_date)
}

export function ManagedAccountFields({ value, options, disabled, onChange, opening = false, error, minDate, hideFormat }: {
  hideFormat?: boolean
  value: ManagedValues
  options: Capabilities
  disabled: boolean
  onChange: (values: ManagedValues) => void
  opening?: boolean
  error?: (key: string) => string | undefined
  minDate?: string
}) {
  const { t } = useI18n()
  const [chosen, setChosen] = useState<ManagedInstitution>()
  const ref = value.statement_format
  const method = ref && [chosen, ...options.institutions ?? []].find(item =>
    item?.provider === ref.provider && item.revision === ref.revision && item.mapping_sha256 === ref.mapping_sha256)
  const card = value.product === 'credit_card'
  const includesBalance = value.opening_balance != null && value.opening_balance.trim() !== ''
  const date = t('开始记账日', 'Start date')
  const purpose = t('账户类型', 'Account type')
  const unit = t('币种', 'Currency')
  const update = (patch: Partial<ManagedValues>) => onChange({ ...value, ...patch })
  const form = useRef<HTMLDivElement>(null)
  const chooseProduct = useRef(!value.product).current
  useLayoutEffect(() => {
    if (chooseProduct) form.current?.querySelector<HTMLElement>('[role=combobox]')?.focus({preventScroll:true})
  }, [chooseProduct])
  return <div ref={form} className="grid min-w-0 gap-3">
    <Field label={purpose} error={error?.('product')}>
      <FilterSelect size="default" label={purpose} className="w-full" value={value.product}
        disabled={disabled || includesBalance} placeholder={t('选择账户类型', 'Choose account type')}
        items={options.products.map(product => ({
          value: product,
          label: product === 'credit_card' ? t('信用卡', 'Credit card') : t('存款账户', 'Deposit account'),
        }))}
        onChange={product => {
          const selected = options.products.find(item => item === product)
          if (selected || !value.product) update({ product: selected ?? '', ...(selected !== value.product ? { statement_format: null } : {}) })
        }}/>
    </Field>
    <Field label={t('账户名称', 'Account name')} error={error?.('name')}>
      <Input data-init-name autoComplete="off" aria-required disabled={disabled} value={value.name}
        placeholder={t('如银行名称和账户用途', 'Bank name and account nickname')}
        onChange={event => update({ name: event.target.value })}/>
    </Field>
    <div className="grid min-w-0 gap-3 sm:grid-cols-2">
      <Field label={unit} error={error?.('currency')}>
        <FilterSelect size="default" label={unit} className="w-full" value={value.currency}
          disabled={disabled || includesBalance} placeholder={t('选择币种', 'Choose currency')}
          items={options.currencies.map(code => ({ value: code, label: code }))}
          onChange={currency => update({ currency })}/>
      </Field>
      <Field label={date} error={error?.('start_date')}>
        <DateInput label={date} value={value.start_date} disabled={disabled} min={minDate || undefined} max={localDate()}
          onChange={start_date => update({ start_date })}/>
      </Field>
    </div>
    {value.product && !hideFormat && <div className="flex min-w-0 flex-wrap items-center gap-2" data-registration-format>
      <div className="min-w-0 flex-1 basis-36">
        <span className="block text-min text-ink-3">{t('账单格式', 'Statement format')}</span>
        <span className="block wrap-anywhere text-sm">{method
          ? [t(method.name, method.name_en), t(method.export_name, method.export_name_en)].join(' ')
          : ref ? t('待关联', 'Pending link') : t('手动记录', 'Manual entry')}</span>
      </div>
      {ref && <Button type="button" variant="link" size="sm" disabled={disabled}
        onClick={() => update({ statement_format: null })}>{t('改为手动', 'Use manual entry')}</Button>}
      <StatementFormats mode="picker" product={value.product} currency={value.currency} disabled={disabled}
        label={ref ? t('更换格式', 'Change format') : undefined}
        onSelect={item => { setChosen(item); update({ statement_format: choiceOf(item) }) }}/>
    </div>}
    {error?.('statement_format') && <span role="alert" className="text-sm text-warn">{error('statement_format')}</span>}
    {opening && value.product && value.currency && <Field
      label={(card ? t('期初欠款', 'Opening amount owed') : t('期初余额', 'Opening balance')) + ' ' + value.currency}
      hint={card ? t('欠款填正数', 'Use a positive amount for debt') : undefined} error={error?.('opening_balance')}>
      <Input inputMode="decimal" autoComplete="off" disabled={disabled} value={value.opening_balance ?? ''}
        placeholder={t('待补', 'Pending')} onChange={event => update({ opening_balance: event.target.value || null })}/>
    </Field>}
  </div>
}

type Request = AccountRegistration | OpeningRegistration
export function useRegistration(onSaved: () => void, recoveryKey?: string) {
  const { t } = useI18n()
  const context = useRef(readContext()).current
  const active = useRef(false)
  useLayoutEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])
  const current = () => active.current && context === readContext()
  const pending = useRef<Request | null>(recoveryKey ? savedView<Request | null>(recoveryKey, null) : null)
  const remember = (request: Request | null) => {
    pending.current = request
    if (recoveryKey) saveView(recoveryKey, request)
  }
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(Boolean(pending.current))
  const [error, setError] = useState('')
  const submit = async (input: Omit<AccountRegistration, 'request_id'> | Omit<OpeningRegistration, 'request_id'>) => {
    if (running.current || !current()) return
    running.current = true
    setBusy(true)
    setError('')
    const request = pending.current ?? { ...input, request_id: crypto.randomUUID() }
    remember(request)
    try {
      const saved = await registerAccount(request)
      if (!current()) return
      remember(null)
      setUncertain(false)
      onSaved()
      return saved
    } catch (reason) {
      if (!current()) return
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) {
        remember(null)
        setUncertain(false)
        setError(reason.detail)
      } else {
        setUncertain(true)
        setError(t('保存结果待核实，请重试。', 'Retry to verify the save.'))
      }
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  return { busy, uncertain, error, submit, clearError: () => { if (!pending.current) setError('') } }
}
