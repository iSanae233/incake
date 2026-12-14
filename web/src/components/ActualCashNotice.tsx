import { useI18n } from "../i18n"
import type { DailyView } from '../api/dailyTypes'
import { Banner } from './layout/Banner'

export function ActualCashNotice({ flow }: { flow?: Pick<DailyView['flow'], 'actual_cash_complete' | 'reconciliation'> }) {
  const { t: uiText } = useI18n()
  if (flow?.actual_cash_complete !== false) return null
  const count = flow.reconciliation?.unresolved_transactions
  return <Banner tone="warn">
    {count ? uiText(`有 ${count} 笔资金用途待核实。`, `${count} ${count === 1 ? 'transaction needs' : 'transactions need'} review. `)
      : uiText("部分资金用途待核实。", "Some transactions still need review. ")}
    {uiText("汇总仅采用已核实的收付金额。", "Totals include only verified receipts and payments.")}
  </Banner>
}
