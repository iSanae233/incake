import { useViewState } from '../api/useRead'
import type { DailyQuery } from '../api/dailyTypes'
import { localDate, monthDates } from '../lib/datePeriod'

type Selection = { kind: 'months' | 'dates'; from: string; to: string } | { kind: 'all' }

 
export function useDailySelection() {
  const today = localDate()
  const month = today.slice(0, 7)
  const [stored, set] = useViewState<Selection | null>('daily.period', null)
  const selection = stored ?? { kind: 'months' as const, from: month, to: month }
  let query: DailyQuery
  if (selection.kind === 'all') query = { period: 'all' }
  else if (selection.kind === 'dates') query = { date_from: selection.from, date_to: selection.to }
  else query = { date_from: monthDates(selection.from).from, date_to: selection.to === month ? today : monthDates(selection.to).to }
  return {
    selection, query, today,
    setMonths: (from: string, to: string) => set({ kind: 'months', from, to }),
    setDates: (from: string, to: string) => set({ kind: 'dates', from, to }),
    all: () => set({ kind: 'all' }),
  }
}
