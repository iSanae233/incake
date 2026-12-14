import { useFunctionalCurrency } from '../hooks/useFunctionalCurrency'

import { cashPeriodLabel, feedKindLabel, sourceLabel, transactionKindLabel } from '../lib/ledgerLanguage'
import { ManualCsv } from '../components/ManualCsv'
import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { reportsApi, dailyViewPath } from '../api/reports'
import { signed, wiseAmount } from '../lib/presentation/amount'
import { ApprovedPurposeDetails, ApprovedPurposeLine, ApprovedDecisionHistory, isApprovedPurpose } from '../components/ApprovedPurpose'
import { Amount } from '../components/Amount'
import { hasTransactionMoney, TransactionMoney } from '../components/TransactionMoney'
import { isSecurityTrade, transactionTitle } from '../lib/transactionDisplay'
import { GroupAssignmentNote } from '../components/PaymentGroupEvidence'
import type {
  FeedRow, Transactions,
} from '../api/types'
import { useRead, useViewState } from '../api/useRead'
import { readContext, readPath } from '../api/readCache'
import type { DailyView } from '../api/dailyTypes'
import { useDailySelection } from '../hooks/useDailySelection'
import { DailyPeriodControls } from '../components/DailyPeriodControls'
import { ReadNotice } from '../components/ReadNotice'
import { ActualCashNotice } from '../components/ActualCashNotice'
import { DailyCashTotals } from '../components/DailyCashTotals'
import { ChannelLogo, NeutralMark } from '../components/ChannelLogo'
import { Collapse, CollapseChevron } from '../components/Collapse'
import { EmptyNext, EMPTY_BOX } from '../components/EmptyNext'
import { Banner } from '../components/layout/Banner'
import { Button } from '../components/ui/button'
import { EntryTags } from '../components/EntryTags'
import { RepaymentBreakdownDetails, TransactionEvidence } from '../components/TransactionEvidence'
import {
  LegacyManualVoidButton, EditEntryButton, NewEntryButton, WhyNoDelete,
} from '../components/EntryDialog'
import { VoucherButton } from '../components/corrections/VoucherDetails'
import { FilterSelect } from '../components/layout/FilterSelect'
import {
  busyFade, Section, SectionBody, SectionHead, SECTION_GAP,
} from '../components/layout/Section'
import { DEFAULT_PAGE_SIZE, Pager, SERVER_PAGE_SIZES } from '../components/Pager'
import { Input } from '../components/ui/input'
import { Skeleton } from '../components/ui/skeleton'

const CAT_COLORS = [
  'var(--color-cat-1)', 'var(--color-cat-2)', 'var(--color-cat-3)',
  'var(--color-cat-4)', 'var(--color-cat-5)', 'var(--color-cat-6)',
]

const SUB_ALPHA = 0.42

function CatRow({ name, v, max, color, sub }: {
  name: string; v: number; max: number
  color: string; sub?: boolean
}) {
  const paint = { background: color, opacity: sub ? SUB_ALPHA : 1 }
  return (
    <div className={`grid grid-cols-[minmax(0,1fr)_minmax(0,58%)] items-center gap-x-3 gap-y-1 py-1 @min-[25rem]:grid-cols-[6rem_minmax(0,1fr)_10rem] ${sub ? 'pl-5' : ''}`}>
      <span className={`min-w-0 wrap-anywhere text-min ${
        sub ? 'text-ink-2' : 'text-ink'}`}>
        {name}
      </span>

      <span aria-hidden="true"
            className="col-span-full row-start-2 h-1.5 overflow-hidden rounded-pill bg-bg-neutral @min-[25rem]:col-auto @min-[25rem]:row-auto">
        <span className="block h-full transition-[width] duration-base ease-soft"
              style={{ ...paint, width: `${(Math.abs(v) / max * 100).toFixed(1)}%` }} />
      </span>
      <span data-cash-category-amount className="min-w-0 text-min">
        <Amount value={v} size="min" tone="none" overflow="scroll" scrollLabel={`${name}金额`}
                className={v < 0 ? 'text-neg' : sub ? 'text-ink-2' : 'text-ink'} />
      </span>
    </div>
  )
}

