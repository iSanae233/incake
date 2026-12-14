import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useI18n, type Translate } from '../i18n'
import type { SemanticChart } from '../api/contracts/chart'
import { netWorthEstimatePath, readNetWorthEstimate, refreshNetWorthEstimate } from '../api/netWorthEstimates'
import { peekRead, readContext, readGeneration, readPath, readVersion, subscribeReads } from '../api/readCache'
import { useRead, useViewState } from '../api/useRead'
import { CakeWait } from './CakeWait'
import { ChoiceGroup } from './ChoiceGroup'
import { InfoTip } from './ui/InfoTip'
import { Button } from './ui/button'
import { ReportChart } from './charts/SemanticChart'

type TrendProps = { book: SemanticChart; from: string | null; to: string | null; currency: string }
type Refresh = { generation: number; version: number; phase: 'pending' | 'failed' | 'readback' | 'done' }

const BASIS_NOTES = new Map([
  ['部分项目沿用账面，月末正式值按发行版承接。', 'Some items use book values. Published month-end figures come from the issued statements.'],
  ['价格或净值不足的项目沿用账面。', 'Items without sufficient price or NAV data use book values.'],
  ['正式月末使用当月发行版。', 'Published month-end figures come from the issued statements for each month.'],
  ['缺少日汇率的月份按各月所选期间末日的汇率折算。', 'For months without daily exchange rates, book values use the rate at the end of the selected dates in each month.'],
])

function basisNote(note: string, t: Translate) {
  const dated = /^(\d{4}-\d{2}) 的每日账面净资产按截至 (\d{4}-\d{2}-\d{2}) 的汇率折算。$/.exec(note)
  return t(note, dated ? `Daily book net worth for ${dated[1]} uses exchange rates as of ${dated[2]}.` : BASIS_NOTES.get(note) ?? note)
}

function hasTrend(chart: SemanticChart) {
  return chart.kind === 'trend' && Boolean(chart.data?.points.some(point =>
    point.values.some(({ reading }) => reading && Number.isFinite(Number(reading.amount.exact)))))
}

export function OverviewNetWorthTrend(props: TrendProps) {
  const context = useSyncExternalStore(subscribeReads, readContext)
  const { from, to, book } = props
  const path = from && to ? readPath(netWorthEstimatePath(from, to)) : null
  return <ScopedTrend key={JSON.stringify([context, book.scope.ledger, path])} {...props} context={context} path={path} />
}

