import { useRef, useState, useSyncExternalStore } from 'react'
import { monthApi } from '../../api/months'
import { readContext, subscribeReads } from '../../api/readCache'
import type { CommunityFormat } from '../../api/sourceTypes'
import type { UploadChannelRow } from '../../api/types'
import { useI18n } from '../../i18n'
import { BASE, navigate } from '../../router'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { Combobox, ComboboxCollection, ComboboxContent, ComboboxEmpty, ComboboxInput, ComboboxItem, ComboboxList } from '../ui/combobox'
import { Input } from '../ui/input'
import { StatementPreviewPanel, type PreviewSelection, type LocalFormat } from './StatementPreview'
import { acceptsFile } from './uploadModel'

type Props = {
  month: string
  formats: CommunityFormat[]
  channels: UploadChannelRow[]
  disabled: boolean
  onChanged: (changed: boolean) => void
}

function FormatPicker({ formats, selected, onChange, disabled }: {
  formats: CommunityFormat[]; selected: string; onChange: (id: string) => void; disabled: boolean
}) {
  const { t } = useI18n()
  const names = formats.map(format => t(format.name, format.name_en || format.name))
  const labels = new Map(formats.map((format, index) => {
    const name = names[index]!
    return [format.id, names.indexOf(name) === names.lastIndexOf(name) ? name : name + ' ' + (format.format_id ?? format.id)]
  }))
  return <div className="flex min-w-0 flex-col gap-1.5">
    <span className="text-min text-ink-3">{t('CSV 格式', 'CSV format')}</span>
    <Combobox items={[...labels.keys()]} value={selected || null} disabled={disabled}
      itemToStringLabel={(id: string) => labels.get(id) ?? ''}
      onValueChange={value => onChange(typeof value === 'string' ? value : '')}
      onInputValueChange={(_, event) => {
        if (selected && (event.reason === 'input-change' || event.reason === 'clear-press')) onChange('')
      }}>
      <ComboboxInput aria-label={t('CSV 格式', 'CSV format')} className="w-full" disabled={disabled}
        placeholder={t('搜索账单格式', 'Search formats')} autoComplete="off" />
      <ComboboxContent>
        <ComboboxEmpty>{t('没有匹配的格式', 'No matching format')}</ComboboxEmpty>
        <ComboboxList><ComboboxCollection>{(id: string) => <ComboboxItem key={id} value={id}>
          <span className="min-w-0 [overflow-wrap:anywhere]">{labels.get(id)}</span>
        </ComboboxItem>}</ComboboxCollection></ComboboxList>
      </ComboboxContent>
    </Combobox>
  </div>
}

type Candidate = CommunityFormat['accounts'][number]
const allowed = (row: Candidate) => row.currencies.filter(code => !row.bound || !row.currency || row.currency === code)

export function CommunityImport(props: Props) {
  const context = useSyncExternalStore(subscribeReads, readContext)
  return <ImportForm key={JSON.stringify([context, props.month, props.formats])} {...props} context={context} />
}

