import { Badge } from '../ui/badge'
import { useRef, useState, useSyncExternalStore } from 'react'
import { readContext, subscribeReads } from '../../api/readCache'
import { useRead } from '../../api/useRead'
import { directoryPath, statementFormats, available } from '../../api/statementFormats'
import { StatementFormats, localVersion, newerForAccount } from './StatementFormats'
import { formatLabel } from './FormatTrial'
import { statementSources } from '../../api/statementSources'
import { ApiError, publicErrorMessage } from '../../api/errors'
import type { StatementSourceProvider } from '../../api/types'
import { useI18n } from '../../i18n'
import { appHref } from '../../lib/correctionUi'
import { enterSubmits } from '../../lib/form'
import { navigate } from '../../router'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { localMonth, MonthInput } from '../MonthInput'

type BindingProps = {
  accountId: string
  embedded?: boolean
  formats?: boolean
  providers: StatementSourceProvider[]
  disabled: boolean
  onChanged: () => void
}

export function usableSources(accountId: string, providers: StatementSourceProvider[]) {
  return providers.filter(row => row.binding
    ? row.binding.account_id === accountId
    : row.available !== false && !row.local_mapping && row.currencies?.length !== 0
      && (!row.community_csv || Boolean(row.institution)))
}

export function StatementSourceBinding(props: BindingProps) {
  const context = useSyncExternalStore(subscribeReads, readContext)
  const providers = usableSources(props.accountId, props.providers)
  if (!props.accountId) return null
  const linked = providers.find(row => row.binding)
  if (props.formats && (!linked || linked.community_csv || linked.binding && 'format_id' in linked.binding)) {
    const native = providers.filter(row => !row.community_csv && !row.local_mapping && !row.binding)
    return <AccountFormats key={JSON.stringify([context, props.accountId])} {...props} legacy={linked} native={native}/>
  }
  if (!providers.length) return null
  const binding = linked?.binding
  const revision = binding && 'revision' in binding ? [binding.revision, binding.can_edit] : null
  const options = providers.map(row => [row.id, row.identity_required, row.currencies, row.available, row.local_mapping, row.institution])
  return <Binding key={JSON.stringify([context, props.accountId, linked?.id, revision, options])} {...props} providers={providers} />
}

function AccountFormats({ accountId, disabled, onChanged, legacy, native, embedded }: BindingProps & {
  legacy?: StatementSourceProvider
  native: StatementSourceProvider[]
}) {
  const { t } = useI18n()
  const { data, error, retry } = useRead(directoryPath, statementFormats.read)
  const target = data?.accounts.find(a => a.account_id === accountId)
  const binding = target?.binding
  const row = binding && data?.formats.find(f => f.format_id === binding.format_id)
  const active = row && row.installed_revision === binding?.mapping_revision ? localVersion(row) : row
  const withdrawn = binding?.withdrawn ?? (row?.installed_revision === binding?.mapping_revision ? row?.installed_withdrawn : row?.withdrawn)
  const current = !withdrawn && (binding?.confirmed_format || row && (available(row) || row.revision !== binding?.mapping_revision))
  const update = row && available(row) && newerForAccount(row, target)
  const pending = !binding && target?.pending_format
  const button = { mode:'account' as const, accountId, disabled, onChanged }
  if (!target && legacy) return <Binding accountId={accountId} providers={[legacy]} embedded={embedded} disabled={disabled} onChanged={onChanged}/>
  return <div className="contents">
    <div className={binding ? 'flex w-full min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 pb-1 text-table' : 'text-table'}>
      {binding && !embedded && <span className="text-ink-3">{t('账单格式', 'Statement format')}</span>}
      {!data && !error ? <span>{t('正在读取…', 'Loading…')}</span> : binding ? <>
        {!embedded && <span className="min-w-0 wrap-anywhere">{binding.confirmed_format || (active ? formatLabel(active, t) : t('原账单格式', 'Previous format'))}</span>}
        {(!embedded || (target?.currencies.length ?? 0) > 1 && !binding.confirmed_format) && <span>{binding.currency}</span>}
        {embedded && !binding.stop_month && <span>{t('自动导入','Automatic import')}</span>}
        <span>{t('从 ' + binding.start_month + ' 起', 'From ' + binding.start_month)}</span>
        {binding.stop_month && <span>{t('从 ' + binding.stop_month + ' 起手动记录', 'Manual from ' + binding.stop_month)}</span>}
        {!current && !binding.stop_month && <span className="text-warn">
          {withdrawn ? t('已撤回', 'Withdrawn') : t('暂时无法自动导入', 'Automatic import unavailable')}
        </span>}
      </> : !error && <Badge variant="mut">{target?.stop_month
        ? t('从 ' + target.stop_month + ' 起手动记录', 'Manual from ' + target.stop_month)
        : t('手动记录', 'Manual entry')}</Badge>}
    </div>
    {error && <div role="alert" className="flex flex-wrap items-center gap-2 text-neg">
      {t('关联读取失败。', 'Could not load the link.')}
      <Button type="button" size="sm" variant="outline" onClick={() => retry()}>{t('重新读取', 'Reload')}</Button>
    </div>}
    <div className="contents">
      <StatementFormats hidden={!pending} {...button} initial="pending" label={t('预览并关联', 'Preview and link')}/>
      <StatementFormats hidden={!update} {...button} initial="update" label={t('预览新版', 'Preview update')}/>
      <StatementFormats hidden={!(binding && !current)} {...button} initial="check" label={t('检查更新', 'Check for updates')}/>
      <StatementFormats {...button} maintenance={embedded} label={embedded ? t('管理账单来源','Manage statement source') : undefined}/>
      <StatementFormats hidden={!(binding && !binding.stop_month)} {...button} initial="stop" label={t('停用自动导入', 'Stop automatic import')}/>
      {!binding && !legacy && native.length > 0 && <Binding accountId={accountId} providers={native} embedded={embedded} disabled={disabled} onChanged={onChanged}/>}
    </div>
  </div>
}

