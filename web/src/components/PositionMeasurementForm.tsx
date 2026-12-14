import type { PositionMeasurementRecovery, PositionMeasurementRequest } from '../api/positionMeasurement'
import { useI18n } from '../i18n'
import { Amount } from './Amount'
import { Button } from './ui/button'

export function hasPositionRecoveryDetail(recovery: PositionMeasurementRecovery) {
  return recovery.state === 'awaiting_close' || recovery.state === 'conflict'
    || recovery.state === 'no_available_source' && recovery.missing.some(reason => reason.startsWith('unsupported_'))
}

export function PositionMeasurementForm({ recovery, action, disabled, onConfirm }: {
  recovery: PositionMeasurementRecovery
  action?: PositionMeasurementRequest | null
  disabled: boolean
  onConfirm(action: PositionMeasurementRequest): void
}) {
  const { t } = useI18n()
  const { listing, observation } = recovery
  const identity = listing ?? recovery.identity
  const market = identity?.venue === 'XNAS' ? t('纳斯达克', 'Nasdaq')
    : identity?.venue === 'XNYS' ? t('纽约证券交易所', 'NYSE')
    : identity?.venue === 'XHKG' ? t('香港交易所', 'Hong Kong Stock Exchange') : identity?.venue
  const unsupported = recovery.missing.some(reason => reason.startsWith('unsupported_'))
  const detail = recovery.state === 'awaiting_close'
    ? t('本月结束后可以获取收盘价。', 'The closing price is available after the month ends.')
    : recovery.state === 'conflict'
      ? t('现有行情与证券登记或已采用的收盘价不符。请查看原持仓。', 'The price does not match the listing or the adopted close. Review the holding.')
      : recovery.state === 'no_available_source' && unsupported
        ? t('暂无匹配的行情或结单。此标的暂不支持自动取价。',
            'No matching price or statement is available. Automatic quotes are unavailable for this holding.')
        : null
  if (!identity && !detail) return null
  return <div className="space-y-2 text-sm">
    {identity && (market || identity.currency) && <p className="m-0 flex flex-wrap gap-x-3 text-ink-2 [overflow-wrap:anywhere]">
      {market && <span>{market}</span>}
      {identity.currency && <span>{t('报价', 'Quote')} {identity.currency}{listing && <> ({listing.provider})</>}</span>}
    </p>}
    {detail && <p className="m-0 text-ink-2">{detail}</p>}
    {observation && listing && <p className="m-0 flex flex-wrap items-baseline gap-x-2 text-ink-2">
      <span>{t('收盘价', 'Closing price')} {observation.date}</span>
      <Amount raw={observation.value} ccy={listing.currency} size="sm" />
    </p>}
    {action && <Button type="button" size="sm" variant="outline" disabled={disabled}
      onClick={() => onConfirm(action)}>{action.kind === 'position_observe'
        ? t('获取本月历史收盘价', 'Fetch month-end close')
        : t('采用此收盘价', 'Use this closing price')}</Button>}
  </div>
}
