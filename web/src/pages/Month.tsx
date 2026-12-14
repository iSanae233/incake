import { monthStepLabel, monthStatusLabel, monthActionLabel } from '../lib/workflowLanguage'


import { useI18n } from "../i18n"
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { readContext, subscribeReads } from '../api/readCache'
import { monthApi, monthReviewIssuesPath } from '../api/months'
import { useRead } from '../api/useRead'
import { BASE, useQueryParam } from '../router'
import { issuedReportHref, type MonthIndexRead } from '../lib/monthNavigation'
import { useMonthData, monthlyRun, postingRecovery } from '../hooks/month/useMonthData'
import { useMonthNavigation } from '../hooks/month/useMonthNavigation'
import { monthViewForAction, useMonthRun } from '../hooks/month/useMonthRun'
import { correctionTimestamp } from '../lib/correctionPresentation'
import { STAGE_CN, STATE_CN } from '../api/labels'
import { monthStepHref, Pipeline } from '../components/Pipeline'
import { MonthScrollFrame } from '../components/MonthScrollFrame'
import { MonthHistory } from '../components/MonthHistory'
import { MonthReviewTargets, MonthWorkflowIssues, visibleWorkflowBlockers } from '../components/MonthWorkflowIssues'
import { MonthReviewIssues } from '../components/MonthReviewIssues'
import { SourceResults, SourceSelection } from '../components/SourceSelection'
import { CakeWait } from '../components/CakeWait'
import { RunLog } from '../components/RunLog'
import { UploadPage } from '../features/Upload'
import type { UploadRecoveries } from '../components/upload/uploadModel'
import { ReviewPage } from '../features/Review'
import { Banner } from '../components/layout/Banner'
import { AccountReconciliation } from '../components/AccountReconciliation'
import { CorrectionNotices } from '../components/corrections/CorrectionNotices'
import { Section, SectionHead, SECTION_GAP } from '../components/layout/Section'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter
} from '../components/ui/dialog'

export function MonthPage(props: { month: string; months?: MonthIndexRead }) {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <MonthWorkflowPage key={`${ledger}:${props.month}`} {...props} />
}

