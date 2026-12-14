import { useI18n } from "../../i18n"
import { useState, useRef, useEffect } from 'react'
import { N26StatementBalances } from './N26StatementBalances'
import { accountsApi } from '../../api/accounts'
import { publicErrorMessage } from '../../api/errors'
import { queueApi, type N26TransferChoice } from '../../api/queue'
import { ApiError } from '../../api/errors'
import { cls, money, signed } from '../../lib/presentation/amount'
import { readRefreshActive } from '../../api/readCache'
import { useReadRefresh } from '../../api/useRead'
import { TOLERANCE_BALANCE } from '../../api/constants'
import type { QueueDoc, BookBalances } from '../../api/types'
import type { PeriodEligibility } from '../../api/periodTypes'
import type { ReviewWriteGuard } from '../../lib/reviewWriteGuard'
import { scrollElementIntoView } from '../../lib/scroll'
import { useQueue } from '../../hooks/useQueue'
import { parseAmt } from '../transactions/DecisionEvidence'
import { Collapse, CollapseChevron } from '../Collapse'
import { InfoTip } from '../ui/InfoTip'
import { Section, SectionBody, SectionHead } from '../layout/Section'
import { Banner } from '../layout/Banner'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../ui/table'
import { REVIEW_ROW as ROW, ReviewNote as Note } from './ReviewQueueRows'

