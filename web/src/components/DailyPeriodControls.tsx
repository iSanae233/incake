import { useI18n } from "../i18n"
import type { ReactNode } from 'react'
import type { DailyPeriod } from '../api/dailyTypes'
import type { useDailySelection } from '../hooks/useDailySelection'
import { DateRangePopover } from './DateRangePopover'
import { PeriodBar } from './layout/PeriodBar'

export function DailyPeriodControls({ state, period, onChange, children, showPeriodLabel = true }: {
  state: ReturnType<typeof useDailySelection>; period?: DailyPeriod; onChange?: () => void; children?: ReactNode; showPeriodLabel?: boolean
}) {
  const { t: uiText } = useI18n()
  const { selection, query } = state
  const today = period?.today ?? state.today
  const dateFrom = query.date_from ?? period?.from ?? ''
  const dateTo = query.date_to ?? period?.to ?? ''
  const month = today.slice(0, 7)
  const apply = (action: () => void) => { onChange?.(); action() }
  return <div data-daily-period className="flex flex-wrap items-center gap-2">
    <PeriodBar from={dateFrom.slice(0, 7) || month} to={dateTo.slice(0, 7) || month} max={month}
      label={selection.kind === 'months' ? undefined : uiText("按月选择", "By month")}
      onRange={(from, to) => apply(() => state.setMonths(from, to))}/>
    <DateRangePopover from={dateFrom} to={dateTo} today={today} label={selection.kind === 'all' ? uiText("全部期间", "All time") : selection.kind === 'dates' ? uiText(`${dateFrom} 至 ${dateTo}`, `${dateFrom} to ${dateTo}`) : undefined}
      onApply={(from, to) => apply(() => state.setDates(from, to))} onAll={() => apply(state.all)}/>
    {showPeriodLabel && period?.label && <span className="min-w-0 text-min text-ink-3">{uiText(period.label, period.from && period.to ? `${period.from} to ${period.to}` : 'No booked activity')}</span>}
    {children}
  </div>
}
