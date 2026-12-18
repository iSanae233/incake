import { useFunctionalCurrency } from '../hooks/useFunctionalCurrency'
import { useEffect, useState, useSyncExternalStore } from 'react'

import { reportsApi, summaryPath, investRangePath, investPath } from '../api/reports'
import { ApiError } from '../api/errors'
import { cls, money, signed } from '../lib/presentation/amount'
import type {
  Holdings, InvestAllocationRow, InvestHoldingRow, InvestReturnRow, InvestValuationGap,
  InvestRealizedIssue, InvestSummary, InvestValuationIssue, PricesRefreshResult,
} from '../api/types'
import { useRead } from '../api/useRead'
import { readContext, readPath, subscribeReads } from '../api/readCache'
import { ReadNotice } from '../components/ReadNotice'
import { Amount } from '../components/Amount'
import { ChartBox, RESERVE } from '../components/ChartBox'
import { CountUp } from '../components/CountUp'
import { EmptyNext, EMPTY_BOX } from '../components/EmptyNext'
import { InfoTip } from '../components/ui/InfoTip'
import { Banner } from '../components/layout/Banner'
import { STICKY_CELL, STICKY_HEAD, TableIdentity } from '../components/layout/StickyCell'
import { PeriodBar } from '../components/layout/PeriodBar'
import { PeriodTag } from '../components/layout/PeriodTag'
import {
  busyFade, Section, SectionBody, SectionHead,
} from '../components/layout/Section'
import { Button } from '../components/ui/button'
import { Skeleton } from '../components/ui/skeleton'
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from '../components/ui/table'
import { toast } from '../lib/notifications'
import { TOAST_SHORT, toastUnexpectedFailure } from '../lib/toast'
import { CHART_SCHEMA } from '../api/contracts/chart'
import type { ChartInvestRange, ChartInvestSummary, ChartReturns } from '../api/chartViews'
import { ReportChart } from '../components/charts/SemanticChart'
import { InvestmentActivities, InvestmentRewardEvidence, INVESTMENT_REWARD_EVIDENCE } from '../components/InvestmentRewardEvidence'
import { useMonthSelection } from '../hooks/useMonthSelection'
import { localMonth } from '../lib/datePeriod'
import { focusNavigationAnchor } from '../lib/scroll'
import { PortfolioValuationGaps, QuoteReviews, valuationIssue } from '../components/PortfolioEvidence'
import { useI18n, type Message } from '../i18n'

const PORTFOLIO_SECTIONS = 'flex flex-col gap-6 sm:gap-8'
const PERFORMANCE_LAYOUT = 'grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-10'

const currencyNames = new Intl.DisplayNames('zh-CN', { type: 'currency' })
const NF = new Intl.NumberFormat('en-US',
  { minimumFractionDigits: 2, maximumFractionDigits: 2 })

function monthDay(d: string) {
  const parts = d.split('-')
  return parts.length === 3 ? `${Number(parts[1])}-${Number(parts[2])}` : d
}

function PriceWarnings({ warnings }: { warnings: PricesRefreshResult['warnings'] }) {
  const { t } = useI18n()
  if (warnings.length === 0) return null
  return (
    <Banner tone="warn">
      <div className="font-bold">{t(warnings.length + ' 个标的未更新', 'Prices unchanged for ' + warnings.length + ' instruments')}</div>
      <ul className="m-0 mt-1 list-none space-y-1.5 p-0">
        {warnings.map((w, i) => (
          <li key={`${w.symbol}-${i}`} className="mt-1 first:mt-0">
            <span className="font-bold">{w.symbol}</span>：{w.message}
          </li>
        ))}
      </ul>
    </Banner>
  )
}

function toneOf(v: number) {
  const c = cls(v)
  return c ? `text-${c}` : ''
}

function HeroStat({ label, children }: {
  label: string; children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-min text-ink-3">{label}</span>
      <div className="text-stat font-num leading-tight tnum">{children}</div>
    </div>
  )
}

function RealizedStat({ exact, known }: { exact?: number | null; known?: number | null }) {
  const { t } = useI18n()
  const value = exact ?? known
  return <HeroStat label={exact == null && known != null
    ? t('累计已实现小计（已知）', 'Known realized subtotal to date')
    : t('累计已实现', 'Realized gain/loss to date')}>
    <span className={value == null ? '' : toneOf(value)}>{signed(value)}</span>
  </HeroStat>
}

function RealizedSaleNote({ issues }: { issues: InvestRealizedIssue[] }) {
  const { t } = useI18n()
  if (!issues.length) return null
  const refs = [...new Set(issues.map(issue => issue.ref))]
  return <p className="m-0 mt-2 text-min text-ink-3 [overflow-wrap:anywhere]">
    {t(`以下凭证的交收款无法按标的或账户核对：${refs.join('、')}`,
      `Settlement proceeds cannot be verified by instrument or account for: ${refs.join(', ')}`)}
  </p>
}

function RealizedHoldingAmount({ exact, known, currency, inlineLabel }: {
  exact: number | null; known?: number; currency?: string; inlineLabel?: boolean
}) {
  const { t } = useI18n()
  const value = exact ?? known
  const partial = exact == null && known != null
  const label = inlineLabel
    ? partial ? t('已知已实现小计', 'Known realized subtotal') : t('累计已实现', 'Realized to date')
    : partial ? t('已知小计', 'Known subtotal') : undefined
  return <Amount value={value} ccy={value == null ? undefined : currency} tone="signed" format={signed} sub={label} />
}

function InvestSection({ invErr, inv, children }: {
  invErr: string | null
  inv: ChartInvestSummary | null
  children: (inv: ChartInvestSummary) => React.ReactNode
}) {
  if (inv) return children(inv)
  return invErr ? null : <Skeleton className="h-24 w-full" />
}

