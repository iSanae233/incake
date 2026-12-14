import { useRef, useState } from 'react'
import { type FormatPreview, type FormatSelection, type FormatTarget, type StatementFormat, installed, statementFormats } from '../../api/statementFormats'
import { ApiError } from '../../api/errors'
import { useI18n, type Translate } from '../../i18n'
import { MonthInput, localMonth } from '../MonthInput'
import { FilterSelect } from '../layout/FilterSelect'
import { Field } from '../Field'
import { Amount } from '../Amount'
import { Button } from '../ui/button'
import { Checkbox } from '../ui/checkbox'

export function productLabel(product: StatementFormat['product'], t: Translate) {
  return product === 'credit_card' ? t('信用卡', 'Credit card') : t('存款账户', 'Deposit account')
}

export function exportLabel(row: StatementFormat, t: Translate) {
  const label = t(row.export_name, row.export_name_en || row.export_name)
  return /\bCSV\b/i.test(label) ? label : label + ' CSV'
}

export function formatLabel(row: StatementFormat, t: Translate) {
  return [t(row.name, row.name_en || row.name), exportLabel(row, t)].join(' ')
}

export function targetLabel(row: FormatTarget, t: Translate) {
  return [row.name, productLabel(row.product, t), ...row.currencies].join(' ')
}

type Operation = (task: () => Promise<void>) => void
type Props = {
  account: FormatTarget
  format: StatementFormat
  disabled: boolean
  run: Operation
  done: (month: string, href: string | null) => void
  reload: () => void
}

function issueText(error: unknown, t: Translate) {
  if (error instanceof ApiError) {
    if (error.status === 409) return t('账户或账单格式已变化，请重新试读。', 'The account or format changed. Try the file again.')
    if (error.status === 413) return t('文件过大，请分开导出。', 'The file is too large. Export smaller files.')
    if (error.status > 0 && error.status < 500) return t(error.detail, 'Check the account, currency and statement dates. Export one account at a time.')
  }
  return t('暂时无法试读，请重新选择文件。', 'Could not read this statement. Choose the file again.')
}

function TrialResult({ data, card }: { data: FormatPreview; card: boolean }) {
  const { t } = useI18n()
  return <div className="min-w-0 space-y-2" data-format-preview>
    <div className="flex flex-wrap gap-x-3 gap-y-1 text-table font-bold">
      <span>{t('试读结果', 'Preview')}</span>
      <span>{t(data.record_count + ' 笔', data.record_count === 1 ? '1 entry' : data.record_count + ' entries')}</span>
      {data.identity_hint && <span className="wrap-anywhere">{data.identity_hint.replace(/^.{4}/u, '****')}</span>}
    </div>
    <div className="flex flex-wrap gap-x-6 gap-y-2 text-table">
      <div className="flex min-w-0 flex-wrap gap-x-2"><span className="text-ink-3">
        {card ? t('还款及退款', 'Repayments and refunds') : t('流入', 'Inflows')}</span>
        <Amount raw={data.inflow} unit={data.currency} overflow="scroll" tone="neutral"/>
      </div>
      <div className="flex min-w-0 flex-wrap gap-x-2"><span className="text-ink-3">
        {card ? t('消费及费用', 'Purchases and fees') : t('流出', 'Outflows')}</span>
        <Amount raw={data.outflow} unit={data.currency} overflow="scroll" tone="neutral"/>
      </div>
    </div>
    {data.preview_rows.slice(0, 5).map((line, index) => <div key={index} className="flex min-w-0 flex-wrap justify-between gap-x-4 text-table">
      <span>{line.booking_date}</span>
      <Amount raw={line.account_delta} unit={data.currency} overflow="scroll"/>
    </div>)}
  </div>
}

