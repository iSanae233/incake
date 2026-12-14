import { JournalText } from '../JournalText'
import type { SourceSummary } from '../../api/correctionTypes'
import { Amount } from '../Amount'

 
export function SourceSummaryText({ value, label, accountNames }: {
  value: string | SourceSummary
  label: string
  accountNames?: Readonly<Record<string, string>>
}) {
  return <div className="min-w-0 space-y-2 [overflow-wrap:anywhere]" data-source-summary>
    <p className="m-0 text-min text-ink-3">{label}</p>
    {typeof value === 'string' ? <JournalText label={label} preview={value}>{value}</JournalText> : <>
      {(value.payee || value.date) && <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
        {value.payee && <p className="m-0 min-w-0 font-bold text-ink">{value.payee}</p>}
        {value.date && <time dateTime={value.date} className="text-min text-ink-3">{value.date}</time>}
      </div>}
      {value.narration && value.narration !== value.payee && <p className="m-0 whitespace-pre-wrap text-ink-2">{value.narration}</p>}
      {value.amounts.length > 0 && <ul className="m-0 list-none space-y-1.5 p-0">
        {value.amounts.map((leg, index) => <li key={index} className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5" data-source-summary-leg>
          <span className="min-w-0 text-min text-ink-2" title={leg.account}>{accountNames?.[leg.account] || leg.account}</span>
          <Amount raw={leg.amount} ccy={leg.currency} tone="none" align="none" weight="normal" className="max-w-full whitespace-normal! [overflow-wrap:anywhere]" />
        </li>)}
      </ul>}
    </>}
  </div>
}
