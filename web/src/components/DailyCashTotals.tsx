import { useI18n } from "../i18n"
import type { DailyView } from '../api/dailyTypes'
import { signed } from '../lib/presentation/amount'
import { Amount } from './Amount'
import { Skeleton } from './ui/skeleton'

type CashTotals = Pick<DailyView['flow'], 'income' | 'expense' | 'surplus'>

const CASH_GRID = 'daily-cash flex flex-wrap items-start gap-y-3'
const CASH_STAT = 'min-w-0 max-w-full space-y-1'

function CashStat({ title, value, net = false }: { title: string; value: number; net?: boolean }) {
  return <div className={CASH_STAT}>
    <dt className="text-sm text-ink-3">{title}</dt>
    <dd className="m-0 min-w-0 max-w-full">
      <Amount value={value} tone={net ? 'signed' : 'none'} format={net ? signed : undefined} className="daily-number leading-tight" align="left"
        overflow="scroll" scrollLabel={title} />
    </dd>
  </div>
}

export function DailyCashTotals({ totals, busy }: { totals?: CashTotals | null; busy?: boolean }) {
  const { t: uiText } = useI18n()
  return <div className="@container min-w-0">
    {!totals ? <div className={CASH_GRID} aria-busy>
      {[0, 1, 2].map(index => <div key={index} className={CASH_STAT}>
        <Skeleton className="h-5 w-12 max-w-full" />
        <Skeleton className="h-7 w-24 max-w-full" />
      </div>)}
    </div> : <dl className={`${CASH_GRID} m-0`} aria-busy={busy}>
      <CashStat title={uiText("收入", "Income")} value={totals.income} />
      <CashStat title={uiText("支出", "Spending")} value={totals.expense} />
      <CashStat title={uiText("结余", "Net cash flow")} value={totals.surplus} net />
    </dl>}
  </div>
}