function MonthWorkflowPage({ month, months }: Parameters<typeof MonthPage>[0]) {
  const { t: uiText } = useI18n()
  const data = useMonthData(month)
  const navigation = useMonthNavigation(month, data.workflow)
  const task = useMonthRun(month, data, navigation)
  const [recoveries, setRecoveries] = useState<UploadRecoveries>(() => new Map())
  const { status: st, workflow, error, directory, directoryError, reload, readSources } = data
  const { view, visited, navToken, sourceId, reviewIssue, returnToReview, go, locateReview, registerReview, registerFacts, publishReview } = navigation
  const requestedIssues = useQueryParam('issues')
  const monthHistory = months && <MonthHistory selected={month} read={months} onPick={go} />
  const issued = workflow?.financial.has_issued === true
  const recovery = postingRecovery(workflow)
  const reviewTask = !issued && view === 2
  const closeTask = !issued && view === 3
  const showMonthReview = !issued && (view === 3 || visited.has(3))
  const issuesRead = useRead(workflow && !recovery && showMonthReview ? monthReviewIssuesPath(month) : null, () => monthApi.reviewIssues(month))
  const monthIssues = issuesRead.data?.month === month && Array.isArray(issuesRead.data.items) ? issuesRead.data.items : []
  const { runId, run, viewing, busy, cancelling, notice, epoch, running, executionLocked,
    actionError, actionReviewTargets, tailMeta, readingResult, recoveredExtraction, log, sourceDialog, execute, start, cancel, attach, filesChanged, reviewChanged, retrySource } = task
  const lastReviewEpoch = useRef<number | null>(null)
  if (view === 2) lastReviewEpoch.current = epoch
  const hintKey = st?.hint_scope ? `first-close-hint-dismissed:${st.hint_scope}:${month}` : null
  const [dismissed, setDismissed] = useState<string | null>(null)
  useEffect(() => {
    if (hintKey && localStorage.getItem(hintKey) === '1') setDismissed(hintKey)
  }, [hintKey])
  const hintDismissed = dismissed !== null && dismissed === (hintKey ?? month)
  useEffect(() => {
    if (workflow && view === 1 && directory?.revision !== workflow.inputs.source_revision) void readSources()
  }, [workflow?.inputs.source_revision, view, readSources])
  const { runView } = task
  const liveTask = Boolean(runId && running)
  const showCurrentRun = runId && !viewing && (liveTask || readingResult || runView === view)
  const latestListedExtraction = st?.runs.find(item => monthlyRun(item) && !item.running && item.extract_outcome)
  const lastExtraction = recoveredExtraction && (!latestListedExtraction || recoveredExtraction.started >= latestListedExtraction.started)
    ? recoveredExtraction : latestListedExtraction
  const runDetails = runId && (
    <>
      <RunLog
        key={runId}
        stage={task.stage ?? 'extract'}
        meta={tailMeta}
        checking={readingResult}
        historyLoading={viewing && !tailMeta}
        recovery={log.unverified ? { retry: log.retry, retrying: log.retrying, writeLocked: !viewing } : undefined}
        cancellable={liveTask && Boolean(run?.running && run.cancellable)}
        cancelling={cancelling}
        onCancel={() => { void cancel() }}
        onClose={task.closeLog}
      />
      {log.retried && tailMeta?.running === false && (viewing || view !== 1 || !workflow || lastExtraction?.run_id !== runId) && <SourceResults result={tailMeta} />}
    </>
  )
  if (!st)
    return (
      <div className="space-y-3">
        {monthHistory}
        {error ? <p role="alert">{error}</p> : <CakeWait />}
        {error && (
          <Button
            variant="outline"
            onClick={() => {
              void reload()
            }}
          >
            {uiText("重新读取", "Reload")}
          </Button>
        )}
      </div>
    )
  if (!workflow)
    return (
      <Section>
        <SectionHead title={month}>{monthHistory}</SectionHead>
        <Banner tone="bad">
          {uiText("流程指引未能读取，不能执行任务。", "Could not load the next steps. Tasks are unavailable.")}
          <Button
            variant="outline"
            onClick={() => {
              void reload()
            }}
          >
            {uiText("重新读取流程", "Reload steps")}
          </Button>
        </Banner>
        {runDetails}
      </Section>
    )
   
  const showingRun = liveTask || readingResult
  const waitingHere = showingRun && !log.unverified && (runView == null || runView === view)
  const steps = showingRun ? workflow.steps.map(step => step.primary_action === 'view_run'
    ? { ...step, summary: '' } : step) : workflow.steps
  const step = steps.find(s => s.step === view)
  const primaryId = reviewTask && recovery ? recovery.action
    : issued && step?.primary_action === 'review' ? undefined : step?.primary_action
  const primary = !showingRun || primaryId !== 'view_run'
    ? workflow.actions.find(action => action.id === primaryId) : undefined
  const manualOnly = st.source_completeness?.manual_only === true && !!st.account_reconciliation?.accounts.length
  const closedStep = issued && view !== 1
  const issuedArchive = workflow.financial.issued_archive
  const financial = issued ? '已结账'
    : workflow.financial.has_posted ? '已入账' : STATE_CN[st.state]
  const financialHeader = issued || workflow.financial.has_posted
  const closeStatus = closeTask && !showingRun && (!financialHeader || workflow.label !== financial) ? workflow.label : null
  const statusBlockers = closedStep ? [] : visibleWorkflowBlockers(workflow, view, showingRun)
  const shownIssueDetails = reviewTask
    ? statusBlockers.filter(item => item.code === 'entries_unconfirmed').map(item => item.detail)
    : view === 3 ? monthIssues.map(item => item.detail) : []
  const showingRequiredEvidence = view === 3 && monthIssues.some(item => item.input && item.severity === 'blocking')
  if (showingRequiredEvidence) {
    for (const blocker of statusBlockers) {
      if (blocker.code === 'presentation_review_required') shownIssueDetails.push(blocker.detail)
    }
  }
   
  const sourceSelectionRequired = view === 1 && statusBlockers.some(item => item.code === 'source_selection_required')
  const issueBlockers = statusBlockers.filter(item =>
    !(sourceSelectionRequired && item.code === 'source_selection_required') && !shownIssueDetails.includes(item.detail))
  const workflowIssues = issueBlockers.length > 0 ? (
    <MonthWorkflowIssues workflow={workflow} step={view} blockers={issueBlockers}
      showHeading={view !== 3} onAction={execute} onNavigate={go} />
  ) : null
  const noUploadSource = (sourceSelectionRequired || manualOnly) && !directoryError && directory?.month === month &&
    directory.revision === workflow.inputs.source_revision && !directory.sources.length
  const configureSourceAccount = sourceSelectionRequired && primary?.id === 'upload' && primary.enabled &&
    !issued && !executionLocked && !directoryError && directory?.month === month &&
    directory.revision === workflow.inputs.source_revision
    ? () => go(`${BASE}/setup`) : undefined
  const currentNotice = runView === view && !viewing ? notice : null
  const stageView = monthViewForAction(primary)
  const currentCommand = stageView !== null && stageView === view
  const crossStep = stageView !== null && stageView !== view
  const destination = crossStep ? workflow.steps.find(item => item.step === stageView && item.viewable) : null
  const primaryEnabled = crossStep ? Boolean(destination) : primary?.enabled
  const closeBlocked = closeTask && primary?.stage === 'close' &&
    (!issuesRead.data || Boolean(issuesRead.error) || issuesRead.busy || monthIssues.some(item => item.severity === 'blocking'))
  const primaryButton = closedStep ? (
    <Button onClick={() => go(issuedReportHref(month, issuedArchive))}>{uiText("查看本月报表", "View monthly reports")}</Button>
  ) : primary && !(noUploadSource && primary.id === 'upload') && primary.id !== 'preview' && !(reviewTask && primary.id === 'review') && !(primary.id === 'presentation_review' && showingRequiredEvidence) && (
    <Button
      disabled={!primaryEnabled || closeBlocked || (currentCommand && (executionLocked || Boolean(reviewIssue)))}
      loading={currentCommand && busy}
      onClick={() => execute(primary)}
    >
      {destination ? uiText(`前往${destination.label}`, `Go to ${monthStepLabel(destination.step, destination.label, uiText).toLowerCase()}`) : monthActionLabel(primary, uiText)}
    </Button>
  )
  const history = st.runs.filter(item => monthlyRun(item) && !item.running)
  return (
    <MonthScrollFrame
      footer={null}
      compact={
        <div className="w-full space-y-2">
          {!reviewTask && <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-baseline gap-3 text-sm">
              <span className="font-bold">{month}</span>
              {(financialHeader || closeStatus) && <span>{monthStatusLabel((financialHeader ? financial : closeStatus) ?? '', uiText)}</span>}
            </div>
            {!closeTask && !waitingHere && primaryButton}
          </div>}
          {!issued && <Pipeline compact steps={steps} view={view} onPick={(_step, href) => go(href)} />}
        </div>
      }
      header={() => (
        <header className={reviewTask ? 'space-y-2' : 'space-y-4'}>
          {(!reviewTask || monthHistory) && <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
            {!reviewTask && <div className="flex flex-wrap items-baseline gap-3">
              <h1 className="m-0 text-body font-bold">{month}</h1>
              {financialHeader && <Badge variant={issued ? 'ok' : 'outline'}>{monthStatusLabel(financial ?? '', uiText)}</Badge>}
              {closeStatus && <span className="text-sm text-ink-2">{monthStatusLabel(closeStatus, uiText)}</span>}
            </div>}
            {monthHistory}
          </div>}
          {!issued && <Pipeline steps={steps} view={view} onPick={(_step, href) => go(href)} />}
          {!waitingHere && !reviewTask && !closeTask && (closedStep || issued || primaryButton) && <div className="flex flex-wrap items-center justify-between gap-3">
            {closedStep ? <Button variant="outline" onClick={() => go(monthStepHref(month, 1))}>{uiText("查看账单", "View statements")}</Button>
              : issued ? <Button variant="outline" onClick={() => go(issuedReportHref(month, issuedArchive))}>{uiText("返回本月报表", "Back to monthly reports")}</Button> : null}
            {primaryButton}
          </div>}
        </header>
      )}
    >
      {issued && view === 1 && !executionLocked && <CorrectionNotices notices={st.correction_notices}/>}
      {(error || actionError || currentNotice || reviewIssue || (view === 1 && workflowIssues) || showCurrentRun) && (
        <section aria-label={uiText("当前步骤状态", "Step status")} className="space-y-3">
          {(error || actionError) && (
            <Banner tone="bad">
              {error ?? actionError}
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  data.clearError()
                  task.clearOutcome()
                  void reload()
                }}
              >
                {uiText("重新读取", "Reload")}
              </Button>
            </Banner>
          )}
          {Boolean(actionReviewTargets?.length) && <MonthReviewTargets targets={actionReviewTargets!} onNavigate={go} />}
          {currentNotice && (
            <p className="m-0 text-sm text-ink-2" role="status">
              {uiText(currentNotice, 'Task canceled.')}
            </p>
          )}
          {reviewIssue && (
            <div className="flex flex-wrap items-center gap-2 text-sm text-warn">
              <span>{reviewIssue.message}</span>
              <Button size="sm" variant="outline" onClick={() => locateReview()}>
                {uiText("定位未保存内容", "Find unsaved changes")}
              </Button>
            </div>
          )}
          {view === 1 && !waitingHere && workflowIssues}
          {showCurrentRun && <div className={waitingHere ? 'flex justify-center py-10' : undefined}>{runDetails}</div>}
        </section>
      )}
      {view === 1 && (
        <div data-month-view={1} className={waitingHere ? 'hidden' : SECTION_GAP}>
          {returnToReview && !noUploadSource && (
            <Button variant="outline" size="sm" onClick={() => go(monthStepHref(month, 2))}>
              {uiText("返回核对与入账", "Back to review and posting")}
            </Button>
          )}
          {directoryError && (
            <Banner>
              {directoryError}
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  void readSources()
                }}
              >
                {uiText("重新读取来源", "Reload sources")}
              </Button>
            </Banner>
          )}
          <div id="month-uploads" inert={executionLocked}>
            <UploadPage
              key={`upload:${epoch}`}
              month={month}
              embedded
              scoped
              sourceDirectory={directory}
              sourceId={sourceId}
              sourceFocusToken={navToken}
              onConfigureSourceAccount={configureSourceAccount}
              sourceControls={{
                locked: executionLocked,
                onSelect: retrySource,
                onCredentials: (channel) => go(`${BASE}/setup#credentials-${channel}`)
              }}
              onChanged={filesChanged}
              onRecoveries={setRecoveries}
              identify={{ result: null, recheck: false, rerun: '识别或更新来源' }}
            />
          </div>
          {lastExtraction && (
            <details>
              <summary className="cursor-pointer text-sm text-ink-3">
                {uiText("上次识别", "Last import")}{' '}
                {correctionTimestamp(new Date(lastExtraction.started * 1000).toISOString())}
              </summary>
              <SourceResults result={lastExtraction}
                recoveries={executionLocked ? undefined : recoveries} />
            </details>
          )}
        </div>
      )}
      {reviewTask && recovery && !liveTask && (
        <section data-month-view={2} className="space-y-3" aria-label={uiText('恢复入账', 'Resume posting')}>
          <h1 className="m-0 text-body font-bold">{month} {uiText('入账未完成', 'Posting interrupted')}</h1>
          <p className="m-0 text-sm">{recovery.action === 'apply'
            ? uiText('重新入账会先恢复上次记录，再核验已保存的确认。', 'Reposting first restores the previous records and checks saved decisions.')
            : recovery.detail}</p>
          {primaryButton}
        </section>
      )}
      { }
      {!issued && (!recovery || (reviewIssue && reviewIssue.kind !== 'loading' && reviewIssue.target !== 'month-review-issues'))
        && (view === 2 || visited.has(2) && lastReviewEpoch.current === epoch) && (
        <div hidden={view !== 2 || waitingHere} data-month-view={2} inert={view !== 2 || executionLocked}>
          {st.account_reconciliation && !recovery && <div id={manualOnly ? 'rv-balances' : undefined} className="mb-10">
            <AccountReconciliation report={st.account_reconciliation} month={month} disabled={executionLocked || !!error}
              onChanged={reviewChanged}/>
            {manualOnly && st.account_reconciliation.complete && <Button className="mt-6"
              disabled={executionLocked} onClick={()=>go(monthStepHref(month,3))}>{uiText('查看月结条件','Check month-end requirements')}</Button>}
          </div>}
          {(!manualOnly || st.counts.unresolved > 0 || !!st.correction_notices?.length) && <ReviewPage
            key={`review:${epoch}`}
            month={month}
            embedded
            navigationToken={navToken}
            active={view === 2 && !executionLocked}
            monthState={st.state}
            period={st.period}
            onChanged={reviewChanged}
            onWriteGuard={registerReview}
            onWriteIssue={publishReview}
            afterDecision={!recovery && view === 2 && (workflowIssues || primaryButton) ? (
              <section aria-label={uiText("入账", "Post entries")} className="space-y-3">
                {workflowIssues}
                {primaryButton}
              </section>
            ) : null}
          />}
        </div>
      )}
      {showMonthReview && (
        <div data-month-view={3} hidden={view !== 3 || waitingHere} inert={view !== 3} className="max-w-[45rem] space-y-5">
          <MonthReviewIssues key={month} month={month} items={monthIssues} blockers={view === 3 ? workflowIssues : null}
            loading={issuesRead.busy} error={issuesRead.error} locked={executionLocked}
            rateScope={issuesRead.data?.rate_scope} rateActive={closeTask}
            settled={Boolean(issuesRead.data) && !issuesRead.busy && !issuesRead.error}
            requestedIssues={requestedIssues ?? ''}
            onReload={reload} onRetryIssues={issuesRead.retry} onNavigate={go} onRegister={registerFacts}
            onClearIssue={() => { if (reviewIssue?.target === 'month-review-issues') publishReview(null) }} />
          {closeTask && primaryButton}
          {workflow.source_advisory && (
            <details data-source-advisory className="space-y-2 text-sm">
              <summary className="min-h-8 w-fit cursor-pointer content-center font-bold">{uiText("报表采用的资料", "Records used in reports")}</summary>
              <ul className="m-0 list-none space-y-2 p-0">
                {workflow.source_advisory.sources.map(source => (
                  <li key={source.source_id} className="text-min [overflow-wrap:anywhere]" data-source-advisory-row={source.source_id}>
                    <span className="mr-2 font-bold">{source.label}</span>{source.detail}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {st.first_close_hint && !hintDismissed && (
            <details className="mt-4 text-sm">
              <summary className="cursor-pointer font-bold">{uiText("首次结账前：核对存量资产", "Before the first close, check existing balances")}</summary>
              <p>{uiText("现金、房产、贷款等账单外资产需先登记。", "Register cash, property, loans and other items outside statements first.")}</p>
              <p>
                {uiText("已登记的大件：", "Registered assets: ")}{st.first_close_hint.durables_count} {uiText("件；期初余额：", "items. Opening balances: ")}
                {st.first_close_hint.has_opening ? uiText("已经填过", "Entered") : uiText("还没填", "Not entered")}。
              </p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline" onClick={() => go(`${BASE}/booking`)}>
                  {uiText("去建账登记", "Set up opening balances")}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    if (hintKey) localStorage.setItem(hintKey, '1')
                    setDismissed(hintKey ?? month)
                  }}
                >
                  {uiText("暂不登记", "Skip for now")}
                </Button>
              </div>
            </details>
          )}
        </div>
      )}
      {!waitingHere && !closedStep && history.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-bold">
            {uiText("任务历史（", "Task history (")}{history.length}）
          </summary>
          <ul className="m-0 list-none space-y-3 p-0 pt-3">
            {history.map((item) => (
              <li
                key={item.run_id}
                className="flex flex-wrap items-center justify-between gap-3 text-sm"
              >
                <div>
                  <span>{STAGE_CN[item.stage] ?? item.stage}</span>
                  <span className="ml-2 text-min text-ink-3">
                    {correctionTimestamp(new Date(item.started * 1000).toISOString())}
                  </span>
                  <span className="ml-2">
                    {item.cancelled ? uiText("已取消", "Canceled") : item.exit_code === 0 ? uiText("任务已结束", "Task ended") : uiText("未完成", "Incomplete")}
                  </span>
                </div>
                <Button size="sm" variant="outline" disabled={liveTask || readingResult} onClick={() => attach(item)}>
                  {uiText("查看任务详情", "View task details")}
                </Button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {viewing && <section aria-label={uiText("查阅任务历史", "View task history")}>{runDetails}</section>}
      {view === 1 && sourceDialog && (
        <SourceSelection
          month={month}
          retryId={sourceDialog.retryId}
          initialDirectory={!directoryError && directory?.revision === workflow.inputs.source_revision ? directory : null}
          onClose={task.closeSource}
          onStart={(scope) => start(sourceDialog.action, scope)}
        />
      )}
      <Dialog
        open={navigation.leaving}
        onOpenChange={(open) => {
          if (!open) navigation.cancelLeave()
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{uiText("离开当前月份？", "Leave this month?")}</DialogTitle>
          </DialogHeader>
          <p className="text-sm">{navigation.leaveIssue?.kind === 'saving'
            ? navigation.leaveIssue.message : uiText("离开后会放弃尚未保存的修改。", "You will lose unsaved changes.")}</p>
          <DialogFooter>
            <Button variant="outline" onClick={() => navigation.cancelLeave()}>
              {uiText("继续编辑", "Keep editing")}
            </Button>
            {navigation.leaveIssue?.kind !== 'saving' &&
              <Button onClick={navigation.discardAndLeave}>{uiText("放弃本地输入并离开", "Discard changes and leave")}</Button>}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </MonthScrollFrame>
  )
}
