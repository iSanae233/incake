import { useI18n, type Message, type Translate } from '../i18n'
import { monthApi } from '../api/months'
import { publicErrorMessage } from '../api/errors'
import { useId, useState } from 'react'
import type { PaymentReconciliation, PaymentSourceFact } from '../api/types'
import { BASE, navigate } from '../router'
import { Amount } from './Amount'
import { GROUP_EVIDENCE_LABEL, PaymentGroupEvidence } from './PaymentGroupEvidence'
import { Section, SectionBody, SectionHead } from './layout/Section'
import { Badge } from './ui/badge'
import { Button } from './ui/button'

type PaymentIssue = PaymentReconciliation['issues'][number]
const ISSUE_LABEL: Record<PaymentIssue['status'], Message> = {
  unmatched: ['未匹配', 'No match'],
  ambiguous: ['匹配有歧义', 'Ambiguous match'],
  amount_conflict: ['金额不一致', 'Amounts differ'],
  missing_evidence: ['缺少凭证', 'Missing evidence'],
  parse_failed: ['读取失败', 'Could not read source'],
}
function issueLabel(status: PaymentIssue['status'], t: Translate) {
  const label = Object.hasOwn(ISSUE_LABEL, status) ? ISSUE_LABEL[status] : null
  return label ? t(...label) : status
}
const SOURCE_LABEL = new Map<string, Message>([
  ['alipayhk', ['支付宝HK', 'AlipayHK']],
  ['wechat_bill', ['微信账单', 'WeChat Pay statement']],
  ['alipay_bill', ['支付宝账单', 'Alipay statement']],
  ['wechathk_shots', ['微信香港截图', 'WeChat Pay HK screenshot']],
])
function sourceLabel(source: string, t: Translate) {
  const label = SOURCE_LABEL.get(source)
  return label ? t(...label) : source
}
const FACT_LABEL: Record<'bank' | 'wallet', Record<'record' | 'candidate', Message>> = {
  bank: { record: ['资金账户记录', 'Funding account record'], candidate: ['银行候选', 'Possible bank match'] },
  wallet: { record: ['钱包原交易', 'Original wallet transaction'], candidate: ['钱包候选', 'Possible wallet match'] },
}

const ATTENTION_DETAIL = '存在需要核对的支付记录'
const BLOCKED_DETAIL = '请补充必要凭证后重新识别'
 
 
const SYSTEM_DETAIL = new Map([
  [BLOCKED_DETAIL, 'Add the required documents, then process the statements again.'],
  ['微信香港截图存在多个银行候选，不能自动关联', 'Several bank entries could match this screenshot, so it was not linked automatically.'],
  ['微信香港截图尚未找到唯一银行凭证，请核对原件', 'No unique bank entry was found for this screenshot. Check the original documents.'],
  ['微信香港银行资金尚无唯一截图凭证，请核对原件', 'No unique screenshot was found for this bank entry. Check the original documents.'],
  ['支付记录与银行凭证需要核对，请查看原交易证据', 'Compare the original payment and bank records.'],
  ['支付记录缺少必要资金凭证，请补充后重新识别', 'Add the missing funding records, then process the statements again.'],
  ['部分支付说明没有唯一资金凭证，原记录保留，请核对日期、资金来源及原件', 'Some payment records have no unique funding match. The original records are unchanged. Check the dates, funding sources, and original documents.'],
  ['历史支付凭证读取存在错误，请核对历史原件后重新识别', 'Some earlier payment documents could not be read. Check the originals, then process the statements again.'],
])
const systemDetail = (detail: string, t: Translate) => t(detail, SYSTEM_DETAIL.get(detail) ?? detail)

export function paymentDisplayedDetails(report?: PaymentReconciliation | null) {
  return new Set(report && (report.status === 'attention' || report.status === 'blocked')
    ? [report.detail, ...report.issues.map((issue) => issue.detail)].filter((s): s is string => Boolean(s)) : [])
}

