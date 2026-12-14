import { useI18n } from "../../i18n"
import type { VoucherSnapshot } from '../../api/correctionTypes'
import { isPostingQuantity } from '../../lib/presentation/amount'
import { Amount } from '../Amount'
import { JournalText } from '../JournalText'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '../ui/table'

export function VoucherPostings({ snapshot, compact = false, labelNarration = false }: { snapshot: VoucherSnapshot; compact?: boolean; labelNarration?: boolean }) {
  const { t: uiText } = useI18n()
  if (compact) return <div className="space-y-1 text-sm" data-voucher-context>
    <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
      <span className="min-w-0 text-ink [overflow-wrap:anywhere]">{snapshot.transaction.payee}</span>
      <time className="text-min text-ink-3" dateTime={snapshot.transaction.date}>{snapshot.transaction.date}</time>
    </div>
    {snapshot.transaction.narration && <div className={labelNarration ? 'flex min-w-0 gap-1' : undefined}>
      {labelNarration && <span className="shrink-0 text-ink-3">{uiText("原摘要：", "Original memo: ")}</span>}
      <JournalText label={uiText("原凭证摘要", "Original entry memo")} preview={snapshot.transaction.narration}>{snapshot.transaction.narration}</JournalText>
    </div>}
  </div>
  return <div className="space-y-3" data-voucher-snapshot>
    <div className="text-sm">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <span className="min-w-0 font-bold text-ink [overflow-wrap:anywhere]">{snapshot.transaction.payee}</span>
        <time className="text-min text-ink-3" dateTime={snapshot.transaction.date}>{snapshot.transaction.date}</time>
      </div>
      {snapshot.transaction.narration && snapshot.transaction.narration !== snapshot.transaction.payee
        && <p className="mt-1 mb-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{snapshot.transaction.narration}</p>}
      {snapshot.transaction.note && <p className="mt-1 mb-0 whitespace-pre-wrap text-ink-2">{uiText("备注：", "Note: ")}{snapshot.transaction.note}</p>}
    </div>
    <Table className="max-sm:block" density="reading" scrollLabel={uiText("完整凭证分录", "All postings")}>
      <TableHeader className="max-sm:sr-only"><TableRow><TableHead className="text-left">{uiText("科目", "Account")}</TableHead><TableHead>{uiText("借方", "Debit")}</TableHead><TableHead>{uiText("贷方", "Credit")}</TableHead><TableHead className="text-left">{uiText("单位", "Unit")}</TableHead></TableRow></TableHeader>
      <TableBody className="max-sm:grid max-sm:gap-4">{snapshot.postings.map(posting => (
        <TableRow key={posting.line} className="max-sm:grid max-sm:grid-cols-[minmax(0,1fr)_auto] max-sm:items-baseline max-sm:gap-x-2">
          <TableCell className="text-left whitespace-normal wrap-anywhere max-sm:px-0 max-sm:first:pl-0 sm:min-w-44">
            {posting.account_name || uiText("科目名称未提供", "Account name unavailable")}
          </TableCell>
          {(['debit', 'credit'] as const).map(side => {
            const label = side === 'debit' ? uiText("借方", "Debit") : uiText("贷方", "Credit")
            return <TableCell key={side} className={posting[side] == null ? 'max-sm:hidden' : 'max-sm:col-span-2 max-sm:px-0'}>
              <div className="max-sm:grid max-sm:grid-cols-[auto_minmax(0,1fr)] max-sm:items-baseline max-sm:gap-x-3">
                <span className="text-ink-3 sm:hidden" aria-hidden="true">{label}</span>
                <Amount raw={posting[side]} unit={posting.unit} quantity={isPostingQuantity(posting.unit)} overflow="scroll" scrollLabel={label} />
              </div>
            </TableCell>
          })}
          <TableCell className="text-left max-sm:col-start-2 max-sm:row-start-1 max-sm:px-0 max-sm:last:pr-0 max-sm:text-ink-3">{posting.unit}</TableCell>
        </TableRow>
      ))}</TableBody>
    </Table>
    <details className="text-min text-ink-3"><summary className="cursor-pointer">{uiText("分录来源信息", "Posting source")}</summary>
      <ul className="list-none space-y-2 pl-0">{snapshot.postings.map(posting => <li key={posting.line} className="space-y-1 [overflow-wrap:anywhere]">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <span className="min-w-0">{posting.account}</span>
          <Amount raw={posting.units} ccy={posting.unit} quantity={isPostingQuantity(posting.unit)} align="none" tone="none" />
        </div>
        {(posting.cost || posting.price) && <dl className="m-0 flex flex-wrap gap-x-4 gap-y-1">
          {posting.cost && <div><dt>{uiText("成本", "Cost")}</dt><dd className="m-0 text-ink-2">{posting.cost}</dd></div>}
          {posting.price && <div><dt>{uiText("价格", "Price")}</dt><dd className="m-0 text-ink-2">{posting.price}</dd></div>}
        </dl>}
      </li>)}</ul>
    </details>
  </div>
}
