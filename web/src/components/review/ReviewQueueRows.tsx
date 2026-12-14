import { useI18n } from "../../i18n"
import { useState, type ReactNode } from 'react'
import type { QueueGroup } from '../../api/types'
import { UNDO_DECISION_CONFIRM, UNDO_DECISION_CTA, RECONFIRM_BADGE_CN } from '../../api/labels'
import { transactionTitle } from '../../lib/transactionDisplay'
import { Collapse, CollapseChevron } from '../Collapse'
import { ApprovedPurposeLine, isApprovedPurpose } from '../ApprovedPurpose'
import { hasTransactionMoney } from '../TransactionMoney'
import { DescriptionEvidenceBadge } from '../TransactionEvidence'
import { GroupAssignmentNote } from '../PaymentGroupEvidence'
import { PAGE_ALL, Pager, usePaged } from '../Pager'
import { Section, SectionBody } from '../layout/Section'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { decisionSummary, MergeBadge, QueueAmount } from '../transactions/DecisionEvidence'
export const REVIEW_ROW = 'flex h-14 w-full items-center gap-3 rounded-input px-1 text-left'
const ROW = REVIEW_ROW
export function ReviewNote({children}: {children: React.ReactNode}) {
  return <p className="m-0 py-8 text-center text-sm text-ink-3">{children}</p>
}
function payeeLines(payee?: string, narration?: string, displayTitle?: string) {
  const top = transactionTitle({display_title: displayTitle}, payee || narration || '')
  return {top,sub:narration && narration !== top ? narration : null}
}
function decisionBadgeCn(g: QueueGroup, cnOf: (account: string) => string): string {
  return decisionSummary(g, cnOf)
}







export function DoneList({ done, cnOf, onOpen, onUndo, disabled }: {
  disabled: boolean
  done: QueueGroup[]
  cnOf: (account: string) => string
  onOpen: (id: string) => void
  onUndo: (id: string) => void
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  

  const [asking, setAsking] = useState<string | null>(null)
  const paged = usePaged(done)
  return (
    <Section id="rv-done">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
              className="flex items-center gap-1.5 cursor-pointer text-body font-bold text-forest">
        <CollapseChevron open={open} className="size-4" /> {uiText("已处理", "Processed")} {done.length} {uiText("笔", "transactions")}
      </button>
      <Collapse open={open}>
        <SectionBody>
          {paged.rows.map((g) => {
            const line = payeeLines(g.rows[0]?.payee, g.rows[0]?.display_narration, g.rows[0]?.display_title)
            return (
            <div key={g.id}>
              <div className={`${ROW} ${hasTransactionMoney(g.rows[0]) ? 'h-auto! min-h-14 py-2' : ''}`} data-done-row={g.id}>
                <button type="button" data-done-open={g.id}
                        aria-label={`查看交易详情：${line.top || g.id}`}
                        onClick={() => onOpen(g.id)}
                        className="min-w-0 flex-1 cursor-pointer border-0 bg-transparent p-0 text-left">
                  <span className="block text-sm text-ink [overflow-wrap:anywhere]">{line.top}</span>
                  {line.sub && <span className="block truncate text-tiny text-ink-3">{line.sub}</span>}
                </button>
                <DescriptionEvidenceBadge evidence={g.rows[0]?.description_evidence} />
                {!isApprovedPurpose(g) && g.merge && <MergeBadge round={g.merge.round} />}
                <span className="hidden w-24 shrink-0 text-min text-ink-3 tnum sm:block">
                  {g.date}
                </span>
                <span className="hidden w-40 shrink-0 truncate text-min text-ink-3 md:block">
                  {!isApprovedPurpose(g) && decisionSummary(g, cnOf)}
                </span>
                <QueueAmount row={g.rows[0]} className="w-28 shrink-0" />
                {!isApprovedPurpose(g) && g.decision_kind !== 'rule' && g.decision_kind !== 'covered' && !g.covered_by && <Button size="sm" variant="danger" disabled={disabled}
                        onClick={() => setAsking(asking === g.id ? null : g.id)}>
                  {UNDO_DECISION_CTA}
                </Button>}
              </div>
              {isApprovedPurpose(g) && <ApprovedPurposeLine value={g.approved_purpose}/>}
              <GroupAssignmentNote evidence={g.rows[0]?.description_evidence} />
              {asking === g.id && !isApprovedPurpose(g) && g.decision_kind !== 'rule' && g.decision_kind !== 'covered' && !g.covered_by && (
                <div className="mb-2 flex flex-wrap items-center gap-2.5 rounded-input bg-warn-bg px-3.5 py-2.5 text-sm text-warn">
                  <span>{UNDO_DECISION_CONFIRM}</span>
                  <Button size="sm" variant="danger-solid" disabled={disabled}
                          onClick={() => { setAsking(null); onUndo(g.id) }}>
                    {uiText("确认撤销", "Confirm reversal")}
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => setAsking(null)}>
                    {uiText("再想想", "Cancel")}
                  </Button>
                </div>
              )}
            </div>
            )
          })}
          <Pager {...paged.pager} unit="transaction" className="pt-3" topId="rv-done" />
        </SectionBody>
      </Collapse>
    </Section>
  )
}

