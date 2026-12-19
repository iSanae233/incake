import { useState } from 'react'
import { useI18n } from '../../i18n'
import { Button } from '../ui/button'
import { Amount } from '../Amount'

export type CsvEntry = { row: number; booking_date: string; description?: string; account_delta: string }

export function ImportRows({ rows, count, currency }: { rows: CsvEntry[]; count: number; currency: string }) {
  const { t } = useI18n()
  const [page, setPage] = useState(0)
  const start = page * 20
  const visible = rows.slice(start, start + 20)
  return <div className="grid min-w-0 gap-2">
    <table className="w-full table-fixed text-left tabular-nums">
      {count > rows.length && <caption>{t('前 ' + rows.length + ' 笔', rows.length === 1 ? 'First entry' : 'First ' + rows.length + ' entries')}</caption>}
      <thead className="text-sm font-normal text-ink-3"><tr><th className="w-12 font-normal">{t('原行', 'Row')}</th><th className="font-normal">{t('日期', 'Date')}</th>
        <th className="text-right font-normal">{t('账户变动', 'Account change')} {currency}</th></tr></thead>
      <tbody>{visible.map(r => <tr key={r.row}>
        <td className="align-top py-1 text-ink-3">{r.row}</td>
        <td className="py-2"><time>{r.booking_date}</time>
          {r.description && <div className="max-w-52 wrap-anywhere text-min text-ink-2">{r.description}</div>}
        </td>
        <td className="align-top py-1 text-right"><Amount raw={r.account_delta} unit={currency} overflow="scroll" tone="signed" scrollLabel={t("账户变动","Account change")}/></td>
      </tr>)}</tbody>
    </table>
    {rows.length > 20 && <div className="flex flex-wrap items-center justify-between">
      <Button type="button" variant="link" size="sm" disabled={!start} onClick={() => setPage(page - 1)}>{t('上一页', 'Previous')}</Button>
      <span>{start + 1}–{start + visible.length}</span>
      <Button type="button" variant="link" size="sm" disabled={start + visible.length >= rows.length} onClick={() => setPage(page + 1)}>{t('下一页', 'Next')}</Button>
    </div>}
  </div>
}
