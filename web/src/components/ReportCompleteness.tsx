import { useI18n } from "../i18n"
import type { ReportCompleteness as Completeness, ReportDrilldown } from '../api/reportTypes'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'

 
export function ReportCompleteness({ value, onDrill, onRetry }: {
  value: Completeness; onDrill?: (scope: ReportDrilldown) => void; onRetry?: () => void
}) {
  const { t: uiText } = useI18n()
  const causes = value.complete ? value.issues.filter(issue => issue.severity === 'error') : value.issues
  if (value.complete && !causes.length) return null
  return <Banner tone="bad" className="[overflow-wrap:anywhere]">
    {!causes.length && <div>{uiText("部分金额资料不完整，请处理后重试。", "Some amounts are missing. Resolve them and try again.")}</div>}
    {causes.length > 0 && <ul className="m-0 list-none space-y-2 p-0">{causes.map((issue,index)=><li key={issue.code+index}>
      {issue.message}
      {Boolean(issue.currencies?.length) && <span className="ml-1">（{issue.currencies!.join('、')}）</span>}
      {Boolean(issue.accounts?.length) && onDrill && <Button variant="outline" className="text-ink-2" size="sm"
        onClick={()=>onDrill({accounts:issue.accounts})}>{uiText("查看相关科目", "View related accounts")}</Button>}
    </li>)}</ul>}
    {onRetry && <Button variant="outline" className="text-ink-2" size="sm" onClick={onRetry}>{uiText("重试", "Retry")}</Button>}
  </Banner>
}