function classifiedPurpose(group: QueueGroup, cnOf: (account: string) => string) {
  if (group.pending_valuation || isApprovedPurpose(group)) return decisionSummary(group, cnOf)
  if (group.decision_kind === 'prepaid' && group.decision.prepaid) {
    const account = group.decision.prepaid.expense_account
    return group.actions.prepaid_accounts?.find(item => item.account === account)?.name ?? cnOf(account)
  }
  if (group.decision_kind !== 'rule' && group.decision_kind !== 'category' && !group.classified_projection) {
    return decisionSummary(group, cnOf)
  }
   
  const row = group.rows[0]
  const account = group.decision.account || group.rule_classification?.account || row?.counter_account
  if (!account) return decisionSummary(group, cnOf)
  return group.decision_account_cn || group.actions.category_accounts.find(item => item.account === account)?.name
    || (account === row?.counter_account && row.counter_cn !== '—' ? row.counter_cn : '') || cnOf(account)
}

function ClassifiedRow({ group, purpose, dirty, onOpen }: {
  group: QueueGroup; purpose: string; dirty: boolean; onOpen: (id: string) => void
}) {
  const { t } = useI18n()
  const row = group.rows[0]
  const line = payeeLines(row?.payee, row?.display_narration || row?.narration, row?.display_title)
  const adjusted = !group.classified_projection && group.decision_kind !== 'rule' && !isApprovedPurpose(group)
  const months = group.decision.prepaid?.months
  return <>
    <button type="button" data-queue-row data-queue-id={group.id} onClick={() => onOpen(group.id)}
      className="grid w-full min-w-0 cursor-pointer grid-cols-[minmax(0,1fr)_minmax(0,auto)] items-center gap-x-3 gap-y-1 rounded-input px-1 py-2.5 text-left transition-colors hover:bg-bg-neutral @min-[36rem]/auto:grid-cols-[minmax(0,1fr)_minmax(0,10rem)_minmax(0,9rem)_auto]">
      <span className="min-w-0">
        <span className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="text-sm font-bold [overflow-wrap:anywhere]">{line.top || t('无商户名', 'No merchant name')}</span>
          {line.sub && <span className="hidden min-w-0 truncate text-min text-ink-3 @min-[36rem]/auto:inline" title={line.sub}>{line.sub}</span>}
          {group.merge && <MergeBadge round={group.merge.round} />}
          <DescriptionEvidenceBadge evidence={row?.description_evidence} />
        </span>
        <span className="mt-0.5 flex flex-wrap gap-x-2 text-min text-ink-3 [overflow-wrap:anywhere]">
          <time dateTime={group.date} className="tnum">{group.date}</time>
          {row?.account_cn && <span>{row.account_cn}</span>}
        </span>
        {line.sub && <span className="block truncate text-min text-ink-3 @min-[36rem]/auto:hidden" title={line.sub}>{line.sub}</span>}
      </span>
      <span className="col-start-1 row-start-2 flex min-w-0 flex-wrap items-baseline gap-x-2 text-sm [overflow-wrap:anywhere] @min-[36rem]/auto:col-auto @min-[36rem]/auto:row-auto">
        <span data-classified-purpose>{purpose}</span>
        {months && <span className="text-min text-ink-2">{t(`分摊 ${months} 个月`, `Spread over ${months} months`)}</span>}
        {dirty ? <span className="text-min text-warn">{t('未保存', 'Unsaved')}</span>
          : adjusted && <span className="text-min text-forest">{t('已调整', 'Adjusted')}</span>}
      </span>
      <span className="col-start-2 row-start-1 min-w-0 max-w-[42vw] overflow-x-auto text-right @min-[36rem]/auto:col-auto @min-[36rem]/auto:row-auto">
        <QueueAmount row={row} />
      </span>
      <span className="justify-self-end text-min font-bold text-forest">{isApprovedPurpose(group) ? t('查看', 'View') : t('修改', 'Edit')}</span>
    </button>
    {isApprovedPurpose(group) && <ApprovedPurposeLine value={group.approved_purpose}/>}
    <GroupAssignmentNote evidence={row?.description_evidence} />
  </>
}