function SourceFact({ fact, side, candidate = false }: { fact: PaymentSourceFact; side: 'bank' | 'wallet'; candidate?: boolean }) {
  const { t: uiText } = useI18n()
  const context = fact.source?.row_context
  const time = fact.time || (context && 'time' in context && typeof context.time === 'string' ? context.time : null)
  return <div data-payment-fact={candidate ? undefined : side} className="min-w-0 space-y-1 break-words [overflow-wrap:anywhere] text-sm text-ink-2">
    <h3 className="m-0 text-sm font-bold">{uiText(...FACT_LABEL[side][candidate ? 'candidate' : 'record'])}</h3>
    {fact.account_cn && <div>{uiText("账户：", "Account: ")}{fact.account_cn}</div>}
    {fact.date && <div className="flex flex-wrap gap-x-2"><time dateTime={fact.date}>{fact.date}</time>{time && <span>{time}</span>}</div>}
    {(fact.merchant || !candidate) && <div className="whitespace-pre-wrap">{fact.merchant || uiText("商户未提供", "Merchant unavailable")}</div>}
    {fact.amount != null && <Amount raw={fact.amount} tone="none" align="none" size="sm" ccy={fact.currency ?? undefined} overflow="scroll" />}
    {fact.narration && <div className="whitespace-pre-wrap">{uiText("原始摘要：", "Original memo: ")}{fact.narration}</div>}
    {(!candidate || fact.source?.file) && <div className="flex flex-wrap gap-x-3 whitespace-pre-wrap text-tiny">
      <span className="min-w-0 [overflow-wrap:anywhere]">{uiText("来源：", "Source: ")}{fact.source?.file || uiText("未提供", "Unavailable")}</span>
      {fact.source?.line != null && fact.source.line > 0 && <span>{uiText("来源行：", "Source row: ")}{fact.source.line}</span>}
    </div>}
    {fact.source?.serial && <div className="text-tiny">{uiText("原件编号：", "Document ID: ")}{fact.source.serial}</div>}
  </div>
}

function hasIssueEvidence({ evidence, coverage }: PaymentIssue) {
  return Boolean(evidence?.bank || evidence?.wallet || evidence?.candidates?.length || coverage?.length)
}

