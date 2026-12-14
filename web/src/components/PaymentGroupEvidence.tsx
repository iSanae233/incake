import { useI18n } from "../i18n"
import type { DescriptionEvidence, EvidenceSource, PaymentEvidenceGroup } from '../api/types'
import { Amount } from './Amount'

export const GROUP_EVIDENCE_LABEL = '整组已核对，非逐笔唯一对应'

export function GroupAssignmentNote({ evidence }: { evidence?: DescriptionEvidence | null }) {
  const { t: uiText } = useI18n()
  if (evidence?.match !== 'group_equivalent') return null
  return <p className="mt-1 mb-0 text-tiny text-ink-3" data-group-assignment>
    {GROUP_EVIDENCE_LABEL}{uiText("。组内展示分配。", ". Allocations are shown within the group.")}
  </p>
}

 
function Metadata({ value }: { value: unknown }) {
  const { t: uiText } = useI18n()
  if (value === null || value === undefined) return <span>{uiText("未提供", "Unavailable")}</span>
  if (typeof value !== 'object') return <span>{String(value)}</span>
  return <dl className="m-0 space-y-1">
    {Object.entries(value).map(([key, item]) => <div key={key} className="flex flex-wrap gap-x-2">
      <dt>{key}</dt><dd className="m-0 min-w-0"><Metadata value={item} /></dd>
    </div>)}
  </dl>
}

function Source({ source }: { source: EvidenceSource | null }) {
  const { t: uiText } = useI18n()
  if (!source) return <div>{uiText("来源：未提供", "Source unavailable")}</div>
  return <div className="space-y-1 text-tiny text-ink-3" data-group-source>
    <div>{uiText("来源：", "Source: ")}{source.file}</div>
    <div>{uiText("来源行：", "Source row: ")}{source.line === null || source.line === 0 ? uiText("未提供", "Unavailable") : source.line}</div>
    {(source.serial !== undefined || source.row_context !== undefined) && <details>
      <summary className="cursor-pointer">{uiText("原始来源字段", "Original source fields")}</summary>
      {source.serial !== undefined && <div>{uiText("原件编号：", "Document ID: ")}{source.serial}</div>}
      {source.row_context !== undefined && <div>{uiText("原件上下文：", "Source context: ")}<Metadata value={source.row_context} /></div>}
    </details>}
  </div>
}

 
export function PaymentGroupEvidence({ group }: { group?: PaymentEvidenceGroup | null }) {
  const { t: uiText } = useI18n()
  if (!group) return <p className="m-0 text-tiny text-ink-3" data-payment-group-missing>{uiText("整组来源未提供。", "Group source unavailable.")}</p>
  return <section data-payment-group={group.id} className="min-w-0 space-y-3 break-words [overflow-wrap:anywhere] text-sm text-ink-2">
    <div>
      <p className="m-0 text-sm text-ink">{GROUP_EVIDENCE_LABEL}</p>
      {group.selected_wallet_member_id !== undefined && <p className="mt-1 mb-0 text-tiny text-ink-3">{uiText("组内展示分配", "Group allocation")}</p>}
      <p className="mt-1 mb-0 whitespace-pre-wrap text-tiny text-ink-3">{group.detail}</p>
      <details className="mt-1 text-tiny text-ink-3"><summary className="cursor-pointer">{uiText("来源定位", "Source location")}</summary>
        <div>{uiText("来源组：", "Source group: ")}{group.id}</div><div>{uiText("来源渠道：", "Channel: ")}{group.source}</div>
      </details>
    </div>
    <div className="grid min-w-0 grid-cols-1 gap-4 sm:grid-cols-2">
      <div className="min-w-0 space-y-3" data-group-bank-list>
        <h4 className="m-0 text-sm font-bold text-ink">{uiText("资金账户记录", "Funding account record")}</h4>
        {group.bank_members.map(member => <div key={member.member_id} data-group-bank-member={member.member_id} className="space-y-1 pl-3">
          <div>{member.date}</div><div className="whitespace-pre-wrap">{member.merchant}</div>
          <Amount raw={member.amount} ccy={member.currency} tone="none" align="none" overflow="scroll" />
          <div>{uiText("账户：", "Account: ")}{member.account_cn ?? uiText("未提供", "Unavailable")}</div>
          <div className="whitespace-pre-wrap">{uiText("原始摘要：", "Original memo: ")}{member.narration}</div>
          <Source source={member.source} />
          <details className="text-tiny text-ink-3"><summary className="cursor-pointer">{uiText("来源定位", "Source location")}</summary>
            <div>{uiText("成员记录：", "Linked records: ")}{member.member_id}</div><div>{uiText("确认条目：", "Confirmed entry: ")}{member.group_id ?? uiText("未提供", "Unavailable")}</div>
            <div>{uiText("原始账户标识：", "Original account ID: ")}{member.account}</div>
          </details>
        </div>)}
      </div>
      <div className="min-w-0 space-y-3" data-group-wallet-list>
        <h4 className="m-0 text-sm font-bold text-ink">{uiText("钱包原交易", "Original wallet transaction")}</h4>
        {group.wallet_members.map(member => <div key={member.member_id} data-group-wallet-member={member.member_id}
          data-selected={member.member_id === group.selected_wallet_member_id ? 'true' : undefined}
          className={`space-y-1 pl-3 ${member.member_id === group.selected_wallet_member_id ? 'bg-bg-neutral' : ''}`}>
          <div className="flex flex-wrap gap-x-2"><time dateTime={member.date}>{member.date}</time><span>{member.time || uiText("时间未提供", "Time unavailable")}</span></div>
          <div className="whitespace-pre-wrap">{member.merchant}</div>
          <Amount raw={member.amount} ccy={member.currency} tone="none" align="none" overflow="scroll" />
          <div>{uiText("账户：", "Account: ")}{member.account_cn ?? uiText("未提供", "Unavailable")}</div>
          <div className="whitespace-pre-wrap">{uiText("原始摘要：", "Original memo: ")}{member.narration}</div>
          <Source source={member.source} />
          <details className="text-tiny text-ink-3"><summary className="cursor-pointer">{uiText("来源定位", "Source location")}</summary>
            <div>{uiText("成员记录：", "Linked records: ")}{member.member_id}</div><div>{uiText("原始账户标识：", "Original account ID: ")}{member.account ?? uiText("未提供", "Unavailable")}</div>
            <div>{uiText("原始交易类型：", "Original transaction type: ")}{member.type}</div>
            {member.refs.map((ref, index) => <div key={index}>{uiText("来源引用：", "Source reference: ")}{ref}</div>)}
          </details>
        </div>)}
      </div>
    </div>
  </section>
}
