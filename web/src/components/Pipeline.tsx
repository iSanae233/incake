import { monthStepLabel } from '../lib/workflowLanguage'
import { useI18n } from "../i18n"
import type { MonthWorkflow } from '../api/types'
import type { MonthView } from '../lib/monthNavigation'

export { monthStepHref, monthViewForStage, parseView, STEP_PARAM, type MonthView } from '../lib/monthNavigation'

 
export function Pipeline({
  steps,
  view,
  onPick,
  compact = false
}: {
  steps: MonthWorkflow['steps']
  view: MonthView
  onPick: (step: MonthView, href: string) => void
  compact?: boolean
}) {
  const { t: uiText } = useI18n()
  return (
    <nav aria-label={uiText("月度处理任务", "Month-end tasks")} className="grid w-full min-w-0 grid-cols-3 gap-2">
      {steps.map((step) => {
        const shown = step.step === view
        const style = `flex min-w-0 items-center justify-center rounded-input px-2 text-center text-sm leading-notes ${compact ? 'min-h-9' : 'min-h-10'} ${
          shown ? 'bg-bg-neutral font-bold text-forest' : 'text-ink-2 hover:bg-bg-neutral'}`
        return step.viewable ? (
          <a
            key={step.step}
            href={step.href}
            aria-current={shown ? 'step' : undefined}
            className={`${style} no-underline focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright`}
            title={step.summary}
            onClick={(event) => {
              if (
                event.button !== 0 ||
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey
              )
                return
              event.preventDefault()
              onPick(step.step, step.href)
            }}
          >
            {monthStepLabel(step.step, step.label, uiText)}
          </a>
        ) : (
          <span key={step.step} className={style} title={step.summary}>
            {monthStepLabel(step.step, step.label, uiText)}
          </span>
        )
      })}
    </nav>
  )
}