interface Filters {
  kind: string; account: string; account_id: string; q: string
}
const NO_FILTER: Filters = { kind: '', account: '', account_id: '', q: '' }

export function SpendingPage() {
  const { t: uiText } = useI18n()
  const period = useDailySelection()
  const selected = period.selection
  const pastMonth = selected.kind === 'months' && selected.from === selected.to && selected.from < period.today.slice(0, 7)
    ? selected.from : undefined
  const actualPeriod = { ...period.query, basis: 'actual_cash' } as const
  const [f, setF] = useViewState<Filters>('spending.filters', NO_FILTER)
  const periodKey = readPath(dailyViewPath(actualPeriod))
  const [page, setPage] = useViewState('spending.page:' + periodKey, 1)
  const [size, setSize] = useViewState('spending.size', DEFAULT_PAGE_SIZE)
  const [appliedQ, setAppliedQ] = useViewState('spending.appliedQ', f.q)
  const searchPending = appliedQ !== f.q
  useEffect(() => {
    if (!searchPending) return
    const timer = window.setTimeout(() => { setAppliedQ(f.q); setPage(1) }, 220)
    return () => window.clearTimeout(timer)
  }, [f.q, appliedQ])
  const query = { ...actualPeriod, ...f, q: appliedQ, include_transactions: 1 as const, page, size }
  const hasFilters = Boolean(query.kind || query.account_id || query.account || query.q.trim())

  const stats = useRead(readPath(dailyViewPath(query)), () => reportsApi.dailyView(query))
  const previous = useRef<{ ledger: number; period: string; value: DailyView } | null>(null)
  if (stats.data) previous.current = { ledger: readContext(), period: periodKey, value: stats.data }

  const s = stats.data ?? (previous.current?.ledger === readContext() && previous.current.period === periodKey ? previous.current.value : null)
  const u = s?.flow, d = stats.data?.transactions ?? null
  const busy = stats.busy
  const searching = searchPending || Boolean(appliedQ && busy)
  const [facets, setFacets] = useViewState<Transactions['facets'] | null>('spending.facets', null)
  useEffect(() => { if (d) setFacets(d.facets) }, [d])
  const options = facets?.account_options ?? (facets?.accounts ?? []).map(value => ({ value, label: value }))
  const set = (key: keyof Filters, value: string) => {
    setF(old => key === 'account_id' || key === 'account'
      ? { ...old, account_id: '', account: '', [key]: value } : { ...old, [key]: value })
    if (key !== 'q') setPage(1)
  }

  const wrote = () => {}
  const smax = u ? Math.max(...u.spend_cats.map(c => Math.abs(c.v)), 1) : 1
  const imax = u ? Math.max(...u.income_cats.map(c => Math.abs(c.v)), 1) : 1

  return (
    <div className={SECTION_GAP} data-daily-ready={Boolean(stats.data) && !busy && !searchPending && !stats.error}
      data-daily-mode={stats.data?.period.mode} data-daily-revision={stats.data?.source.revision}
      data-daily-from={stats.data?.period.from ?? undefined} data-daily-to={stats.data?.period.to ?? undefined}>
      <DailyPeriodControls state={period} period={s?.period} showPeriodLabel={false} onChange={() => setPage(1)} />

      <Section id="sp-pulse">
        <SectionHead title={uiText("日常收付", "Cash activity")} meta={s && <span className="flex flex-wrap gap-x-3">
          <span>{cashPeriodLabel(s.period, uiText)}</span><span>{s.currency}</span>
        </span>}>
          {busy && s && <span role="status" aria-live="polite" className="text-min text-ink-3">{uiText("正在更新…", "Updating…")}</span>}
          <ManualCsv month={pastMonth} />
          <NewEntryButton onDone={wrote} />
        </SectionHead>
        <SectionBody className={busyFade(busy && !s)}>

          <ReadNotice error={stats.error} retained={Boolean(s)} retry={stats.retry} />
          <ActualCashNotice flow={u} />
          {(u || !stats.error) && <DailyCashTotals totals={u} busy={busy} />}
        </SectionBody>
      </Section>

      {s && u && (
        <div className="grid gap-10 [grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr))]"
             aria-busy={busy}>
          <Section id="sp-spend-cats">
            <SectionHead title={uiText("付款去向", "Where money went")} />
            <SectionBody className="@container">
              {u.spend_cats.length ? u.spend_cats.map((c, i) => {
                const color = CAT_COLORS[i % CAT_COLORS.length]!
                return (
                  <div key={c.name}>
                    <CatRow name={c.name} v={c.v} max={smax} color={color} />

                    {(c.children ?? []).filter(child => child.name !== c.name || child.v !== c.v).map((ch) => (
                      <CatRow key={ch.account ?? ch.name} name={ch.name} v={ch.v} max={smax}
                              color={color} sub />
                    ))}
                  </div>
                )
              }) : <EmptyNext fallback={uiText('本期暂无付款', 'No payments for this period.')} />}
            </SectionBody>
          </Section>

          <Section id="sp-income-cats">
            <SectionHead title={uiText("收款来源", "Where money came from")} />
            <SectionBody className="@container">
              {u.income_cats.length ? u.income_cats.map((c, i) => {
                const color = c.v < 0 ? 'var(--color-neg)' : CAT_COLORS[i % CAT_COLORS.length]!
                return <div key={c.name}>
                  <CatRow name={c.name} v={c.v} max={imax} color={color}/>
                  {c.children?.map(ch => <CatRow key={ch.account ?? ch.name} name={ch.name}
                    v={ch.v} max={imax} color={color} sub/>)}
                </div>
              }) : <EmptyNext fallback={uiText('本期暂无收款', 'No receipts for this period.')} />}
            </SectionBody>
          </Section>
        </div>
      )}

      <Section id="sp-feed">
        <SectionHead title={uiText("收付流水", "Cash transactions")}
                     meta={!busy && !searchPending && d && d.total > 0 ? uiText(`共 ${d.total} 笔`, `${d.total} ${d.total === 1 ? 'transaction' : 'transactions'}`) : undefined}>
          {searching && <span className="text-min text-ink-3" role="status">{uiText("正在搜索…", "Searching…")}</span>}
        </SectionHead>

        <SectionBody>

          <div role="search" aria-label={uiText("流水筛选", "Filter transactions")} className="mb-4 grid grid-cols-2 items-end gap-3 py-3 xl:grid-cols-[minmax(8rem,1fr)_minmax(10rem,1.2fr)_minmax(14rem,1.5fr)]">
            <div className="min-w-0"><span className="mb-1 block text-min text-ink-3">{uiText("类型", "Type")}</span>
            <FilterSelect value={f.kind} onChange={(v) => set('kind', v)}
                          label={uiText("流水类型", "Transaction type")} className="w-full" placeholder={uiText("全部类型", "All types")}
                          items={[
                            { value: 'inc', label: uiText('收款', 'Money in') },
                            { value: 'exp', label: uiText('付款', 'Money out') },
                            { value: 'mut', label: uiText('内部划转', 'Internal transfer') },
                          ]} /></div>
            <div className="min-w-0"><span className="mb-1 block text-min text-ink-3">{uiText("账户", "Accounts")}</span>
            <FilterSelect value={f.account_id || f.account} onChange={(v) => set(facets?.account_options ? 'account_id' : 'account', v)}
                          label={uiText("流水账户", "Account")} className="w-full" placeholder={uiText("全部账户", "All accounts")}
                          wrapLabels items={options} /></div>
            <label className="col-span-2 min-w-0 xl:col-span-1"><span className="mb-1 block text-min text-ink-3">{uiText("搜索", "Search")}</span><Input type="search" aria-label={uiText("搜索流水", "Search transactions")} value={f.q} size="compact" className="w-full"
                   placeholder={uiText("商户、摘要、分类或渠道", "Merchant, memo, category or channel")}
                   onChange={(e) => set('q', e.target.value)} /></label>
          </div>

          <div className={busyFade(busy || searchPending)} aria-busy={busy || searchPending}
               inert={busy || searchPending}>
            {!d && stats.error ? null : !d && s && !busy ? <Banner>{uiText("本期流水暂不可用。", "Transactions unavailable for this period.")}<Button variant="outline" size="sm" onClick={stats.retry}>{uiText("重新读取", "Reload")}</Button></Banner>
              : <Feed d={d} hasFilters={hasFilters} pending={busy || searchPending} onWrote={wrote} />}
          </div>
          {d && !busy && !searchPending && (
            <Pager page={d.page} pages={d.pages} total={d.total} size={size}
                   sizes={SERVER_PAGE_SIZES} unit="transaction" showTotal={false}
                   className="mt-4 pt-3.5"
                   topId="sp-feed"
                   onPage={setPage}
                   onSize={(n) => { setSize(n); setPage(1) }} />
          )}
        </SectionBody>
      </Section>
    </div>
  )
}

