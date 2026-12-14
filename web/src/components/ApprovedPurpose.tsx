import { useI18n } from "../i18n"
import type { ApprovedPurpose as Purpose, Decision } from '../api/types'
import { Amount } from './Amount'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'

 
export const isApprovedPurpose = (value: {
  approved_purpose?: Purpose; decision_kind?: string; transaction_kind?: string
}) => Boolean(value.approved_purpose) || value.decision_kind === 'approved_financial_fact'
  || value.transaction_kind === 'approved_financial_fact'

export function ApprovedPurposeLine({ value }: { value?: Purpose }) {
  const { t: uiText } = useI18n()
  if (!value) return <span className="text-min text-warn">{uiText("用途资料未取得", "Purpose unavailable")}</span>
  return <span data-approved-purpose-line className="mt-0.5 flex min-w-0 flex-wrap items-baseline gap-x-2 text-min text-ink-3">
    <span>{value.label}</span><span>{value.account_cn || '—'}</span>
    <Amount raw={value.amount} ccy={value.currency} align="none" tone="neutral" overflow="scroll" />
    {!value.source_valid && <span className="text-warn">{uiText("来源需核对", "Check source")}</span>}
  </span>
}

export function ApprovedPurposeDetails({ value, issue, onRetry }: {
  value?: Purpose; issue?: string | null; onRetry?: () => void
}) {
  const { t: uiText } = useI18n()
  return <div data-approved-purpose data-source-valid={value?.source_valid}>
    {(!value || !value.source_valid) && <Banner tone="bad">
      {value && !value.source_valid && <div className="font-bold">{uiText("来源需核对", "Check source")}</div>}
      {issue || value?.read_only_reason || uiText("用途资料未取得，请重试读取。", "Could not load the purpose. Try again.")}
      {onRetry && <Button type="button" size="sm" variant="outline" onClick={onRetry}>{uiText("重试读取", "Retry")}</Button>}
    </Banner>}
    {value && <>
      <div className="grid min-w-0 gap-x-6 gap-y-2 text-sm sm:grid-cols-3">
        <div><div className="text-min text-ink-3">{uiText("用途", "Purpose")}</div><div>{value.label}</div></div>
        <div><div className="text-min text-ink-3">{uiText("往来账户", "Counterparty account")}</div><div>{value.account_cn || '—'}</div></div>
        <div className="min-w-0"><div className="text-min text-ink-3">{uiText("往来金额", "Amount owed")}</div>
          <Amount raw={value.amount} ccy={value.currency} tone="none" align="none" overflow="scroll" />
        </div>
      </div>
      {value.source_valid && value.read_only_reason && <p className="mb-0 text-min text-ink-3">{value.read_only_reason}</p>}
    </>}
  </div>
}

 
export function ApprovedDecisionHistory({ value, purpose }: { value?: Decision; purpose?: Purpose }) {
  const { t: uiText } = useI18n()
  if (!value && !purpose) return null
  return <div data-approved-purpose-audit>
    {purpose && <div><div>{uiText("确认月份：", "Confirmed month")}{purpose.recognition_month}</div>{purpose.recognition_rate != null && <div>{uiText("采用汇率：", "Exchange rate used")}{purpose.recognition_rate}</div>}</div>}
    {value && <div data-historical-decision><div className="font-bold">{uiText("历史确认", "Previous confirmation")}</div>
      <pre className="m-0 whitespace-pre-wrap break-words">{JSON.stringify(value, null, 2)}</pre>
    </div>}
  </div>
}
