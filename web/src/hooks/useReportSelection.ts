import type { ReportQuery } from '../api/reportTypes'
import { useMonthSelection } from './useMonthSelection'

 
export function useReportSelection() {
  const selection = useMonthSelection('reports.month-range')
  const { mode, month, asof, from, to, error, setRange, setArchive, beforeChange } = selection
  const query: ReportQuery = mode === 'month' ? { month, ...(asof ? { asof } : {}) } : { from, to }
  return { selection, query, error, setRange, setArchive, beforeChange }
}