function markOf(r: FeedRow) {
  return r.channel_id
    ? <ChannelLogo id={r.channel_id} size={30} />
    : <NeutralMark text={r.channel || r.who || r.chip} size={30} />
}

function CashMovements({ movements, details }: {
  movements: NonNullable<FeedRow['cash_movements']>; details?: boolean
}) {
  const base = useFunctionalCurrency()
  return <span data-cash-movements className={`flex min-w-0 max-w-full flex-col gap-1 ${details ? 'items-start' : 'items-end'}`}>
    {movements.map((movement, index) => (
      <span key={index} className="min-w-0 max-w-full">
        {details && <span className="flex flex-wrap gap-x-2 text-min text-ink-2 [overflow-wrap:anywhere]">
          {movement.counterparty_name ? <span>{movement.counterparty_name}</span> : movement.category && <span>{movement.category}</span>}
          {movement.account_cn && <span>{movement.account_cn}</span>}
        </span>}
        <Amount raw={movement.amount} value={movement.amount_cny} ccy={movement.currency}
          size="table" tone="cash" align={details ? 'left' : 'right'}
          overflow={details && movement.amount.length > 20 ? 'scroll' : undefined}
          subValue={movement.currency === base ? undefined : movement.amount_cny}
          subCcy={base} subApprox subFormat={signed} subTone="cash" />
      </span>
    ))}
  </span>
}

