import { useI18n } from "../i18n"
import type { N26StatementSummary } from '../api/sourceTypes'
import { Amount } from './Amount'

export function N26StatementTotals({ statement }: { statement: N26StatementSummary }) {
  const { t: uiText } = useI18n()
  return <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
    <span>{statement.transaction_count} {uiText("笔交易", "transactions")}</span>
    <span>{uiText("流入", "Inflow")} <Amount raw={statement.incoming} ccy={statement.currency} /></span>
    <span>{uiText("流出", "Outflow")} <Amount raw={statement.outgoing} ccy={statement.currency} /></span>
  </div>
}
