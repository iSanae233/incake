import { useI18n } from "../i18n"
import { formatSourceAmount } from '../lib/presentation/amount'
import { useState, type ReactNode } from 'react'

import type { Counterparty, DescriptionEvidence, RepaymentBreakdown } from '../api/types'
import { transactionTitle } from '../lib/transactionDisplay'
import { Collapse, CollapseChevron } from './Collapse'
import { GROUP_EVIDENCE_LABEL, GroupAssignmentNote, PaymentGroupEvidence } from './PaymentGroupEvidence'
import { Badge } from './ui/badge'

const KIND_LABEL: Record<DescriptionEvidence['kind'], string> = {
  source: '交易说明',
  wechat_bill: '微信交易说明',
  alipay_bill: '支付宝交易说明',
  wechat_hk_shot: '微信交易说明（HK 截图）',
}

const MATCH_LABEL: Record<DescriptionEvidence['match'], string> = {
  source: '来源原文',
  unique: '唯一匹配',
  unmatched: '未匹配到',
  ambiguous: '匹配有歧义',
  group_equivalent: GROUP_EVIDENCE_LABEL,
}

const COMPACT_EVIDENCE_LABEL: Partial<Record<DescriptionEvidence['kind'], string>> = {
  wechat_bill: '微信账单',
  alipay_bill: '支付宝账单',
  wechat_hk_shot: 'HK截图',
}



export function DescriptionEvidenceBadge({ evidence }: { evidence?: DescriptionEvidence | null }) {
  if (!evidence || (evidence.kind === 'source' && evidence.match === 'source')) return null
  const kind = COMPACT_EVIDENCE_LABEL[evidence.kind]
  const fullLabel = `${KIND_LABEL[evidence.kind]}，${MATCH_LABEL[evidence.match]}`
  const label = evidence.match === 'group_equivalent' ? '整组核对' : evidence.match === 'ambiguous'
    ? `${kind ?? '来源'}匹配有歧义`
    : evidence.match === 'unmatched'
      ? `${kind ?? '来源'}未匹配`
      : kind ?? MATCH_LABEL[evidence.match]
  const warn = evidence.match === 'ambiguous' || evidence.match === 'unmatched'
  return (
    <Badge variant={warn ? 'warn' : 'mut'} title={fullLabel} aria-label={fullLabel}
           data-description-evidence-badge data-kind={evidence.kind} data-match={evidence.match}>
      {label}
    </Badge>
  )
}

const REPAYMENT_MODE_LABEL: Record<RepaymentBreakdown['mode'], string> = {
  principal: '还本金',
  interest: '付利息',
  mixed: '本息合并还款',
}

export function RepaymentBreakdownDetails({ value, liabilityName }: {
  value: RepaymentBreakdown | null
   
  liabilityName?: string | null
}) {
  const { t: uiText } = useI18n()
  if (!value) return null
  return (
    <div className="text-tiny text-ink-3" data-repayment-breakdown data-mode={value.mode}>
      <div>{REPAYMENT_MODE_LABEL[value.mode]}</div>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-ink-2">
        {(value.mode === 'principal' || value.mode === 'mixed') && (
          <span>{uiText("本金：", "Principal: ")}{formatSourceAmount(value.principal, value.currency)} {value.currency}</span>
        )}
        {(value.mode === 'interest' || value.mode === 'mixed') && (
          <span>{uiText("利息：", "Interest: ")}{formatSourceAmount(value.interest, value.currency)} {value.currency}</span>
        )}
        {liabilityName && <span>{uiText("偿还账户：", "Repayment account: ")}{liabilityName}</span>}
      </div>
    </div>
  )
}