function Feed({ d, hasFilters, pending, onWrote }: {
  d: Transactions | null
  hasFilters: boolean
  pending: boolean
  onWrote: () => void
}) {
  const { t: uiText } = useI18n()

  const [open, setOpen] = useState<string | null>(null)

  if (!d) {

    return (
      <div aria-busy>
        <div className="pb-1.5"><Skeleton className="h-4 w-24" /></div>
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="flex h-14 items-center gap-3 px-1">
            <Skeleton className="size-[30px] shrink-0 rounded-pill" />
            <div className="min-w-0 flex-1">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="mt-1.5 h-3 w-56" />
            </div>
            <Skeleton className="h-4 w-20 max-w-[38%] shrink-0" />
          </div>
        ))}
      </div>
    )
  }
  if (!d.rows.length) {
    if (pending) return null
    return <p className={`m-0 ${EMPTY_BOX}`}>{d.total > 0
      ? uiText("此页没有交易", "No transactions on this page")
      : hasFilters ? uiText("无匹配交易", "No matching transactions")
        : uiText("本期暂无交易", "No transactions this period")}</p>
  }

  let lastDay = ''
  return (
    <div>
      {d.rows.map((r, i) => {
        const key = r.id ?? `${r.date}-${i}`
        const head = r.date !== lastDay
        if (head) lastDay = r.date
        return (
          <div key={key}>
            {head && <time dateTime={r.date} className={`block pb-1.5 text-min text-ink-3 ${i === 0 ? '' : 'mt-5'}`}>
              {r.date}
            </time>}
            <FeedLine r={r} open={open === key}
                      onToggle={() => setOpen(open === key ? null : key)} />

            <Collapse open={open === key}>
              <RowDetail r={r} open={open === key} onWrote={onWrote} />
            </Collapse>
          </div>
        )
      })}
    </div>
  )
}

