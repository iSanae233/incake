import { reportAssetGroupLabel } from '../lib/reportLanguage'
import { cashPeriodLabel } from '../lib/ledgerLanguage'
import { useI18n, type Translate } from "../i18n"
import { reportsApi, dailyViewPath } from '../api/reports'
import { chartColor } from '../lib/presentation/chartColor'
import { cls, signed, tri } from '../lib/presentation/amount'
import { CHART_SCHEMA } from '../api/contracts/chart'
import type { DailyPeriod } from '../api/dailyTypes'
import type { FeedRow } from '../api/types'
import { OverviewNetWorthTrend } from '../components/OverviewNetWorthTrend'
import { ReportChart } from '../components/charts/SemanticChart'
import { useRead } from '../api/useRead'
import { readPath } from '../api/readCache'
import { ReadNotice } from '../components/ReadNotice'
import { ActualCashNotice } from '../components/ActualCashNotice'
import { DailyCashTotals } from '../components/DailyCashTotals'
import { ChartBox, RESERVE } from '../components/ChartBox'
import { Amount } from '../components/Amount'
import { TransactionMoney } from '../components/TransactionMoney'
import { Banner } from '../components/layout/Banner'
import { DailyPeriodControls } from '../components/DailyPeriodControls'
import { useDailySelection } from '../hooks/useDailySelection'
import { NegativeBalanceDetails } from '../components/NegativeBalanceDetails'
import { busyFade, Section, SectionBody, SectionHead, SECTION_GAP } from '../components/layout/Section'
import { Badge } from '../components/ui/badge'
import { Skeleton } from '../components/ui/skeleton'
import { monthDates } from '../lib/datePeriod'
import { transactionTitle } from '../lib/transactionDisplay'
import { BASE, navigate } from '../router'

const NF = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

function toneOf(value: number) {
  const tone = cls(value)
  return tone ? `text-${tone}` : 'text-ink'
}

function cashHeading(period: DailyPeriod, t: Translate) {
  if (period.mode !== 'all' && period.from && period.to) {
    const month = period.from.slice(0, 7)
    const dates = monthDates(month)
    if (period.from === dates.from && period.to === dates.to) {
      const name = new Intl.DateTimeFormat('en', { month: 'long', timeZone: 'UTC' }).format(new Date(month + '-01T00:00:00Z'))
      return { title: t(`${Number(month.slice(5))}月日常收付`, `${name} cash activity`), meta: undefined }
    }
  }
  return { title: t('日常收付', 'Cash activity'), meta: cashPeriodLabel(period, t) }
}

function OverviewSkeleton() {
  return <div className={SECTION_GAP}>
    <div className="overview-lead">
      <div>
        <Skeleton className="h-4 w-44 max-w-full" />
        <Skeleton className="mt-2 h-14 w-72 max-w-full" />
        <Skeleton className="mt-2 h-4 w-36 max-w-full" />
      </div>
      <ChartBox {...RESERVE.trend} maxWidth={480}>
        <Skeleton className="h-full w-full" />
      </ChartBox>
    </div>
    <DailyCashTotals />
  </div>
}

function RecentTransactions({ rows }: { rows: FeedRow[] | undefined }) {
  const { t: uiText } = useI18n()
  const spendingHref = BASE + '/spending'
  return <Section id="ov-recent">
    <SectionHead title={uiText("最近流水", "Recent transactions")}
      more={{ label: uiText('查看全部', 'View all'), href: spendingHref, onClick: () => navigate(spendingHref) }} />
    <SectionBody>
      {rows?.length ? <ul className="m-0 list-none p-0">
        {rows.map((row, index) => <li key={row.id ?? `${row.date}:${row.version}:${index}`}
          className="grid min-h-14 grid-cols-[minmax(0,1fr)_minmax(0,0.85fr)] items-center gap-3 py-2">
          <div className="min-w-0">
            <div className="text-body font-bold [overflow-wrap:anywhere]">
              {transactionTitle(row, row.payee || row.who || '—')}
            </div>
            <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-min text-ink-3">
              <time dateTime={row.date} className="tnum">{row.date}</time>
              {row.account && <span className="[overflow-wrap:anywhere]">{row.account}</span>}
            </div>
          </div>
          <div className="min-w-0 text-right [overflow-wrap:anywhere]">
            <TransactionMoney value={row} fallback={
              <Amount value={row.amt} ccy={row.ccy} format={signed} tone="cash" weight="normal"
                overflow="scroll" scrollLabel={uiText("原币金额", "Original amount")} />
            } />
          </div>
        </li>)}
      </ul> : <p className="m-0 text-sm text-ink-3">{rows ? uiText("本期暂无流水。", "No transactions for this period.") : uiText("流水暂不可用。", "Transactions are currently unavailable.")}</p>}
    </SectionBody>
  </Section>
}