function ScopedTrend({ book, from, to, currency, context, path }: TrendProps & { context: number; path: string | null }) {
  const { t } = useI18n()
  const [mode, setMode] = useViewState<'market' | 'book'>('overview.netWorthTrend', 'market')
  const active = useRef(false)
  useLayoutEffect(() => { active.current = true; return () => { active.current = false } }, [])
  const inScope = () => active.current && context === readContext()
  const read = useRead(path, () => readNetWorthEstimate(path!), inScope)
  const generation = readGeneration(), version = readVersion(path)
  const current = () => inScope() && generation === readGeneration() && version === readVersion(path)
  const [refresh, setRefresh] = useState<Refresh | null>(null)
  const flight = useRef<Refresh | null>(null)
  const attempted = useRef(false)
  const phase = refresh?.generation === generation && refresh.version === version ? refresh.phase : null
  const estimate = read.data?.ledger === book.scope.ledger ? read.data : null
  const readFailed = !read.busy && (Boolean(read.error) || Boolean(read.data && !estimate))
  const needsPrices = !read.busy && !readFailed && estimate?.refresh_needed === true

  const reread = () => { if (current() && !peekRead(path).loading) read.retry() }
  const refreshPrices = () => {
    if (!path || !from || !to || !needsPrices || !estimate || !current()) return
    const snapshot = peekRead(path)
    if (snapshot.loading || snapshot.error || snapshot.data !== estimate) return
    if (flight.current?.generation === generation && flight.current.version === version) return
    const ticket: Refresh = { generation, version, phase: 'pending' }
    attempted.current = true
    flight.current = ticket
    setRefresh(ticket)
    void refreshNetWorthEstimate(from, to, estimate.ledger).then(result => {
      if (current()) setRefresh({ ...ticket, phase: typeof result?.refreshed === 'boolean' ? 'readback' : 'failed' })
    }, () => {
      if (current()) setRefresh({ ...ticket, phase: 'failed' })
    }).finally(() => { if (flight.current === ticket) flight.current = null })
  }

  useEffect(() => {
    if (mode === 'market' && needsPrices && !attempted.current) refreshPrices()
  }, [mode, estimate, needsPrices, generation, version])

  useEffect(() => {
    if (phase !== 'readback' || !refresh || read.busy || !current() || peekRead(path).loading) return
    setRefresh({ ...refresh, phase: 'done' })
     
    read.retry()
  }, [phase, read.busy, generation, version])

  const market = mode === 'market' && estimate?.has_market && hasTrend(estimate.chart) ? estimate.chart : null
  const chart = market ?? book
  const plotted = market !== null || hasTrend(book)
  const updatingPrices = phase === 'pending' || phase === 'readback' || (needsPrices && !attempted.current)
  const retryPrices = needsPrices && !updatingPrices
  const notice = mode !== 'market' ? null
    : read.busy ? t('正在读取每日估值…', 'Loading daily valuations…')
    : updatingPrices ? t('正在获取本期行情…', 'Fetching prices for this period…')
    : readFailed ? t('未能读取每日估值。', 'Could not load daily valuations.')
    : phase === 'failed' && needsPrices ? t('未能获取本期行情。', 'Could not fetch prices for this period.')
    : retryPrices ? t('本期行情仍需更新。', 'Prices for this period still need updating.')
    : !market ? t('本期暂无每日估值。', 'No daily valuations for this period.') : null
  const consequence = mode !== 'market' ? null : !market
    ? plotted ? t('当前显示账面净资产走势。', 'Showing book net worth.')
      : t('本期也没有可用的账面走势。', 'The book-value trend is also unavailable.')
    : notice ? t('当前显示已读取的估值。', 'Showing previously loaded valuations.') : null
  const retryRead = path && !read.busy && !updatingPrices && (readFailed || (!plotted && !retryPrices))
  const detail = plotted && chart.availability.reason
  return <div className="min-w-0 space-y-1" data-overview-trend>
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <ChoiceGroup label={t('净资产走势口径', 'Net worth basis')} value={mode} options={[{ value: 'market', label: t('每日估值', 'Daily valuation') }, { value: 'book', label: t('账面', 'Book value') }]}
        onChange={value => setMode(value as 'market' | 'book')} />
      {plotted && <span data-trend-axis-unit className="text-min text-ink-3">{currency}</span>}
      {to && detail && <InfoTip label={market ? t('估值依据', 'Valuation basis') : t('账面口径', 'Book value basis')}>{basisNote(detail, t)}</InfoTip>}
    </div>
    {notice && <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      {read.busy || updatingPrices ? <>
        <CakeWait compact label={notice} />
        {consequence && <span className="text-min text-ink-3">{consequence}</span>}
      </> : <p className="m-0 text-min text-ink-3" role="status">{notice}{consequence && <> {consequence}</>}</p>}
      {retryRead ? <Button type="button" size="sm" variant="outline" onClick={reread}>{t('重新读取估值', 'Reload valuations')}</Button>
        : retryPrices && <Button type="button" size="sm" variant="outline" onClick={refreshPrices}>{t('重试获取本期行情', 'Retry fetching prices')}</Button>}
    </div>}
    {(mode === 'book' || plotted) && <ReportChart key={chart.revision} chart={chart} axisUnit={currency}
      label={market ? t(`每日估值走势（${currency}）`, `Daily valuation (${currency})`) : t(`账面净资产走势（${currency}）`, `Book net worth (${currency})`)} />}
  </div>
}
