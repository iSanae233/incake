import { useRef, useState, useLayoutEffect } from 'react'
import { useI18n, type Translate } from '../../i18n'
import { Button } from '../ui/button'

export type Trial = {
  format_id: string
  can_import: boolean
  alias_of?: string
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

type Role = keyof Trial['template']['columns']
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

export function TrialLayout({item}: {item: Trial}) {
  const { t } = useI18n()
  const { layout } = item.template
  const mapped = mappedColumns(item,t)
  const columns = Array.from({ length: layout.width }, (_, index) => mapped.find(c => c.index === index))
  const region=useRef<HTMLDivElement>(null)
  const [expanded,setExpanded]=useState(false)
  const [wide,setWide]=useState(false)
  useLayoutEffect(()=>{
    const el=region.current
    if(!el)return
    const measure=()=>{
      const skipped=el.querySelectorAll<HTMLElement>('[data-skipped]')
      skipped.forEach(c=>{c.hidden=false})
      const overflow=el.scrollWidth>el.clientWidth+1&&skipped.length>0
      skipped.forEach(c=>{c.hidden=overflow&&!expanded})
      setWide(overflow)
    }
    const observer=new ResizeObserver(measure)
    observer.observe(el)
    measure()
    return ()=>observer.disconnect()
  },[expanded,item])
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
      {wide&&<Button variant="link" type="button" size="sm" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        {expanded?t('只看读取列','Show used columns'):t('查看全部 '+layout.width+' 列','Show all '+layout.width+' columns')}</Button>}
    </div>
    <div ref={region} className="min-w-0 overflow-x-auto rounded-input focus-visible:ring-3 focus-visible:ring-bright"
      tabIndex={0} role="region" aria-label={title}>
      <table className="w-full whitespace-nowrap text-left text-sm tnum">
        <thead><tr>{columns.map((col,index) => <th data-skipped={!col||undefined} key={index} scope="col"
          className={'rounded-input px-2 py-2 ' + (col ? 'bg-chip-1 text-chip-1-ink' : 'bg-bg-neutral font-normal text-ink-3')}>
          {index + 1} {col?.name}</th>)}</tr></thead>
        <tbody>{[false,true].map(refund => <tr key={String(refund)}>{columns.map((col,index) =>
          <td data-skipped={!col||undefined} key={index} className="px-2 py-1.5">{col && sample(col.key,refund)}</td>)}</tr>)}</tbody>
      </table>
    </div>
    {layout.reverse&&<p className="m-0 text-sm text-warn">{t('文件中的正数表示支出。','Positive amounts in the file are outflows.')}</p>}
  </section>
}
