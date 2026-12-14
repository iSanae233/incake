



import { useI18n } from "../i18n"
import { useState } from 'react'

import { RECONCILE_REASON_CN, reconcilePrevCn, reconcileReasonCn } from '../api/labels'
import type { ReconcileInvalid, ReconcileReason, ReconcileView } from '../api/types'
import { Collapse, CollapseChevron } from './Collapse'

 
const REASONS: ReconcileReason[] = ['removed', 'replaced', 'changed']

export function ReconcileLine({ kept, invalidated, new: added, retired, byReason, items }: {
   
  kept?: number
   
  invalidated?: number
   
  new?: number
   
  retired?: number
   
  byReason?: ReconcileView['by_reason']
   
  items?: ReconcileInvalid[]
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  if (kept == null || invalidated == null || added == null) return null

   
  const expandable = invalidated > 0 && Boolean(items || byReason)
   
  const why = REASONS.filter((r) => (byReason?.[r] ?? 0) > 0)
    .map((r) => `${RECONCILE_REASON_CN[r]} ${byReason![r]} 条`).join('、')
  const line = (
    <span className="flex flex-wrap gap-x-3 gap-y-1">
      <span>{uiText("保留", "Kept")} {kept} {uiText("条确认", "confirmations")}</span>
      <span className={invalidated > 0 ? 'text-warn' : undefined}>
        {invalidated} {uiText("条原确认已失效", "prior confirmations expired")}
      </span>
      <span>{uiText("新增", "Added")} {added} {uiText("条", "items")}</span>
      {retired != null && <span>{retired} {uiText("条已无需确认", "no longer need confirmation")}</span>}
    </span>
  )

  return (
    <div data-reconcile className="mt-1.5">
      {expandable ? (
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
                className="flex cursor-pointer items-center gap-1 text-left text-sm text-ink-2 tnum">
          <CollapseChevron open={open} className="size-3.5 text-ink-3" />
          {line}
        </button>
      ) : (
        <p className="m-0 text-sm text-ink-2 tnum">{line}</p>
      )}
      {expandable && (
        <Collapse open={open}>
          <div data-reconcile-detail className="mt-2 pl-4">
            {why && <p className="m-0 text-min text-ink-3">{uiText("失效原因：", "Reason: ")}{why}</p>}
            <ul className="mt-1.5 mb-0 flex list-none flex-col gap-1 p-0">
              {items?.map((r) => {
                const was = reconcilePrevCn(r.prev)
                return (
                  <li key={`${r.kind}-${r.id}`} data-reconcile-item
                      className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-min">
                    <span className="break-all text-ink-2 tnum">{r.id}</span>
                    <span className="text-ink-3">{r.kind === 'override' ? uiText("改判", "Change decision") : uiText("确认", "Confirm")}</span>
                    {r.source && <span className="break-all text-ink-2">{uiText("来源：", "Source: ")}{r.source}</span>}
                    <span className="text-ink-3">{reconcileReasonCn(r.reason)}</span>
                    {was && <span className="text-ink-2">{uiText("原来记为「", "Previously recorded as “")}{was}」</span>}
                  </li>
                )
              })}
            </ul>
          </div>
        </Collapse>
      )}
    </div>
  )
}