function ImportForm({ month, formats, channels, disabled, onChanged, context }: Props & { context: number }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const [formatId, setFormatId] = useState('')
  const [accountId, setAccountId] = useState('')
  const [chosenCurrency, setChosenCurrency] = useState('')
  const [observed, setObserved] = useState('')
  const [file, setFile] = useState<File>()
  const [mapping, setMapping] = useState<File>()
  const [local, setLocal] = useState<LocalFormat>()
  const [mappingError, setMappingError] = useState('')
  const [fileError, setFileError] = useState('')
  const [selection, setSelection] = useState<PreviewSelection | null>(null)
  const [hasIdentity, setHasIdentity] = useState(false)
  const [saving, setSaving] = useState(false)
  const identity = useRef<HTMLInputElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const mappingPicker = useRef<HTMLInputElement>(null)
  const sequence = useRef(0)
  const source = formats.find(row => row.id === formatId)
  const format = source?.local_mapping ? {
    ...source, format_id: undefined, mapping_revision: undefined, mapping_sha256: undefined,
    product: local?.product, identity_required: local?.identity_required, currency_required: local?.currency_required,
  } : source
  const options = (format?.accounts ?? []).filter(row => (!format?.local_mapping || row.product === local?.product)
    && allowed(row).some(code => !observed || observed === code))
  const accountItems = options.map(row => ({
    value: row.account_id,
    label: options.some(other => other !== row && other.name === row.name) ? row.name + ' ' + row.account_id : row.name,
  }))
  const account = options.find(row => row.account_id === accountId)
  const currencies = account ? allowed(account).filter(code => !observed || code === observed)
    : [...new Set(options.flatMap(allowed))]
  const currency = account && currencies.length === 1 ? currencies[0] : currencies.find(code => code === chosenCurrency)
  const needsIdentity = account && !account.bound && format?.identity_required
  const originalRow = account && channels.find(row => row.community_csv && row.id === formatId && row.account_id === account.account_id)
  const original = originalRow?.file ?? originalRow?.existing_file ?? null
  const locked = saving || disabled
  const ready = file && format && (!format.local_mapping || mapping) &&
    (!(account || format.currency_required) || currency) && (!needsIdentity || hasIdentity)
  const clearTarget = () => {
    setAccountId(''); setChosenCurrency(''); setObserved(''); setHasIdentity(false); setSelection(null)
  }
  const clearMapping = () => { setMapping(undefined); setLocal(undefined); setMappingError(''); clearTarget() }
  const reset = () => { clearMapping(); setFile(undefined); setFileError(''); setOpen(false) }
  const pick = (next?: File) => {
    if (!next || locked) return
    if (file) clearTarget()
    const valid = acceptsFile(next.name, ['.csv'])
    setFile(valid ? next : undefined)
    setFileError(valid ? '' : t('请选择 CSV 文件。', 'Choose a CSV file.'))
  }
  const preview = () => {
    if (locked || !ready || !format || !file || context !== readContext()) return
    const identifier = needsIdentity ? identity.current?.value : undefined
    if (needsIdentity && !identifier?.trim()) return
    const fields = { currency, identity: identifier, mapping }
    setSelection({ sequence: ++sequence.current, file, context, original, fields,
      request: monthApi.previewStatement(month, format.id, account?.account_id, file, fields) })
  }
  if (!open) return <Button type="button" size="sm" variant="outline" disabled={locked} onClick={() => setOpen(true)}>
    {t('导入 CSV', 'Import CSV')}
  </Button>
  const card = format?.product === 'credit_card'
  return <div className="min-w-0 space-y-3 py-2" data-community-import>
    <div className="flex flex-wrap items-center gap-2">
      <input type="file" accept=".csv" ref={picker} hidden disabled={locked}
        onChange={event => { pick(event.target.files?.[0]); event.target.value = '' }} />
      <Button size="sm" variant="outline" type="button" disabled={locked} onClick={() => picker.current?.click()}>
        {file ? t('更换文件', 'Change file') : t('选择 CSV 文件', 'Choose CSV file')}
      </Button>
      {file && !selection && <bdi className="min-w-0 text-sm [overflow-wrap:anywhere]">{file.name}</bdi>}
      {fileError && <span role="alert" className="text-sm text-neg">{fileError}</span>}
    </div>
    <div className="grid min-w-0 gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <FormatPicker formats={formats} selected={formatId} disabled={locked}
        onChange={id => { if (id !== formatId) { setFormatId(id); clearMapping() } }} />
      {source?.local_mapping && <div className="min-w-0 space-y-1 self-end">
        <input type="file" ref={mappingPicker} hidden accept=".json" disabled={locked} onChange={event => {
          const next = event.target.files?.[0]
          event.target.value = ''
          if (!next) return
          clearMapping()
          if (!acceptsFile(next.name, ['.json']) || !next.size || next.size > 16 * 1024)
            setMappingError(t('请选择不超过 16 KiB 的格式 JSON 文件。', 'Select a JSON mapping file up to 16 KiB.'))
          else setMapping(next)
        }}/>
        <Button type="button" size="sm" variant="outline" disabled={locked} onClick={() => mappingPicker.current?.click()}>
          {mapping ? t('更换格式文件', 'Change mapping') : t('选择 mapping.json', 'Choose mapping.json')}
        </Button>
        {mapping && <bdi className="block text-min [overflow-wrap:anywhere]">{mapping.name}</bdi>}
        {mappingError && <p role="alert" className="m-0 text-sm text-neg">{mappingError}</p>}
      </div>}
      {format && !!options.length && <Field label={card ? t('信用卡账户', 'Credit card account') : t('存款账户', 'Deposit account')}>
        <FilterSelect className="w-full" size="default" wrapLabels label={t('记入账户', 'Destination account')}
          value={account?.account_id ?? ''} items={accountItems} disabled={locked}
          placeholder={t('选择账户', 'Select account')} onChange={id => {
            if (accountId === id) return
            setSelection(null); setAccountId(id); setChosenCurrency(''); setHasIdentity(false)
          }} />
      </Field>}
      {format && !!currencies.length && (account || format.currency_required) && <Field label={t('结算币种', 'Settlement currency')}>
        <FilterSelect className="w-full" size="default" label={t('结算币种', 'Settlement currency')}
          placeholder={t('选择币种', 'Select currency')} value={currency ?? ''}
          items={currencies.map(code => ({ value: code, label: code }))} disabled={locked || Boolean(account && currencies.length === 1)}
          onChange={code => { setChosenCurrency(code); setSelection(null) }} />
      </Field>}
      {needsIdentity && <Field label={t('CSV 中的完整账户标识', 'Full account identifier in the CSV')}>
        <Input key={accountId} type="password" ref={identity} autoComplete="off" spellCheck={false} disabled={locked}
          onChange={event => { setHasIdentity(!!event.target.value.trim()); setSelection(null) }} />
      </Field>}
    </div>
    {format?.product && !options.length && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>{observed ? t(`没有支持 ${observed} 的账户`, `No account supports ${observed}`)
        : card ? t('暂无可用信用卡账户', 'No eligible credit card') : t('暂无可用存款账户', 'No eligible deposit account')}</span>
      <Button type="button" size="sm" variant="outline" disabled={locked}
        onClick={() => navigate(BASE + '/booking?product=' + format.product)}>
        {card ? t('登记信用卡', 'Add credit card') : t('登记存款账户', 'Add deposit account')}
      </Button>
    </div>}
    {selection && format ? <StatementPreviewPanel key={selection.sequence} month={month} current={original}
      selection={selection} disabled={disabled || !ready} onCancel={reset} onRetry={preview} onSaving={setSaving}
      channel={{ id: format.id, slot: null, name: accountItems.find(row => row.value === accountId)?.label ?? '',
        account_id: account?.account_id, format_id: format.format_id, mapping_revision: format.mapping_revision,
        currency: selection.fields?.currency, product: format.product, identity_required: format.identity_required,
        mapping_sha256: format.mapping_sha256 }}
      onFormat={meta => {
        setLocal({ product: meta.product, identity_required: meta.identity_required, currency_required: meta.currency_required })
        if (!('can_save' in meta) && meta.currency_required && !selection.fields?.currency) setSelection(null)
      }}
      onCurrency={code => { if (!format.currency_required && !account) setObserved(code) }}
      onSaved={result => { reset(); onChanged(!result.unchanged || !original) }} onStale={() => onChanged(false)} />
    : <div className="flex flex-wrap items-center gap-2">
      <Button type="button" size="sm" disabled={locked || !ready} onClick={preview}>{t('预览账单', 'Preview statement')}</Button>
      <Button type="button" size="sm" variant="outline" disabled={saving} onClick={reset}>{t('取消', 'Cancel')}</Button>
    </div>}
  </div>
}
