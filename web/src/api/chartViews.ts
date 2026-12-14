import { decodeSemanticChart, type SemanticChart } from './contracts/chart'
import { ApiError } from './errors'
import type { DailyView } from './dailyTypes'
import type { ComparableInvestReturns, InvestRange, InvestReturns, InvestSummary, Summary } from './types'

type ChartOf<K extends SemanticChart['kind']> = Extract<SemanticChart, { kind: K }>
export type ChartDailyView = Omit<DailyView, 'trend' | 'stock' | 'flow'> & {
  trend: ChartOf<'trend'>
  stock: Omit<DailyView['stock'], 'expo'> & { expo: ChartOf<'exposure'> }
  flow: Omit<DailyView['flow'], 'sankey'> & { sankey: ChartOf<'flow'> }
}
export type ChartSummary = Omit<Summary, 'hero' | 'expo' | 'sankey'> & {
  hero: Omit<Summary['hero'], 'trend'> & { trend: ChartOf<'trend'> }
  expo: ChartOf<'exposure'>
  sankey: ChartOf<'flow'>
}
export type ChartReturns = Omit<InvestReturns, 'chart' | 'comparable'> & {
  chart: ChartOf<'returns'>
  comparable?: Omit<ComparableInvestReturns, 'chart'> & { chart: ChartOf<'returns'> }
}
export type ChartInvestSummary = Omit<InvestSummary, 'returns'> & { returns: ChartReturns }
export type ChartInvestRange = Omit<InvestRange, 'returns'> & { returns: ChartReturns }

function readChart<K extends SemanticChart['kind']>(raw: unknown, kind: K): ChartOf<K> {
  const decoded = decodeSemanticChart(raw)
  if (!decoded.ok || decoded.value.kind !== kind) {
    throw new ApiError(502, '图表数据读取不完整，请重新读取。')
  }
  return decoded.value as ChartOf<K>
}

function requireSharedScope(first: SemanticChart, ...rest: SemanticChart[]) {
  if (rest.some(({ scope }) => scope.ledger !== first.scope.ledger ||
      scope.policy_revision !== first.scope.policy_revision)) {
    throw new ApiError(502, '图表的数据来源不一致，请重新读取。')
  }
}

export function decodeDailyCharts(raw: unknown): ChartDailyView {
  const view = raw as DailyView | null
  const trend = readChart(view?.trend, 'trend')
  const expo = readChart(view?.stock?.expo, 'exposure')
  const sankey = readChart(view?.flow?.sankey, 'flow')
  requireSharedScope(trend, expo, sankey)
  return {
    ...view!,
    trend, stock: { ...view!.stock, expo }, flow: { ...view!.flow, sankey },
  }
}

export function decodeSummaryCharts(raw: unknown): ChartSummary {
  const view = raw as Summary | null
  const trend = readChart(view?.hero?.trend, 'trend')
  const expo = readChart(view?.expo, 'exposure')
  const sankey = readChart(view?.sankey, 'flow')
  requireSharedScope(trend, expo, sankey)
  return {
    ...view!,
    hero: { ...view!.hero, trend }, expo, sankey,
  }
}

export function decodeReturnChart<T extends InvestSummary | InvestRange>(raw: unknown): Omit<T, 'returns'> & { returns: ChartReturns } {
  const view = raw as T | null
  const chart = readChart(view?.returns?.chart, 'returns')
  const comparable = view!.returns.comparable
  const comparableChart = comparable ? readChart(comparable.chart, 'returns') : null
  if (comparableChart) requireSharedScope(chart, comparableChart)
  return {
    ...view!,
    returns: { ...view!.returns, chart,
      comparable: comparable && comparableChart ? { ...comparable, chart: comparableChart } : undefined },
  }
}
