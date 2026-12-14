










import { useI18n } from "../i18n"
import { Input } from './ui/input'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from './ui/select'
import { METHOD_CN, RESIDUAL_RATE_MAX } from '../api/labels'
import type { Method } from '../api/labels'
import { InfoTip } from './ui/InfoTip'

 
 
export type { Method }
export { METHOD_CN }

function MethodTip() {
  const { t: uiText } = useI18n()
  return (
    <InfoTip label={uiText("折旧方法说明", "Depreciation methods")}>
      <ol className="m-0 list-decimal space-y-1.5 pl-4 leading-notes">
        <li>{uiText("直线法：按使用年限分摊，末期可因尾差调整", "Straight-line spreads cost over the useful life. The final charge may include rounding.")}</li>
        <li>{uiText("双倍余额递减：前期计提较多", "Double declining balance charges more in the early years.")}</li>
        <li>{uiText("残值率：期末残值占原价比例", "Residual value as a percentage of original cost")}</li>
      </ol>
    </InfoTip>
  )
}

const YEARS = [1, 2, 3, 4, 5, 6, 8, 10]





export const isResidualValid = (value: string) =>
  /^[0-9]+(\.[0-9]+)?$/.test(value) && Number(value) <= RESIDUAL_RATE_MAX

export function MethodYears({ method, lifeMonths, residual, onMethod, onLifeMonths, onResidual }: {
  method: Method | null; lifeMonths: number | null; residual: string | null
  onMethod: (m: Method) => void
  onLifeMonths: (months: number) => void
  onResidual: (r: string) => void
}) {
  const { t: uiText } = useI18n()
  const methods = (Object.keys(METHOD_CN) as Method[]).map(value => ({
    value, label: uiText(METHOD_CN[value], value === 'straight_line' ? 'Straight-line' : 'Double declining balance'),
  }))
  const years = YEARS.map(y => ({ value: String(y * 12), label: uiText(`${y} 年`, y === 1 ? '1 year' : `${y} years`) }))
  const rOk = residual === null || isResidualValid(residual)
  const lifeValue = lifeMonths === null ? null : String(lifeMonths)
  const yearItems = lifeValue !== null && !years.some(item => item.value === lifeValue)
    ? [...years, { value: lifeValue, label: uiText(`${lifeMonths} 个月`, lifeMonths === 1 ? "1 month" : `${lifeMonths} months`) }]
    : years
  return (
    <>
      <Select wrapLabels items={methods} value={method}
              onValueChange={(v) => typeof v === 'string' && onMethod(v as Method)}>
        <SelectTrigger aria-label={uiText("折旧方法", "Depreciation method")} className={uiText("w-44 max-w-full", "w-60 max-w-full")}><SelectValue placeholder={uiText("按政策", "Use policy")} /></SelectTrigger>
        <SelectContent>
          {methods.map((m) => (
            <SelectItem key={m.value} value={m.value}>{m.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Select wrapLabels items={yearItems} value={lifeValue}
              onValueChange={(v) => typeof v === 'string' && onLifeMonths(Number(v))}>
        <SelectTrigger aria-label={uiText("折旧年限", "Useful life in years")} className={uiText("w-24 max-w-full", "w-32 max-w-full")}><SelectValue placeholder={uiText("按政策", "Use policy")} /></SelectTrigger>
        <SelectContent>
          {yearItems.map((y) => (
            <SelectItem key={y.value} value={y.value}>{y.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      <span className="inline-flex items-center gap-1.5">
        <Input aria-label={uiText("残值率", "Residual value rate")} aria-invalid={!rOk || undefined} inputMode="decimal"
               value={residual ?? ''} placeholder={residual === null ? uiText("按政策", "Use policy") : undefined}
               className="w-20"
               onChange={(e) => onResidual(e.target.value.trim())} />
        <span className="text-tiny text-ink-3">{uiText("% 残值", "% residual value")}</span>
      </span>
      <MethodTip />
    </>
  )
}
