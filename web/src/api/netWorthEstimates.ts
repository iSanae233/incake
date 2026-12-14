import { decodeSemanticChart, type SemanticChart } from './contracts/chart'
import { ApiError } from './errors'
import { cachedJson, requestJson } from './transport'

interface MarketTrend {
  ledger: string
  refresh_needed: boolean
  has_market: boolean
  chart: SemanticChart
}

export function netWorthEstimatePath(from: string, to: string) {
  return '/api/net-worth-estimates?' + new URLSearchParams({ date_from: from, date_to: to })
}

export function readNetWorthEstimate(path: string) {
  return cachedJson(path, raw => {
    const data = raw as MarketTrend
    const chart = decodeSemanticChart(data?.chart)
    if (typeof data?.ledger !== 'string' || typeof data?.refresh_needed !== 'boolean'
      || typeof data?.has_market !== 'boolean' || !chart.ok || chart.value.kind !== 'trend'
      || chart.value.scope.ledger !== data.ledger) {
      throw new ApiError(502, '估值趋势依据不完整，请重新读取。')
    }
    return { ...data, chart: chart.value }
  })
}

export function refreshNetWorthEstimate(from: string, to: string, ledger: string) {
  return requestJson<{ refreshed: boolean }>('/api/net-worth-estimates', {
    method: 'POST', body: JSON.stringify({ date_from: from, date_to: to, ledger }),
  })
}
