import { CakeWait } from '../components/CakeWait'
import { useI18n } from "../i18n"
import {useReviewReferences} from '../hooks/month/useReviewReferences'
import {useReviewDraftSession} from '../hooks/month/useReviewDraftSession'
import {ReviewBalances} from '../components/review/ReviewBalances'
import { TransferBridgeAction } from '../components/review/TransferBridgeAction'
import {ClassifiedList, DoneList, CollapsedRow, ReviewNote as Note} from '../components/review/ReviewQueueRows'
import type { ReviewWriteGuard, ReviewWriteIssue } from '../lib/reviewWriteGuard'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { readContext } from '../api/readCache'
import { CorrectionNotices } from '../components/corrections/CorrectionNotices'
import { goCorrection } from '../lib/correctionUi'
import { NEEDS_REAPPLY_CN, REASON_CN } from '../api/labels'
import type { MonthDetail, QueueGroup } from '../api/types'

import { PaymentReconciliationIssues } from '../components/PaymentReconciliationIssues'

import { Banner } from '../components/layout/Banner'
import {
  Section, SectionBody, SectionHead, SECTION_GAP,
} from '../components/layout/Section'

import { ReconcileLine } from '../components/ReconcileLine'

import { Button } from '../components/ui/button'

import { focusNavigationAnchor } from '../lib/scroll'
import { useQueue } from '../hooks/useQueue'

import type { PeriodEligibility } from '../api/periodTypes'
import { SourceReviewPanel } from '../components/corrections/SourceReviewPanel'
import { queueSections, queueVisualOrder } from './reviewOrder'
import { BASE, navigate, useQueryParam } from '../router'
import { QueueDecisionCard } from '../components/transactions/DecisionEditor'

