import { useI18n } from "../i18n"
import type { DailyView } from '../api/dailyTypes'
import { signed } from '../lib/presentation/amount'
import { Amount } from './Amount'
import { Skeleton } from './ui/skeleton'

type CashTotals = Pick<DailyView['flow'], 'income' | 'expense' | 'surplus'>

const CASH_GRID = 'grid items-start gap-x-5 gap-y-2 @min-[50rem]:grid-cols-3'
const CASH_STAT = 'flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 @min-[50rem]:flex-col @min-[50rem]:items-end'

function CashStat({ title, value, net = false }: { title: string; value: number; net?: boolean }) {
  return <div className={CASH_STAT}>
    <dt className="text-min text-ink-3">{title}</dt>
    <dd className="m-0 ml-auto min-w-0 max-w-full text-right">
      <Amount value={value} tone={net ? 'signed' : 'none'} format={net ? signed : undefined} size="stat"
        overflow="scroll" scrollLabel={title} />
    </dd>
  </div>
}

export function DailyCashTotals({ totals, busy }: { totals?: CashTotals | null; busy?: boolean }) {
  const { t: uiText } = useI18n()
  return <div className="@container min-w-0">
    {!totals ? <div className={CASH_GRID} aria-busy>
      {[0, 1, 2].map(index => <div key={index} className={CASH_STAT}>
        <Skeleton className="h-3 w-12 max-w-full" />
        <Skeleton className="ml-auto h-6 w-28 max-w-full" />
      </div>)}
    </div> : <dl className={`${CASH_GRID} m-0`} aria-busy={busy}>
      <CashStat title={uiText("实收", "Cash in")} value={totals.income} />
      <CashStat title={uiText("实付", "Cash out")} value={totals.expense} />
      <CashStat title={uiText("净额", "Net")} value={totals.surplus} net />
    </dl>}
  </div>
}