function Binding({ accountId, providers, disabled, onChanged, embedded }: BindingProps) {
  const { t } = useI18n()
  const [editing, setEditing] = useState(false)
  const [providerId, setProviderId] = useState<string | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [saved, setSaved] = useState<StatementSourceProvider | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const sending = useRef(false)
  const identity = useRef<HTMLInputElement>(null)
  const [hasIdentity, setHasIdentity] = useState(false)
  const name = (row: StatementSourceProvider) => {
    const institution = row.institution
    if (institution && !row.local_mapping && row.available !== false) {
      return [t(institution.name, institution.name_en), t(institution.export_name, institution.export_name_en)].join(' ')
    }
    if (row.binding && (row.community_csv || row.local_mapping || 'format_id' in row.binding || row.available === false)) {
      return row.product === 'credit_card' ? t('信用卡账单', 'Credit card statements') : t('银行账单', 'Bank statements')
    }
    return t(row.name, row.name_en || row.name)
  }
  const [stale, setStale] = useState(false)
  const attached = saved ?? providers.find(row => row.binding?.account_id === accountId)
  const binding = attached?.binding
  const [context] = useState(readContext)
  const reset = () => { setValues({}); setError(''); setHasIdentity(false) }

  const revision = binding && 'can_edit' in binding && binding.can_edit
    && !attached?.local_mapping && attached?.available !== false ? binding.revision : null
  if (attached && binding && !editing) {
    const upload = attached.available === false ? null : appHref(attached.upload_href)
    return <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-statement-binding
      data-n26-binding={'iban_confirmed' in binding || undefined}>
      {!embedded && <span className="min-w-0 wrap-anywhere">{t('已关联', 'Linked')} {name(attached)}</span>}
      <span className="text-ink-3">{t('首期', 'First month')} {binding.start_month}</span>
      {'currency' in binding && binding.currency && (!embedded || (attached.currencies?.length ?? 0) > 1) && <span>{binding.currency}</span>}
      {attached.available === false &&
        <span className="text-ink-3">{t('自动导入不可用，已收账单保留。', 'Auto-import unavailable. Existing statements kept.')}</span>}
      {'iban_confirmed' in binding && binding.iban_confirmed && binding.iban_tail &&
        <span className="text-ink-3">{t('已确认 IBAN 尾号', 'Confirmed IBAN ending in')} {binding.iban_tail}</span>}
      {revision && !stale && <Button type="button" size="sm" variant="outline" disabled={disabled}
        onClick={() => { setValues({ start_month: binding.start_month }); setEditing(true) }}>
        {t('更正关联', 'Correct link')}
      </Button>}
      {stale && <>
        <span role="alert" className="text-warn">{t('关联或原件已变更，请重新核对。', 'Link or original changed. Check again.')}</span>
        <Button type="button" size="sm" variant="outline" onClick={onChanged}>{t('重新读取账户', 'Reload account')}</Button>
      </>}
      {upload && !stale && <Button type="button" size="sm" variant="outline" onClick={() => navigate(upload)}>
        {t('上传首期账单', 'Upload the first statement')}
      </Button>}
    </div>
  }
  if (!editing) return <Button type="button" size="sm" variant="outline" disabled={disabled}
    onClick={() => setEditing(true)}>{t('关联账单来源', 'Link statement source')}</Button>

  const provider = attached ?? (providerId === null && providers.length === 1
    ? providers[0] : providers.find(row => row.id === providerId))
  const fields = (provider?.needs ?? []).filter(field => field.key !== 'currency' &&
    !(field.key === 'identity' && provider?.identity_required === false))
  const currencies = provider?.currencies
  const currency = currencies?.length === 1 ? currencies[0] : currencies?.find(code => code === values.currency)
  const input = (field: typeof fields[number]) => values[field.key] ?? (field.type === 'month' ? localMonth() : '')
  const ready = Boolean(provider && (!currencies || currency) && (!provider.identity_required || hasIdentity)
    && (!binding || revision) && fields.every(field => field.type === 'month'
    ? field.optional || input(field)
    : field.type === 'text' && field.key === 'identity' && (field.optional || hasIdentity)))
  const submit = async () => {
    if (sending.current || disabled || !provider || !ready || context !== readContext()) return
    const identifier = identity.current?.value
    if (identity.current && !identifier?.trim()) return
    sending.current = true; setBusy(true); setError('')
    try {
      const body = Object.fromEntries(fields.map(field =>
        [field.key, field.key === 'identity' ? identifier ?? '' : input(field)]))
      if (currency) body.currency = currency
      if (revision) body.expected_binding = revision
      const out = await statementSources.attach(accountId, provider.id, body)
      if (out.provider.id !== provider.id || out.provider.binding?.account_id !== accountId)
        throw new Error('Unexpected statement binding')
      setSaved({ ...provider, ...out.provider })
      reset()
      setEditing(false)
      onChanged()
    } catch (failure) {
      if (revision && failure instanceof ApiError && failure.status === 409
          && (failure.body as {field?: string} | null)?.field === 'expected_binding') {
        reset()
        setEditing(false)
        setStale(true)
        return
      }
      const fallback = t('关联失败，请核对来源和账户。', 'Check the statement source and account.')
      const detail = publicErrorMessage(failure, '')
      setError(detail && !(identifier && detail.includes(identifier)) ? t(detail, fallback) : fallback)
    } finally { sending.current = false; setBusy(false) }
  }
  const items = providers.map(row => ({value: row.id, label: name(row)}))
  return <form {...enterSubmits(() => void submit(), busy || disabled || !ready)}
    className="min-w-0 space-y-2" autoComplete="off" data-statement-binding-form
    data-n26-binding-form={provider && !provider.product && !fields.some(field => field.key === 'identity') ? true : undefined}>
    <div className="flex flex-wrap items-end gap-2">
      {!attached && items.length > 1 ? <Field label={t('账单来源', 'Statement source')}>
        <Select size="compact" wrapLabels items={items} value={providerId} disabled={busy || disabled} onValueChange={value => {
          setProviderId(value); reset()
        }}>
          <SelectTrigger className="max-w-full" aria-label={t('账单来源', 'Statement source')}><SelectValue placeholder={t('选择来源', 'Select a source')} /></SelectTrigger>
          <SelectContent>{items.map(item => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
        </Select>
      </Field> : provider && <p className="m-0 min-w-0 self-center wrap-anywhere text-sm font-bold">{name(provider)}</p>}
      {currencies?.length === 1 ? <span className="self-center text-sm">{currency}</span> : currencies && <Field label={t('结算币种', 'Settlement currency')}>
        <FilterSelect value={currency ?? ''} items={currencies.map(code => ({ value: code, label: code }))}
          label={t('结算币种', 'Settlement currency')} disabled={busy || disabled || currencies.length < 2}
          placeholder={t('选择币种', 'Select currency')} onChange={code => {
            setValues(current => ({ ...current, currency: code })); setError('')
          }} />
      </Field>}
      {fields.map(field => {
        const label = t(field.name, field.name_en || field.name)
        if (field.type === 'text' && field.key === 'identity') return <Field key={provider?.id} label={label}>
          <Input ref={identity} type="password" size="compact" aria-label={label} autoComplete="off" autoCapitalize="none" spellCheck={false}
            disabled={busy || disabled} onChange={event => setHasIdentity(Boolean(event.target.value.trim()))} />
        </Field>
        if (field.type !== 'month') return null
        return <Field key={field.key} label={label}>
          <MonthInput size="compact" label={label} value={input(field)} disabled={busy || disabled}
            onChange={value => setValues(current => ({ ...current, [field.key]: value }))} />
        </Field>
      })}
      <Button type="submit" size="sm" disabled={busy || disabled || !ready} loading={busy}>
        {binding ? t('保存更正', 'Save correction') : t('关联到此账户', 'Link to this account')}
      </Button>
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => {
        setEditing(false); setProviderId(null); reset()
      }}>{t('取消', 'Cancel')}</Button>
    </div>
    {error && <p role="alert" className="m-0 text-sm text-neg">{error}</p>}
  </form>
}
