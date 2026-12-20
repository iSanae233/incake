import { monthStepLabel, monthActionLabel } from '../lib/workflowLanguage'
import { useI18n } from "../i18n"
import type { MonthStep, MonthWorkflow, MonthWorkflowAction, WorkflowReviewTarget } from '../api/types'
import { Button } from './ui/button'
import { monthViewForStage } from './Pipeline'

export function visibleWorkflowBlockers(workflow: MonthWorkflow, step: MonthStep, taskVisible = false) {
  const primary = workflow.steps.find((item) => item.step === step)?.primary_action
  const relevant = new Set(
    workflow.actions
      .filter((action) => monthViewForStage(action.stage) === step)
      .map((action) => action.id)
  )
  const ids = new Set(workflow.actions.find((action) => action.id === primary)?.blocker_ids ?? [])
  return workflow.blockers.filter(
    (item) => (!taskVisible || item.code !== 'run_active') &&
      (ids.has(item.id) || item.blocks.some((id) => relevant.has(id)))
  )
}

export function MonthReviewTargets({ targets, onNavigate, shownDetails = [] }: {
  targets: WorkflowReviewTarget[]
  onNavigate: (href: string) => void
  shownDetails?: string[]
}) {
  const { t: uiText } = useI18n()
  return (
    <ul className="m-0 list-none space-y-2 p-0">
      {targets.map(target => (
        <li key={target.group_id} data-workflow-review-target={target.group_id}
          className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
          <div className="min-w-0 break-words">
            <span>{target.label}</span>
            {target.detail && !shownDetails.includes(target.detail) && <p className="m-0 text-min text-ink-3">{target.detail}</p>}
          </div>
          <Button type="button" variant="outline" size="sm" onClick={() => onNavigate(target.href)}>
            {uiText("核对这笔交易", "Review transaction")}
          </Button>
        </li>
      ))}
    </ul>
  )
}

const blockerTranslations = new Map([
  ['source_selection_required', 'No sources are ready to read. Upload statements or configure a connection.'],
  ['extraction_required', 'Select statement sources and read them before posting.'],
  ['source_extraction_required', 'Read the sources for this period first.'],
  ['manual_source_links', 'Check whether the manual entries match the statement transactions.'],
  ['correction_required', 'Reports have already been issued for this period.'],
])

export function MonthWorkflowIssues({
  workflow,
  step,
  blockers,
  showHeading = true,
  onAction,
  onNavigate
}: {
  workflow: MonthWorkflow
  step: MonthStep
  blockers: MonthWorkflow['blockers']
  showHeading?: boolean
  onAction: (action: MonthWorkflowAction, href?: string | null) => void
  onNavigate: (href: string) => void
}) {
  const { t: uiText } = useI18n()
  const primaryId = workflow.steps.find((item) => item.step === step)?.primary_action
  const primary = workflow.actions.find((item) => item.id === primaryId)
  const groups = new Map<string, typeof blockers>()
  for (const item of blockers) {
    const key = item.action ?? item.href ?? item.code
    groups.set(key, [...(groups.get(key) ?? []), item])
  }
  if (!groups.size) return null

  const shownActions = new Set(primary ? [`${primary.id}:${primary.href ?? ''}`] : [])
  const button = (id: string | null, href: string | null) => {
    const action = workflow.actions.find((item) => item.id === id)
    const destination = href ?? action?.href
    if (!id && !destination) return null
    if (step === 1 && id === 'upload' && destination === action?.href) return null
    const identity = `${id ?? ''}:${destination ?? ''}`
    if (shownActions.has(identity)) return null
    shownActions.add(identity)
    const actionView = monthViewForStage(action?.stage)
    const crossStep = actionView !== null && actionView !== step
    const viewDestination = crossStep ? workflow.steps.find(item => item.step === actionView && item.viewable) : null
    return action ? (
      <Button
        variant="outline"
        size="sm"
        disabled={crossStep ? !viewDestination : !action.enabled}
        onClick={() => onAction(action, destination)}
      >
        {viewDestination ? uiText(`前往${viewDestination.label}`, `Go to ${monthStepLabel(viewDestination.step, viewDestination.label, uiText).toLowerCase()}`) : monthActionLabel(action, uiText)}
      </Button>
    ) : href ? (
      <Button variant="outline" size="sm" onClick={() => onNavigate(href)}>
        {uiText("查看处理位置", "Go to action")}
      </Button>
    ) : null
  }
  return (
    <section aria-label={showHeading ? uiText("待处理事项", "Open tasks") : undefined} className="space-y-3" data-workflow-blockers>
      {showHeading && <h2 className="m-0 text-sm font-bold">{uiText("待处理事项", "Open tasks")}</h2>}
      <ul className="m-0 list-none space-y-4 p-0">
        {[...groups].map(([key, items]) => {
          const details = [...new Set(items.map((item) => item.detail))]
          const targets = new Map(
            items.flatMap((item) =>
              (item.targets ?? []).map(
                (target) => [`${target.source_id}:${target.action}:${target.href}`, target] as const
              )
            )
          )
          const reviewTargets = new Map(items.flatMap(item =>
            (item.review_targets ?? []).map(target => [target.group_id, target] as const)
          ))
          return (
            <li key={key} className="min-w-0 space-y-2">
              <ul className="m-0 list-none space-y-1 p-0 text-sm text-ink-2">
                {details.map(detail => {
                  const code = items.find(item => item.detail === detail)?.code
                  return <li key={detail}>{uiText(detail, blockerTranslations.get(code ?? '') ?? detail)}</li>
                })}
              </ul>
              {targets.size ? (
                <ul className="m-0 list-none space-y-2 p-0">
                  {[...targets].map(([identity, target]) => (
                    <li
                      key={identity}
                      data-workflow-source-target={target.source_id}
                      className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm"
                    >
                      <div className="min-w-0 break-words">
                        <span>{target.label}</span>
                        {target.detail && !details.includes(target.detail) && <p className="m-0 text-min text-ink-3">{target.detail}</p>}
                      </div>
                      {button(target.action, target.href)}
                    </li>
                  ))}
                </ul>
              ) : !reviewTargets.size && (
                button(items[0]!.action, items[0]!.action === primaryId
                  ? primary?.href ?? items[0]!.href : items[0]!.href)
              )}
              {reviewTargets.size > 0 && <MonthReviewTargets targets={[...reviewTargets.values()]} onNavigate={onNavigate} shownDetails={details} />}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
