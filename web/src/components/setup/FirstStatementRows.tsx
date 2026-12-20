import { useState } from 'react'
import type { FirstPreview } from '../../api/firstStatement'
import { currencyTotals } from '../../api/firstStatement'
import { useI18n } from '../../i18n'
import { signed } from '../../lib/presentation/amount'
import { Amount } from '../Amount'
import { Button } from '../ui/button'

export function FirstRows({result}:{result:Pick<FirstPreview,'entries'|'currencies'|'currency_mode'>}) {
  const {t}=useI18n()
  const [page,setPage]=useState(0)
  const multi=result.currency_mode==='multi'
  const rows=result.entries.slice(page*20,page*20+20)
  return <div className="min-w-0">
    <table className="w-full table-fixed text-left text-table tnum">
      <thead className="text-min text-ink-3"><tr>
        <th className="w-1/4 font-normal">{t('日期','Date')}</th>
        <th className="font-normal">{t('摘要','Description')}</th>
        <th className="w-2/5 text-right font-normal">{t('账户变动','Account change')} {!multi&&result.currencies[0]}</th>
      </tr></thead>
      <tbody>{rows.map(r=><tr key={r.row} title={t('原文件第 '+r.row+' 行','File row '+r.row)}>
        <td className="py-2 align-top"><time dateTime={r.booking_date}>{r.booking_date.slice(5)}</time></td>
        <td className="wrap-anywhere py-2 pr-2 align-top">{r.description}</td>
        <td className="py-2 align-top"><Amount raw={r.account_delta} format={signed} tone="signed" unit={r.currency}
          ccy={multi?r.currency:undefined} overflow="scroll" scrollLabel={t('账户变动','Account change')}/></td>
      </tr>)}</tbody>
    </table>
    {result.entries.length>20&&<div className="flex flex-wrap items-center justify-between">
      <Button size="sm" variant="link" type="button" disabled={!page} onClick={()=>setPage(page-1)}>{t('上一页','Previous')}</Button>
      <span>{page*20+1}–{page*20+rows.length}</span>
      <Button size="sm" variant="link" type="button" disabled={page*20+20>=result.entries.length} onClick={()=>setPage(page+1)}>{t('下一页','Next')}</Button>
    </div>}
  </div>
}
export function FirstTotals({result}:{result:FirstPreview}) {
  const {t}=useI18n()
  const card=result.product==='credit_card'
  return <div className="grid min-w-0 gap-1 text-sm text-ink-2" aria-live="polite">
    {currencyTotals(result).map(row=><div key={row.currency} className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 wrap-anywhere">
      {result.currency_mode==='multi'&&<strong>{row.currency}</strong>}
      <span>{t(row.transaction_count+' 笔',row.transaction_count===1?'1 entry':row.transaction_count+' entries')}</span>
      <span>{card?t('还款及退款','Repayments and refunds'):t('收入','Inflow')} <Amount raw={row.inflow} unit={row.currency}/></span>
      <span>{card?t('消费及费用','Purchases and fees'):t('支出','Outflow')} <Amount raw={row.outflow} unit={row.currency}/></span>
    </div>)}
  </div>
}
