import { useI18n } from "../../i18n"
import { correctionTimestamp } from '../../lib/correctionPresentation'
import { Tooltip, TooltipTrigger, TooltipContent } from '../ui/tooltip'

export function CorrectionTimestamp({ value }: { value: string | null | undefined }) {
  const { t: uiText } = useI18n()
  if (!value) return <span>{uiText("未提供", "Unavailable")}</span>
  return <Tooltip><TooltipTrigger render={<time dateTime={value} tabIndex={0} className="cursor-help whitespace-nowrap focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"/>}>{correctionTimestamp(value)}</TooltipTrigger>
    <TooltipContent className="max-w-[85vw] break-all">{uiText("原始时间：", "Original time:")}{value}</TooltipContent></Tooltip>
}
