import { useId, useMemo } from 'react'
import { useI18n, type Translate } from '../../i18n'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Checkbox } from '../ui/checkbox'

export type Trial = {
  format_id: string
  can_import: boolean
  name: string
  source: string
  locator: string
  has_header: boolean
  needs_currency: boolean
  date_example: string
  assumptions: string[]
  template: {
    delimiter: string
    layout: { width: number; skip: number; footer: number; reverse: boolean }
    columns: { description?: number; booking_date: number; currency?: number; identity?: number; identity_check?: number
      delta?: number; debit?: number; credit?: number; native_id?: number }
  }
}

export type FormatConflict = { format_id: string; name: string; fields: string[] }
type Role = keyof Trial['template']['columns']
export const trialName = (item: {name: string}) => item.name.replaceAll(' · ', ' ')
export const canImport = (item: Trial) => item.can_import && item.template.columns.identity_check === undefined

function mappedColumns(item: Trial, t: Translate) {
  const names: Record<Role, string> = {
    booking_date: t('日期', 'Date'), description: t('摘要', 'Description'), delta: t('金额', 'Amount'),
    debit: t('支出', 'Outflow'), credit: t('收入', 'Inflow'), currency: t('币种', 'Currency'),
    identity: t('账号', 'Account'), identity_check: t('账号核对', 'Other ID'), native_id: t('交易编号', 'Reference'),
  }
  const columns = item.template.columns
  return (Object.keys(columns) as Role[]).map(key => ({ key, name: names[key], index: columns[key]! }))
    .sort((a,b) => a.index - b.index)
}

export function ColumnMap({item, header}: {item: Trial; header?: string[] | null}) {
  const { t } = useI18n()
  return <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
    {mappedColumns(item,t).map(({key,name,index}) => <span key={key} className="wrap-anywhere">
      {name} <span className="text-ink-3">{t('第 ' + (index + 1) + ' 列', 'Column ' + (index + 1))}</span>
      {header?.[index] && <bdi className="ml-1">{header[index]}</bdi>}
    </span>)}
  </div>
}

export function TrialLayout({item}: {item: Trial}) {
  const { t } = useI18n()
  const { layout } = item.template
  const mapped = mappedColumns(item,t)
  const columns = Array.from({ length: layout.width }, (_, index) => mapped.find(c => c.index === index))
  const title = t('账单示例', 'Example statement')
  const sample = (key: Role, refund: boolean) => {
    const value = refund ? '6.50' : '28.00'
    const cells: Record<Role,string> = {
      booking_date: item.date_example, currency: 'USD', native_id: refund ? 'T002' : 'T001',
      identity:'DEMO 01', identity_check:'DEMO 02', description:refund ? t('退款','Refund') : t('书店','Bookshop'),
      delta:(refund === layout.reverse ? '-' : '') + value,
      credit:refund ? value : '', debit:refund ? '' : value,
    }
    return cells[key]
  }
  return <section className="grid min-w-0 gap-3" data-csv-example>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h3 className="m-0 text-body font-bold">{title}</h3>
      <span className="text-sm text-ink-3">{layout.width} {t('列','columns')}　{item.has_header
        ? t('第 ' + (layout.skip+1) + ' 行是表头', 'Header on row ' + (layout.skip+1))
        : t('无表头','No header') + (layout.skip ? t('，跳过前 ' + layout.skip + ' 行', ', skip first ' + layout.skip + ' rows') : '')}
      {layout.footer > 0 && t('，跳过末尾 ' + layout.footer + ' 行', ', skip last ' + layout.footer + ' rows')}</span>
    </div>
    {layout.width > 4 && <ColumnMap item={item}/>}
    <div className="min-w-0 overflow-x-auto rounded-input focus-visible:ring-3 focus-visible:ring-bright"
      tabIndex={0} role="region" aria-label={title}>
      <table className="w-full whitespace-nowrap text-left text-sm tnum">
        <thead><tr>{columns.map((col,index) => <th key={index} scope="col"
          className={'rounded-input px-2 py-2 ' + (col ? 'bg-chip-1 text-chip-1-ink' : 'bg-bg-neutral font-normal text-ink-3')}>
          {index + 1} {col?.name}</th>)}</tr></thead>
        <tbody>{[false,true].map(refund => <tr key={String(refund)}>{columns.map((col,index) =>
          <td key={index} className="px-2 py-1.5">{col && sample(col.key,refund)}</td>)}</tr>)}</tbody>
      </table>
    </div>
    <p className="m-0 text-sm text-ink-3">
      {t('模拟交易，绿色标注列的用途。','Sample transactions. Green labels show how columns are used. ')}
      {layout.width > mapped.length && t('灰色列不读取。','Grey columns are ignored. ')}
      {layout.reverse && t('此格式会将金额正负号反转。','This format reverses the sign of amounts.')}
    </p>
  </section>
}

export function TrialCurrency({value, disabled, onChange}: {value: string; disabled: boolean; onChange: (unit: string) => void}) {
  const {t,locale} = useI18n()
  const id = useId()
  const options = useMemo(() => {
    const names = new Intl.DisplayNames(locale,{type:'currency'})
    return Intl.supportedValuesOf?.('currency').map(code => <option key={code} value={code}>{names.of(code)}</option>)
  },[locale])
  return <>
    <Input aria-label={t('币种代码','Currency code')} placeholder={t('搜索币种','Search currencies')}
      list={id} autoComplete="off" size="compact" disabled={disabled} value={value}
      onChange={e => onChange(e.target.value.trim().toUpperCase())}/>
    <datalist id={id}>{options}</datalist>
  </>
}

export function FormatConflicts({item,conflicts,disabled,accepted,onAccept,onSwitch}: {
  item: Trial; conflicts: FormatConflict[]; disabled: boolean; accepted: boolean
  onAccept?: (checked: boolean) => void; onSwitch: (id: string) => void
}) {
  const {t} = useI18n()
  const fields: Record<string,string> = {
    direction:t('收支方向','direction'), amount:t('金额','amount'), booking_date:t('日期','date'),
    description:t('摘要','description'), identity_evidence:t('账号','account'), native_id:t('交易编号','reference'),
    currency:t('币种','currency'), row:t('记录范围','included entries'),
  }
  const direction = conflicts.some(c => c.fields.includes('direction'))
  return <section className="grid min-w-0 gap-2" data-format-conflicts>
    <h3 className="m-0 text-body font-bold text-warn">{direction
      ? t('请核对收入和支出的方向','Check which payments are money in or out')
      : t('有多种格式可以读取这份文件','More than one format can read this file')}</h3>
    {conflicts.map(conflict => <div key={conflict.format_id} className="flex flex-wrap items-center gap-x-2">
      <Button type="button" variant="link" size="sm" className="h-auto max-w-full px-0 py-1 text-left whitespace-normal wrap-anywhere"
        disabled={disabled} onClick={() => onSwitch(conflict.format_id)}>
        {t('改用 ', 'Switch to ') + trialName(conflict)}
      </Button>
      <span className="text-sm text-ink-2">{conflict.fields.length
        ? t('差异在', 'Differs in ') + conflict.fields.map(f => fields[f] ?? t('交易内容','entry details')).join(t('、',', '))
        : t('读取结果一致','Same entries')}</span>
    </div>)}
    {onAccept && <label className="flex items-start gap-2 wrap-anywhere">
      <Checkbox className="mt-0.5" checked={accepted} disabled={disabled} onCheckedChange={onAccept}/>
      {t('我已核对原账单，确认使用 ', 'I checked the original statement and confirm ') + trialName(item)}
    </label>}
  </section>
}