function ReturnsMonths({ r, benchmark }: {
  r: ChartReturns; benchmark: InvestSummary['benchmark']
}) {
  const { t } = useI18n()
  if (r.months.length === 0) return <p className={EMPTY_BOX}>{t('数据不足', 'Insufficient data')}</p>
  const comparable = r.comparable?.months
  const rates = new Map(comparable?.map(row => [row.month, row.r]))
  const benchmarks = new Map(benchmark?.months.map(row => [row.month, row.r]))
  return <Table density="reading" scrollLabel={t('逐月收益明细', 'Monthly return details')}>
    <TableHeader><TableRow>
      <TableHead className={STICKY_HEAD}>{t('月份', 'Month')}</TableHead>
      <TableHead>{t('组合收益率', 'Portfolio return')}</TableHead>
      {comparable && <TableHead>{t('可比持仓收益率', 'Comparable holdings return')}</TableHead>}
      {benchmark && <TableHead>{t(`基准（${benchmark.symbol}）`, `Benchmark (${benchmark.symbol})`)}</TableHead>}
    </TableRow></TableHeader>
    <TableBody>
      {r.months.map(row => <TableRow key={row.month}>
        <TableCell className={`${STICKY_CELL} tnum`}>{row.month}</TableCell>
        <TableCell>
          <ReturnRate value={row.r}/>
          {row.note && <InfoTip label={t('收益率计算依据', 'Return calculation')}>
            {t(row.note, row.note.includes('Modified Dietz')
              ? 'Modified Dietz requires positive weighted capital.'
              : 'Valuation data is incomplete for this period.')}
          </InfoTip>}
        </TableCell>
        {comparable && <TableCell><ReturnRate value={rates.get(row.month)}/></TableCell>}
        {benchmark && <TableCell><ReturnRate value={benchmarks.get(row.month)}/></TableCell>}
      </TableRow>)}
    </TableBody>
  </Table>
}

function ReturnRate({ value }: { value: number | null | undefined }) {
  return value == null ? <span className="text-ink-3">—</span>
    : <span className={toneOf(value)}>{signed(value)}%</span>
}

const holdingMethods: Record<string, Message> = {
  snapshot: ['净值快照', 'NAV snapshot'],
  cost: ['成本计量', 'Measured at cost'],
  weighted_average: ['加权平均法', 'Weighted average'],
  fifo: ['先进先出法', 'First in, first out'],
}

const mergeKey = (symbol: string, label: string, accountId?: string) =>
  JSON.stringify([symbol, accountId || null, accountId ? null : label])

interface MergedHolding {
  key: string
  symbol: string
  account: string | null
  qty: string | null
  cost: number | null
  costCcy: string | null
  realized: number | null
  knownRealized?: number
  hasRealizedIssue?: boolean
  method: string | null
  marketValue: number | null
  unrealized: number | null
  ret: number | null
  priceDay: string | null
  snapshot?: boolean
}

function uniqueBy<T>(rows: T[], key: (row: T) => string) {
  const index = new Map<string, T | null>()
  for (const row of rows) {
    const identity = key(row)
    index.set(identity, index.has(identity) ? null : row)
  }
  return index
}

function mergeHoldings(rows: InvestHoldingRow[], h: Holdings): MergedHolding[] {
  const holdingKey = (row: InvestHoldingRow) => mergeKey(row.symbol, row.account, row.account_id)
  const lots = uniqueBy(rows.filter(row => row.kind === 'lots'), holdingKey)
  const market = uniqueBy(h.market, row => mergeKey(row.name, row.src, row.account_id))
  const represented = new Set(rows.map(holdingKey))
  const official = rows.map((row, index): MergedHolding => {
    const key = holdingKey(row)
    const current = lots.get(key) === row ? market.get(key) : null
    return {
      key: `${key}#${index}`, symbol: row.symbol, account: row.account, qty: row.qty,
      cost: row.cost, costCcy: row.cost_ccy, realized: row.realized_cumulative,
      knownRealized: row.known_realized_cumulative, hasRealizedIssue: !!row.realized_issues?.length,
      method: row.kind === 'balance' ? 'snapshot' : row.method,
      marketValue: row.market_value, unrealized: row.unrealized,
      ret: current && current.mkt === row.market_value && current.pnl === row.unrealized ? current.ret : null,
      priceDay: row.price_asof ?? null, snapshot: row.kind === 'balance',
    }
  })
  const cost = h.market.flatMap((row, index): MergedHolding[] => {
    const key = mergeKey(row.name, row.src, row.account_id)
    if (row.measured !== 'cost' || represented.has(key)) return []
    return [{
      key: `${key}#m${index}`, symbol: row.name, account: row.src, qty: row.qty,
      cost: null, costCcy: null, realized: null, method: 'cost',
      marketValue: row.mkt, unrealized: null, ret: null, priceDay: null,
    }]
  })
  return [...official, ...cost]
}

