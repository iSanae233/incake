import { useI18n } from "../i18n"
import type { ReportRateRow } from '../api/reportTypes'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { STICKY_CELL, STICKY_HEAD } from './layout/StickyCell'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table'

export function ReportRates({ rows, currency = rows?.[0]?.quote_currency, onRetry }: { rows: ReportRateRow[] | undefined; currency?: string; onRetry?: () => void }) {
  const { t: uiText } = useI18n()
  if (!rows) return <Banner tone="bad">{uiText("未取得参考汇率。", "Reference rates unavailable.")}
    {onRetry&&<Button size="sm" variant="outline" className="text-ink-2" onClick={onRetry}>{uiText("刷新", "Refresh")}</Button>}
  </Banner>
  const selected = rows.filter(row => row.currency !== row.quote_currency)
  return <Table density="reading" scrollLabel={uiText("参考汇率", "Reference rates")}>
    <TableHeader><TableRow>
      <TableHead className={STICKY_HEAD}>{uiText("月份", "Month")}</TableHead>
      <TableHead className="text-left">{uiText("币种", "Currency")}</TableHead>
      <TableHead>{uiText(`汇率（1单位折${currency}）`, `${currency} per unit`)}</TableHead>
    </TableRow></TableHeader>
    <TableBody>{selected.map(row=><TableRow key={row.period+':'+row.currency+':'+row.id}>
      <TableCell className={STICKY_CELL}>{row.period_label}</TableCell>
      <TableCell className="text-left whitespace-nowrap">{row.currency}</TableCell>
      <TableCell className="whitespace-nowrap tnum">{row.status === 'missing' || row.rate == null ? uiText("未取得", "Unavailable") : row.rate}</TableCell>
    </TableRow>)}
    {!selected.length && <TableRow><TableCell colSpan={3} className="py-4 text-center text-ink-3">{uiText("本期无外币汇率", "No foreign exchange rates for this period")}</TableCell></TableRow>}
    </TableBody>
  </Table>
}
