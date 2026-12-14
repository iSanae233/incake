 
import { useI18n } from "../../i18n"
import type { ApprovedPurpose, Decision, QueueRow, QueueGroup } from '../../api/types'
import { mergeRoundCn, TRANSFER_CN } from '../../api/labels'
import { Amount } from '../Amount'
import { formatSourceAmount } from '../../lib/presentation/amount'
import { TransactionMoney, hasTransactionMoney } from '../TransactionMoney'
import { TransactionEvidence } from '../TransactionEvidence'
import { ApprovedDecisionHistory, isApprovedPurpose } from '../ApprovedPurpose'
import { Badge } from '../ui/badge'

export function parseAmt(s: string): { raw: string; n: number; ccy: string } | null {
  const m = s.trim().match(/^(-?\d+(?:\.\d+)?)\s+([A-Z][A-Z0-9]+)$/)
  return m ? { raw: m[1]!, n: Number(m[1]), ccy: m[2]! } : null
}

export function QueueAmount({
  row,
  className = '',
  details = false
}: {
  row: QueueRow | undefined
  className?: string
  details?: boolean
}) {
  const amount = row?.amount
  const a = amount ? parseAmt(amount) : null
  const fallback = !a ? (
    <span className={`text-table font-num tnum text-ink ${className}`.trim()}>{amount ? formatSourceAmount(amount) : '—'}</span>
  ) : (
    <Amount raw={a.raw} ccy={a.ccy} size="table" tone="cash" className={className} />
  )
  return (
    <TransactionMoney value={row} details={details} fallback={fallback} className={className} />
  )
}

export function MergeBadge({ round }: { round: string }) {
  const { t: uiText } = useI18n()
  return <Badge variant="mut">{uiText("已合并（", "Merged (")}{mergeRoundCn(round)}）</Badge>
}

export function EvidenceRow({
  r,
  history,
  purpose,
  hideAmount = false
}: {
  r: QueueRow
  history?: Decision
  purpose?: ApprovedPurpose
  hideAmount?: boolean
}) {
  return (
    <div className="w-full rounded-input px-1">
      <TransactionEvidence
        payee={r.payee}
        narration={r.narration}
        displayTitle={r.display_title}
        bankNarration={r.bank_narration}
        displayNarration={r.display_narration}
        counterparty={r.counterparty}
        evidence={r.description_evidence}
        multilineTrailing={!hideAmount && hasTransactionMoney(r)}
        trailing={
          <>
            <span
              className="hidden w-32 shrink-0 truncate text-min text-ink-3 sm:block"
              title={r.account}
            >
              {r.account_cn || '—'}
            </span>
            {!hideAmount && <QueueAmount row={r} details className="w-28 shrink-0" />}
          </>
        }
      >
        {(history || purpose) && <ApprovedDecisionHistory value={history} purpose={purpose} />}
      </TransactionEvidence>
    </div>
  )
}

export function decisionSummary(g: QueueGroup, cnOf: (account: string) => string) {
  if (isApprovedPurpose(g)) return g.approved_purpose?.label ?? '用途资料未取得'
  if (g.pending_valuation) return g.decision.prepaid ? '预付待计价' : '固定资产待计价'
  if (g.decision_label) return g.decision_label
  const d = g.decision
  switch (g.decision_kind) {
    case 'asset_transfer':
      return `${TRANSFER_CN}（${g.transfer_account_cn ?? '对方账户'}）`
    case 'repayment': {
      const repayment = d.repayment
      if (!repayment) return '还款决定'
      const label =
        repayment.mode === 'principal'
          ? '还本金'
          : repayment.mode === 'interest'
            ? '付利息'
            : '本息合并'
      const account = g.actions.repayment_accounts.find(
        (candidate) => candidate.account === repayment.liability_account
      )?.name
      return account ? `${label}（${account}）` : label
    }
    case 'external_purpose':
      return d.external_purpose ? `按最终用途记入${cnOf(d.external_purpose.account)}` : '按最终用途'
    case 'legacy_liability_transfer':
      return `旧版负债决定${g.transfer_account_cn ? `（${g.transfer_account_cn}）` : ''}`
    case 'confirmed':
      return '确认无误'
    case 'durable':
      return d.durable === false ? '一次性费用' : '记成固定资产'
    case 'prepaid':
      return '按月分摊'
    case 'category':
      return g.decision_account_cn ?? (d.account ? cnOf(d.account) : '')
    default:
      return ''
  }
}





