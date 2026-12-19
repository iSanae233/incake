import { useI18n } from "../i18n"
import type { ReactNode } from 'react'
import type { DailyPeriod } from '../api/dailyTypes'
import type { useDailySelection } from '../hooks/useDailySelection'
import { cashPeriodLabel } from '../lib/ledgerLanguage'
import { monthDates } from '../lib/datePeriod'
import { DateRangePopover } from './DateRangePopover'
import { PeriodBar } from './layout/PeriodBar'

export function DailyPeriodControls({ state, period, onChange, children, showPeriodLabel = true, showThrough = true }: {
  state: ReturnType<typeof useDailySelection>; period?: DailyPeriod; onChange?: () => void; children?: ReactNode; showPeriodLabel?: boolean; showThrough?: boolean
}) {
  const { t: uiText } = useI18n()
  const { selection, query } = state
  const today = period?.today ?? state.today
  const dateFrom = query.date_from ?? period?.from ?? ''
  const dateTo = query.date_to ?? period?.to ?? ''
  const month = today.slice(0, 7)
  const incomplete = showThrough && selection.kind === 'months' && period?.to && period.to !== monthDates(selection.to).to
  const apply = (action: () => void) => { onChange?.(); action() }
  return <div data-daily-period className="flex flex-wrap items-center gap-2">
    <PeriodBar from={dateFrom.slice(0, 7) || month} to={dateTo.slice(0, 7) || month} max={month}
      label={selection.kind === 'months' ? undefined : uiText("按月选择", "By month")}
      onRange={(from, to) => apply(() => state.setMonths(from, to))}/>
    <DateRangePopover from={dateFrom} to={dateTo} today={today} label={selection.kind === 'all' ? uiText("全部期间", "All time") : selection.kind === 'dates' ? uiText(`${dateFrom} 至 ${dateTo}`, `${dateFrom} to ${dateTo}`) : undefined}
      onApply={(from, to) => apply(() => state.setDates(from, to))} onAll={() => apply(state.all)}/>
    {period?.label && (showPeriodLabel || selection.kind === 'all' || incomplete) &&
      <span className="min-w-0 text-min text-ink-3">{incomplete && !showPeriodLabel
        ? uiText(`截至 ${period.to}`, `Through ${period.to}`) : cashPeriodLabel(period, uiText)}</span>}
    {children}
  </div>
}
