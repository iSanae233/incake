import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { monthApi } from '../../api/months'
import { ApiError } from '../../api/errors'
import { readContext, invalidateReads, refreshReadData } from '../../api/readCache'
import type { MonthWorkflowAction, RunMeta, Stage, WorkflowReviewTarget } from '../../api/types'
import type { ExtractionScope } from '../../api/sourceTypes'
import { goCorrection } from '../../lib/correctionUi'
import { readRunHistory, terminalRun, useRunLog } from '../../components/RunLog'
import { monthViewForStage, parseView, STEP_PARAM } from '../../lib/monthNavigation'
import { monthWorkflow, monthlyRun, postingRecovery } from './useMonthData'
import type { useMonthData } from './useMonthData'
import type { useMonthNavigation, MonthNavigationIntent } from './useMonthNavigation'

type MonthRunData = Pick<ReturnType<typeof useMonthData>,
  'status' | 'workflow' | 'loading' | 'failed' | 'reload' | 'acknowledgeRun' | 'canStart' | 'clearError'>
type MonthRunNavigation = Pick<ReturnType<typeof useMonthNavigation>,
  'view' | 'reviewIssueNow' | 'showReviewIssue' | 'publishReview' | 'go' | 'locateReview' | 'captureIntent' | 'advanceIfUnmoved'>

export function monthViewForAction(action: MonthWorkflowAction | undefined) {
  if (action?.id === 'apply_investment_funding' && action.stage === 'apply') return 3
  return monthViewForStage(action?.stage)
}