export function OverviewPage() {
  const { t: uiText } = useI18n()
  const period = useDailySelection()
  const query = { ...period.query, basis: 'actual_cash', chart_schema: CHART_SCHEMA,
    include_transactions: 1, page: 1, size: 3 } as const
  const key = readPath(dailyViewPath(query))
  const result = useRead(key, () => reportsApi.dailyView(query))
  const s = result.data, error = result.error, busy = result.busy
  const controls = <DailyPeriodControls state={period} period={s?.period} showPeriodLabel={false} />
  if (!s) return <div className={`overview-page ${SECTION_GAP}`}>
    {error ? <ReadNotice error={result.failure ?? error} retry={result.retry} /> : <OverviewSkeleton />}
    {controls}
  </div>

  const flow = s.flow, stock = s.stock
  const { nonnegative: recon, bal_errs: balanceErrors } = s.diagnostics
  const cash = cashHeading(s.period, uiText)
  return <div className={`overview-page ${SECTION_GAP}`} data-daily-ready={!busy && !error}
    data-daily-mode={s.period.mode} data-daily-revision={s.source.revision}
    data-daily-from={s.period.from ?? undefined} data-daily-to={s.period.to ?? undefined}>
    <div className={`${SECTION_GAP} ${busyFade(busy)}`} aria-busy={busy}>
      <Section id="ov-hero" className="overview-lead">
        <div className="min-w-0 self-center">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
            <h1 tabIndex={-1} className="m-0 text-body font-bold">{uiText("账面净资产", "Book net worth")} <span className="ml-1 text-min font-normal text-ink-3">{s.currency}</span></h1>
            {stock.as_of && <span className="text-min text-ink-3">{uiText("截至", "As of")} <time dateTime={stock.as_of}>{stock.as_of}</time></span>}
          </div>
          <div className="mt-2" data-overview-balance>
            <Amount value={stock.net} size="hero" align="none" tone="none" overflow="scroll" scrollLabel={uiText("账面净资产", "Book net worth")} />
          </div>
          <div className="mt-2 flex min-w-0 flex-wrap items-baseline gap-x-1 text-sm text-ink-3">
            <span>{uiText("本期账面变动", "Change in book value")}</span>
            <span className="min-w-0 max-w-full"><Amount value={stock.change} format={signed} tone="signed" align="none"
              overflow="scroll" scrollLabel={uiText("本期账面变动", "Change in book value")} /></span>
          </div>
        </div>
        <OverviewNetWorthTrend key={key} book={s.trend} from={s.period.from} to={s.period.to} currency={s.currency} />
      </Section>
      {controls}
      <ReadNotice error={result.failure ?? error} retained retry={result.retry} />
      <Section id="ov-pulse" className="overview-cash">
        <SectionHead title={cash.title} meta={<>{cash.meta && <span className="mr-2">{cash.meta}</span>}{s.currency}</>} />
        <DailyCashTotals totals={flow} />
        <ActualCashNotice flow={flow} />
      </Section>
      <RecentTransactions rows={s.transactions?.rows} />
      <Section id="ov-pools">
        <SectionHead title={uiText("资产分布", "Asset allocation")} meta={stock.debt !== null ? uiText(`资产负债率 ${NF.format(stock.debt)}%`, `Debt-to-assets ratio ${NF.format(stock.debt)}%`) : undefined} />
        <SectionBody>{stock.status === 'unavailable' ? <p className="text-sm text-ink-3">{uiText("所选截止日暂无可靠余额。", "No reliable balance for this date.")}</p>
          : stock.pools === null ? <p className="text-sm text-ink-3">{uiText("截至该日的资产分布估值不可用。", "Asset values are unavailable for this date.")}</p>
          : stock.pools.length === 0 ? <p className="m-0 text-sm text-ink-3">{uiText("暂无资产。", "No assets.")}</p> : <>
            {stock.pools.every(pool => pool.share !== null && pool.share >= 0 && pool.share <= 100) &&
            <div aria-hidden="true" className="flex h-2 w-full overflow-hidden rounded-pill bg-bg-neutral">
              {stock.pools.map(pool => <span key={pool.name} style={{ width: `${pool.share}%`, background: chartColor(pool.color) }} />)}
            </div>}
            <div className="mt-1">{stock.pools.map(pool => <div key={pool.name} data-asset-pool
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-2.5 sm:flex">
              <span data-asset-pool-name className="min-w-0 flex-1 text-sm text-ink [overflow-wrap:anywhere]">{reportAssetGroupLabel(pool.name, uiText)}</span>
              <span className="w-24 shrink-0 text-right text-min text-ink-3 sm:w-12">{pool.share == null ? '—' : pool.share + '%'}</span>
              <span data-asset-pool-value className="col-start-1 row-start-2 min-w-0 shrink-0 sm:w-32">
                <Amount value={pool.v} size="pool" tone="none" overflow="scroll" scrollLabel={uiText(pool.name + '资产金额', reportAssetGroupLabel(pool.name, uiText) + ' asset value')} className="text-ink" />
              </span>
              <span data-asset-pool-pnl className="col-start-2 row-start-2 w-24 min-w-0 shrink-0">
                <Amount value={pool.pnl} format={tri} size="min" tone="none" overflow={pool.pnl === null ? undefined : 'scroll'}
                  scrollLabel={uiText(pool.name + '浮动盈亏', reportAssetGroupLabel(pool.name, uiText) + ' unrealized gain or loss')} className={pool.pnl === null ? 'text-ink-3' : toneOf(pool.pnl)} />
              </span>
            </div>)}</div>
          </>}
        </SectionBody>
        {stock.check != null && stock.check !== 0 && (
          <details className="mt-3 text-min text-ink-3" id="ov-remeasurement">
            <summary className="cursor-pointer">{uiText("未入账重计量", "Unposted valuation changes")}</summary>
            <p className="m-0 mt-2">
              <Amount value={stock.check} ccy={s.currency} size="min" tone="none" align="none" />
            </p>
          </details>
        )}
      </Section>
      {(!recon || recon.neg > 0 || balanceErrors > 0) && (
        <Section id="ov-recon">
          <SectionHead title={uiText("余额核对", "Balance checks")} meta={recon ? uiText('检查截至 ' + recon.checked_through, 'Checked through ' + recon.checked_through) : undefined} />
          <SectionBody className="space-y-3">
            {balanceErrors > 0 && <Banner tone="warn">{uiText(`${balanceErrors} 项余额核对未通过`, `${balanceErrors} balance checks failed`)}</Banner>}
            {!recon && <p className="m-0 text-sm text-ink-3">{uiText("余额检查依据未提供。", "Balance evidence unavailable.")}</p>}
            {recon && recon.neg > 0 && (
              <div>
                <Badge variant={recon.neg_blocking > 0 ? 'bad' : 'warn'}>{recon.neg} {uiText("项余额需要核对", "balances to review")}</Badge>
                <NegativeBalanceDetails recon={{ neg_details: recon.neg_details }} />
              </div>
            )}
          </SectionBody>
        </Section>
      )}
      <Section id="ov-sankey">
        <SectionHead title={uiText("资金流", "Flow of funds")} meta={cashPeriodLabel(s.period, uiText)} />
        <SectionBody><ReportChart key={key} chart={flow.sankey} label={uiText("资金流", "Flow of funds")} /></SectionBody>
      </Section>
    </div>
  </div>
}