function HoldingsTable({ rows }: { rows: MergedHolding[] }) {
  const base = useFunctionalCurrency()
  const { t } = useI18n()
  if (rows.length === 0) {
    return <EmptyNext fallback={t('暂无持仓', 'No holdings')} />
  }
  const anyAsof = rows.some((r) => Boolean(r.priceDay))
  const anyRealized = rows.some((r) => r.realized !== null || r.hasRealizedIssue)
  return (
    <Table density="reading" scrollLabel={t('持仓明细', 'Holdings')}>
      <TableHeader>
        <TableRow>
          <TableHead className={STICKY_HEAD}><TableIdentity>{t('标的／账户', 'Instrument / account')}</TableIdentity></TableHead>
          <TableHead>{t(`市值 ${base}`, `Market value (${base})`)}</TableHead>
          <TableHead>{t('未实现盈亏', 'Unrealized gain/loss')}</TableHead>
          <TableHead>{t('数量', 'Quantity')}</TableHead>
          <TableHead>{t('成本', 'Cost')}</TableHead>
          {anyRealized && <TableHead>{t('累计已实现', 'Realized gain/loss to date')}</TableHead>}
          <TableHead>{t('收益率', 'Return')}</TableHead>
          {anyAsof && <TableHead className="text-left">{t('估值依据日', 'Valuation date')}</TableHead>}
          <TableHead className="text-left">{t('计价方法', 'Valuation method')}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.key} className="group">
            <TableCell className={`${STICKY_CELL} font-bold text-ink`}>
              <TableIdentity secondary={[r.account !== r.symbol && r.account, r.snapshot && r.costCcy].filter(Boolean).join(' ')}>{r.symbol}</TableIdentity>
            </TableCell>
            <TableCell><Amount value={r.marketValue} /></TableCell>
            <TableCell>
              <Amount value={r.unrealized} tone="signed" format={signed} />
            </TableCell>
            <TableCell className="tnum">{r.qty ?? '—'}</TableCell>
            <TableCell>
              <Amount value={r.cost} ccy={r.costCcy ?? undefined} />
            </TableCell>
            {anyRealized && (
              <TableCell>
                <RealizedHoldingAmount exact={r.realized} known={r.knownRealized} currency={r.costCcy ?? undefined} />
              </TableCell>
            )}
            <TableCell className={`tnum ${r.ret === null ? '' : toneOf(r.ret)}`}>
              {r.ret === null ? '—' : `${signed(r.ret)}%`}
            </TableCell>
            {anyAsof && <TableCell className="text-left text-min tnum text-ink-3">
              {r.priceDay ? <><span className="mr-1">{r.snapshot ? t('净值核对', 'NAV checked') : t('行情', 'Market price')}</span>
                <time dateTime={r.priceDay}>{monthDay(r.priceDay)}</time></> : '—'}
            </TableCell>}
            <TableCell className="text-left text-ink-3">{r.method && holdingMethods[r.method] ? t(...holdingMethods[r.method]!) : r.method ?? '—'}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function AllocationBars({ rows }: { rows: InvestAllocationRow[] }) {
  const { t } = useI18n()
  if (rows.length === 0) {
    return <EmptyNext fallback={t('本月暂无资产分布。', 'No asset breakdown for this month.')} />
  }
  const hasNegative = rows.some(row => row.cny < 0)
  return <ul className="m-0 list-none space-y-3 p-0">
    {rows.map(row => {
      const width = Math.min(100, Math.abs(row.share))
      const negative = row.cny < 0
      return <li key={row.group} className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,auto)] items-center gap-x-3 gap-y-1">
        <span className="min-w-0 text-sm [overflow-wrap:anywhere]">{row.group}</span>
        <span className="flex min-w-0 items-baseline justify-end gap-2 text-sm tnum">
          <Amount value={row.cny} tone="signed" format={signed} size="table" overflow="scroll" scrollLabel={t(row.group + '金额', row.group + ' amount')}/>
          <span className="shrink-0 text-min text-ink-3">{row.share}%</span>
        </span>
        <span aria-hidden="true" className="relative col-span-2 h-1.5 overflow-hidden rounded-pill bg-bg-neutral">
          {width > 0 && <span data-allocation-bar className={`absolute inset-y-0 ${negative ? 'right-1/2 bg-neg' : 'bg-cat-2'}`}
            style={{ width: `${hasNegative ? width / 2 : width}%`, left: negative ? undefined : hasNegative ? '50%' : 0 }}/>}
        </span>
      </li>
    })}
  </ul>
}

