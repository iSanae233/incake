import { useI18n } from "../i18n"
import type { Recon } from '../api/types'
import { useState, type ReactNode } from 'react'
import { Amount } from './Amount'
import { Collapse, CollapseChevron } from './Collapse'
import { Button } from './ui/button'

const FACTS = 'grid grid-cols-2 gap-x-4 gap-y-2 text-min sm:grid-cols-3'
const SOURCE_TEXT = 'min-w-0 [overflow-wrap:anywhere]'

function BalanceFact({ label, children }: { label: string; children: ReactNode }) {
  return <div className={SOURCE_TEXT}>
    <dt className="text-ink-3">{label}</dt>
    <dd className="m-0 text-sm text-ink">{children}</dd>
  </div>
}

function BalanceDate({ date }: { date: string | null }) {
  return date ? <time dateTime={date}>{date}</time> : '未确定'
}

function AccountName({ account, label }: { account: string; label: string }) {
  return <p title={account} className={'m-0 text-sm font-bold text-ink ' + SOURCE_TEXT}>{label}</p>
}

function BasisLines({ evidence }: { evidence: string[] | undefined }) {
  if (!evidence?.length) return null
  return <ul className={'mt-2 mb-0 list-none space-y-2 pl-3 text-min whitespace-pre-wrap ' + SOURCE_TEXT}>
    {evidence.map((line, index) => <li key={index}>{line}</li>)}
  </ul>
}

 
export function NegativeBalanceDetails({ recon }: { recon: Pick<Recon, 'neg_details' | 'explained_opening'> }) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  if (!recon.neg_details?.length && !recon.explained_opening?.length) return null
  return <div className="mt-3 min-w-0">
    <Button variant="outline" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
      <CollapseChevron open={open} />{uiText("查看余额依据", "View balance details")}
    </Button>
    <Collapse open={open}>
      <div className="min-w-0 space-y-4 pt-3">
        {Boolean(recon.neg_details?.length) && <ul aria-label={uiText("存款负余额依据", "Negative deposit balance details")} className="m-0 min-w-0 list-none space-y-4 p-0">
          {recon.neg_details!.map(row => <li key={`${row.account}:${row.currency}`} className="min-w-0 space-y-2" data-negative-balance-row>
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
              <AccountName account={row.account} label={row.label} />
              <span className={`text-min ${row.severity === 'warning' ? 'text-warn' : row.severity === 'error' ? 'text-neg' : 'text-ink-3'}`}>
                {row.severity === 'warning' ? uiText("现金余额待核对", "Check cash balance") : row.severity === 'error' ? uiText("账户余额异常", "Unexpected balance") : uiText("未分级", "Unclassified")}
              </span>
            </div>
            <dl className={FACTS}>
              <BalanceFact label={uiText("最低余额", "Lowest balance")}><Amount raw={row.min_balance_raw} value={row.min_balance} ccy={row.currency} className="whitespace-normal! [overflow-wrap:anywhere]" /></BalanceFact>
              <BalanceFact label={uiText("首次负余额日", "First negative balance")}><BalanceDate date={row.first_date} /></BalanceFact>
              <BalanceFact label={uiText("最低余额日", "Date of lowest balance")}><BalanceDate date={row.min_date} /></BalanceFact>
            </dl>
          </li>)}
        </ul>}
        {Boolean(recon.explained_opening?.length) && <div className="space-y-3">
          <h4 className="m-0 text-sm font-bold">{uiText("期初推算说明", "Opening balance calculation")}</h4>
          <ul className="m-0 min-w-0 list-none space-y-4 p-0">
            {recon.explained_opening!.map(row => <li key={`${row.account}:${row.currency}`} className="min-w-0 space-y-2" data-explained-opening-row>
              <AccountName account={row.account} label={row.label} />
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-min sm:grid-cols-4">
                <BalanceFact label={uiText("最低余额", "Lowest balance")}><Amount raw={row.min_balance_raw} ccy={row.currency} tone="neutral" className="whitespace-normal! [overflow-wrap:anywhere]" /></BalanceFact>
                <BalanceFact label={uiText("检查起点", "Checks start")}><BalanceDate date={row.effective_from} /></BalanceFact>
                <BalanceFact label={uiText("首次日期", "First occurrence")}><BalanceDate date={row.first_date} /></BalanceFact>
                <BalanceFact label={uiText("最低日期", "Lowest balance date")}><BalanceDate date={row.min_date} /></BalanceFact>
              </dl>
              {row.evidence.length > 0 && <details className="text-min text-ink-3">
                <summary className="w-fit cursor-pointer">{uiText("查看期初推算依据", "View opening balance calculation")}</summary>
                <BasisLines evidence={row.evidence} />
              </details>}
            </li>)}
          </ul>
        </div>}
        {recon.neg_details?.some(row => row.evidence?.length) && <details>
          <summary className="w-fit cursor-pointer text-sm text-ink-2">{uiText("历史检查范围与依据", "Previous checks and evidence")}</summary>
          <ul className="mt-3 mb-0 list-none space-y-3 p-0">
            {recon.neg_details.map(row => <li key={`${row.account}:${row.currency}`} className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                <AccountName account={row.account} label={row.label} />
                <span className="text-min text-ink-3">{row.currency}</span>
              </div>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-min">
                <BalanceFact label={uiText("依据", "Supporting evidence")}>{row.basis_kind === 'derived_clearing' ? uiText("推导清算余额", "Calculated clearing balance") : row.basis_kind === 'opening_reconstruction' ? uiText("期初回推", "Derived opening balance") : uiText("实际记录余额", "Recorded balance")}</BalanceFact>
                <BalanceFact label={uiText("有效起点", "Effective from")}><BalanceDate date={row.effective_from} /></BalanceFact>
              </dl>
              <BasisLines evidence={row.evidence} />
            </li>)}
          </ul>
        </details>}
      </div>
    </Collapse>
  </div>
}