export function ReviewBalances({ onWriteGuard, onWriteIssue, month, doc, onSave, readBlocked, pendingSave = false, staging = false, stagedValues, period, allowStatementWrites, reloadAfterStatement }: {
  month: string
  doc: NonNullable<ReturnType<typeof useQueue>['doc']>
  readBlocked: boolean
  pendingSave?: boolean
  staging?: boolean
  stagedValues?: Record<string, string | string[]> | null
  period?: PeriodEligibility | null
  onWriteGuard?: (guard: ReviewWriteGuard | null) => void
  onWriteIssue?: () => void
  allowStatementWrites: boolean
  reloadAfterStatement: () => Promise<QueueDoc | null>
  onSave: (b: Record<string, string | string[]>) => Promise<boolean>
}) {
  const { t: uiText } = useI18n()
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [book, setBook] = useState<BookBalances | null>(null)
  const [auto, setAuto] = useState(false)
  const [unsaved, setUnsaved] = useState(false)
  const [confirming, setConfirming] = useState<'iban' | 'balance' | 'link' | null>(null), confirmingNow = useRef(false)
  const [linkWasCleared, setLinkWasCleared] = useState(false)
  const [confirmationError, setConfirmationError] = useState<string | null>(null)
  const original = (row: QueueDoc['manual_rows'][number]) => {
    const value = stagedValues && Object.hasOwn(stagedValues, row.account) ? stagedValues[row.account]! : row.value
    return Array.isArray(value) ? value.join('，') : value
  }
  const unsavedRows = doc.manual_rows.filter((row) => Object.hasOwn(draft, row.account) && draft[row.account]!.trim() !== original(row))
  const confirmable = period?.phase === 'ended' ? doc.manual_rows.filter(row => row.verification?.status === 'needs_confirmation'
    && !(stagedValues && Object.hasOwn(stagedValues, row.account))
    && (Array.isArray(row.value) ? row.value.some(value => value.trim() !== '') : row.value.trim() !== '')) : []
  const draftNow = useRef(draft)
  draftNow.current = draft
  const writingNow = useRef(0)
  const balanceState = useRef({ doc, original, readBlocked, pendingSave })
  balanceState.current = { doc, original, readBlocked, pendingSave }
  const balanceIssueCallback = useRef(onWriteIssue)
  balanceIssueCallback.current = onWriteIssue
  const writeGuard = useRef<ReviewWriteGuard>({
    read: () => {
      if (writingNow.current || confirmingNow.current || balanceState.current.pendingSave)
        return { kind: 'saving', message: '正在保存或核实余额，请稍候。', target: '#rv-balances' }
      const changed = balanceState.current.doc.manual_rows.find(
        (row) =>
          Object.hasOwn(draftNow.current, row.account) &&
          draftNow.current[row.account]!.trim() !== balanceState.current.original(row)
      )
      return changed
        ? { kind: 'dirty', message: '先保存本页修改。', target: changed.account }
        : null
    },
    focus: () => {
      const changed = balanceState.current.doc.manual_rows.find(
        (row) =>
          Object.hasOwn(draftNow.current, row.account) &&
          draftNow.current[row.account]!.trim() !== balanceState.current.original(row)
      )
      const input = [...document.querySelectorAll<HTMLInputElement>('[data-balance-account]')].find(
        (n) => n.dataset.balanceAccount === changed?.account
      )
      const target = input ?? document.getElementById('rv-balances')
      if (target) {
        scrollElementIntoView(target)
        target.focus({ preventScroll: true })
      }
    },
    discard: () => {
      draftNow.current = {}
      setDraft({})
      setUnsaved(false)
    }
  })
  useEffect(() => {
    onWriteGuard?.(writeGuard.current)
    return () => onWriteGuard?.(null)
  }, [onWriteGuard])
  useEffect(() => {
    balanceIssueCallback.current?.()
  })
  const saveBalances = async (values: Record<string, string | string[]>) => {
    const submitted = Object.fromEntries(
      Object.keys(values).map((key) => [key, draftNow.current[key]])
    )
    writingNow.current++
    balanceIssueCallback.current?.()
    try {
      const accepted = await onSave(values)
      if (accepted) {
        const next = { ...draftNow.current }
        for (const key of Object.keys(values)) if (next[key] === submitted[key]) delete next[key]
        draftNow.current = next
        setDraft(next)
      }
      return accepted
    } finally {
      writingNow.current--
      balanceIssueCallback.current?.()
    }
  }
  const confirmationBlocked = readBlocked || pendingSave || confirming !== null || unsavedRows.length > 0
  const statement = doc.balances?.n26_statement
  const confirmIban = async () => {
    if (!statement || statement.iban_confirmed || !allowStatementWrites || confirmationBlocked
        || confirmingNow.current || readRefreshActive()) return
    confirmingNow.current = true
    setConfirming('iban')
    setConfirmationError(null)
    balanceIssueCallback.current?.()
    try {
      await accountsApi.n26Statement(statement.account_id, { month, confirm_iban_digest: statement.iban_digest })
      const fresh = (await reloadAfterStatement())?.balances?.n26_statement
      if (!fresh?.iban_confirmed || fresh.account_id !== statement.account_id || fresh.iban_digest !== statement.iban_digest)
        setConfirmationError('账户尾号的确认结果尚待核实，请重新读取本月记录。')
    } catch (failure) {
      setConfirmationError(publicErrorMessage(failure, '未能确认账户尾号，请重新读取结单后核对。'))
    } finally {
      confirmingNow.current = false
      setConfirming(null)
      balanceIssueCallback.current?.()
    }
  }
  const changeTransfer = async (bankRowId: string, choice: N26TransferChoice) => {
    const reference = choice.voucher_ref
    if (!statement?.statement_revision || (reference && !statement.iban_confirmed) || !allowStatementWrites || confirmationBlocked
        || confirmingNow.current || readRefreshActive()) return
    confirmingNow.current = true
    setConfirming('link')
    setConfirmationError(null)
    balanceIssueCallback.current?.()
    try {
      const result = await queueApi.n26TransferLink(month, statement.statement_revision, bankRowId, choice)
      if (!result.ok || !result.reextract) throw new Error()
      const fresh = (await reloadAfterStatement())?.balances?.n26_statement
      if (choice.voucher_ref === null) {
        if (fresh?.saved_links && !fresh.saved_links.some(row => row.bank_row_id === bankRowId))
          setLinkWasCleared(true)
        else setConfirmationError('撤销结果尚待核实，请重新读取本月记录。')
      } else {
        setLinkWasCleared(false)
        const locator = choice.voucher_ref.locator
        const chosen = fresh?.conflicts?.find(row => row.bank_row_id === bankRowId)
        if (chosen?.selected_voucher_ref?.locator !== locator && !fresh?.matches.some(row => row.voucher_ref.locator === locator))
          setConfirmationError('已提交选择，结果尚待核实。请重新读取本月记录。')
      }
    } catch (failure) {
      setConfirmationError(publicErrorMessage(failure, '未能核实此选择，请重新读取本月记录。'))
    } finally {
      confirmingNow.current = false
      setConfirming(null)
      balanceIssueCallback.current?.()
    }
  }
  const confirmExisting = async () => {
    if (!confirmable.length || confirmationBlocked || confirmingNow.current || readRefreshActive()) return
    confirmingNow.current = true; setConfirming('balance'); setConfirmationError(null)
    try {
       
       
      const values = Object.fromEntries(confirmable.map(row => [row.account, Array.isArray(row.value) ? [...row.value] : row.value]))
      const saved = await saveBalances(values)
      if (!saved) setUnsaved(true)
    } catch (failure) { setConfirmationError(failure instanceof ApiError ? failure.detail : '确认结果尚未核实，请刷新队列后检查。') }
    finally { confirmingNow.current = false; setConfirming(null) }
  }

   
   
   
   
  useEffect(() => { queueApi.bookBalances(month).then(setBook).catch(() => setBook(null)) },
    [month])
  useReadRefresh(() => queueApi.bookBalances(month).then(setBook).catch(() => setBook(null)))

  return (
    <Section id="rv-balances">
      <SectionHead title={confirmable.length ? uiText("确认期末余额", "Confirm closing balance") : uiText("期末余额", "Closing balance")} meta={period?.phase === 'in_progress' ? '可在月末填写' : undefined}>
        {confirmable.length > 0 && <Button variant={doc.counts.unresolved === 0 ? 'default' : 'outline'} size={doc.counts.unresolved === 0 ? 'default' : 'sm'} disabled={confirmationBlocked} loading={confirming === 'balance'} onClick={() => { void confirmExisting() }}>{uiText("确认已填期末余额", "Confirm entered balances")}</Button>}
      </SectionHead>
      <SectionBody>
        {statement && <N26StatementBalances month={month} statement={statement}
          onChangeLink={allowStatementWrites ? changeTransfer : undefined} linkWasCleared={linkWasCleared}
          onConfirm={allowStatementWrites ? () => { void confirmIban() } : undefined}
          disabled={confirmationBlocked} confirming={confirming === 'iban'}
          onChanged={() => { void reloadAfterStatement() }} />}
        {confirmationError && <Banner tone="warn">{confirmationError}</Banner>}
        {(readBlocked || unsaved && unsavedRows.length > 0) && <p role="status" className="m-0 mb-3 text-sm text-warn">
          {readBlocked ? uiText("最新队列读取失败，余额输入暂不可保存。请先重试读取。", "Reload the latest review queue to save balances.")
            : uiText("有余额输入尚未保存，请核对后重新保存。", "Some balances were not saved. Review and save them again.")}
        </p>}
        {!readBlocked && unsaved && unsavedRows.length > 0 && <Button size="sm" variant="outline"
          onClick={() => {
            const values = Object.fromEntries(unsavedRows.map((row) => {
              const value = draft[row.account]!.trim()
              return [row.account, row.multi ? value.split(/[，,]/).map((s) => s.trim()).filter(Boolean) : value]
            }))
            void onSave(values).then((ok) => setUnsaved(!ok))
          }}>{uiText("保存未提交的余额", "Save pending balances")}</Button>}
        {doc.manual_rows.length === 0
          ? <Note>{uiText("没有需要手工抄录的账户", "No accounts require manual balances")}</Note>
          : (
            <Table scrollLabel={uiText("月末余额核对", "Month-end reconciliation")}>
              <TableHeader>
                <TableRow>
                  <TableHead className="text-left">{uiText("账户", "Accounts")}</TableHead>
                  <TableHead className="text-left"><span className="inline-flex items-center gap-1">{uiText("你抄的余额", "Entered balance")}
                    {doc.manual_rows.some(row => row.multi) && <InfoTip label={uiText("多币种余额填写说明", "Entering multiple currencies")}>{uiText("多币种用逗号分隔，例如 100 CNY，20 HKD。", "Separate balances with commas, e.g. 100 CNY, 20 HKD.")}</InfoTip>}
                  </span></TableHead>
                  <TableHead>{staging ? uiText("当前账面参考", "Current book balance") : uiText("账面", "Book value")}</TableHead>
                  <TableHead>{uiText("差额", "Difference")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {doc.manual_rows.map((r) => {
                  const cur = draft[r.account] ?? original(r)
                  const b = book?.[r.account]
                  const typed = parseAmt(cur)
                   
                   
                  const bookNum = typed && b ? (b.book[typed.ccy] ?? 0) : undefined
                  const diff = typed && bookNum !== undefined
                    ? typed.n - bookNum : null
                  const bad = cur.trim() !== '' && !typed && !r.multi
                  return (
                    <TableRow key={r.account}>
                      <TableCell className="text-left">{r.cn}</TableCell>
                      <TableCell className="text-left">
                        <Input
                          size="compact"
                          disabled={readBlocked}
                          className={(r.multi ? 'w-72' : 'w-40') + (bad ? ' border-neg' : '')}
                          aria-invalid={bad || undefined}
                          value={cur}
                          title={cur}
                          placeholder={uiText("未提供余额", "No balance provided")}
                          data-balance-account={r.account}
                          onChange={(e) => { const next = { ...draftNow.current, [r.account]: e.target.value }; draftNow.current = next; setDraft(next); balanceIssueCallback.current?.() }}
                          onBlur={(e) => {
                            if (readBlocked || readRefreshActive()) { setUnsaved(true); return }
                            const v = e.target.value.trim()
                            const orig = original(r)
                            if (v === orig) return
                            void saveBalances({
                              [r.account]: r.multi
                                ? v.split(/[，,]/).map((s) => s.trim()).filter(Boolean)
                                : v,
                            }).then((ok) => setUnsaved(!ok))
                          }}
                        />
                        <div className="mt-1 space-y-1" data-balance-verification={r.verification?.status ?? 'unavailable'}>
                          <Badge variant={cur.trim() !== original(r) || stagedValues && Object.hasOwn(stagedValues, r.account) ? 'mut' : r.verification?.status === 'period_end_confirmed' ? 'ok' : r.verification?.status === 'needs_confirmation' ? 'warn' : 'mut'}>
                            {cur.trim() !== original(r) ? uiText("输入尚未保存", "Unsaved input") : stagedValues && Object.hasOwn(stagedValues, r.account) ? uiText("草稿待预览核对", "Draft awaiting preview")
                              : r.verification?.status === 'period_end_confirmed' ? uiText("已确认期末余额", "Closing balance confirmed")
                                : r.verification?.status === 'needs_confirmation' ? uiText("期末余额待确认", "Confirm closing balance")
                                  : r.verification?.status === 'interim_unconfirmed' ? uiText("中期已填，尚未核对", "Interim balance entered, not verified")
                                    : r.verification?.status === 'missing' ? uiText("未提供", "Unavailable") : uiText("核对状态未提供", "Review status unavailable")}
                          </Badge>
                          {r.verification?.as_of && cur.trim() === original(r) && !(stagedValues && Object.hasOwn(stagedValues, r.account)) && <span className="block text-tiny text-ink-3">{uiText("余额截至", "Balance as of")} {r.verification.as_of}</span>}
                        </div>
                        {bad && (
                          <div className="mt-1 text-tiny text-neg">{uiText("格式应为「金额 币种」", "Use amount followed by currency")}</div>
                        )}
                        {r.measurement === 'snapshot' && (
                          <div className="mt-1 text-tiny text-ink-3">
                            {uiText("填月末净值", "Enter month-end value")}
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="tnum">
                        {b
                          ? (Object.entries(b.book).map(([c, v]) =>
                              `${money(v)} ${c}`).join('　') || '0.00')
                          : '—'}
                      </TableCell>
                      <TableCell className={`tnum ${staging || diff === null ? '' :
                        diff === 0 ? '' : cls(diff)}`}>
                        {staging ? uiText("待影响预览核对", "Pending impact review") : diff === null ? '—'
                          : diff === 0 ? uiText("金额一致", "Amounts match") : Math.abs(diff) < TOLERANCE_BALANCE ? uiText("微小差额", "Minor difference") : signed(diff)}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          )}
        {unsavedRows.some(row => draft[row.account]?.trim() === '') && <p className="mt-3 text-min text-warn">{uiText("清空会撤回手工余额，账单中的余额仍参与核对。", "Clearing removes the manual balance. Statement balances still count.")}</p>}
        {doc.manual_rows.some(row => row.verification?.reason || row.verification?.confirmed_on || row.verification?.basis) && <details className="mt-3">
          <summary className="cursor-pointer text-sm text-ink-2">{uiText("已保存余额的确认依据", "Saved balance evidence")}</summary><div className="mt-2 space-y-2 text-sm text-ink-3">
            {doc.manual_rows.map(row => <div key={row.account}><span className="text-ink">{row.cn}</span>{row.verification?.reason && <p>{row.verification.reason}</p>}
              {row.verification?.basis && <p className="flex flex-wrap gap-x-3 gap-y-1">
                <span>{row.verification.basis === 'legacy_formal' ? uiText("原正式归档依据", "Original archive") : uiText("用户明确确认", "Confirmed by you")}</span>
                {row.verification.confirmed_on && <span>{uiText("确认于", "Confirmed on")} <time dateTime={row.verification.confirmed_on}>{row.verification.confirmed_on}</time></span>}
              </p>}
            </div>)}
          </div>
        </details>}

        {book && doc.manual_rows.some((r) => book[r.account]?.manual_outside_block) && (
          <p className="mt-3 mb-0 text-tiny leading-notes text-ink-3">
            {uiText("含手工补录的账户，差额先查补录。", "Check manual entries first if balances differ.")}
          </p>
        )}
        {book && doc.manual_rows.some((r) => book[r.account]?.dropped_ccys.length) && (
          <p className="mt-3 mb-0 text-tiny leading-notes text-neg">
            {uiText("不含报表币种之外的头寸。", "Excludes positions outside the reporting currencies.")}
          </p>
        )}

        {doc.auto_rows.length > 0 && (
          <div className="mt-4">
            <button type="button" aria-expanded={auto} onClick={() => setAuto((o) => !o)}
                    className="flex items-center gap-1.5 cursor-pointer text-sm font-bold text-forest">
              <CollapseChevron open={auto} className="size-4" /> {uiText("已自动对账", "Reconciled automatically")} {doc.auto_rows.length} {uiText("户", "accounts")}
            </button>
            <Collapse open={auto}>
              <div className="mt-2">
                {doc.auto_rows.map((r) => (
                  <div key={r.account} className={ROW}>
                    <span className="min-w-0 flex-1 truncate text-sm text-ink">{r.cn}</span>
                    <span className="min-w-0 truncate text-min text-ink-3">
                      {r.values.join('；')}
                    </span>
                    <Badge variant="mut">{uiText("结单已给", "From statement")}</Badge>
                  </div>
                ))}
              </div>
            </Collapse>
          </div>
        )}
      </SectionBody>
    </Section>
  )
}