function PortfolioReturns({ returns, month, selected, benchmark, gaps, unavailable }: {
  returns?: ChartReturns
  month?: string
  selected?: InvestReturnRow
  benchmark?: InvestSummary['benchmark']
  gaps: InvestValuationGap[]
  unavailable?: string | null
}) {
  const { t } = useI18n()
  const strict = month ? (selected ?? returns?.months.find(row => row.month === month))?.r : returns?.twr
  const comparable = returns?.comparable
  const alternate = month ? comparable?.months.find(row => row.month === month)?.r : comparable?.twr
  const alternateRate = strict == null && alternate != null
  const strictChart = returns?.chart
  const hasStrictPoints = strictChart?.data?.points.some(point => point.portfolio)
  const alternateChart = alternateRate || (!hasStrictPoints && comparable?.chart.data?.points.some(point => point.portfolio))
  const chart = alternateChart ? comparable?.chart : strictChart
  const portfolioPoints = chart?.data?.points.filter(point => point.portfolio) ?? []
  const single = portfolioPoints.length === 1 ? portfolioPoints[0] : null
  const sameMonth = month && single?.label === month && (strict ?? alternate) != null && Boolean(alternateChart) === alternateRate
  const plotted = sameMonth ? null : single
  const excluded = alternateRate || alternateChart ? comparable?.excluded ?? [] : []
  const excludedNames = [...new Set(excluded.map(item => [item.symbol, item.account !== item.symbol && item.account, item.currency].filter(Boolean).join(' ')))]
  const hasBenchmark = chart?.data?.points.some(point => point.benchmark) && benchmark
  const title = alternateRate
    ? month ? t('本月可比持仓收益率', 'Comparable holdings return this month') : t('期间可比持仓收益率', 'Comparable holdings return for the period')
    : month ? t('本月收益率', 'Return this month') : t('期间收益率', 'Return for the period')
  const chartTitle = alternateChart ? t('可比持仓月度收益率', 'Monthly returns for comparable holdings')
    : t('月度收益率', 'Monthly returns')
  return <Section id="pf-returns" className="min-w-0 space-y-3">
    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
      <h2 className="m-0 text-body font-bold text-ink">{title}</h2>
      <div className="text-stat font-num leading-tight tnum">
        {returns ? <ReturnRate value={strict ?? alternate}/> : !unavailable && <Skeleton className="h-6 w-16"/>}
      </div>
      {chart?.data && <InfoTip label={t('收益率口径', 'Return methodology')}>
        {t(`按 ${chart.data.basis} 估算月度收益率。`, `Monthly returns estimated using ${chart.data.basis}.`)}
      </InfoTip>}
    </div>
    {excludedNames.length > 0 && <details className="text-min text-ink-2">
      <summary className="w-fit max-w-full cursor-pointer [overflow-wrap:anywhere]">
        {excludedNames.length === 1 ? t(`不含 ${excludedNames[0]}`, `Excludes ${excludedNames[0]}`)
          : t(`不含 ${excludedNames[0]} 等 ${excludedNames.length} 项持仓`,
            excludedNames.length === 2 ? `Excludes ${excludedNames[0]} and 1 other holding`
              : `Excludes ${excludedNames[0]} and ${excludedNames.length - 1} other holdings`)}
      </summary>
      <ul className="my-1 list-none space-y-1 p-0">
        {excluded.map((item, index) => <li key={`${item.account_id}:${item.symbol}:${item.as_of}:${index}`}>
          {item.as_of} {item.symbol} {item.currency} {item.account === item.symbol ? '' : item.account} {valuationIssue(item.valuation_issue, t)}
        </li>)}
      </ul>
    </details>}
    {returns && strict == null && alternate == null && !gaps.length && !excluded.length &&
      <p className="m-0 text-min text-ink-3">{t('数据不足，无法计算收益率。', 'Insufficient data to calculate returns.')}</p>}
    <PortfolioValuationGaps gaps={gaps}/>
    {plotted?.portfolio && <p className="m-0 flex flex-wrap items-baseline gap-x-2 text-min text-ink-2" data-return-single>
      <span>{chartTitle}</span><time dateTime={plotted.label} className="tnum">{plotted.label}</time>
      <span className="font-num tnum text-ink">{plotted.portfolio.amount.display}</span>
    </p>}
    {portfolioPoints.length > 1 && chart && <>
      <h3 className="m-0 text-min font-medium text-ink-2">{chartTitle}</h3>
      <ReportChart key={chart.revision} chart={chart} label={chartTitle}/>
      {hasBenchmark && <div className="flex flex-wrap gap-x-3 gap-y-1 text-min text-ink-3">
        <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="w-4 border-t-2 border-cat-2"/>
          {alternateChart ? t('可比持仓', 'Comparable holdings') : t('投资组合', 'Portfolio')}</span>
        <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="w-4 border-t-2 border-dashed border-ink-3"/>
          {t(`基准（${hasBenchmark.symbol}）`, `Benchmark (${hasBenchmark.symbol})`)}</span>
      </div>}
    </>}
  </Section>
}

const VALUATION_ISSUE_LABELS: Record<InvestValuationIssue, Message> = {
  missing_price: ['暂无可用行情', 'No market price'],
  old_price: ['最近行情', 'Last price'],
  missing_snapshot: ['暂无净值', 'No NAV'],
  old_snapshot: ['最近净值', 'Last NAV'],
  missing_fx: ['暂无可用汇率', 'No exchange rate'],
  old_fx: ['最近汇率', 'Last FX rate'],
}

type RangeHolding = ChartInvestRange['holdings']['rows'][number]
type ValuationNotice = { issue: InvestValuationIssue; asOf: string | null }

function valuationNotice(cell: RangeHolding['months'][string]): ValuationNotice | null {
  const issue = cell?.valuation_issue
  if (!issue) return null
  const asOf = issue === 'old_fx' ? cell.fx_as_of
    : issue === 'old_price' || issue === 'old_snapshot' ? cell.price_as_of : null
  return { issue, asOf }
}

function sharedValuationNotice(rows: RangeHolding[], month: string) {
  const cells = rows.map(row => row.months[month]).filter(cell => cell != null)
  if (cells.length < 2) return null
  const notice = valuationNotice(cells[0]!)
  if (!notice) return null
  return cells.every(cell => {
    const current = valuationNotice(cell)
    return current?.issue === notice.issue && current.asOf === notice.asOf
  }) ? notice : null
}

function ValuationNote({ notice }: { notice: ValuationNotice }) {
  const { t } = useI18n()
  return (
    <span className="block text-min font-normal text-ink-3">
      {t(...VALUATION_ISSUE_LABELS[notice.issue])}
      {notice.asOf && <>{t(' ', ': ')}<time className="tnum" dateTime={notice.asOf}>{notice.asOf}</time></>}
    </span>
  )
}

const RANGE_HOLDINGS_READING = 'pf-holdings-reading'

function HoldingCell({ cell, showNotice, currency }: {
  cell: RangeHolding['months'][string]
  showNotice: boolean
  currency: string
}) {
  if (!cell) return <TableCell className="tnum text-ink-3">—</TableCell>
  const notice = showNotice ? valuationNotice(cell) : null
  return (
    <TableCell className="tnum">
      <span className="block">{money(cell.market_value)}</span>
      <span className={`block text-min ${
        cell.unrealized === null ? 'text-ink-3' : toneOf(cell.unrealized)}`}>
        {signed(cell.unrealized)}
      </span>
      {!!cell.realized_issues?.length && <RealizedHoldingAmount exact={cell.realized_cumulative}
        known={cell.known_realized_cumulative} currency={currency} inlineLabel />}
      {notice && <ValuationNote notice={notice} />}
    </TableCell>
  )
}