const INLINE_MONEY_WIDTH = 44

function FeedLine({ r, open, onToggle }: {
  r: FeedRow; open: boolean; onToggle: () => void
}) {
  const { t: uiText } = useI18n()
  const host = useRef<HTMLDivElement>(null)
  const inlineMoney = useRef<HTMLSpanElement>(null)
  const measuredMoney = useRef(0)
  const [cashSplit, setCashSplit] = useState(false)
  useLayoutEffect(() => { measuredMoney.current = 0; setCashSplit(false) }, [r])
  useLayoutEffect(() => {
    const row = host.current
    if (!row || r.is_noncash) return
    let current = true
    const check = () => {
      if (!current) return
      const amount = inlineMoney.current
      if (!cashSplit && amount && amount.scrollWidth > amount.clientWidth + 1) {
        measuredMoney.current = amount.scrollWidth
        setCashSplit(true)
      } else if (cashSplit && row.clientWidth * INLINE_MONEY_WIDTH / 100 >= measuredMoney.current + 12) {
        if (row.querySelector('[data-feed-money-scroll]')?.contains(document.activeElement)) {
          row.querySelector<HTMLButtonElement>('[data-feed-row]')?.focus({ preventScroll: true })
        }
        setCashSplit(false)
      }
    }
    check()
    const observer = new ResizeObserver(check)
    observer.observe(row)
    void document.fonts.ready.then(check)
    return () => { current = false; observer.disconnect() }
  }, [r, cashSplit])

  const { text } = wiseAmount(r.amt, r.kind)
  const security = isSecurityTrade(r)
  const base = useFunctionalCurrency()
  const cny = r.period_amt_cny === undefined ? r.amt_cny : r.period_amt_cny
  const showConverted = cny !== null && r.ccy !== base
  const movements = r.cash_movements ?? []
  const cashCategories = [...new Set(movements.map(movement => movement.category))].filter(Boolean).join('、')
  const approved = isApprovedPurpose(r)
  const category = cashCategories || (security ? transactionKindLabel(r.transaction_kind, uiText) : approved ? null : r.chip)
  const money = movements.length
    ? <CashMovements movements={movements} />
    : r.cash_unresolved ? <span className="text-min text-warn">{uiText("收付待核实", "Verify cash activity")}</span>
      : <TransactionMoney value={r} cny={r.cash_movements ? undefined : cny} nature={security ? 'security' : 'cash'} fallback={<>
        {security && <span className="block text-tiny text-ink-3">{uiText("资金变动", "Cash movements")}</span>}
        <Amount value={r.amt} size="table" tone="cash" ccy={r.ccy} subTone="cash"
                subValue={showConverted && !r.cash_movements ? cny : undefined} subCcy={base} subApprox
                subFormat={(v) => (v === null || v === undefined
                  ? '—' : security ? signed(v) : wiseAmount(v, r.kind).text)}>
          {security ? signed(r.amt) : text}
        </Amount>
      </>} />
  return <>
    <div ref={host} data-feed-line data-noncash-feed-row={r.is_noncash || undefined}
         className={r.is_noncash ? 'grid min-w-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,44%)] sm:items-center sm:gap-3' : 'min-w-0'}>
      <button type="button" onClick={onToggle} aria-expanded={open} data-feed-row
              className="flex min-h-14 w-full min-w-0 items-center gap-2.5 rounded-input px-1 py-1.5 text-left transition-colors hover:bg-bg-neutral">
        <span aria-hidden="true" className="shrink-0">{markOf(r)}</span>
        <span className="min-w-0 flex-1">
          <span data-feed-title className="block text-body text-ink [overflow-wrap:anywhere]">
            {transactionTitle(r, r.payee || r.who || '—')}
          </span>
          <span data-feed-context className="flex min-w-0 flex-wrap gap-x-2.5 gap-y-0.5 text-min text-ink-3 [overflow-wrap:anywhere]">
            {r.account && <span data-feed-account className="min-w-0 max-w-full text-ink-2">{r.account}</span>}
            {category && <span className="min-w-0 max-w-full">{category}</span>}
          </span>
        </span>

        {!r.is_noncash && !cashSplit && <span ref={inlineMoney} data-feed-inline-money
          style={{ maxWidth: INLINE_MONEY_WIDTH + '%' }} className="block min-w-0 shrink-0 overflow-hidden text-right">
          <span className="block w-max min-w-full">{money}</span>
        </span>}
        <CollapseChevron open={open} className="size-4 text-ink-3" />
      </button>
      {r.is_noncash && <div className="min-w-0 px-1 pb-2 text-right sm:pb-0">{money}</div>}
      {!r.is_noncash && cashSplit && <div className="min-w-0 px-1 pb-2">
        <div data-feed-money-scroll role="region" tabIndex={0} aria-label={uiText("原币金额与币种", "Original amount and currency")}
             className="min-w-0 max-w-full overflow-x-auto text-right focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
          <span className="block w-max min-w-full">{money}</span>
        </div>
      </div>}
    </div>
    {approved && <ApprovedPurposeLine value={r.approved_purpose} />}
    <GroupAssignmentNote evidence={r.description_evidence} />
  </>
}

