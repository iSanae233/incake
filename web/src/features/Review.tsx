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

/** 审核队列页 —— 规则引擎跑完后，把拿不准的分录交给用户确认。
 *
 * 结构：一次只展开一条，四段——证据行 / 系统为什么拿不准 / 你的决定 / 后果。
 * 答完即塌陷成一行流水，视觉上就是「它已经是一笔正常交易了」。
 * 决策先保存在卡片草稿中，用户可取消或显式保存确认。
 *
 * ── 两种节奏不强融 ──────────────────────────────────────────
 * 这是**动作页**（ARCHITECTURE.md §8.5 原则五）：一次问一条、显式确认、
 * 宁可拒绝也不猜。视觉与组件取自收支页那套体系（token/shadcn），但节奏
 * 不套阅读页的密度优先——一次只展开一条待决项，这一点历次重排原样保留，
 * 换的只是外壳。
 *
 * ── 串行写入与回读 / 409 冲突 ────────────────────────────────
 * 逻辑由 hooks/useQueue.ts 管理：冲突时该 hook 会
 * `reload()` 整份文档，本页只需要把 `q.saveErr` 显眼地摆出来——冲突之后
 * 页面下方立刻就是重新取回的最新全文，不存在「静默覆盖」。
 *
 * ── 去卡片化与确认页范式（设计语言 v3 · S2d）──────────────────
 * 本页原先是一摞圆角卡片，而待决那一条更是**灰底套白**的反转结构：一张
 * 灰卡片里再摆一块白色的证据面板。换成共享的 `Section`（白底全宽、无边框
 * 无阴影无圆角，区块之间只靠留白分开），待决条目按 Wise 的确认页范式重排：
 *
 *   信息胶囊（这一笔的来历） → 金额行组（证据，行间零分隔线）
 *   → 一条 hairline → 信息行（为什么问你） → 可改项（浅胶囊 / 选择器）
 *   → 主按钮紧随内容左对齐（不推到某个卡底）→ 后果小注收尾
 *
 * 已确认的那些塌陷成统一行高的流水行，与收支页同一范式。
 */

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
  const viewGroup = (id: string): boolean => {
    if (!q.doc?.groups.some((group) => group.id === id)) {
      nextFocusId.current = null
      setNavigationNotice(`找不到原确认条目「${id}」。没有自动打开其他条目。`)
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

  const queueWait = uiText(`正在读取 ${month} 的确认队列…`, `Loading ${month} review queue…`)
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
      readBlocked={Boolean(q.err)} pendingSave={busy || q.refreshRequired || queueReloadPending || q.readState !== 'ready'}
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
          <Banner key={id} tone="warn" data-local-orphan={id} tabIndex={-1}>{uiText("条目「", "Item “")}{id}{uiText("」已移除，", "” was removed. ")}{entry.acceptedEpoch === entry.epoch ? uiText("已接受的决定待核对", "Review the saved decision") : uiText("未提交草稿仍保留", "Unsaved draft retained")}{uiText("，不能继续提交。", ". Submission unavailable.")}</Banner>
        ))}
        {requestedGroup && <Banner tone="warn">{uiText("找不到原确认条目「", "Could not find the original item “")}{requestedGroup}」。</Banner>}
        <Note>
          {mstate === 'closed'
            ? `${month} 已结账，没有需要确认的条目。`
            : `${month} 还没有审核队列。`}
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
      unresolved || !editing ? uiText(`${unresolved} 笔待确认`, `${unresolved} pending review`) : '',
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
      ? '正在读取最新队列…' : '请先核对最新队列'
    if (findNextGroup(currentId)) return '下一条待确认'
    return q.currentDoc()?.counts.unresolved === 0
      ? null : '暂时没有可继续的条目'
  }
  const navigateNext = (currentId: string) => {
    if (!canNavigateNext) return
    const result = findNextGroup(currentId)
    const next = result?.group
    if (!next) {
      const latest = q.currentDoc()
      setNavigationNotice(latest?.counts.unresolved === 0
        ? '已全部确认' : '当前没有可继续的条目。')
      return
    }
    setNavigationNotice(result.wrapped
      ? '已到末尾，回到前面遗漏的待确认交易。' : null)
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
    (balancesNeedConfirmation ? `${balancesNeedConfirmation} 个期末余额待确认` : doc.counts.pending_balances
      ? `${doc.counts.pending_balances} 项未提供余额` : suppliedBalancesConfirmed ? '已提供余额均已确认' : null)
  const savedNotice = q.save === 'saved' && (
    q.draftMode ? '已保存到更正草稿'
      : session.refundSaveStatus === 'readback' ? '退款关联结果待核对'
      : session.refundSaveStatus === 'unresolved' ? '退款关联仍待确认'
      : session.identityStillNeedsReview ? '用途仍待确认'
      : q.echo?.rule ? (q.echo.ruleEffects ? `规则已保存，本月有${q.echo.ruleEffects.length}笔按规则分类` : '规则已保存')
      : session.refundSaveStatus ? '已保存' : null
  )
  const saveNotice = q.save === 'refreshing' ? '已保存，正在刷新受影响交易'
    : q.refreshRequired && q.save === 'refresh_error'
      ? (q.echo?.rule ? '规则已保存，当前列表未刷新' : '确认已保存，当前列表未刷新')
      : savedNotice
  const pendingValuation = !q.draftMode && doc.counts.pending_valuation
  const pendingOverrides = !q.draftMode && doc.overrides_pending.count
  const showReadback = q.readState === 'loading'
  const showSaveError = Boolean(q.saveErr && !session.hasSubmission &&
    (q.save !== 'conflict' || (!q.err && q.readState === 'ready')))
  const showUndo = Boolean(q.echo && (q.echo.cleared.length > 0 || q.echo.needsReapply))
  const showNotices = Boolean(pendingValuation || balanceNotice || pendingOverrides || saveNotice)
  const showNoticeSection = showNotices || rec || showReadback || accountsErr || q.err || showSaveError || showUndo

  return (
    <div className={`review-page ${SECTION_GAP}`}>
      <Section id="rv-head">
        {currentGroup && !inlineId ? renderGroup(currentGroup) : <h1 data-review-pending-count tabIndex={-1} className="m-0 text-body font-bold">
          {progress(Boolean(inlineId && monthDrafts.get(inlineId)?.dirty))}
        </h1>}
      </Section>
      {afterDecision}
      <CorrectionNotices notices={doc.correction_notices}/>
      {q.draftSaved && <Banner tone="warn">{uiText("草稿已保存，账本尚未更新。", "Draft saved. The ledger is unchanged.")}<Button variant="outline" size="sm" className="ml-2" onClick={() => goCorrection(q.draftSaved!)}>{uiText("继续处理更正", "Continue correction")}</Button></Banner>}
      <PaymentReconciliationIssues report={doc.payment_reconciliation} month={month}
          onViewGroup={(id) => {
            return viewGroup(id)
          }} />
      {requestedSelectionMissing && (
        <Banner tone="warn">{uiText("找不到原确认条目「", "Could not find the original item “")}{requestedGroup}{uiText("」。没有自动打开其他条目。", "”. No other item was opened.")}</Banner>
      )}
      {!q.draftMode && <SourceReviewPanel onDeleted={manualDeleted} onWriteGuard={registerSourceGuard} onWriteIssue={publishWriteIssue} month={month} disabled={busy || Boolean(q.err)}/>}
      {showNoticeSection && <Section className="space-y-3">
        {showNotices && <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-min text-ink-3">
          {pendingValuation ? <span>{pendingValuation} {uiText("笔交易待计价", "transactions awaiting valuation")}</span> : null}
          {balanceNotice && <span>{balanceNotice}</span>}
          {pendingOverrides ? <span>{pendingOverrides} {uiText("条改判待入账生效", "revised decisions pending posting")}</span> : null}
          {saveNotice && <span role="status">{saveNotice}</span>}
        </div>}
        <ReconcileLine kept={rec?.summary.kept} invalidated={rec?.summary.invalidated}
                       new={rec?.summary.new} retired={rec?.summary.retired}
                       byReason={rec?.by_reason} items={rec?.invalidated} />
        {showReadback && <CakeWait compact label={queueWait} />}
        {accountsErr && (
          <SectionBody>
            <div className="flex flex-wrap items-center gap-2">
              <Banner tone="bad">{uiText("账户类别列表没取到：", "Could not load account categories: ")}{accountsErr}</Banner>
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
              <Banner tone="bad">{uiText("队列最新状态没取到，当前只显示上次读取内容：", "Showing the last available queue: ")}{q.err}</Banner>
              <Button size="sm" variant="outline" disabled={queueReloadPending}
                      onClick={() => { void reloadQueue() }}>{uiText("重试读取", "Retry")}</Button>
            </div>
          </SectionBody>
        )}
        {showSaveError && (
          <SectionBody>
            <Banner tone={q.save === 'conflict' ? 'warn' : 'bad'}>
              {q.save === 'conflict' && q.saveErr === '确认队列已更新，请读取最新决定后重新保存'
                ? uiText("队列已更新，请核对后再保存。", "The review queue changed. Check the latest entries before saving.")
                : q.saveErr}
            </Banner>
          </SectionBody>
        )}
        {
}
        {showUndo && q.echo && (
          <SectionBody>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-input bg-warn-bg px-3.5 py-2.5 text-sm text-warn">
              {q.echo.cleared.length > 0 && (
                <span>
                  {uiText("已撤销", "Reopened")} {q.echo.cleared.length} {uiText("笔的确认，它们回到「待确认」。", "transactions for review.")}
                </span>
              )}
              {q.echo.needsReapply && <span>{NEEDS_REAPPLY_CN}</span>}
              <Button type="button" size="sm" variant="outline" className="ml-auto" onClick={q.dismissEcho}>{uiText("知道了", "Got it")}</Button>
            </div>
          </SectionBody>
        )}
      </Section>}

      {
}
      {queueSections(reviewGroups).map((direction) => (
        <Section key={direction.key} id={`rv-direction-${direction.key}`}>
          <SectionHead title={direction.title} />
          {direction.sections.map(({ reason: r, groups }) => (
          <section key={r} id={`rv-${direction.key}-${r}`} className="mt-4" data-review-direction={direction.key}>
            <h3 className="m-0 text-sm font-bold text-ink">{REASON_CN[r as keyof typeof REASON_CN] ?? uiText("需要核对", "Needs review")}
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
        <Banner key={id} tone="warn" data-local-orphan={id} tabIndex={-1}>{uiText("条目「", "Item “")}{id}{uiText("」已移除，", "” was removed. ")}{entry.acceptedEpoch === entry.epoch ? uiText("已接受的决定待核对", "Review the saved decision") : uiText("未提交草稿仍保留", "Unsaved draft retained")}{uiText("，不能继续提交。", ". Submission unavailable.")}</Banner>
      ))}
      {vanishedAnchor && (
        <Section id="rv-missing-anchor">
          <SectionBody>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-ink-3">{uiText("当前条目已从最新队列移除。", "This item was removed from the latest queue.")}</span>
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
        <p className="m-0 text-min text-ink-3">{uiText("本月已结账；改动不影响已出报表。", "This month is closed. Changes do not affect issued reports.")}</p>
      )}

      {classified.length > 0 && <ClassifiedList key={`classified:${formScope}`} groups={classified}
        selected={inlineId} renderGroup={renderGroup} cnOf={cnOf} onOpen={viewGroup}
        unsaved={id => Boolean(monthDrafts.get(id)?.dirty)} onClose={() => setOpen(null)} />}

      {done.length > 0 && (
        <DoneList done={done} cnOf={cnOf} onOpen={viewGroup} disabled={busy || q.refreshRequired || Boolean(q.err) || queueReloadPending}
                  onUndo={undoGroup} />
      )}

      {balanceReview}

      { }
      {!embedded && !q.draftMode && (
        <Section id="rv-next">
          <SectionHead title={mstate === 'closed' ? uiText("回看完了？", "Finished reviewing?") : uiText("下一步", "Next")} />
          <SectionBody>
            <p className="m-0 text-sm text-ink-3">
              {mstate === 'closed'
                ? uiText("本月流程已全部走完。", "All monthly steps are complete.")
                : unresolved
                   
                   
                  ? `还有 ${unresolved} 笔待确认。`
                  : uiText("已全部确认", "All confirmed")}
            </p>
            <div className="mt-3.5">
              {
}
              {mstate === 'closed' ? (
                <Button onClick={() => navigate(`${BASE}/statements`)}>
                  {uiText("查看本月报表", "View monthly reports")}
                </Button>
              ) : (
                <Button variant={unresolved ? 'secondary' : 'default'}
                        onClick={() => navigate(`${BASE}/month/${month}`)}>
                  {unresolved ? uiText("回流程页", "Back to month-end close") : uiText("去入账", "Go to posting")}
                </Button>
              )}
            </div>
          </SectionBody>
        </Section>
      )}
    </div>
  )
}