export function TransactionEvidence({
  payee, narration, bankNarration, displayNarration, displayTitle, who, sub, counterparty, evidence, trailing, multilineTrailing, children,
}: {
  payee?: string | null
  narration?: string | null
  bankNarration?: string | null
  displayNarration?: string | null
  displayTitle?: string
  who?: string | null
  sub?: string | null
  counterparty?: Counterparty | null
  evidence?: DescriptionEvidence | null
  trailing?: ReactNode
  multilineTrailing?: boolean
  children?: ReactNode
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const fullNarration = narration || ''
  const fullDisplayNarration = displayNarration || ''
  const compactPayee = payee || who || ''
  const compactDescription = fullDisplayNarration || (!narration ? sub : '') || ''
  const title = transactionTitle({ display_title: displayTitle }, compactPayee || compactDescription || '（无商户名）')
  const differentPayee = !!payee && displayTitle !== undefined && displayTitle !== payee
  const hasExtra = Boolean(fullNarration || bankNarration || (fullDisplayNarration && fullDisplayNarration !== fullNarration)
    || differentPayee || evidence || counterparty?.name || counterparty?.bank || counterparty?.account_tail || children)

  return (
    <div className="w-full min-w-0">
      <div className={`flex ${multilineTrailing ? 'min-h-14 py-2' : 'h-14'} min-w-0 items-center gap-3`}>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm text-ink">
            {title}
          </span>
          {compactDescription && compactDescription !== title && (
            <span className="block truncate text-tiny text-ink-3">{compactDescription}</span>
          )}
        </span>
        <DescriptionEvidenceBadge evidence={evidence} />
        {hasExtra && (
          <button type="button" aria-expanded={open}
                  aria-label={open ? uiText("收起交易详情", "Hide transaction details") : uiText("展开交易详情", "Show transaction details")}
                  className="shrink-0 cursor-pointer border-0 bg-transparent p-0 text-tiny text-ink-3"
                  onClick={() => setOpen((value) => !value)}>
            <CollapseChevron open={open} className="size-3.5" />
          </button>
        )}
        {trailing}
      </div>
      <GroupAssignmentNote evidence={evidence} />
      {hasExtra && (
        <Collapse open={open}>
          <div className="mt-2 space-y-2 text-tiny text-ink-3">
            {differentPayee && <div>
              <div>{uiText("账单原始商户", "Merchant on statement")}</div>
              <div data-evidence-raw-payee className="whitespace-pre-wrap break-words text-ink-2">{payee}</div>
            </div>}
            {fullDisplayNarration && fullDisplayNarration !== fullNarration && (
              <div>
                <div>{evidence ? KIND_LABEL[evidence.kind] : uiText("交易说明", "Transaction details")}</div>
                <div data-evidence-display-narration
                     className="whitespace-pre-wrap break-words text-ink-2">{fullDisplayNarration}</div>
              </div>
            )}
            {fullNarration && (
              <div>
                <div>{uiText("账单原始摘要", "Statement memo")}</div>
                <div data-evidence-raw-narration
                     className="whitespace-pre-wrap break-words text-ink-2">{fullNarration}</div>
              </div>
            )}
            {bankNarration && <div>
              <div>{uiText("银行原始摘要", "Bank memo")}</div>
              <div data-evidence-bank-narration className="whitespace-pre-wrap break-words text-ink-2">{bankNarration}</div>
            </div>}
            {evidence && (
              <div>
                <div className="flex flex-wrap gap-x-3 gap-y-1">
                  <span>{KIND_LABEL[evidence.kind]}</span>
                  <span>{MATCH_LABEL[evidence.match]}</span>
                </div>
                {evidence.sources.length > 0 && (
                  <div className="mt-1">
                    <div>{uiText("来源", "Source")}</div>
                    <ul role="list" className="m-0 flex list-none flex-wrap gap-x-3 gap-y-1 p-0">
                      {evidence.sources.map((source, index) => (
                        <li key={index} className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{source}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
            {evidence?.match === 'group_equivalent' && <PaymentGroupEvidence group={evidence.group} />}
            {(counterparty?.name || counterparty?.bank || counterparty?.account_tail) && (
              <div className="flex flex-wrap gap-x-3 gap-y-1">
                {counterparty.name && <span>{uiText("对手方：", "Counterparty: ")}{counterparty.name}</span>}
                {counterparty.bank && <span>{uiText("开户行：", "Bank: ")}{counterparty.bank}</span>}
                {counterparty.account_tail && <span>{uiText("账号末四位：", "Account ending in ")}{counterparty.account_tail}</span>}
              </div>
            )}
            {children}
          </div>
        </Collapse>
      )}
    </div>
  )
}
