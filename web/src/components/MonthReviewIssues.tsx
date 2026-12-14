import { CakeWait } from './CakeWait'
import { useI18n } from "../i18n"
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { monthApi, monthReviewIssuesPath, type MonthReviewFact, type MonthReviewIssue } from '../api/months'
import { positionMeasurement, savePositionMeasurement, type PositionMeasurementRequest } from '../api/positionMeasurement'
import { readContext } from '../api/readCache'
import type { ReviewWriteGuard } from '../lib/reviewWriteGuard'
import { focusNavigationAnchor, scrollElementIntoView } from '../lib/scroll'
import { Amount } from './Amount'
import { ChoiceGroup } from './ChoiceGroup'
import { Field } from './Field'
import { ReportingCurrencyIssue } from './ReportingCurrencyIssue'
import { hasPositionRecoveryDetail, PositionMeasurementForm } from './PositionMeasurementForm'
import { useReportingRateRecovery } from '../hooks/useReportingRateRecovery'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { DateInput } from './DateInput'

function issueKey(item: MonthReviewIssue) {
  return item.id ?? JSON.stringify([item.code, item.object, item.currency, item.input?.account, item.input?.as_of, item.href,
    item.input ? null : item.detail])
}

export function MonthReviewIssues({ month, items, blockers, error, loading, locked, rateScope, rateActive, settled, requestedIssues = '', onReload, onRetryIssues, onNavigate, onRegister, onClearIssue }: {
  month: string
  items: MonthReviewIssue[]
  blockers?: ReactNode
  error: string | null
  loading: boolean
  locked: boolean
  rateScope?: string
  rateActive?: boolean
  settled?: boolean
  requestedIssues?: string
  onReload: () => Promise<unknown>
  onRetryIssues: () => void
  onNavigate(href: string): void
  onRegister(guard: ReviewWriteGuard | null): void
  onClearIssue(): void
}) {
  const { t: uiText } = useI18n()
  const [editing, setEditing] = useState<string | null>(null)
  const [classification, setClassification] = useState<'current' | 'noncurrent' | ''>('')
  const [principal, setPrincipal] = useState('')
  const [maturityMode, setMaturityMode] = useState<'amount' | 'date'>('amount')
  const [noPrincipalBefore, setNoPrincipalBefore] = useState('')
  const [source, setSource] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [positionPending, setPositionPending] = useState<{
    key: string
    fact: PositionMeasurementRequest
    name: string
    close?: { date: string; value: string; currency: string }
  } | null>(null)
  const [positionFailure, setPositionFailure] = useState<{ key: string; detail: string } | null>(null)
  const inFlight = useRef(false)
  const current = useRef(true)
  const form = useRef<HTMLFormElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const section = useRef<HTMLElement>(null)
  const returnFocus = useRef(false)
  const arrived = useRef('')
  const recovery = useReportingRateRecovery({
    ledger: rateScope, issues: items.flatMap(item => item.reporting_issue ? [item.reporting_issue] : []),
    enabled: Boolean(rateActive) && !locked && !loading && !error && !editing,
    readKey: monthReviewIssuesPath(month), settled: Boolean(settled),
  })
  const visibleItems = items.filter(item => !item.reporting_issue || recovery.visible(item.reporting_issue))
  const ids = new Set(requestedIssues.split(',').filter(Boolean))
  const requested = visibleItems.filter(item => item.id && ids.has(item.id))
  const displayed = ids.size ? [...requested, ...visibleItems.filter(item => !item.id || !ids.has(item.id))] : visibleItems
  const blockingCount = displayed.filter(item => item.severity === 'blocking').length
  const mixedPriority = blockingCount > 0 && blockingCount < displayed.length
  const liquidityDetail = displayed[0]?.detail
  const sharedLiquidityDetail = displayed.length > 1 && liquidityDetail && displayed.every(
    item => item.input?.kind === 'liquidity' && item.detail === liquidityDetail
  ) ? liquidityDetail : null

  const discard = (restoreFocus = true) => {
    setEditing(null)
    setClassification('')
    setPrincipal('')
    setMaturityMode('amount')
    setNoPrincipalBefore('')
    setSource('')
    setFailure(null)
    if (restoreFocus) {
      returnFocus.current = true
      onClearIssue()
    }
  }
  const pendingItem = positionPending && items.find(item => issueKey(item) === positionPending.key)
  const pendingTarget = pendingItem ? positionMeasurement(pendingItem) : null
  const oldCapability = positionPending?.fact.kind === 'position_observe'
    ? pendingTarget?.recovery?.fetch : pendingTarget?.confirmation
  const positionRead = positionPending && !loading && !error && oldCapability?.revision !== positionPending.fact.revision
  const checkingPosition = Boolean(positionPending && (busy || loading))
  const positionSaved = positionRead && !checkingPosition && !locked && (!pendingItem
    || positionPending.fact.kind === 'position_observe' && Boolean(pendingTarget?.recovery?.observation))
  const nextClassification = positionSaved && positionPending.fact.kind === 'position_measurement'
    ? displayed.find(item => item.input?.kind === 'liquidity' && item.input.account === positionPending.fact.account
        && (!item.input.symbol || item.input.symbol === positionPending.fact.symbol)
        && (!item.action_mode || item.action_mode === 'save'))
    : undefined
  const dirty = Boolean(editing && (classification || principal || noPrincipalBefore || source))
  const pending = useRef(dirty)
  pending.current = dirty
  const positionReadback = useRef(false)
  positionReadback.current = !!positionPending && !positionRead
  useEffect(() => {
    current.current = true
    onRegister({
      read: () => inFlight.current
        ? { kind: 'saving', message: '正在保存月结依据。', target: 'month-review-issues' }
        : positionReadback.current
          ? { kind: 'readback', message: '正在核实持仓计量登记。', target: 'month-review-issues' }
          : pending.current
          ? { kind: 'dirty', message: '有尚未保存的月结依据。', target: 'month-review-issues' }
          : null,
      focus: () => {
        const target = form.current ?? section.current
        if (target) { scrollElementIntoView(target); target.focus({ preventScroll: true }) }
      },
      discard: () => discard(false),
    })
    return () => { current.current = false; onRegister(null) }
  }, [onRegister])

  const active = items.find(item => issueKey(item) === editing)
  const canEdit = (item: MonthReviewIssue) => Boolean(item.input && (!item.action_mode || item.action_mode === 'save'))
  useEffect(() => {
    if (!requestedIssues) { arrived.current = ''; return }
    if (loading || error || !requested.length || arrived.current === requestedIssues) return
    const target = section.current?.querySelector<HTMLElement>('[data-review-requested]')
    arrived.current = requestedIssues
    focusNavigationAnchor(target)
  }, [error, loading, requestedIssues, requested.length])
  useEffect(() => {
    if (editing) form.current?.focus()
    else if (returnFocus.current) {
      returnFocus.current = false
      trigger.current?.focus()
    }
  }, [editing])
  const currency = active?.input?.currency ?? active?.currency
  const canSave = Boolean(active?.input && source.trim() && (
    active.input.kind === 'liquidity' ? classification : currency && (
      maturityMode === 'date' ? /^\d{4}-\d{2}-\d{2}$/.test(noPrincipalBefore) : /^\d+(?:\.\d+)?$/.test(principal.trim())
    )
  ))
  const save = async () => {
    if (!active?.input || !canEdit(active) || !canSave || inFlight.current || locked || loading || error) return
    const { kind, ...scope } = active.input
    const basis = { ...scope, source: source.trim() }
    const fact: MonthReviewFact = kind === 'liquidity'
      ? { ...basis, kind, classification: classification as 'current' | 'noncurrent' }
      : maturityMode === 'date'
        ? { ...basis, kind, no_principal_before: noPrincipalBefore, currency: currency! }
        : { ...basis, kind, current_principal: principal.trim(), currency: currency! }
    const context = readContext()
    const visible = () => current.current && context === readContext()
    inFlight.current = true
    setBusy(true)
    setFailure(null)
    try {
      await monthApi.saveReviewFact(month, fact)
      if (!visible()) return
      if (active === nextClassification) setPositionPending(null)
      discard(false)
      onClearIssue()
      await onReload()
      if (visible()) section.current?.focus({ preventScroll: true })
    } catch (reason) {
      if (visible()) setFailure(reason instanceof ApiError ? reason.detail : '依据未保存，请重新核对后再试。')
    } finally {
      inFlight.current = false
      if (visible()) setBusy(false)
    }
  }
  const confirmPosition = async (key: string, fact: PositionMeasurementRequest) => {
    if (inFlight.current || locked || loading || error || editing || positionReadback.current) return
    const selected = items.find(item => issueKey(item) === key)
    const basis = selected ? positionMeasurement(selected)?.recovery : undefined
    const name = basis?.listing?.symbol ?? fact.symbol
    const close = fact.kind === 'position_measurement' && basis?.observation
      ? { ...basis.observation, currency: fact.currency }
      : undefined
    const context = readContext()
    const visible = () => current.current && context === readContext()
    inFlight.current = true
    setBusy(true)
    setPositionFailure(null)
    try {
      await savePositionMeasurement(month, fact)
      if (!visible()) return
      positionReadback.current = true
      setPositionPending({ key, fact, name, close })
      await onReload()
      if (visible()) section.current?.focus({ preventScroll: true })
    } catch (reason) {
      if (visible()) setPositionFailure({ key, detail: reason instanceof ApiError
        ? reason.detail : '未能核实持仓计量登记，请重新读取。' })
    } finally {
      inFlight.current = false
      if (visible()) setBusy(false)
    }
  }
  if (!visibleItems.length && !positionSaved && !checkingPosition && !blockers && !error && !editing && !ids.size) {
    return loading ? <CakeWait compact label={uiText("正在读取本月待办…", "Loading tasks…")} /> : null
  }
  return (
    <section id="month-review-issues" ref={section} tabIndex={-1} aria-label={uiText("月结待办", "Tasks before closing")} aria-busy={loading || busy}
      className="min-w-0 space-y-4 focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="m-0 text-body font-bold">{uiText("月结待办", "Tasks before closing")}</h2>
        {blockingCount > 0 && <span className="text-min text-warn">{blockingCount} {uiText("项需先处理", "items to resolve first")}</span>}
      </div>
      {checkingPosition && <CakeWait compact label={uiText('正在读取更新后的待办…', 'Loading updated tasks…')} />}
      {positionSaved && <p role="status" className="m-0 flex flex-wrap items-baseline gap-x-2 text-sm text-ink-2">
        {positionPending.close ? <>
          <span>{positionPending.name} {uiText('已采用', 'uses')} {positionPending.close.date} {uiText('收盘价', 'close')}</span>
          <Amount raw={positionPending.close.value} ccy={positionPending.close.currency} size="min" />
        </> : positionPending.fact.kind === 'position_observe'
          ? pendingItem ? uiText('收盘价已取得，待确认采用。', 'Closing price fetched. Review it before using it.')
            : uiText('本月收盘价已取得。', 'Closing price fetched for this month.')
          : <span>{positionPending.name} {uiText('计量依据已保存。', 'valuation basis saved.')}</span>}
      </p>}
      {sharedLiquidityDetail && <p className="m-0 text-sm text-ink-2">{uiText('请确认下列项目的流动性分类。', 'Confirm the classification of these items.')}</p>}
      {blockers}
      {error && <Banner tone="warn">{error}<Button type="button" size="sm" variant="outline" onClick={onRetryIssues}>{uiText("重试读取", "Retry")}</Button></Banner>}
      {!error && !busy && !loading && !positionFailure && positionReadback.current && <Banner tone="warn">
        {uiText('操作已返回，尚未读取到更新后的持仓依据。', 'The request returned, but the updated evidence has not been read back.')}
        <Button type="button" size="sm" variant="outline" onClick={onRetryIssues}>{uiText('重新读取持仓', 'Reload holdings')}</Button>
      </Banner>}
      {ids.size > 0 && !requested.length && !loading && !error && <p className="m-0 text-sm text-ink-2">{uiText("所选事项已更新。可查看本月其余待办。", "Updated. Review the remaining tasks for this month.")}</p>}
      {editing && !busy && (!active && !loading && !error || active && !canEdit(active)) && <Banner tone="warn">
        {uiText("本月待办已更新。", "Monthly tasks updated.")}
        <Button type="button" size="sm" variant="outline" onClick={() => discard()}>{uiText("关闭原编辑", "Close previous editor")}</Button>
      </Banner>}
      {displayed.length > 0 && <ul className="m-0 list-none space-y-4 p-0">
        {displayed.map(item => {
          const key = issueKey(item)
          const selected = Boolean(item.id && ids.has(item.id))
          const position = positionMeasurement(item)
          const positionFact = position?.confirmation
          const positionRetry = positionFailure?.key === key ? positionFailure : null
          const positionRecovery = position?.recovery
          const listingRecovery = positionRecovery && (positionRecovery.listing || positionRecovery.identity
            || hasPositionRecoveryDetail(positionRecovery)) ? positionRecovery : null
          const positionAction = listingRecovery ? listingRecovery.fetch ?? positionFact : null
          const positionTitle = listingRecovery?.listing?.symbol ?? listingRecovery?.identity?.symbol
          const reviewInput = item.input
          const valuationScope = item === nextClassification && reviewInput?.kind === 'liquidity'
            ? reviewInput.symbol
              ? `${positionPending?.name ?? reviewInput.symbol} ${uiText('持仓', 'holding')}`
              : `${uiText('整个持仓科目', 'Whole holding account')} ${item.object}`
            : null
          const detailText = item.code === 'liquidity_unknown' && reviewInput?.kind === 'liquidity'
            ? reviewInput.symbol
              ? uiText('核对持有用途和预计变现时间。', 'Confirm the holding purpose and expected time to sell.')
              : null
            : item.detail
          const actionLabel = positionRecovery?.state === 'correction_required'
            ? uiText('查看受影响的报表', 'View affected reports')
            : positionRecovery?.state === 'source_reextract'
              ? uiText('核对券商结单', 'Review brokerage statement')
              : positionRecovery ? uiText('查看原持仓', 'View holding') : item.action
          const positionDisabled = locked || busy || loading || Boolean(error) || Boolean(editing) || positionReadback.current
          const attempt = item.reporting_issue ? recovery.state(item.reporting_issue) : undefined
          return <li key={key} tabIndex={selected ? -1 : undefined} data-review-requested={selected || undefined}
            data-month-review-issue={item.code}
            className={`min-w-0 space-y-3 rounded-input py-1 ${selected ? 'focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright' : ''}`}>
            <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
              <div className="min-w-0 flex-1 basis-52 space-y-1 [overflow-wrap:anywhere]">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm">
                  <span className="break-words font-bold">{positionTitle ?? valuationScope ?? item.object}</span>
                  {item.amount != null && <Amount raw={item.amount} ccy={item.currency ?? undefined} size="min"
                    overflow="scroll" scrollLabel={uiText("待办金额", "Amount to review")} />}
                  {mixedPriority && item.severity === 'blocking' && <span className="text-min text-warn">{uiText("需先处理", "Resolve first")}</span>}
                </div>
                {position && <p className="m-0 text-min text-ink-3 [overflow-wrap:anywhere]" title={position.account}>
                  {position.label}{positionFact && !listingRecovery && <>{uiText("，报价币", ", quoted in")} {positionFact.currency}</>}
                </p>}
                {!positionAction && !item.reporting_issue && detailText && detailText !== item.object && !sharedLiquidityDetail
                  && (!listingRecovery || !hasPositionRecoveryDetail(listingRecovery))
                  && <p className="m-0 text-sm text-ink-2">{detailText}</p>}
              </div>
              {!positionAction && item.href && item.action && <Button type="button" size="sm" variant="outline" onClick={() => onNavigate(item.href!)}>{actionLabel}</Button>}
              {positionFact && !listingRecovery && !positionRetry && <Button type="button" size="sm" variant="outline"
                disabled={positionDisabled}
                onClick={() => { void confirmPosition(key, positionFact) }}>{uiText("纳入投资计量", "Include in valuation")}</Button>}
              {canEdit(item) && <span hidden={key === editing}><Button type="button" size="sm"
                variant={item === nextClassification ? 'default' : 'outline'}
                aria-label={sharedLiquidityDetail ? `确认流动性：${item.object}` : undefined}
                disabled={positionDisabled} onClick={event => {
                  trigger.current = event.currentTarget
                  setEditing(key)
                }}>{item.input?.kind === 'liquidity' ? sharedLiquidityDetail ? uiText("确认", "Confirm") : uiText("确认流动性", "Confirm classification") : uiText("填写还款信息", "Add repayment details")}</Button></span>}
            </div>
            {listingRecovery && <PositionMeasurementForm recovery={listingRecovery}
              action={positionRetry ? null : positionAction} disabled={positionDisabled}
              onConfirm={fact => { void confirmPosition(key, fact) }} />}
            {item.reporting_issue && <ReportingCurrencyIssue issue={item.reporting_issue} returnMonth={month}
              failure={attempt?.kind === 'failed' ? attempt.message : undefined}
              completed={attempt?.kind === 'complete'}
              onRetry={attempt?.kind === 'failed' ? () => recovery.retry(item.reporting_issue!) : undefined}
              locked={locked || loading || Boolean(error) || Boolean(editing) || recovery.pending} onNavigate={onNavigate} />}
            {positionRetry && <Banner tone="bad" className="flex flex-wrap items-center gap-2">
              {positionRetry.detail}
              <Button type="button" size="sm" variant="outline" disabled={busy || loading} onClick={() => {
                setPositionFailure(null)
                onRetryIssues()
              }}>{uiText("重新读取持仓", "Reload holdings")}</Button>
            </Banner>}
            {item.input && canEdit(item) && key === editing && (
              <form ref={form} tabIndex={-1} className="max-w-lg space-y-3 pt-2" onSubmit={event => { event.preventDefault(); void save() }}>
                <p className="m-0 text-min text-ink-3">{uiText("依据截至", "Evidence as of")} {item.input.as_of}</p>
                {item.input.kind === 'liquidity'
                  ? <div className="space-y-1">
                      <p aria-hidden="true" className="m-0 text-sm font-bold">{uiText("流动性", "Current or non-current")}</p>
                      <ChoiceGroup label={uiText("流动性", "Current or non-current")} value={classification} disabled={locked || busy}
                        options={[{ value: 'current', label: '流动' }, { value: 'noncurrent', label: '非流动' }]}
                        onChange={value => setClassification(value as 'current' | 'noncurrent')} />
                    </div>
                  : <>
                      <ChoiceGroup label={uiText("已知的还款信息", "Known repayment terms")} value={maturityMode} disabled={locked || busy}
                        options={[{ value: 'amount', label: '应还本金' }, { value: 'date', label: '暂不还本金' }]}
                        onChange={value => setMaturityMode(value as 'amount' | 'date')} />
                      {maturityMode === 'date' ? <Field label={uiText("在此日期前无需归还本金", "No principal due before")}>
                        <DateInput label={uiText("在此日期前无需归还本金", "No principal due before")} value={noPrincipalBefore} disabled={locked || busy} onChange={setNoPrincipalBefore}/>
                      </Field> : <Field label={currency ? `未来 12 个月应还本金（${currency}）` : uiText("未来 12 个月应还本金", "Principal due in the next 12 months")}>
                        <Input inputMode="decimal" value={principal} disabled={locked || busy} onChange={event => setPrincipal(event.target.value)} />
                      </Field>}
                    </>}
                <Field label={uiText("依据", "Supporting evidence")}><Input value={source} maxLength={500} placeholder={uiText("例如 还款计划或账户条款", "e.g. repayment schedule or account terms")} disabled={locked || busy}
                  onChange={event => setSource(event.target.value)} /></Field>
                {failure && <Banner tone="bad">{failure}</Banner>}
                <div className="flex flex-wrap gap-2">
                  <Button type="submit" size="sm" disabled={!canSave || locked || busy || loading || Boolean(error)} loading={busy}>
                    {uiText("保存依据", "Save evidence")}
                  </Button>
                  <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => discard()}>{uiText("取消", "Cancel")}</Button>
                </div>
              </form>
            )}
          </li>
        })}
      </ul>}
    </section>
  )
}
