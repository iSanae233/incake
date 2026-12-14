import { ApiError } from './errors'
import type { MonthReviewIssue } from './months'
import { monthNavigationPath, monthPath, monthReviewIssuesPath, monthsPath } from './months'
import { invalidateReadPaths } from './readCache'
import { requestJson } from './transport'

interface PositionScope {
  account: string
  symbol: string
  currency: string
  revision: string
}

export type PositionMeasurementConfirmation = PositionScope & { kind: 'position_measurement' }
export type PositionObservationRequest = PositionScope & { kind: 'position_observe' }
export type PositionMeasurementRequest = PositionMeasurementConfirmation | PositionObservationRequest

export interface PositionMeasurementRecovery {
  state: 'no_available_source' | 'provider_available' | 'observation_available' | 'awaiting_close'
    | 'source_reextract' | 'conflict' | 'correction_required'
  registered: boolean
  missing: string[]
  source_id?: string
  listing?: { symbol: string; venue: string; currency: string; provider: string }
  identity?: { symbol?: string; venue?: string; currency?: string }
  observation?: { date: string; value: string }
  fetch?: PositionObservationRequest
}

interface PositionMeasurementTarget {
  account: string
  label: string
  confirmation: PositionMeasurementConfirmation | null
  recovery?: PositionMeasurementRecovery
}

export function positionMeasurement(item: MonthReviewIssue): PositionMeasurementTarget | null {
  if (item.code !== 'position_measurement' || !('position_measurement' in item)) return null
  const data = item.position_measurement as PositionMeasurementTarget | null
  if (!data || typeof data.account !== 'string' || typeof data.label !== 'string') return null
  return data
}

export async function savePositionMeasurement(month: string, fact: PositionMeasurementRequest) {
  const result = await requestJson<{ month: string; saved: boolean }>(
    monthPath(month) + '/review-facts', { method: 'POST', body: JSON.stringify(fact) })
  if (result?.month !== month || result.saved !== true) {
    throw new ApiError(502, '未能核实持仓计量登记，请重新读取本月待办。')
  }
  invalidateReadPaths(monthsPath, key => key === monthsPath || key === monthNavigationPath
    || key === monthPath(month) || key === monthReviewIssuesPath(month))
}