export function ReviewPage({ month, monthState, embedded, onChanged, period, onWriteGuard, onWriteIssue, navigationToken, active = true, afterDecision }: {
  month: string

  monthState?: MonthDetail['state']
  period?: PeriodEligibility | null

  embedded?: boolean

  onChanged?: () => void
  onWriteGuard?: (guard: ReviewWriteGuard | null) => void
  onWriteIssue?: (issue: ReviewWriteIssue | null) => void
  navigationToken?: number
  active?: boolean
  afterDecision?: ReactNode
}) {
  const { t: uiText } = useI18n()
  const correctionId = useQueryParam('correction'), operationId = useQueryParam('operation')
  const q = useQueue(month, { correctionId, operationId, includeClassified: !correctionId })
  const formScope = [month, correctionId ?? '', operationId ?? '', readContext()].join('|')
  const [open, setOpen] = useState<string | null>(null)
  const revealGroup = useRef<(id: string) => boolean>(() => false)
  const session = useReviewDraftSession({q,formScope,onChanged,onWriteGuard,onWriteIssue,onOpen:setOpen,onReveal:id=>revealGroup.current(id)})
  const {entries:monthDrafts,formGroup,busy,queueReloadPending,reloadQueue,registerSourceGuard,registerBalanceGuard,undoGroup,currentError,publishWriteIssue} = session
  const requestedGroup = useQueryParam('group')
  const {accounts,vocab,accountsErr,accountsLoading,reloadAccounts,mstate,currentPeriod} = useReviewReferences(month,monthState,period)

  const queueCardElements = useRef(new Map<string, HTMLElement>())
  const nextFocusId = useRef<string | null>(null)
  const [viewRequest, setViewRequest] = useState(0)
  const visibleOrderByAnchor = useRef(new Map<string, string[]>())
  const [navigationNotice, setNavigationNotice] = useState<string | null>(null)
  useEffect(() => { setOpen(requestedGroup) }, [requestedGroup])
  const requestedReviewFocus = useRef<string | null>(null)
  const missingEntry = uiText('找不到这笔记录。', 'Entry not found.')
  const viewGroup = (id: string): boolean => {
    if (!q.doc?.groups.some((group) => group.id === id)) {
      nextFocusId.current = null
      setNavigationNotice(missingEntry)
      return false
    }
    setNavigationNotice(null)
    nextFocusId.current = id
    setOpen(id)
    setViewRequest((request) => request + 1)
    return true
  }
  revealGroup.current = viewGroup
  useEffect(() => {
    if (!requestedGroup || location.hash !== '#rv-head') {
      requestedReviewFocus.current = null
      return
    }
    if (!active) return
    const request = [navigationToken ?? 0, requestedGroup].join('|')
    if (requestedReviewFocus.current === request || !q.doc?.groups.some(group => group.id === requestedGroup)) return
    requestedReviewFocus.current = request
    viewGroup(requestedGroup)
  }, [requestedGroup, q.doc, location.hash, navigationToken, active])
  useLayoutEffect(() => {
    const id = nextFocusId.current
    if (!id || id !== open) return
    const element = queueCardElements.current.get(id)
    if (!element) return
    nextFocusId.current = null
    focusNavigationAnchor(element.querySelector<HTMLElement>('[data-review-heading]') ?? element)
  }, [open, viewRequest])

  const queueWait = uiText(`正在读取 ${month} 的待确认记录…`, `Loading entries for ${month}…`)
  const removedDraft = (id: string, accepted: boolean) => (
    <Banner key={id} tone="warn" data-local-orphan={id} tabIndex={-1}>
      {accepted
        ? uiText('记录已移除，请核对已保存的修改。', 'Entry removed. Check your saved changes.')
        : uiText('记录已移除，草稿已保留，无法提交。', 'Entry removed. Your draft is still here but can’t be submitted.')}
    </Banner>
  )
  if (!q.doc) return q.err ? (
    <div className="flex flex-col items-start gap-2">
      <Banner tone="bad">{q.err}</Banner>
      <Button size="sm" variant="outline" disabled={queueReloadPending}
              onClick={() => { void reloadQueue() }}>{uiText("重试读取", "Retry")}</Button>
      {q.readState === 'loading' && <CakeWait compact label={queueWait} />}
      {q.saveErr && <Banner tone={q.save === 'conflict' ? 'warn' : 'bad'}>{q.saveErr}</Banner>}
    </div>
  ) : <CakeWait label={queueWait} />

  const doc = q.staging ? { ...q.doc, groups: q.doc.groups.filter(group => q.stagedDecisions && Object.hasOwn(q.stagedDecisions, group.id)) } : q.doc
  const manualDeleted = () => { void reloadQueue(); onChanged?.() }
  const balanceReview = (!q.staging || q.stagedBalances) && (
    <ReviewBalances key={formScope} month={month} doc={doc} period={currentPeriod}
      onWriteGuard={registerBalanceGuard} onWriteIssue={publishWriteIssue}
      readBlocked={Boolean(q.err)} pendingSave={busy || q.refreshRequired} reading={queueReloadPending || q.readState !== 'ready'}
      staging={q.draftMode} stagedValues={q.stagedBalances} onSave={session.saveBalances}
      allowStatementWrites={!q.draftMode && Boolean(mstate) && mstate !== 'closed'}
      reloadAfterStatement={async () => {
        const current = await reloadQueue()
        if (current) onChanged?.()
        return current
      }} />
  )
  if (!doc.exists) {
    return (
      <div className={SECTION_GAP}>
        <PaymentReconciliationIssues report={doc.payment_reconciliation} month={month}
          onViewGroup={(id) => {
            return viewGroup(id)
          }} />
        {[...monthDrafts.entries()].filter(([, entry]) => entry.dirty).map(([id, entry]) => (
          removedDraft(id, entry.acceptedEpoch === entry.epoch)
        ))}
        {requestedGroup && <Banner tone="warn">{missingEntry}</Banner>}
        <Note>
          {mstate === 'closed'
            ? uiText(`${month} 已结账`, `${month} is closed`)
            : uiText(`${month} 暂无待确认记录`, `No entries to review for ${month}`)}
        </Note>
        {doc.balances?.n26_statement && balanceReview}
        {afterDecision}
        {!q.draftMode && <SourceReviewPanel onDeleted={manualDeleted} onWriteGuard={registerSourceGuard} onWriteIssue={publishWriteIssue} month={month} disabled={Boolean(q.err)}/>}
      </div>
    )
  }

  const names = new Map(accounts.flatMap(group => group.rows.map(row => [row.account, row.cn_l2] as const)))
  const cnOf = (account: string) => names.get(account) ?? account

  const visualGroups = queueVisualOrder(doc.groups)
  const pending = visualGroups.filter((g) => !g.resolved)
  const requestedGroupMissing = Boolean(requestedGroup
    && !doc.groups.some((group) => group.id === requestedGroup))
  const vanishedAnchor = Boolean(open) && !doc.groups.some((group) => group.id === open)
    && visibleOrderByAnchor.current.has(open!)
  const requestedSelectionMissing = requestedGroupMissing && (!open || open === requestedGroup)
  const selectedGroup = requestedSelectionMissing
    ? null : (open ?? (!requestedGroup ? pending[0]?.id ?? null : null))
  const unresolved = doc.counts.unresolved

  const otherDrafts = [...monthDrafts].filter(([id, entry]) =>
    id !== selectedGroup && entry.dirty && entry.acceptedEpoch !== entry.epoch).length
  const progress = (editing = false) => {
    if (q.draftMode) return uiText("更正草稿", "Correction draft")
    const unsaved = otherDrafts + Number(editing)
    return [
      month,
      unresolved || (!editing && (!embedded || doc.groups.length || !afterDecision)) ? uiText(`${unresolved} 笔待确认`, `${unresolved} pending review`) : '',
      unsaved ? uiText(`${unsaved} 项未保存`, `${unsaved} unsaved`) : '',
    ].filter(Boolean).join(' ')
  }
  const currentGroup = visualGroups.find(group => group.id === selectedGroup)

  const inlineId = currentGroup?.source_classified && currentGroup.resolved && selectedGroup !== requestedGroup
    ? currentGroup.id : null

  const classified = doc.groups.filter(group => group.source_classified && group.resolved &&
    (group.id !== selectedGroup || group.id === inlineId)).sort((a, b) => a.date.localeCompare(b.date))
  const reviewGroups = doc.groups.filter(group => group.id !== selectedGroup &&
    (!group.source_classified || !group.resolved) &&
    (unresolved > 0 || !group.resolved || monthDrafts.get(group.id)?.dirty))
  const balancesNeedConfirmation = doc.manual_rows.filter(row => row.verification?.status === 'needs_confirmation' || row.verification?.status === 'interim_unconfirmed').length
  const suppliedBalancesConfirmed = doc.manual_rows.some(row => row.verification?.status === 'period_end_confirmed') && doc.manual_rows.every(row => row.verification?.status === 'period_end_confirmed' || row.verification?.status === 'missing')

  const done = visualGroups.filter((g) => g.resolved && !g.source_classified && g.id !== selectedGroup)

  if (open && visualGroups.some((group) => group.id === open)) {
    visibleOrderByAnchor.current.set(open, visualGroups.map((group) => group.id))
  }
  const canNavigateNext = !q.err && !queueReloadPending && !busy && !q.refreshRequired && q.save !== 'error'
    && q.save !== 'conflict' && !!q.currentDoc()
  const findNextGroup = (currentId: string) => {
    const latest = q.currentDoc()
    if (!latest) return null
    const ordered = queueVisualOrder(latest.groups)
    const currentIndex = ordered.findIndex((group) => group.id === currentId)
    if (currentIndex >= 0) {
      const candidates = [...ordered.slice(currentIndex + 1), ...ordered.slice(0, currentIndex)]
      const next = candidates.find((group) => !group.resolved)
      return next ? { group: next, wrapped: ordered.indexOf(next) < currentIndex } : null
    }
    const previousOrder = visibleOrderByAnchor.current.get(currentId)
    if (previousOrder?.includes(currentId)) {
      const oldIndex = previousOrder.indexOf(currentId)
      const idsAfter = [...previousOrder.slice(oldIndex + 1), ...previousOrder.slice(0, oldIndex)]
      for (let i = 0; i < idsAfter.length; i++) {
        const candidate = ordered.find((group) => group.id === idsAfter[i])
        if (candidate && !candidate.resolved) {
          return { group: candidate, wrapped: i >= previousOrder.length - oldIndex - 1 }
        }
      }
      const newPending = ordered.find((group) => group.id !== currentId && !group.resolved)
      return newPending ? { group: newPending, wrapped: false } : null
    }
    const next = ordered.find((group) => group.id !== currentId && !group.resolved)
    return next ? { group: next, wrapped: false } : null
  }
  const nextActionLabel = (currentId: string) => {
    if (!canNavigateNext) return queueReloadPending || busy
      ? uiText('刷新中…', 'Refreshing…') : uiText('请先核对最新记录', 'Review the latest entries first')
    if (findNextGroup(currentId)) return uiText('下一条待确认', 'Next entry')
    return q.currentDoc()?.counts.unresolved === 0
      ? null : uiText('暂无下一笔', 'No next entry')
  }
  const navigateNext = (currentId: string) => {
    if (!canNavigateNext) return
    const result = findNextGroup(currentId)
    const next = result?.group
    if (!next) {
      const latest = q.currentDoc()
      setNavigationNotice(latest?.counts.unresolved === 0
        ? uiText('已全部确认', 'All confirmed') : uiText('暂无下一笔', 'No next entry'))
      return
    }
    setNavigationNotice(result.wrapped
      ? uiText('已回到首笔待确认交易。', 'Back to the first pending entry.') : null)
    nextFocusId.current = next.id
    setOpen(next.id)
  }
  const renderGroup = (g: QueueGroup) => g.id === selectedGroup
    ? <div key={`${formScope}:${g.id}`}>
      <QueueDecisionCard g={formGroup(g)} month={month} correctionMode={q.draftMode || mstate === 'closed'}
        entry={monthDrafts.get(g.id)!} queueRev={doc.rev}
        onEdit={() => session.editingGroup(g.id)}
        onViewGroup={viewGroup}
        groupExists={(id) => doc.groups.some((item) => item.id === id)}
        cnOf={cnOf}
        vocab={vocab}
        reloadAccounts={reloadAccounts}
        onReloadQueue={reloadQueue}
        saveField={q.saveField}
        saveErr={currentError(g.id)}
        saveTone={q.save === 'conflict' ? 'warn' : 'bad'}
        readError={q.err}
        pendingSave={busy || q.refreshRequired}
        active={active}
        nextDisabled={inlineId === g.id ? busy : !canNavigateNext || !findNextGroup(g.id)}
        nextLabel={inlineId === g.id ? uiText('收起本笔', 'Close transaction') : nextActionLabel(g.id)}
        progress={inlineId === g.id ? undefined : progress}
        onNext={() => inlineId === g.id ? setOpen(null) : navigateNext(g.id)}
        cardRef={(element) => {
          if (element) queueCardElements.current.set(g.id, element)
          else queueCardElements.current.delete(g.id)
        }}
        onUndo={() => undoGroup(g.id)}
        onDecide={(d) => session.decideGroup(g.id,d)} />
      {active && !g.resolved && !g.covered_by && !g.identity_recheck && !g.approved_purpose && !q.draftMode
        && mstate !== 'closed' && g.actions.allowed.includes('asset_transfer') && (
          <TransferBridgeAction month={month} entryId={g.id} disabled={session.bridgeBlocked}
            onSave={session.saveBridge} saveError={q.saveErr ?? q.err} registerGuard={session.registerBridgeGuard} />
        )}
    </div>
    : <CollapsedRow key={g.id} g={g} cnOf={cnOf} onOpen={() => viewGroup(g.id)} />

  const rec = doc.reconcile?.prior_queue ? doc.reconcile : null
  const balanceNotice = !q.draftMode && currentPeriod?.phase !== 'in_progress' &&
    (balancesNeedConfirmation ? uiText(`${balancesNeedConfirmation} 个期末余额待确认`, `Closing balances to review (${balancesNeedConfirmation})`) : doc.counts.pending_balances
      ? uiText(`${doc.counts.pending_balances} 项未提供余额`, `Missing balances (${doc.counts.pending_balances})`) : suppliedBalancesConfirmed ? uiText('已提供余额均已确认', 'All supplied balances confirmed') : null)
  const savedNotice = q.save === 'saved' && (
    q.draftMode ? !q.draftSaved && uiText('已保存到更正草稿', 'Correction draft saved')
      : session.refundSaveStatus === 'readback' ? uiText('退款关联结果待核对', 'Check the refund link')
      : session.refundSaveStatus === 'unresolved' ? uiText('退款关联仍待确认', 'Confirm the refund link')
      : session.identityStillNeedsReview ? uiText('用途仍待确认', 'Confirm the purpose')
      : q.echo?.rule ? (q.echo.ruleEffects ? uiText(`规则已保存，本月分类 ${q.echo.ruleEffects.length} 笔`, `Rule saved. Entries classified this month (${q.echo.ruleEffects.length})`) : uiText('规则已保存', 'Rule saved'))
      : session.refundSaveStatus ? uiText('已保存', 'Saved') : null
  )
  const saveNotice = q.save === 'refreshing' ? uiText('已保存，正在刷新受影响交易', 'Saved. Refreshing affected entries…')
    : q.refreshRequired && q.save === 'refresh_error'
      ? (q.echo?.rule ? uiText('规则已保存，当前列表未刷新', 'Rule saved. Refresh the list.') : uiText('确认已保存，当前列表未刷新', 'Confirmed. Refresh the list.'))
      : savedNotice
  const pendingValuation = !q.draftMode && doc.counts.pending_valuation
  const pendingOverrides = !q.draftMode && doc.overrides_pending.count
  const showReadback = q.readState === 'loading'
  const showSaveError = Boolean(q.saveErr && !session.hasSubmission &&
    (q.save !== 'conflict' || (!q.err && q.readState === 'ready')))
  const showUndo = Boolean(q.echo && (q.echo.cleared.length > 0 || q.echo.needsReapply))
  const showNotices = Boolean(pendingValuation || balanceNotice || pendingOverrides || saveNotice)
  const showNoticeSection = showNotices || rec || accountsErr || q.err || showSaveError || showUndo

  return (
    <div className={`review-page ${SECTION_GAP}`}>
      <Section id="rv-head">
        {showReadback && <span className="sr-only" role="status">{queueWait}</span>}
        {currentGroup && !inlineId ? renderGroup(currentGroup) : <h1 data-review-pending-count tabIndex={-1} className="m-0 text-body font-bold">
          {progress(Boolean(inlineId && monthDrafts.get(inlineId)?.dirty))}
        </h1>}
      </Section>
      {afterDecision}
      <CorrectionNotices notices={doc.correction_notices}/>
      {q.draftSaved && <Banner tone="warn">{uiText("草稿已保存，账本尚未更新。", "Draft saved. The ledger is unchanged.")}<Button variant="outline" size="sm" className="ml-2" onClick={() => goCorrection(q.draftSaved!)}>{uiText("继续更正", "Continue correction")}</Button></Banner>}
      <PaymentReconciliationIssues report={doc.payment_reconciliation} month={month}
          onViewGroup={(id) => {
            return viewGroup(id)
          }} />
      {requestedSelectionMissing && (
        <Banner tone="warn">{missingEntry}</Banner>
      )}
      {!q.draftMode && <SourceReviewPanel onDeleted={manualDeleted} onWriteGuard={registerSourceGuard} onWriteIssue={publishWriteIssue} month={month} disabled={busy || Boolean(q.err)}/>}
      {showNoticeSection && <Section className="space-y-3">
        {showNotices && <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-min text-ink-3">
          {pendingValuation ? <span>{pendingValuation} {uiText("笔交易待计价", "transactions awaiting valuation")}</span> : null}
          {balanceNotice && <span>{balanceNotice}</span>}
          {pendingOverrides ? <span>{pendingOverrides} {uiText("项修改待入账", "changes pending posting")}</span> : null}
          {saveNotice && <span role="status">{saveNotice}</span>}
        </div>}
        <ReconcileLine kept={rec?.summary.kept} invalidated={rec?.summary.invalidated}
                       new={rec?.summary.new} retired={rec?.summary.retired}
                       byReason={rec?.by_reason} items={rec?.invalidated} />

        {accountsErr && (
          <SectionBody>
            <div className="flex flex-wrap items-center gap-2">
              <Banner tone="bad">{accountsErr}</Banner>
              <Button size="sm" variant="outline" disabled={accountsLoading}
                      onClick={() => { void reloadAccounts() }}>
                {accountsLoading ? uiText("重试中…", "Retrying…") : uiText("重试", "Retry")}
              </Button>
            </div>
          </SectionBody>
        )}
        {q.err && (
          <SectionBody>
            <div className="flex flex-wrap items-center gap-2">
              <Banner tone="bad">{uiText("当前显示上次的记录。", "Showing previous entries. ")}{q.err}</Banner>
              <Button size="sm" variant="outline" disabled={queueReloadPending}
                      onClick={() => { void reloadQueue() }}>{uiText("重试读取", "Retry")}</Button>
            </div>
          </SectionBody>
        )}
        {showSaveError && (
          <SectionBody>
            <Banner tone={q.save === 'conflict' ? 'warn' : 'bad'}>
              {q.save === 'conflict' && q.saveErr === '确认队列已更新，请读取最新决定后重新保存'
                ? uiText("记录已更新，请核对后再保存。", "Review the updated entries before saving.")
                : q.saveErr}
            </Banner>
          </SectionBody>
        )}

        {showUndo && q.echo && (
          <SectionBody>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-input bg-warn-bg px-3.5 py-2.5 text-sm text-warn">
              {q.echo.cleared.length > 0 && (
                <span>
                  {uiText("已撤销", "Reopened")} {q.echo.cleared.length} {uiText("笔确认。", "entries for review.")}
                </span>
              )}
              {q.echo.needsReapply && <span>{uiText(NEEDS_REAPPLY_CN, 'Repost to apply changes.')}</span>}
              <Button type="button" size="sm" variant="outline" className="ml-auto" onClick={q.dismissEcho}>{uiText("知道了", "Got it")}</Button>
            </div>
          </SectionBody>
        )}
      </Section>}

      {queueSections(reviewGroups).map((direction) => (
        <Section key={direction.key} id={`rv-direction-${direction.key}`}>
          <SectionHead title={uiText(direction.title, direction.english)} />
          {direction.sections.map(({ reason: r, groups }) => (
          <section key={r} id={`rv-${direction.key}-${r}`} className="mt-4" data-review-direction={direction.key}>
            <h3 className="m-0 text-sm font-bold text-ink">{uiText(REASON_CN[r] ?? "待核对",
              r === 'uncategorized' ? 'Uncategorized' : r === 'durable-confirm' ? 'Possible fixed assets' : 'Needs review')}
            </h3>
            <SectionBody>
              {groups.map(renderGroup)}
            </SectionBody>
          </section>
          ))}
        </Section>
      ))}

      {[...monthDrafts.entries()].filter(([id, entry]) => entry.dirty
        && !doc.groups.some((group) => group.id === id)).map(([id, entry]) => (
        removedDraft(id, entry.acceptedEpoch === entry.epoch)
      ))}
      {vanishedAnchor && (
        <Section id="rv-missing-anchor">
          <SectionBody>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-ink-3">{uiText("这笔记录已移除。", "Entry removed.")}</span>
              <Button disabled={!canNavigateNext || !findNextGroup(open!)}
                      onClick={() => navigateNext(open!)}>
                {nextActionLabel(open!)}
              </Button>
            </div>
          </SectionBody>
        </Section>
      )}

      {navigationNotice && <p role="status" aria-live="polite" className="m-0 text-min text-ink-3">
        {navigationNotice}
      </p>}

      {unresolved === 0 && !q.draftMode && mstate === 'closed' && (
        <p className="m-0 text-min text-ink-3">{uiText("本月已结账，修改不会更新已出报表。", "This month is closed. Issued reports stay unchanged.")}</p>
      )}

      {classified.length > 0 && <ClassifiedList key={`classified:${formScope}`} groups={classified}
        selected={inlineId} renderGroup={renderGroup} cnOf={cnOf} onOpen={viewGroup}
        unsaved={id => Boolean(monthDrafts.get(id)?.dirty)} onClose={() => setOpen(null)} />}

      {done.length > 0 && (
        <DoneList done={done} cnOf={cnOf} onOpen={viewGroup} disabled={busy || q.refreshRequired || Boolean(q.err) || queueReloadPending}
                  onUndo={undoGroup} />
      )}

      {balanceReview}

      {!embedded && !q.draftMode && (
        <Section id="rv-next">
          <SectionBody>
            <div>

              {mstate === 'closed' ? (
                <Button onClick={() => navigate(`${BASE}/statements`)}>
                  {uiText("查看本月报表", "View monthly reports")}
                </Button>
              ) : (
                <Button variant={unresolved ? 'secondary' : 'default'}
                        onClick={() => navigate(`${BASE}/month/${month}`)}>
                  {unresolved ? uiText("返回月结", "Back to month-end close") : uiText("去入账", "Go to posting")}
                </Button>
              )}
            </div>
          </SectionBody>
        </Section>
      )}
    </div>
  )
}