export function useMonthRun(month: string, data: MonthRunData, navigation: MonthRunNavigation) {
  const [runId, setRunId] = useState<string | null>(null), [curRun, setCurRun] = useState<RunMeta | null>(null)
  const [viewing, setViewing] = useState(false), [busy, setBusy] = useState(false), [cancelling, setCancelling] = useState(false)
  const [notice, setNotice] = useState<string | null>(null), [epoch, setEpoch] = useState(0)
  const [actionError, setActionError] = useState<{
    view: MonthNavigationIntent['view']; detail: string; reviewTargets?: WorkflowReviewTarget[]
  } | null>(null)
  const [sourceDialog, setSourceDialog] = useState<{ action: MonthWorkflowAction; retryId?: string } | null>(null)
  const [recoveredExtraction, setRecoveredExtraction] = useState<RunMeta | null>(null)
  const ledger = readContext(), scope = `${ledger}|${month}`
  const alive = useRef(true), activation = useRef({ scope, token: {} })
  if (activation.current.scope !== scope) activation.current = { scope, token: {} }
  const token = activation.current.token
  const current = () => alive.current && activation.current.token === token && readContext() === ledger
  const selection = useRef({ runId, viewing })
  if (selection.current.runId !== runId || selection.current.viewing !== viewing) selection.current = { runId, viewing }
  const selected = selection.current
  const stillSelected = () => current() && selection.current === selected
  const starting = useRef(false), completed = useRef(new Set<string>()), runningNow = useRef(false), cancelRequest = useRef<object | null>(null)
  const stage = useRef<Stage | null>(null), launched = useRef<MonthNavigationIntent | null>(null), viewingNow = useRef(viewing)
  viewingNow.current = viewing
  useLayoutEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => { if (navigation.view !== 1) setSourceDialog(null) }, [navigation.view])
  useEffect(() => {
    if (data.workflow) setActionError(previous => previous?.reviewTargets ? null : previous)
  }, [data.workflow])
  useEffect(() => {
    const active = data.status?.active_run
    if (active?.running && active.month === month && monthlyRun(active) && !completed.current.has(active.run_id)) {
       
      if (runId && !viewing && runId !== active.run_id && !completed.current.has(runId)) return
      if (runId !== active.run_id) launched.current = null
      stage.current = active.stage as Stage; setViewing(false); setCurRun(active); setRunId(active.run_id)
    }
  }, [data.status?.active_run, month])
  const run = data.status?.runs.find(r => r.run_id === runId && r.month === month) ?? curRun
  const log = useRunLog(runId, scope, {
    onFinish: (receipt, recovered, retried) => {
      if (!stillSelected() || viewing || !runId || completed.current.has(runId)) return
      const extraction = recovered ?? (retried && run && receipt.source_results?.length ? { ...run, ...receipt } : null)
      if (extraction?.extract_outcome) setRecoveredExtraction(extraction)
      completed.current.add(runId); data.acknowledgeRun(runId); invalidateReads()
      const ok = receipt.exit_code === 0 && !receipt.cancelled
      const intent = launched.current
      const updatedFromClose = intent?.view === 3 && stage.current === 'apply'
       
      void data.reload().then(fresh => {
        if (!fresh || !stillSelected()) return
        const next = fresh.active_run
        const nextMonthly = next?.running && next.month === month && monthlyRun(next)
        if (ok && !nextMonthly) { setRunId(null); setCurRun(null) }
        setEpoch(n => n + 1)
        setNotice(receipt.cancelled && !nextMonthly ? '任务已取消。' : null)
        if (ok && !nextMonthly && intent && !updatedFromClose) navigation.advanceIfUnmoved(monthWorkflow(fresh), intent)
      })
    },
    readTerminal: async (id, isCurrent) => {
      const runStage = stage.current
      const owns = (row: RunMeta) => row.month === month && row.stage === runStage
       
      try {
        const fresh = await monthApi.month(month)
        if (!isCurrent()) return null
        const row = fresh?.month === month && fresh.runs?.find(r => terminalRun(r, id) && owns(r))
        if (row) return row
      } catch {   }
      return isCurrent() ? readRunHistory(id, month, owns) : null
    },
  })
  const tailMeta = log.meta
  const running = !viewing && Boolean(runId && (!tailMeta || tailMeta.running)); runningNow.current = running
  const readingResult = !viewing && tailMeta?.running === false && data.loading
  const executionLocked = busy || running || data.loading || data.failed || Boolean(data.status?.active_run)
  const start = async (requested: MonthWorkflowAction, extractionScope?: ExtractionScope) => {
    const intent = navigation.captureIntent()
    if (monthViewForAction(requested) !== intent.view) throw new ApiError(409, '请在对应步骤执行此操作。')
    const issue = navigation.reviewIssueNow()
    if (issue) { navigation.showReviewIssue(issue); throw new ApiError(409, issue.message) }
    if (starting.current || runningNow.current || !data.canStart() || !current()) throw new ApiError(409, '当前有操作正在处理，请稍后再试。')
    starting.current = true; setBusy(true); setActionError(null); data.clearError()
    try {
       
       
      const sameSourceRevision = requested.stage === 'extract' && extractionScope?.revision === data.workflow?.inputs.source_revision
      const fresh = sameSourceRevision ? data.status : await data.reload(), guide = monthWorkflow(fresh)
      if (!fresh || !guide || !current()) throw new ApiError(409, '请重新读取流程指引。')
      if (navigation.captureIntent().count !== intent.count) throw new ApiError(409, '步骤已切换，请在当前页面重新操作。')
      const action = guide.actions.find(a => a.id === requested.id && a.stage === requested.stage)
       
      if (requested.stage === 'apply' && postingRecovery(guide)?.action !== postingRecovery(data.workflow)?.action)
        throw new ApiError(409, '入账状态已变化，请核对后重新操作。')
      const freshIssue = navigation.reviewIssueNow()
      if (freshIssue) { navigation.publishReview(freshIssue); throw new ApiError(409, freshIssue.message) }
      if (!action?.enabled || !action.stage || fresh.active_run) throw new ApiError(409, '处理条件已变化，请查看当前待办。')
      if (action.stage === 'extract' && (!extractionScope?.source_ids.length || extractionScope.revision !== guide.inputs.source_revision)) throw new ApiError(409, '来源资料已变化，请重新选择本次识别范围。')
      const result = await monthApi.startRun(month, action.stage, extractionScope)
      if (current()) {
        launched.current = intent; stage.current = action.stage
        setViewing(false); setCurRun(result); setRunId(result.run_id); setNotice(null)
      }
    } finally { if (current()) { starting.current = false; setBusy(false) } }
  }
  const execute = (action: MonthWorkflowAction, targetHref?: string | null) => {
    const intent = navigation.captureIntent()
    const targetView = monthViewForAction(action)
    const href = targetHref ?? action.href
    if (targetView && targetView !== intent.view) {
      const destination = data.workflow?.steps.find(step => step.step === targetView && step.viewable)
      if (destination) {
        const explicitStep = href ? parseView(new URL(href, location.origin).searchParams.get(STEP_PARAM)) : null
        navigation.go(explicitStep === targetView && href ? href : destination.href)
      }
      return
    }
    if (!action.enabled) return
    if (!action.stage) { if (href) navigation.go(href); return }
    if (executionLocked || !current()) return
    const issue = navigation.reviewIssueNow()
    if (issue) { navigation.showReviewIssue(issue); return }
    if (action.stage === 'extract') { setSourceDialog({ action }); return }
    void start(action).catch(failure => {
      const body = failure instanceof ApiError ? failure.body as { code?: string; review_targets?: WorkflowReviewTarget[] } | null : null
      const reviewTargets = body?.code === 'source_identity_recheck' && Array.isArray(body.review_targets)
        ? body.review_targets : undefined
      if (current() && navigation.captureIntent().count === intent.count) {
        setActionError({ view: intent.view, detail: failure instanceof ApiError ? failure.detail : '任务未能开始，请重试。', reviewTargets })
        if (reviewTargets) void refreshReadData()
      }
    })
  }
  const selectSource = (id: string) => {
    if (navigation.captureIntent().view !== 1 || executionLocked || !current()) return
    if (navigation.reviewIssueNow()) { navigation.locateReview(); return }
    const action = data.workflow?.actions.find(a => a.stage === 'extract')
    if (action) setSourceDialog({ action, retryId: id })
  }
  const cancel = async () => {
    if (!runId || viewing || !run?.cancellable || !run.running || !log.canCancel() || cancelRequest.current || !stillSelected()) return
    const request = {}; cancelRequest.current = request
    const intent = navigation.captureIntent()
    setCancelling(true)
    setActionError(null)
    try { const next = await monthApi.cancelRun(runId); if (stillSelected()) setCurRun(next) }
    catch (failure) {
      if (stillSelected()) setActionError({ view: intent.view, detail: failure instanceof ApiError ? failure.detail : '取消未完成，请重读任务状态。' })
    }
    finally {
      if (cancelRequest.current === request) { cancelRequest.current = null; if (current()) setCancelling(false) }
    }
  }
  const clearOutcome = useCallback(() => {
    setActionError(null)
    setNotice(null)
    if (!runningNow.current && !viewingNow.current) {
      setRunId(null)
      setCurRun(null)
    }
  }, [])
  const filesChanged = useCallback((changed: boolean) => {
    if (!changed || !current()) return
    clearOutcome()
    void data.reload()
  }, [data.reload, clearOutcome, token])
  const reviewChanged = useCallback(() => { if (!current()) return Promise.resolve(null); clearOutcome(); return data.reload() }, [data.reload, clearOutcome, token])
  const attach = (item: RunMeta) => {
    if (!current() || item.month !== month || runningNow.current || readingResult) return
    if (!monthlyRun(item)) { goCorrection(item.correction_id ?? undefined); return }
    setViewing(!item.running); setCurRun(item); setRunId(item.run_id); stage.current = item.stage as Stage; launched.current = null
  }
  const currentActionError = actionError?.view === navigation.view ? actionError : null
  return { runId, run, stage: stage.current, runView: launched.current?.view ?? monthViewForStage(stage.current), viewing, busy, cancelling, notice, epoch, running, executionLocked,
    actionError: currentActionError?.detail ?? null, actionReviewTargets: currentActionError?.reviewTargets, clearOutcome,
    tailMeta, readingResult, recoveredExtraction, log, sourceDialog, execute, start, cancel, attach, filesChanged, reviewChanged,
    retrySource: selectSource,
    closeSource: () => setSourceDialog(null),
    closeLog: () => { if (!running) { setRunId(null); setViewing(false); setNotice(null) } } }
}
