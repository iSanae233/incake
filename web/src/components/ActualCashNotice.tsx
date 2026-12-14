import { useI18n } from "../i18n"
import type { DailyView } from '../api/dailyTypes'
import { Banner } from './layout/Banner'

export function ActualCashNotice({ flow }: { flow?: Pick<DailyView['flow'], 'actual_cash_complete' | 'reconciliation'> }) {
  const { t: uiText } = useI18n()
  if (flow?.actual_cash_complete !== false) return null
  const count = flow.reconciliation?.unresolved_transactions
  return <Banner tone="warn">
    {count ? uiText(`${count} 笔用途待核实`, `${count} payments to review`)
      : uiText("部分资金用途待核实。", "Some transactions still need review. ")}
    {uiText("仅汇总已核实的收付。", "Totals include verified cash activity only.")}
  </Banner>
}
