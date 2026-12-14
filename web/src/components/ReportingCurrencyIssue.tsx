import { useI18n } from "../i18n"
import type { ReportingCurrencyIssue as Issue } from '../api/reportingCurrency'
import { BASE, navigate } from '../router'
import { Button } from './ui/button'

const roleLabel = { units: '分录原币', cost: '成本币种', quote: '交易报价币', balance: '余额原币' }

export function ReportingCurrencyIssue({ issue, returnMonth, failure, completed, locked, onRetry, onNavigate = navigate }: {
  issue: Issue
  returnMonth?: string
  locked?: boolean
  failure?: string
  completed?: boolean
  onRetry?: () => void
  onNavigate?: (href: string) => void
}) {
  const { t: uiText } = useI18n()
  const { code, month, archive, use } = issue
  const { currency, fetch: fixing, fetch_blocked, roles } = use
  const quoteOnly = roles.length === 1 && roles[0] === 'quote'
  const description = code === 'missing_exchange_rate'
    ? fixing ? `缺少 ${fixing.date} 的 ${currency} 兑 ${fixing.quote_currency} 汇率。`
      : `缺少 ${currency} 兑 CNY 的折算汇率。`
    : code === 'unvalued_commodity' ? `${currency} 缺少货币计价依据。请核对凭证上的数量和成本。`
      : quoteOnly ? `${currency} 出现在交易报价中，超出当前列报范围。请核对凭证上的报价币和实际资金原币。`
        : `${currency} 涉及的分录超出当前列报范围。请核对原币、成本和余额依据。`
  const review = () => {
    const params = new URLSearchParams({ month, journal_only: '1', journal_from: use.first_used, journal_currency: currency })
    if (archive) params.set('asof', archive)
    if (returnMonth) params.set('return_month', returnMonth)
    for (const account of use.accounts) params.append('journal_account', account)
    onNavigate(BASE + '/books/journal?' + params)
  }
  return <div className="min-w-0 space-y-2 [overflow-wrap:anywhere]">
    <p className="m-0">{description}</p>
    {roles.length > 0 && <p className="m-0 text-min">{roles.map(role => roleLabel[role]).join('、')}{uiText("，首次见于", ", first seen on ")} {use.first_used}</p>}
    {fetch_blocked === 'issued' && <p className="m-0 text-min">{uiText("所需期间涉及已发行报表，请通过更正记录处理。", "This period includes issued reports. Use Corrections to proceed.")}</p>}
    {fetch_blocked === 'month_open' && <p className="m-0 text-min">{uiText("该期间尚未到月末，月末汇率可在期间结束后补取。", "Month-end rates will be available after this month ends.")}</p>}
    <div className="flex flex-wrap gap-2">
      {onRetry && <Button type="button" size="sm" variant="outline" disabled={locked}
        onClick={onRetry}>{uiText("重新获取月末汇率", "Fetch month-end rates again")}</Button>}
      {use.accounts.length > 0 && <Button type="button" size="sm" variant="outline" className="text-ink-2"
        onClick={review}>{uiText("查看关联凭证", "View related entries")}</Button>}
      {fetch_blocked === 'issued' && <Button type="button" size="sm" variant="outline" className="text-ink-2"
        onClick={() => onNavigate(BASE + '/books/corrections')}>{uiText("查看更正记录", "View corrections")}</Button>}
    </div>
    {failure && <p role="alert" className="m-0 text-sm text-neg">{failure}</p>}
    {completed && <p className="m-0 text-sm">{uiText("汇率已取得，仍须核对本期折算依据。", "Rates retrieved. Check the conversion basis for this period.")}</p>}
  </div>
}
