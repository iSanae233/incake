import { useI18n } from "../../i18n"
import type { N26TransferChoice } from '../../api/queue'
import { monthStepHref } from '../Pipeline'
import { navigate } from '../../router'
import type { N26StatementReview } from '../../api/types'
import { N26StatementTotals } from '../N26StatementTotals'
import { Amount } from '../Amount'
import { VoucherButton } from '../corrections/VoucherDetails'
import { Button } from '../ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../ui/table'

export function N26StatementBalances({ month, statement, onConfirm, onChangeLink, linkWasCleared, confirming, disabled, onChanged }: {
  month: string
  onChangeLink?: (bankRowId: string, choice: N26TransferChoice) => Promise<void>
  linkWasCleared: boolean
  statement: N26StatementReview
  onConfirm?: () => void
  confirming: boolean
  disabled: boolean
  onChanged: () => void
}) {
  const { t: uiText } = useI18n()
  const s = statement
  const openingDiffers = s.opening_difference !== null && Number(s.opening_difference) !== 0
  const closingDiffers = s.closing_difference !== null && Number(s.closing_difference) !== 0
  const amounts = [
    { label: '银行结单', opening: s.bank_opening, closing: s.bank_closing },
    { label: '账面', opening: s.book_opening, closing: s.book_closing },
    { label: '差额（银行减账面）', opening: s.opening_difference, closing: s.closing_difference },
  ]
  const savedLinks = s.saved_links ?? []
  const conflicts = s.conflicts ?? []
  const standaloneLinks = savedLinks.filter(link => !conflicts.some(row => row.bank_row_id === link.bank_row_id))
  const revoke = (link: (typeof savedLinks)[number]) => onChangeLink && s.statement_revision && (
    <Button type="button" size="sm" variant="link" disabled={disabled}
      onClick={() => { void onChangeLink(link.bank_row_id, { voucher_ref: null, previous_peer: link.previous_peer }) }}>{uiText("撤销关联", "Unlink")}</Button>
  )
  return <section aria-label={uiText("N26 月结单核对", "Reconcile N26 statement")} className="mb-6 space-y-3" data-n26-statement>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h3 className="m-0 text-body font-bold">{uiText("N26 月结单", "N26 monthly statement")}</h3>
      <span className="text-min text-ink-3">{s.opening_date} {uiText("至", "to")} {s.closing_date}</span>
    </div>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm">
      <span>{uiText("IBAN 尾号", "IBAN ending in")} {s.iban_tail}</span>
      {s.iban_confirmed ? <span className="text-min text-ink-3">{uiText("已核对", "Reviewed")}</span>
        : onConfirm && <Button type="button" variant="outline" size="sm"
            disabled={disabled || confirming} loading={confirming}
            onClick={onConfirm}>{uiText("确认此尾号属于我的账户", "Confirm this account ending is mine")}</Button>}
    </div>
    <N26StatementTotals statement={s} />
    <Table className="max-w-xl">
      <TableHeader><TableRow>
        <TableHead>{uiText("余额（", "Balance (")}{s.currency}）</TableHead>
        <TableHead className="text-right">{uiText("期初", "Opening")}</TableHead>
        <TableHead className="text-right">{uiText("期末", "Closing")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>{amounts.map(row => <TableRow key={row.label}>
        <TableCell>{row.label}</TableCell>
        <TableCell className="text-right"><Amount raw={row.opening} unit={s.currency} /></TableCell>
        <TableCell className="text-right"><Amount raw={row.closing} unit={s.currency} /></TableCell>
      </TableRow>)}</TableBody>
    </Table>
    {openingDiffers ? <p className="m-0 text-sm text-warn">{uiText("期初有差额。请核对上期银行结余和原期初凭证。", "Check the prior bank balance and opening entry.")}</p>
      : closingDiffers && <p className="m-0 text-sm text-warn">{uiText("期末有差额。请核对本月银行交易及其入账金额。", "Check this month’s bank transactions and posted amounts.")}</p>}
    {s.movements_agree === false && <p className="m-0 text-sm text-warn">{uiText("本期资金流水尚未核平，请对照本月进出账和原凭证。", "Compare this period’s inflows and outflows with the original entries.")}</p>}
    {conflicts.map(conflict => <section key={conflict.bank_row_id} aria-label={uiText("待核对的银行交易", "Bank transactions to review")}
      className="space-y-1.5 text-sm" data-n26-conflict>
      <h4 className="m-0 text-sm font-bold">{conflict.explicit_required
        ? uiText('关联对侧凭证', 'Link the matching entry') : uiText('核对同额交易', 'Review identical amounts')}</h4>
      <p className="m-0 flex flex-wrap gap-x-3 gap-y-1">
        <span>{conflict.date}</span><span>{conflict.payee}</span>
        <Amount raw={conflict.amount} ccy={s.currency}/>
      </p>
      <ul className="m-0 list-none space-y-2 p-0">
        {conflict.candidates.map(candidate => <li key={candidate.voucher_ref.locator}
          className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>{candidate.date}</span><span className="[overflow-wrap:anywhere]">{candidate.counterpart_account}</span>
          <VoucherButton reference={candidate.voucher_ref} label={uiText("查看候选凭证", "View matching entries")} onChanged={onChanged} />
          {candidate.voucher_ref.locator === conflict.selected_voucher_ref?.locator
            ? <span className="text-min text-ink-3">{uiText("已选，待重新识别", "Selected, pending reprocessing")}</span>
            : onChangeLink && s.iban_confirmed && s.statement_revision && <Button type="button" size="sm" variant="outline"
                disabled={disabled} onClick={() => { void onChangeLink(conflict.bank_row_id, { voucher_ref: candidate.voucher_ref }) }}>{uiText("选定此凭证", "Select this entry")}</Button>}
        </li>)}
      </ul>
      {conflict.explicit_required && conflict.candidates.length === 0 && !conflict.selected_voucher_ref &&
        <p className="m-0 text-ink-3">{uiText('没有可选的原凭证，请核对本笔用途。', 'No original entry is available. Review this movement separately.')}</p>}
      {savedLinks.filter(link => link.bank_row_id === conflict.bank_row_id).map(link =>
        <span key={link.bank_row_id}>{revoke(link)}</span>)}
      {conflict.selected_voucher_ref && onChangeLink && <Button type="button" variant="outline" size="sm"
        disabled={disabled} onClick={() => navigate(monthStepHref(month, 1))}>{uiText("前往重新识别 N26", "Reprocess N26")}</Button>}
    </section>)}
    {standaloneLinks.length > 0 && <div className="space-y-1.5 text-sm" data-n26-saved-links>
      <h4 className="m-0 text-sm font-bold">{uiText("人工关联", "Matched manually")}</h4>
      {standaloneLinks.map(link => <div key={link.bank_row_id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        {link.date && <span>{link.date}</span>}{link.payee && <span>{link.payee}</span>}
        <Amount raw={link.amount} ccy={s.currency} />
        {revoke(link)}
      </div>)}
    </div>}
    {linkWasCleared && onChangeLink && <div role="status" className="flex flex-wrap items-baseline gap-2 text-min">
      {uiText("已撤销关联", "Unlinked")}
      <Button type="button" size="sm" variant="outline" disabled={disabled}
        onClick={() => navigate(monthStepHref(month, 1))}>{uiText("前往重新识别 N26", "Reprocess N26")}</Button>
    </div>}
    {s.matches.length ? <details className="text-sm">
      <summary className="cursor-pointer">{uiText("已关联对侧凭证", "Matching entry linked")} {s.matched_count} {uiText("笔", "transactions")}</summary>
      <ul className="m-0 list-none space-y-2 p-0 pt-2">
        {s.matches.map((row, index) => <li key={row.voucher_ref.locator + ':' + index}
          className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-min text-ink-3">{row.date}</span>
          <span className="min-w-0 break-words">{row.payee}</span>
          <Amount raw={row.amount} ccy={s.currency} />
          <span className="text-min text-ink-3 [overflow-wrap:anywhere]">{row.counterpart_account}</span>
          <VoucherButton reference={row.voucher_ref} label={uiText("查看原凭证", "View original entry")} onChanged={onChanged} />
        </li>)}
      </ul>
    </details> : <p className="m-0 text-min text-ink-3">{uiText("已关联对侧凭证", "Matching entry linked")} {s.matched_count} {uiText("笔", "transactions")}</p>}
  </section>
}