export function FormatTrial({ account, format, disabled, run, done, reload }: Props) {
  const { t } = useI18n()
  const [month, setMonth] = useState(account.start_month)
  const [unit, setUnit] = useState('')
  const [checked, setChecked] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const [preview, setPreview] = useState<{ selection: FormatSelection; data: FormatPreview } | null>(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const currency = account.binding?.currency || (account.currencies.length === 1 ? account.currencies[0]! : unit)
  const needsCheck = Boolean(preview && !preview.data.identity_hint)
  const updating = Boolean(account.binding)
  const clear = () => {
    setPreview(null)
    setChecked(false)
    setError('')
  }
  const choose = (file: File) => {
    clear()
    if (!currency || !month || !account.can_link || disabled) return
    const selection = { account, format, currency, month, file }
    run(async () => {
      try {
        const data = await statementFormats.preview(selection)
        setPreview({ selection, data })
      } catch (reason) {
        setError(issueText(reason, t))
      }
    })
  }
  const verify = async (reason?: ApiError) => {
    const dir = await statementFormats.verify()
    const link = dir.accounts.find(row => row.account_id === account.account_id)?.binding
    if (!reason && link?.provider === format.provider && link.format_id === format.format_id
      && (!link.mapping_sha256 || link.mapping_sha256 === format.mapping_sha256)
      && link.currency === currency && link.mapping_revision === format.revision && link.start_month === month
      && link.revision !== account.binding?.revision && !link.stop_month) {
      done(month, null)
    } else {
      setPending(false)
      clear()
      const held = dir.formats.some(row => row.format_id === format.format_id && row.installed_revision === format.revision)
      setError(held && !link && !installed(format)
        ? t('已安装，未关联。请重新试读。', 'Installed but not linked. Preview again.')
        : reason ? issueText(reason, t) : t('未核实关联，请重新试读。', 'Link not verified. Preview again.'))
      reload()
    }
  }
  const submit = () => {
    if (!preview || disabled || (needsCheck && !checked)) return
    run(async () => {
      setError('')
      try {
        const result = await statementFormats.confirm(preview.selection, preview.data)
        done(month, result.upload_href)
      } catch (reason) {
        setPending(true)
        await verify(reason instanceof ApiError && reason.status >= 400 && reason.status < 500 ? reason : undefined)
      }
    })
  }
  const monthLabel = updating ? t('生效月份', 'Effective month') : t('首期账单月份', 'First statement month')
  const currencyLabel = t('币种', 'Currency')
  const blocked = disabled || pending
  return <div className="grid min-w-0 gap-4">
    <div className="flex min-w-0 flex-wrap items-end gap-4">
      {account.currencies.length > 1 && !account.binding
        ? <Field label={currencyLabel}><FilterSelect size="default" className="w-36" value={unit}
            label={currencyLabel} placeholder={t('选择币种', 'Choose currency')} disabled={blocked}
            items={account.currencies.map(code => ({ value: code, label: code }))}
            onChange={code => { clear(); setUnit(code) }}/></Field>
        : null}
      <div className="grid w-full min-w-0 grid-cols-[min(32%,7rem)_minmax(0,1fr)] items-center gap-3 text-table">
        <span className="text-ink-3">{monthLabel}</span>
        <MonthInput label={monthLabel} value={month} min={account.start_month} disabled={blocked}
          onChange={next => { clear(); setMonth(next) }}/>
      </div>
    </div>
    <input hidden type="file" ref={input} accept=".csv" disabled={blocked || !currency || !month}
      onChange={event => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (file) choose(file)
      }}/>
    <div className="flex min-w-0 flex-wrap items-center gap-3">
      <Button type="button" variant="outline" disabled={blocked || !currency || !month} onClick={() => input.current?.click()}>
        {preview || error ? t('重新选文件', 'Choose another file') : t('选择账单试读', 'Preview a statement')}
      </Button>
      {preview && <bdi className="min-w-0 wrap-anywhere text-sm text-ink-2">{preview.selection.file.name}</bdi>}
    </div>
    {preview && <TrialResult data={preview.data} card={account.product === 'credit_card'}/>}
    {needsCheck && <label className="flex items-start gap-2 text-sm">
      <Checkbox checked={checked} onCheckedChange={v => setChecked(v === true)} disabled={blocked} className="mt-0.5"/>
      <span className="min-w-0 wrap-anywhere">{t('确认账单属于', 'I confirm this statement belongs to')} {account.name} {currency}</span>
    </label>}
    {error && <p role="alert" className="m-0 wrap-anywhere text-sm text-neg">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {pending ? <Button type="button" disabled={disabled} onClick={() => run(verify)}>{t('核实关联', 'Check link')}</Button>
        : preview && <Button type="button" disabled={disabled || (needsCheck && !checked)} onClick={submit}>
          {!installed(format) ? t('安装并关联', 'Install and link')
            : updating ? t('确认更新', 'Confirm update') : t('关联到此账户', 'Link to this account')}
        </Button>}
    </div>
  </div>
}

export function StopFormat({ account, disabled, run, done, cancel }: {
  cancel: () => void
  account: FormatTarget; disabled: boolean; run: Operation; done: (month: string) => void
}) {
  const { t } = useI18n()
  const earliest = account.start_month > (account.binding?.start_month ?? '') ? account.start_month : account.binding!.start_month
  const [month, setMonth] = useState(earliest > localMonth() ? earliest : localMonth())
  const [pending, setPending] = useState(false)
  const label = t('开始手动记录的月份', 'First month of manual entry')
  const verify = async () => {
    const data = await statementFormats.verify()
    const updated = data.accounts.find(row => row.account_id === account.account_id)
    if (updated?.stop_month !== month || updated.binding) {
      setPending(false)
      throw new ApiError(409, '停用结果尚未核实，请重新核对。')
    }
    done(month)
  }
  return <div className="grid min-w-0 gap-4">
    <p className="m-0 wrap-anywhere text-body">{targetLabel(account, t)}</p>
    <Field label={label}>
      <MonthInput label={label} value={month} min={earliest} disabled={disabled || pending} onChange={setMonth}/>
    </Field>
    <div className="flex flex-wrap items-center gap-4">
      <Button type="button" variant="link" className="px-0" onClick={cancel} disabled={disabled}>{t('取消', 'Cancel')}</Button>
      <Button type="button" variant="danger" disabled={disabled || !month} onClick={() => run(async () => {
        if (pending) return verify()
        try {
          await statementFormats.stop(account, month)
          done(month)
        } catch (reason) {
          if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) throw reason
          setPending(true)
          await verify()
        }
      })}>{pending ? t('核实结果', 'Check result') : t('确认停用', 'Stop automatic import')}</Button>
    </div>
  </div>
}
