 

import { useI18n } from "../../i18n"
import type { Summary } from '../../api/types'

export function PeriodTag({ s }: { s: Pick<Summary, 'flow_live' | 'flow_month'> }) {
  const { t: uiText } = useI18n()
  return (
    <span className="inline-flex flex-wrap gap-x-2 text-tiny text-ink-3">
      <time dateTime={s.flow_month} className="tnum">{s.flow_month}</time>
      {s.flow_live && <span>{uiText("进行中", "In progress")}</span>}
    </span>
  )
}

export function AsOfTag({ s }: { s: Pick<Summary, 'as_of'> }) {
  const { t: uiText } = useI18n()
  return <span className="text-min text-ink-3 tnum">{uiText("截至", "As of")} {s.as_of}</span>
}
