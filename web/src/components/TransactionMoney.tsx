import { useFunctionalCurrency } from '../hooks/useFunctionalCurrency'
import { useI18n } from "../i18n"
import type { ReactNode } from 'react'

import { isPostingQuantity, signed } from '../lib/presentation/amount'
import type { FeedRow, TransactionMoneyFields } from '../api/types'
import { Amount } from './Amount'

export function hasTransactionMoney(value?: TransactionMoneyFields) {
  return Boolean(value?.is_noncash || value?.cash_components?.length || value?.merchant_money)
}

export function CashMovements({ movements, details, compact }: {
  movements: NonNullable<FeedRow['cash_movements']>; details?: boolean; compact?: boolean
}) {
  const base = useFunctionalCurrency()
  const showUnits = details || movements.some(row => row.currency !== base)
  return <span data-cash-movements className={`flex min-w-0 max-w-full flex-col gap-1 ${details ? 'items-start' : 'items-end'}`}>
    {movements.map((movement, index) => (
      <span key={index} className="min-w-0 max-w-full">
        {details && <span className="flex flex-wrap gap-x-2 text-min text-ink-2 [overflow-wrap:anywhere]">
          {movement.counterparty_name ? <span>{movement.counterparty_name}</span> : movement.category && <span>{movement.category}</span>}
          {movement.account_cn && <span>{movement.account_cn}</span>}
        </span>}
        <Amount raw={movement.amount} format={signed} unit={movement.currency} ccy={showUnits ? movement.currency : undefined}
          size="table" tone="cash" align={details ? 'left' : 'right'}
          overflow={compact || (details && movement.amount.length > 20) ? 'scroll' : undefined}
          subValue={movement.currency === base ? undefined : movement.amount_cny}
          subCcy={base} subApprox subFormat={signed} subTone="cash" />
      </span>
    ))}
  </span>
}

export function TransactionMoney({ value, fallback, details = false, cny, align = 'right', className = '', nature = 'cash' }: {
  value?: TransactionMoneyFields

  fallback: ReactNode
  details?: boolean

  cny?: number | null
  align?: 'left' | 'right'
  className?: string

  nature?: 'cash' | 'security'
}) {
  const { t: uiText } = useI18n()
  const base = useFunctionalCurrency()
  if (value?.is_noncash) {
    const assets = value.asset_changes ?? [], effect = value.daily_effect
    return <span data-noncash-money className={`inline-flex min-w-0 max-w-full flex-col gap-1 ${align === 'left' ? 'items-start text-left' : 'items-end text-right'} ${className}`}>
      <span className="text-tiny text-ink-3">{uiText("非现金", "Non-cash")}</span>
      {assets.map((asset,index)=><span key={asset.account+':'+asset.currency+':'+index} data-asset-change className="max-w-full">
        {details && <span className="block text-tiny text-ink-3">{asset.account_cn}</span>}
        <Amount raw={asset.amount} ccy={asset.currency} quantity={isPostingQuantity(asset.currency)} size="table" overflow="scroll" scrollLabel={uiText("资产数量", "Quantity")} className={asset.direction==='out'?'text-neg':'text-ink'} />
      </span>)}
      {effect?.included && (details || !assets.length) && <span data-daily-contribution className="flex flex-wrap justify-end gap-x-2 text-tiny text-ink-3">
        {(effect.income!==0 || effect.expense===0) && <span>{uiText("日常收入", "Cash received")} <Amount value={effect.income} ccy={base} tone="none"/></span>}
        {(effect.expense!==0 || effect.income===0) && <span>{uiText("日常支出", "Cash paid")} <Amount value={effect.expense} ccy={base} tone="none"/></span>}
      </span>}
    </span>
  }
  if (!hasTransactionMoney(value)) return fallback
  const components = value?.cash_components ?? []
  const merchant = value?.merchant_money
  const showConverted = cny !== undefined && (cny === null || components.length === 0 || components.length > 1
    || components.some((part) => part.currency !== base))
  return (
    <span data-transaction-money className={`inline-flex min-w-0 max-w-full flex-col gap-1 ${
      align === 'left' ? 'items-start text-left' : 'items-end text-right'} ${className}`}>
      {components.length > 0 && <span className="text-tiny text-ink-3">{uiText("资金变动", "Movement of funds")}</span>}
      {components.length > 0 ? components.map((part, i) => (
        <span key={i} data-cash-component={part.currency} className="flex max-w-full flex-col">
          <Amount value={part.amount} ccy={part.currency} format={signed} tone="cash" size="table" />
          {details && <span data-cash-breakdown className="flex flex-wrap gap-x-3 gap-y-1 text-tiny text-ink-3">
            <span>{nature === 'security' ? uiText("交易部分", "Transaction breakdown") : uiText("消费", "Purchase")} {part.purchase == null ? uiText("未单列", "Not itemized") : <Amount value={part.purchase} ccy={part.currency} tone="none" />}</span>
            <span>{uiText("内含费用", "Fees included")} {part.fee == null ? uiText("未单列", "Not itemized") : <Amount value={part.fee} ccy={part.currency} tone="none" />}</span>
          </span>}
        </span>
      )) : fallback}
      {merchant && <span data-merchant-money className="text-tiny text-ink-3">
        {uiText("商户原价", "Original merchant price")} <Amount value={merchant.amount} ccy={merchant.currency} tone="none" />
      </span>}
      {showConverted && <span data-cash-cny className="text-tiny text-ink-3">
        {uiText("合计折算", "Converted total")} {cny === null ? uiText("未折算", "Not converted") : <Amount value={cny} ccy={base} approx format={signed} tone="cash" />}
      </span>}
    </span>
  )
}