function RangeHoldings({ r }: { r: ChartInvestRange }) {
  const { t } = useI18n()
  if (r.holdings.rows.length === 0) {
    return <EmptyNext fallback={t('暂无持仓', 'No holdings')} />
  }
  const periods = r.months.map(month => ({
    ...month, notice: sharedValuationNotice(r.holdings.rows, month.m),
  }))
  return (
    <Table density="reading" scrollLabel={t('持仓月度对比', 'Holdings by month')} aria-describedby={RANGE_HOLDINGS_READING}>
      <TableHeader>
        <TableRow>
          <TableHead className={STICKY_HEAD}><TableIdentity>{t('标的／账户', 'Instrument / account')}</TableIdentity></TableHead>
          {periods.map((m) => (
            <TableHead key={m.m} scope="col">
              <span className="tnum">{m.m}</span>
              <span className="block text-min font-normal text-ink-3">
                {m.closed ? t('已结账', 'Closed') : m.issued ? t('已出临时报表', 'Provisional statements issued')
                  : m.ended ? t('待结账', 'Open after month-end') : t('进行中', 'In progress')}
              </span>
              {m.notice && <ValuationNote notice={m.notice} />}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {r.holdings.rows.map((row, i) => (
          <TableRow key={`${row.kind}-${row.account}-${row.symbol}-${i}`} className="group">
            <TableCell className={`${STICKY_CELL} font-bold text-ink`}>
              <TableIdentity secondary={[row.account !== row.symbol && row.account, row.kind === 'balance' && row.cost_ccy].filter(Boolean).join(' ')}>{row.symbol}</TableIdentity>
            </TableCell>
            {periods.map(({ m, notice }) => (
              <HoldingCell key={m} cell={row.months[m] ?? null} showNotice={!notice} currency={row.cost_ccy} />
            ))}
          </TableRow>
        ))}
        <TableRow className="group">
          <TableCell className={`${STICKY_CELL} font-bold`}><TableIdentity>{t('合计', 'Total')}</TableIdentity></TableCell>
          {periods.map(({ m }) => {
            const totals = r.holdings.totals[m]
            return (
              <TableCell key={m} className="tnum font-bold">
                <span className="block">{money(totals?.market_value ?? totals?.known_market_value)}</span>
                {totals?.market_value == null && totals?.known_market_value != null && <span className="block text-min font-normal">{t('已估值小计', 'Valued subtotal')}</span>}
                <span className={`block text-min font-normal ${
                  totals?.unrealized == null ? 'text-ink-3' : toneOf(totals.unrealized)}`}>
                  {signed(totals?.unrealized ?? totals?.known_unrealized)}
                  {totals?.unrealized == null && totals?.known_unrealized != null && totals.market_value != null &&
                    <span className="ml-2">{t('可计算小计', 'Partial subtotal')}</span>}
                </span>
              </TableCell>
            )
          })}
        </TableRow>
      </TableBody>
    </Table>
  )
}

function PortfolioSkeleton() {
  return <div className={PORTFOLIO_SECTIONS} aria-busy>
    <div className={PERFORMANCE_LAYOUT}>
      <div>
        <Skeleton className="h-3 w-36"/>
        <Skeleton className="mt-3 h-11 w-56 max-w-full"/>
        <div className="mt-4 flex gap-4">
          {[0, 1, 2].map(i => <Skeleton key={i} className="h-9 w-20 max-w-1/4"/>)}
        </div>
      </div>
      <div>
        <Skeleton className="h-3 w-28"/>
        <div className="mt-3">
          <ChartBox {...RESERVE.returns} maxWidth={480}><Skeleton className="h-full w-full"/></ChartBox>
        </div>
      </div>
    </div>
    <Skeleton className="h-3 w-28"/>
  </div>
}

export function PortfolioPage() {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <LedgerPortfolio key={ledger} />
}

function LedgerPortfolio() {
  const base = useFunctionalCurrency()
  const name = currencyNames.of(base)
  const { t } = useI18n()
  const { from, to, mode, month: shown, error, setRange, linkedMonth } = useMonthSelection('portfolio.selection')
  const [hash, setHash] = useState(() => location.hash)
  useEffect(() => {
    const update = () => setHash(location.hash)
    window.addEventListener('popstate', update)
    window.addEventListener('hashchange', update)
    update()
    return () => {
      window.removeEventListener('popstate', update)
      window.removeEventListener('hashchange', update)
    }
  }, [])
  const evidenceMonth = hash === '#' + INVESTMENT_REWARD_EVIDENCE ? linkedMonth : null
  const monthly = mode === 'month' && !evidenceMonth && !error
  const summaryRead = useRead(monthly ? readPath(summaryPath(shown, CHART_SCHEMA)) : null,
    () => reportsApi.summary(shown, CHART_SCHEMA))
  const s = summaryRead.data
  const investQuery = { month: shown, chart_schema: CHART_SCHEMA } as const
  const investRead = useRead(monthly ? readPath(investPath(investQuery)) : null,
    () => reportsApi.invest(investQuery))
  const inv = investRead.data
  const err = summaryRead.error, invErr = investRead.error
  const busy = summaryRead.busy || investRead.busy
  const rangeRead = useRead(mode === 'range' && !error ? readPath(investRangePath(from, to, CHART_SCHEMA)) : null,
    () => reportsApi.investRange(from, to, CHART_SCHEMA))
  const rng = rangeRead.data, rngErr = rangeRead.error

  const [refreshing, setRefreshing] = useState(false)
  const [refreshErr, setRefreshErr] = useState<{ status: number; detail: string } | null>(null)
  const quoteReviews = useRead(evidenceMonth ? null : '/api/prices/reviews', reportsApi.quoteReviews)
  const [warnings, setWarnings] = useState<PricesRefreshResult['warnings']>([])
  const refreshPrices = () => {
    const owner = readContext()
    setRefreshing(true)
    setRefreshErr(null)
    reportsApi.pricesRefresh()
      .then((r) => {
        if (owner !== readContext()) return
        setWarnings(r.warnings)
        toast.add({
          type: 'success',
          timeout: TOAST_SHORT,
          title: t('已更新 ' + r.written.length + ' 个标的', 'Updated prices for ' + r.written.length + ' instruments'),
          description: r.skipped_same_day.length > 0
            ? t('另有 ' + r.skipped_same_day.length + ' 个今日已是最新', r.skipped_same_day.length + ' already up to date') : undefined,
        })

      })
      .catch((e: ApiError) => {
        if (owner !== readContext()) return
        setRefreshErr({ status: e.status, detail: e.detail })
        toastUnexpectedFailure(e, t('行情刷新失败', 'Prices could not be refreshed'))
      })
      .finally(() => setRefreshing(false))
  }

  useEffect(() => {
    if (!linkedMonth || s?.month !== linkedMonth || hash !== '#pf-holdings') return
    const target = document.getElementById('pf-holdings')
    if (target) {
      target.tabIndex = -1
      focusNavigationAnchor(target)
    }
  }, [linkedMonth, s?.month, hash])

  const bar = <PeriodBar from={from} to={to} onRange={setRange} max={localMonth()}>
      <Button size="sm" variant="secondary" loading={refreshing}
              onClick={refreshPrices}>
        {t('刷新行情', 'Refresh prices')}
      </Button>
    </PeriodBar>

  const refreshTalk = (
    <>
      {refreshErr && (
        <Banner tone={refreshErr.status === 409 ? 'warn' : 'bad'}>
          {refreshErr.status === 403
            ? t('演示账本无法刷新行情。', 'Demo prices cannot be refreshed.')
            : refreshErr.status === 409
              ? t('任务进行中，请稍后重试。', 'Another task is running. Try again later.')
              : refreshErr.detail}
        </Banner>
      )}
      {quoteReviews.error ? <Banner tone="warn" role="alert">
        {t('待核对行情加载失败。', 'Could not load prices for review.')}
        <Button variant="outline" size="sm" className="ml-2" onClick={quoteReviews.retry}>
          {t('重新读取', 'Reload')}
        </Button>
      </Banner> : !quoteReviews.busy && <QuoteReviews reviews={quoteReviews.data?.reviews ?? []} />}
      <PriceWarnings warnings={warnings.filter(row => !row.review_id || quoteReviews.error || quoteReviews.busy)} />
    </>
  )

  if (evidenceMonth) {
    return <InvestmentRewardEvidence key={evidenceMonth} month={evidenceMonth} linked />
  }

  if (error) return <div className={PORTFOLIO_SECTIONS}>{bar}<Banner tone="warn">{error}</Banner></div>

  if (mode === 'range') {
    return <div className={PORTFOLIO_SECTIONS}>
      {bar}
      {refreshTalk}
      {rngErr && <ReadNotice error={rangeRead.failure ?? rngErr} retained={Boolean(rng)} retry={rangeRead.retry}/>}
      {rng ? <div className={`${PORTFOLIO_SECTIONS} ${busyFade(rangeRead.busy)}`} aria-busy={rangeRead.busy}>
        <RangeView r={rng}/>
      </div> : !rngErr && <PortfolioSkeleton/>}
    </div>
  }

  if (!s) {
    const noData = summaryRead.failure instanceof ApiError && summaryRead.failure.status === 404
    return <div className={PORTFOLIO_SECTIONS}>
      {bar}
      {refreshTalk}
      {noData ? <EmptyNext fallback={t(shown + ' 暂无已入账数据', 'No posted activity in ' + shown)}/>
        : err ? <ReadNotice error={summaryRead.failure ?? err} retry={summaryRead.retry}/> : <PortfolioSkeleton/>}
    </div>
  }

  const h = s.holdings
  const priced = inv?.as_of === s.as_of ? inv : null
  const totals = priced?.period_totals
  const knownValue = totals ? totals.market_value ?? totals.known_market_value : priced ? h.total : null
  const knownPnl = totals ? totals.unrealized ?? totals.known_unrealized : priced ? h.pnl : null
  const partial = totals?.market_value == null && totals?.known_market_value != null
  const missingValues = totals?.unvalued ?? 0

  return (
    <div className={PORTFOLIO_SECTIONS}>
      {bar}
      {refreshTalk}
      {err && <ReadNotice error={summaryRead.failure ?? err} retained retry={summaryRead.retry} />}
      {invErr && <section aria-label={t('投资明细', 'Investment details')}>
        <p className="mt-0 mb-2 text-min text-ink-2">{t('投资明细暂未更新', 'Investment details could not be updated')}</p>
        <ReadNotice error={investRead.failure ?? invErr} retained={Boolean(inv)} retry={investRead.retry} />
      </section>}
      <div className={`${PORTFOLIO_SECTIONS} ${busyFade(busy)}`} aria-busy={busy}>

      <div className={PERFORMANCE_LAYOUT}>
      <Section id="pf-hero" className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <h1 className="m-0 text-min font-normal text-ink-3">{partial ? t(`已估值小计（${name}）`, `Valued subtotal (${base})`) : t(`投资市值（${name}）`, `Investment market value (${base})`)}</h1>
          <span className="text-min text-ink-3 tnum">{t('截至 ' + s.as_of, 'As of ' + s.as_of)}</span>
          {h.cost_measured_n > 0 && (
            <span className="text-min text-ink-3">
              {t('其中 ' + h.cost_measured_n + ' 项按成本计量', h.cost_measured_n + ' holdings measured at cost')}
            </span>
          )}
          {missingValues > 0 && <span className="text-min text-ink-3" data-investment-missing-values>
            {t(missingValues + ' 项持仓暂无估值', missingValues === 1 ? '1 holding missing a valuation' : missingValues + ' holdings missing a valuation')}
          </span>}
        </div>
        <div className="mt-1 text-hero font-num leading-none tnum text-ink [overflow-wrap:anywhere]">
          {!inv && investRead.busy ? <Skeleton className="h-11 w-32"/>
            : knownValue == null ? <span aria-label={t('暂无可用投资估值', 'No investment valuation available')}>—</span>
              : <CountUp value={knownValue}/>}
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-x-5 gap-y-3 xl:gap-x-8">
          <HeroStat label={t('未实现盈亏', 'Unrealized gain/loss')}>
            <span className={knownPnl != null ? toneOf(knownPnl) : ''}>{knownPnl != null ? signed(knownPnl) : '—'}</span>
          </HeroStat>
          <RealizedStat exact={priced?.holdings.total_realized} known={priced?.holdings.known_realized} />
        </div>
        <RealizedSaleNote issues={priced?.holdings.rows.flatMap(row => row.realized_issues ?? []) ?? []} />
      </Section>

      <PortfolioReturns returns={priced?.returns} month={shown} selected={priced?.selected_return}
        benchmark={priced?.benchmark} gaps={priced?.valuation_gaps ?? []} unavailable={invErr}/>
      </div>

      <Section id="pf-holdings">
        <SectionHead title={t('持仓明细', 'Holdings')}>
          <InfoTip label={t('持仓收益计算', 'Holding gains')}>
            {t('未实现盈亏按账面成本计算，含期初认定成本。', 'Unrealized gains and losses use book cost, including opening deemed cost.')}
          </InfoTip>
        </SectionHead>
        <SectionBody>
          <InvestSection invErr={invErr} inv={inv}>
            {(iv) => <HoldingsTable rows={mergeHoldings(iv.holdings.rows, h)} />}
          </InvestSection>
          {h.dust_n > 0 && (
            <p className="mt-2 mb-0 text-tiny text-ink-3">
              {t('未列示微额持仓 ' + h.dust_n + ' 项（合计 ' + money(h.dust_v) + ` ${base}）`, h.dust_n + ` small holdings omitted (total ${base} ` + money(h.dust_v) + ')')}
            </p>
          )}
        </SectionBody>
      </Section>

      <Section id="pf-ledger-details">
        <details>
          <summary className="w-fit cursor-pointer py-2 text-sm font-bold text-ink marker:text-ink-3">{t('全账本资产与估值变动', 'Assets and valuation across the ledger')}</summary>
          <div className="mt-3 grid min-w-0 gap-6 lg:grid-cols-2">
            <Section id="pf-alloc">
              <SectionHead title={t('资产分布', 'Asset breakdown')} meta={t(`折合${name}`, `In ${base}`)}/>
              <SectionBody><InvestSection invErr={invErr} inv={inv}>
                {iv => <AllocationBars rows={iv.allocation}/>}
              </InvestSection></SectionBody>
            </Section>
            <Section id="pf-expo">
              <SectionHead title={t(`各币种资产减负债（折合${name}）`, `Assets less liabilities by currency (in ${base})`)}/>
              <SectionBody><ReportChart chart={s.expo} label={t(`各币种资产减负债（折合${name}）`, `Assets less liabilities by currency (in ${base})`)}/></SectionBody>
            </Section>
            <Section id="pf-remeasure">
              <SectionHead title={t('汇率与价格变动影响', 'Impact of exchange rate and price changes')} meta={<PeriodTag s={s}/>}/>
              <dl className="mt-3 mb-0 space-y-2 text-sm">
                {[
                  { label: t('公允价值变动', 'Fair value change'), value: s.pulse.fv },
                  { label: t('汇兑损益', 'Exchange gain/loss'), value: s.pulse.fx },
                  { label: t('合计', 'Total'), value: s.pulse.remeasure },
                ].map(row => <div key={row.label} className="flex flex-wrap items-baseline justify-between gap-x-3">
                  <dt>{row.label}</dt><dd className={`m-0 tnum ${toneOf(row.value)}`}>{signed(row.value)}</dd>
                </div>)}
              </dl>
            </Section>
          </div>
        </details>
      </Section>

      {shown && <InvestmentActivities key={shown} month={shown} />}

      <Section id="pf-registers">
        <details>
          <summary className="cursor-pointer py-2 text-sm font-bold text-ink marker:text-ink-3">
            {t('投资与加密资产台账', 'Investment and crypto registers')}
          </summary>
          <div className="mt-2 pt-2">
            <Table density="reading" scrollLabel={t('投资原币台账', 'Investment register in original currencies')}>
              <TableHeader>
                <TableRow>
                  <TableHead className="text-left">{t('来源', 'Source')}</TableHead>
                  <TableHead className="text-left">{t('品种', 'Instrument')}</TableHead>
                  <TableHead>{t('数量', 'Quantity')}</TableHead>
                  <TableHead>{t('成本', 'Cost')}</TableHead>
                  <TableHead className="text-left">{t('成本币', 'Cost currency')}</TableHead>
                  <TableHead>{t('月末价', 'Month-end price')}</TableHead>
                  <TableHead>{t('市值', 'Market value')}</TableHead>
                  <TableHead className="text-left">{t('计价币', 'Pricing currency')}</TableHead>
                  <TableHead>{t(`市值 ${base}`, `Market value (${base})`)}</TableHead>
                  <TableHead>{t('累计公允调整', 'Cumulative fair value adjustments')}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {s.registers.unit.map((r, i) => (
                  <TableRow key={`u${i}`}>
                    <TableCell className="text-left">{r.src}</TableCell>
                    <TableCell className="text-left">{r.cmdty}</TableCell>
                    <TableCell className="tnum">{r.qty}</TableCell>
                    <TableCell className="tnum">{money(r.cost)}</TableCell>
                    <TableCell className="text-left">{r.cost_ccy}</TableCell>
                    <TableCell className="tnum">{r.px === null ? '—' : NF.format(r.px)}</TableCell>
                    <TableCell className="tnum">{r.mkt === null ? '—' : money(r.mkt)}</TableCell>
                    <TableCell className="text-left">{r.mkt_ccy ?? '—'}</TableCell>
                    <TableCell className="tnum">{money(r.mkt_cny)}</TableCell>
                    <TableCell className={`tnum ${r.adj == null ? '' : toneOf(r.adj)}`}>{money(r.adj)}</TableCell>
                  </TableRow>
                ))}
                {s.registers.shared_adjustments?.map(r => (
                  <TableRow key={`shared:${r.account}`}>
                    <TableCell colSpan={9} className="text-left whitespace-normal [overflow-wrap:anywhere]">
                      {t('共享公允价值调整', 'Shared fair value adjustment')} {r.label}
                      {r.label !== r.account && <span className="block text-ink-3">{r.account}</span>}
                    </TableCell>
                    <TableCell className={`tnum ${toneOf(r.amount)}`}>{money(r.amount, r.currency)} {r.currency}</TableCell>
                  </TableRow>
                ))}
                {s.registers.snap.map((r, i) => (
                  <TableRow key={`s${i}`}>
                    <TableCell className="text-left">{r.name}</TableCell>
                    <TableCell className="text-left">{r.ccy}</TableCell>
                    <TableCell className="tnum">—</TableCell>
                    <TableCell className="tnum">—</TableCell>
                    <TableCell className="text-left">—</TableCell>
                    <TableCell className="tnum">{t('快照', 'Snapshot')}</TableCell>
                    <TableCell className="tnum">—</TableCell>
                    <TableCell className="text-left">—</TableCell>
                    <TableCell className="tnum">{money(r.mkt_cny)}</TableCell>
                    <TableCell className="tnum">—</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </details>
      </Section>

      {inv && <ReturnDetails returns={inv.returns} benchmark={inv.benchmark}/>}
      </div>
    </div>
  )
}

function ReturnDetails({ returns, benchmark }: { returns: ChartReturns; benchmark: InvestSummary['benchmark'] }) {
  const { t } = useI18n()
  return <Section id="pf-returns-months">
    <details>
      <summary className="w-fit cursor-pointer py-2 text-sm font-bold text-ink marker:text-ink-3">{t('逐月收益明细', 'Monthly return details')}</summary>
      <SectionBody><ReturnsMonths r={returns} benchmark={benchmark}/></SectionBody>
    </details>
  </Section>
}

function RangeView({ r }: { r: ChartInvestRange }) {
  const base = useFunctionalCurrency()
  const name = currencyNames.of(base)
  const { t } = useI18n()
  const last = r.months.at(-1)
  const totals = last ? r.holdings.totals[last.m] : undefined
  if (!last) return <EmptyNext fallback={t('所选期间暂无已入账数据', 'No posted activity in this period')}/>
  const realizedIssues = r.holdings.rows.flatMap(row => row.months[last.m]?.realized_issues ?? [])
  return (
    <>
      {r.missing.length > 0 && (
        <div className="rounded-input bg-warn-bg px-3.5 py-2.5 text-sm text-warn">
          {t(r.missing.join('、') + ' 尚无已入账数据', 'No posted activity in ' + r.missing.join(', '))}
        </div>
      )}
      <div className={PERFORMANCE_LAYOUT}>
      <Section id="pf-hero" className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <h1 className="m-0 text-min font-normal text-ink-3">{totals?.market_value == null && totals?.known_market_value != null ? t(`已估值小计（${name}）`, `Valued subtotal (${base})`) : t(`投资市值（${name}）`, `Investment market value (${base})`)}</h1>
          {last && <span className="text-min text-ink-3 tnum">{t('截至 ' + last.as_of, 'As of ' + last.as_of)}</span>}
        </div>
        <div className="mt-1 text-hero font-num leading-none tnum text-ink [overflow-wrap:anywhere]">
          {money(totals?.market_value ?? totals?.known_market_value)}
        </div>
        {!!totals?.unvalued && (
          <p className="m-0 mt-1 text-min text-ink-3">{t(totals.unvalued + ' 项持仓缺少当期估值', totals.unvalued === 1 ? '1 holding missing a period valuation' : totals.unvalued + ' holdings missing a period valuation')}</p>
        )}
        <div className="mt-3 flex flex-wrap items-end gap-x-5 gap-y-3 xl:gap-x-8">
          <HeroStat label={t('累计未实现盈亏', 'Unrealized gain/loss to date')}>
            <span className={totals?.unrealized == null ? '' : toneOf(totals.unrealized)}>
              {signed(totals?.unrealized ?? totals?.known_unrealized)}
            </span>
          </HeroStat>
          <RealizedStat exact={totals?.realized} known={totals?.known_realized} />
        </div>
        <RealizedSaleNote issues={realizedIssues} />
      </Section>

      <PortfolioReturns returns={r.returns} benchmark={r.benchmark} gaps={r.holdings.valuation_gaps ?? []}/>
      </div>
      <Section id="pf-holdings">
        <SectionHead title={t('持仓月度对比', 'Holdings by month')}
          meta={<span id={RANGE_HOLDINGS_READING}>{t(`市值与累计未实现盈亏（${base}）`, `Market value and cumulative unrealized gain/loss (${base})`)}</span>} />
        <SectionBody>
          <RangeHoldings r={r} />
        </SectionBody>
      </Section>

      <ReturnDetails returns={r.returns} benchmark={r.benchmark}/>
    </>
  )
}