export function ClassifiedList({ groups, selected, renderGroup, cnOf, unsaved, onOpen, onClose }: {
  groups: QueueGroup[]
  selected: string | null
  renderGroup: (group: QueueGroup) => ReactNode
  cnOf: (account: string) => string
  unsaved: (id: string) => boolean
  onOpen: (id: string) => void
  onClose: () => void
}) {
  const { t } = useI18n()
  const [search, setSearch] = useState('')
  const [expanded, setExpanded] = useState(true)
  const active = groups.find(group => group.id === selected)
  const open = expanded || Boolean(active)
  const query = search.trim().toLocaleLowerCase()
  const amountQuery = query.replaceAll(',', '')
  const results = groups.map(group => ({ group, purpose: classifiedPurpose(group, cnOf) }))
    .filter(({ group, purpose }) => !query || (amountQuery && group.rows.some(row => row.amount?.includes(amountQuery))) || [
      group.date, purpose, decisionSummary(group, cnOf), group.rule_classification?.keyword,
      ...group.rows.flatMap(row => [row.display_title, row.payee, row.display_narration, row.narration, row.account_cn, row.amount]),
    ].some(text => text?.toLocaleLowerCase().includes(query)))
  const paged = usePaged(results, PAGE_ALL)
  const includeActive = active && !paged.rows.some(({ group }) => group.id === active.id)

  return <Section id="rv-classified" className="@container/auto min-w-0">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <button type="button" aria-expanded={open}
        onClick={() => {
          if (open && active) onClose()
          setExpanded(!open)
        }}
        className="flex items-center gap-1.5 cursor-pointer text-body font-bold text-forest">
        <CollapseChevron open={open} className="size-4" /> {t("已自动归类", "Auto-categorized")} {groups.length} {t("笔", "transactions")}
      </button>
      {open && <Input type="search" size="compact" className="w-full @min-[32rem]/auto:w-64"
        value={search} aria-label={t("搜索已自动归类交易", "Search auto-categorized transactions")} placeholder={t("搜索商户、账户、分类或金额", "Search merchant, account, category or amount")}
        onChange={event => { setSearch(event.target.value); paged.reset() }} />}
    </div>
    <Collapse open={open}>
      <SectionBody>
        {includeActive && renderGroup(active)}
        {paged.rows.map(({ group, purpose }) => group === active ? renderGroup(group)
          : <ClassifiedRow key={group.id} group={group} purpose={purpose} dirty={unsaved(group.id)} onOpen={onOpen}/>)}
        {query && results.length === 0 && <p role="status" className="text-min text-ink-3">{t("没有符合搜索条件的交易。", "No matching transactions.")}</p>}
        <Pager {...paged.pager} unit="transaction" showTotal={Boolean(query)} className="pt-3" topId="rv-classified" />
      </SectionBody>
    </Collapse>
  </Section>
}



export function CollapsedRow({ g, cnOf, onOpen }: {
  g: QueueGroup
  cnOf: (account: string) => string
  onOpen: () => void
}) {
  const { t: uiText } = useI18n()
  const r = g.rows[0]
  const line = payeeLines(r?.payee, r?.display_narration, r?.display_title)
  const approved = isApprovedPurpose(g)
  const badge = !approved && g.resolved ? decisionBadgeCn(g, cnOf) : ''
  return (
     
     
     
    <><button type="button" onClick={onOpen} data-queue-row data-queue-id={g.id}
            className={`${ROW} ${hasTransactionMoney(r) ? 'h-auto! min-h-14 py-2' : ''} transition-colors hover:bg-bg-neutral`}>
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="truncate text-sm text-ink">{line.top || uiText("（无商户名）", "(No merchant name)")}</span>
          {!isApprovedPurpose(g) && g.merge && <MergeBadge round={g.merge.round} />}
        </span>
        {line.sub && (
          <span className="block truncate text-tiny text-ink-3">{line.sub}</span>
        )}
      </span>
      <DescriptionEvidenceBadge evidence={r?.description_evidence} />
      {!approved && g.reconfirm && <Badge variant="warn">{RECONFIRM_BADGE_CN}</Badge>}
      <span className="hidden w-24 shrink-0 text-min text-ink-3 tnum sm:block">{g.date}</span>
      <span className="hidden w-32 shrink-0 truncate text-min md:block">
        {badge
          ? <Badge variant={g.pending_valuation ? 'warn' : 'ok'}>{badge}</Badge>
          : (
             
             
             
            <span className="text-ink-3">
              {g.duplicate_count > 1 ? `${g.duplicate_count} 笔合并` : (r?.account_cn || '—')}
            </span>
          )}
      </span>
      <QueueAmount row={r} className="w-28 shrink-0" />
    </button>{approved && <ApprovedPurposeLine value={g.approved_purpose}/>}<GroupAssignmentNote evidence={r?.description_evidence} /></>
  )
}