function Cell({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="text-min text-ink-3">{k}</div>
      <div className="mt-0.5 min-w-0 text-sm text-ink [overflow-wrap:anywhere]">{children}</div>
    </div>
  )
}

function RowDetail({ r, open, onWrote }: { r: FeedRow; open: boolean; onWrote: () => void }) {
  const { t: uiText } = useI18n()
  const security = isSecurityTrade(r)
  const dash = (v: string) => (v ? v : '—')
  const approved = isApprovedPurpose(r)
  const lookupLegacyManual = open && !approved && !r.is_noncash && !r.voucher_ref && r.source === 'manual' && Boolean(r.id)
  const canEdit = r.editable && !!r.id && (!(approved || r.is_noncash) || r.allowed_actions?.includes('edit_note') && r.editable_fields.includes('note'))

  const base = useFunctionalCurrency()
  const cny = r.period_amt_cny === undefined ? r.amt_cny : r.period_amt_cny
  const showConverted = !r.cash_movements && cny !== null && r.ccy !== base
  const specialKind = r.transaction_kind === 'repayment'
    || r.transaction_kind === 'external_purpose'
    || r.transaction_kind === 'legacy_liability_transfer'
    || r.transaction_kind === 'refund' || r.transaction_kind === 'borrowing'

  return (
    <div className="mt-1 mb-4 py-2 pl-3 sm:ml-8">
      <div className="grid gap-x-6 gap-y-3 [grid-template-columns:repeat(auto-fit,minmax(min(135px,100%),1fr))]">
        <Cell k={uiText("日期", "Date")}>{r.date}</Cell>
        <Cell k={uiText("摘要", "Memo")}>{transactionTitle(r, dash(r.payee || r.who))}</Cell>
        <Cell k={uiText("明细", "Details")}>{dash(r.display_narration || r.sub)}</Cell>
        {!approved && <Cell k={uiText("类型", "Type")}>
          {security || specialKind ? transactionKindLabel(r.transaction_kind, uiText) : feedKindLabel(r.kind, uiText)}
        </Cell>}
        {!approved && (r.category_cn || r.category_ambiguous) &&
          <Cell k={security ? uiText("费用／收益类别", "Expense or income category") : uiText("记在", "Category")}>
            {r.category_ambiguous ? uiText("多个类别", "Multiple categories") : r.category_cn}
          </Cell>}
        <Cell k={uiText("账户", "Accounts")}>{dash(r.account)}</Cell>
        {r.channel && r.channel !== r.account && <Cell k={uiText("渠道", "Channel")}>{r.channel}</Cell>}

        {!approved && r.tags && <Cell k={uiText("标签", "Tags")}><EntryTags tags={r.tags} /></Cell>}
        <Cell k={r.cash_movements?.length || r.cash_unresolved ? uiText('实际收付', 'Cash activity') : security ? uiText("资金变动", "Cash movements") : r.is_noncash ? uiText('资产变动', 'Asset changes') : hasTransactionMoney(r) ? uiText('资金明细', 'Cash details') : r.transaction_kind === 'repayment' ? uiText('银行扣款金额', 'Bank debit') : uiText("金额", "Amount")}>
          {r.cash_movements?.length
            ? <CashMovements movements={r.cash_movements} details />
            : !r.cash_unresolved && <TransactionMoney value={r} details cny={r.cash_movements ? undefined : cny} nature={security ? 'security' : 'cash'} align="left"
                fallback={<Amount value={r.amt} ccy={r.ccy} format={signed} tone="cash" align="none" overflow="scroll" />} />}
          {r.cash_unresolved && <span className="block text-min text-warn">{uiText("收付待核实", "Verify cash activity")}</span>}
        </Cell>
        {showConverted && !hasTransactionMoney(r) && (
          <Cell k={uiText(`折算 ${base}`, `${base} equivalent`)}>
            <Amount value={cny} ccy={base} tone="cash" align="none" />
          </Cell>
        )}
        <Cell k={uiText("来源", "Source")}>{sourceLabel(r.source, uiText)}</Cell>
      </div>

      {(r.cash_unresolved || Boolean(r.cash_movements?.length && hasTransactionMoney(r))) && (
        <details className="mt-3 text-min text-ink-3">
          <summary className="cursor-pointer">{uiText("原交易资金明细", "Original cash movements")}</summary>
          <div className="mt-2"><TransactionMoney value={r} details nature={security ? 'security' : 'cash'} align="left"
            fallback={<Amount value={r.amt} ccy={r.ccy} format={signed} tone="cash" align="none" overflow="scroll" />} /></div>
        </details>
      )}

      {approved && <div className="mt-3"><ApprovedPurposeDetails value={r.approved_purpose}/></div>}
      {!approved && r.repayment_breakdown && (
        <div className="mt-3">
          <RepaymentBreakdownDetails value={r.repayment_breakdown} />
        </div>
      )}

      <div className="mt-3 max-w-3xl">
        <TransactionEvidence payee={r.payee} narration={r.narration} bankNarration={r.bank_narration}
          displayTitle={r.display_title}
          displayNarration={r.display_narration} who={r.who} sub={r.sub}
          counterparty={r.counterparty} evidence={r.description_evidence}>{approved && (r.approved_purpose || r.tags) && <><ApprovedDecisionHistory purpose={r.approved_purpose}/>{r.tags && <div>{uiText("原始标签 ", "Original tags")}<EntryTags tags={r.tags}/></div>}</>}</TransactionEvidence>
      </div>

      {(canEdit || r.voucher_ref || lookupLegacyManual) && (
        <div className="mt-3.5 flex flex-wrap items-center gap-2">
          {r.voucher_ref && <VoucherButton reference={r.voucher_ref} onChanged={onWrote}/>}
          {canEdit && <EditEntryButton row={r} onDone={onWrote} />}
          {lookupLegacyManual && <LegacyManualVoidButton row={r} onDone={onWrote} />}
        </div>
      )}

      {!approved && !r.is_noncash && r.voucher_ref && r.source === 'bill' && <div className="mt-3"><WhyNoDelete /></div>}
    </div>
  )
}