function IssueEvidence({ issue, expanded, choose, pending }: {
  issue: PaymentIssue; expanded: boolean; choose: (choice: string) => void; pending: boolean
}) {
  const { t: uiText } = useI18n()
  const { evidence, coverage } = issue
  if (!hasIssueEvidence(issue)) return null
  const choosing = evidence?.candidates?.some(c => c.choice)
  return <details open={expanded} data-payment-issue-evidence className="mt-1 min-w-0 text-sm text-ink-2">
    <summary className="cursor-pointer focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
      {uiText("查看这笔的来源", "View transaction source")}
    </summary>
    <div className="mt-2 space-y-3 pl-3">
      {((evidence?.bank && !(choosing && evidence?.wallet)) || evidence?.wallet) && <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
        {evidence.bank && !(choosing && evidence.wallet) && <SourceFact fact={evidence.bank} side="bank" />}
        {evidence.wallet && <SourceFact fact={evidence.wallet} side="wallet" />}
      </div>}
      {coverage?.map(({ from, to, file }) => <div key={`${file}:${from}:${to}`} className="flex flex-wrap gap-x-3">
        <span>{uiText("钱包账单覆盖", "Wallet statement coverage")} {from} {uiText("至", "to")} {to}</span><span className="[overflow-wrap:anywhere]">{file}</span>
      </div>)}
      {!!evidence?.candidates?.length && <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-2">
        {evidence.candidates.map(({ side, fact, differences }, index) => <li key={index} data-payment-candidate={side}>
          <SourceFact fact={fact} side={side} candidate />
          {evidence.candidates?.[index]?.choice && <Button size="sm" variant="outline" disabled={pending}
            onClick={() => choose(evidence.candidates![index]!.choice!)}>
            {uiText("确认这笔流水", "Confirm this transaction")}
          </Button>}
          {!choosing && !!differences.length && <ul className="m-0 mt-1 list-none space-y-1.5 p-0">
            {differences.map((difference, i) => <li key={i}>{difference}</li>)}
          </ul>}
        </li>)}
      </ul>}
    </div>
  </details>
}

 
export function PaymentReconciliationIssues({ report, month, hostedRerun, onViewGroup, onConfirmed }: {
  onConfirmed?: () => void
  report?: PaymentReconciliation | null
  month: string
  hostedRerun?: string
  onViewGroup?: (id: string) => boolean
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const [missing, setMissing] = useState<string | null>(null)
  const sourcesId = useId()
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const choose = async (choice: string) => {
    if (pending) return
    setPending(true)
    setMessage('')
    try {
      await monthApi.chooseFunding(month, choice)
      if (onConfirmed) onConfirmed()
      else {
        setMessage(uiText('已确认，请重新识别。','Confirmed. Process statements again.'))
        navigate(`${BASE}/month/${encodeURIComponent(month)}?step=1`)
      }
    } catch (err) {
      setMessage(publicErrorMessage(err, uiText('未能确认，请重新核对。','Check the candidates again.')))
    } finally { setPending(false) }
  }
  if (!report || report.status === 'not_run') return null
  const exception = report.status === 'attention' || report.status === 'blocked'
  if (!exception && !report.groups?.length) return null
  const seen = new Set<string>()
  const visible = report.issues.filter(issue => {
    const key = issue.evidence?.candidates?.map(c => c.choice).filter(Boolean).join('|')
    if (!key) return true
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
  const inspect = report.actions.includes('inspect_evidence') && visible.some(issue =>
    hasIssueEvidence(issue) && !issue.evidence?.candidates?.some(c => c.choice))
  const extract = report.actions.includes('extract')
  const choiceOnly = visible.length > 0 && visible.every(issue => issue.evidence?.candidates?.some(c => c.choice))
  const repair = !choiceOnly && (extract || report.actions.includes('upload'))
  const reportDetail = report.detail === ATTENTION_DETAIL ? null : report.detail
  const needsInstructions = reportDetail !== BLOCKED_DETAIL
  const { groups } = report.counts
  const issues = report.counts.issues - (report.issues.length - visible.length)
  return <Section>
    <div data-payment-reconciliation data-status={report.status} className="min-w-0 [overflow-wrap:anywhere]">
      <SectionHead title={exception ? report.status === 'blocked' ? uiText('支付凭证待补充', 'Payment evidence needed') : uiText('支付记录需要核对', 'Review payment records') : uiText('支付来源', 'Payment sources')}
        meta={exception ? uiText(`${issues} 项`, `${issues} ${issues === 1 ? 'issue' : 'issues'}`)
          : groups === undefined ? undefined : uiText(`${groups} 组`, `${groups} ${groups === 1 ? 'group' : 'groups'}`)}>
        {report.status === 'blocked' && <Badge variant="warn">{uiText('需要处理后继续', 'Resolve before continuing')}</Badge>}
      </SectionHead>
      <SectionBody>
        {message && <p role="status" className="text-sm">{message}</p>}
        {reportDetail && <p className={`m-0 mb-3 text-sm ${exception ? 'text-warn' : 'text-ink-3'}`}>{systemDetail(reportDetail, uiText)}</p>}
        {report.groups?.map(group => <details key={group.id} data-payment-success-group={group.id} className="mb-3 min-w-0 text-ink-2">
          <summary className="cursor-pointer text-sm focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">{uiText(GROUP_EVIDENCE_LABEL, 'Matched as a group, not one-to-one')}</summary>
          <div className="mt-3"><PaymentGroupEvidence group={group} /></div>
        </details>)}
        {inspect && <Button type="button" size="sm" variant="outline" className="mb-3"
          aria-controls={sourcesId} aria-expanded={open} onClick={() => setOpen((value) => !value)}>{open ? uiText("收起来源明细", "Hide source details") : uiText("查看来源明细", "View source details")}</Button>}
        <div id={sourcesId} data-payment-sources className="flex flex-col gap-3">
          {visible.map((issue, index) => <div key={index} data-payment-issue data-status={issue.status} className="min-w-0">
            <div className="flex min-w-0 flex-wrap items-center gap-2 text-sm">
              <Badge variant="warn">{issueLabel(issue.status, uiText)}</Badge>
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">{sourceLabel(issue.source, uiText)}</span>
              {issue.account_name && <span className="min-w-0 break-words [overflow-wrap:anywhere]">{issue.account_name}</span>}
              {issue.date && <span className="whitespace-nowrap">{issue.date}</span>}
              {(issue.amount != null || issue.currency != null) && <Amount raw={issue.amount} ccy={issue.currency ?? undefined}
                tone="none" size="sm" align="none" overflow="scroll" />}
              {issue.amount != null && !issue.currency && <span className="text-tiny text-ink-3">{uiText("币种未提供", "Currency unavailable")}</span>}
            </div>
            {issue.detail && issue.detail !== report.detail && <p className="my-1 text-sm text-ink-2">{systemDetail(issue.detail, uiText)}</p>}
            {!issue.evidence?.candidates?.some(c => c.choice) && issue.counts?.bank_candidates != null && <p className="my-1 text-sm text-ink-2">{uiText(`符合条件的银行候选 ${issue.counts.bank_candidates} 笔`, `Eligible bank candidates: ${issue.counts.bank_candidates}`)}</p>}
            {!issue.evidence?.candidates?.some(c => c.choice) && issue.counts?.wallet_candidates != null && <p className="my-1 text-sm text-ink-2">{uiText(`符合条件的钱包候选 ${issue.counts.wallet_candidates} 笔`, `Eligible wallet candidates: ${issue.counts.wallet_candidates}`)}</p>}
            {!issue.evidence?.candidates?.some(c => c.choice) && !!issue.required_evidence?.length && <div className="my-1 text-sm text-ink-2">
              <span className="font-bold">{uiText('需要核对的凭证', 'Documents to check')}</span>
              <ul className="m-0 list-none space-y-1.5 p-0">
                {issue.required_evidence.map((requirement, i) => <li key={i}>{requirement}</li>)}
              </ul>
            </div>}
            {issue.account_id && issue.status === 'parse_failed' && <Button type="button" size="sm" variant="outline"
              onClick={() => navigate(`${BASE}/setup#field-${encodeURIComponent(issue.account_id!)}`)}>{uiText("补充账户信息", "Add account details")}</Button>}
            {issue.group_id && <Button type="button" size="sm" variant="outline" onClick={() => {
              setMissing(null)
              if (onViewGroup) { if (!onViewGroup(issue.group_id!)) setMissing(issue.group_id!) }
              else navigate(`${BASE}/month/${encodeURIComponent(month)}?step=2&group=${encodeURIComponent(issue.group_id!)}`)
            }}>{uiText("查看原交易", "View original transaction")}</Button>}
            <IssueEvidence issue={issue} choose={choose} pending={pending} expanded={open || !inspect || Boolean(issue.evidence?.candidates?.some(c => c.choice))} />
          </div>)}
        </div>
        {missing && <p role="status" className="text-sm text-warn">{uiText("原确认条目「", "The original item “")}{missing}{uiText("」不在当前队列中，没有打开其他条目。", "” is no longer in this queue. No other item was opened.")}</p>}
        {repair && (!hostedRerun || needsInstructions) && <div className="mt-3 flex flex-wrap items-center gap-2">
          {hostedRerun
            ? <span className="text-tiny text-ink-3">{uiText(`请在本页补充对应原始流水，再点上方「${hostedRerun}」。`, `Add the original statements here, then select “${hostedRerun}” above.`)}</span>
            : <><Button type="button" size="sm" variant="outline" onClick={() => navigate(`${BASE}/month/${encodeURIComponent(month)}?step=1`)}>{uiText('前往账单上传', 'Upload statements')}</Button>
              {extract && needsInstructions && <span className="text-tiny text-ink-3">{uiText('请补充对应原始流水后重新识别。', 'After uploading the missing statements, process them again.')}</span>}</>}
        </div>}
      </SectionBody>
    </div>
  </Section>
}
