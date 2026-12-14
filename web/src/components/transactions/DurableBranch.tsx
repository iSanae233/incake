import { CakeWait } from '../CakeWait'
import { useI18n } from "../../i18n"
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { ApiError } from '../../api/errors'
import { RESIDUAL_RATE_MAX } from '../../api/labels'
import { queueApi, type DurablePreviewProjection } from '../../api/queue'
import { readContext, subscribeReads } from '../../api/readCache'
import type { Decision, DurableDraftPreview, QueueGroup } from '../../api/types'
import { Amount } from '../Amount'
import { Field } from '../Field'
import { MethodYears, isResidualValid, type Method } from '../MethodYears'
import { Button } from '../ui/button'
import { Input } from '../ui/input'

function DepreciationSummary({ preview: p }: { preview: DurableDraftPreview }) {
  const { t: uiText } = useI18n()
  const amount = (value: number) => <Amount value={value} weight="normal" tone="none" align="none" />
  return (
    <div className="space-y-1">
      <p className="m-0 font-bold text-ink">{p.estimated ? uiText("折旧试算（估算）", "Estimated depreciation") : uiText("折旧试算", "Preview depreciation")}</p>
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        <span>{uiText("成本", "Cost")} {amount(p.cost)} {p.ccy}</span>
        {p.original_amount && p.original_ccy && <>
          <span>{p.fx_components?.length ? uiText("商户原价", "Original merchant price") : uiText("原支出", "Original expense")} <Amount raw={p.original_amount} ccy={p.original_ccy} tone="none" weight="normal" align="none" /></span>
          {p.fx_rate && <span>{p.fx_date} {p.estimated ? uiText("参考汇率", "Reference rates") : uiText("计价汇率", "Valuation rate")} <span className="tnum">{p.fx_rate}</span></span>}
        </>}
      </div>
      {p.fx_components && p.fx_components.length > 0 && (
        <ul className="m-0 list-none space-y-1 p-0" data-durable-funding>
          {p.fx_components.map(part => (
            <li key={part.currency} className="flex flex-wrap gap-x-3 gap-y-1">
              <span>{uiText("消费", "Purchase")} <Amount raw={part.amount} ccy={part.currency} tone="none" weight="normal" align="none" /></span>
              {part.currency !== p.ccy && <>
                <span>{part.fx_date} {part.fx_basis === 'estimate' ? uiText("参考汇率", "Reference rates") : uiText("计价汇率", "Valuation rate")} <span className="tnum">{part.rate}</span></span>
                <span>{uiText("折算", "Converted")} <Amount raw={part.cost} ccy={p.ccy} tone="none" weight="normal" align="none" /></span>
              </>}
            </li>
          ))}
        </ul>
      )}
      <p className="m-0 flex flex-wrap gap-x-3 gap-y-1">
        <span>{uiText("共", "Total")} {p.period_count} {uiText("期", "periods")}</span>
        <span>{p.first_period.slice(0, 7)}
          {p.last_period !== p.first_period && <> {uiText("至", "to")} {p.last_period.slice(0, 7)}</>}
        </span>
      </p>
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        {p.period_amounts_vary
          ? <><span>{uiText("首期", "First period")} {amount(p.first_amount)} {p.ccy}</span><span>{uiText("末期", "Final period")} {amount(p.last_amount)} {p.ccy}</span>
              <span>{uiText("各期金额不全相同", "Amounts vary by period")}</span></>
          : <span>{p.period_count === 1 ? uiText("折旧", "Depreciation") : uiText("每期", "Per period")} {amount(p.first_amount)} {p.ccy}</span>}
        <span>{uiText("期末残值", "Residual value")} {amount(p.residual)} {p.ccy}</span>
      </div>
    </div>
  )
}

const residualPercent = new Intl.NumberFormat('en-US', {
  useGrouping: false, maximumSignificantDigits: 15
})

export function DurableBranch({
  group, month, queueRev, projection, decision, onDecide, disabled, nameError, rawResidual, onResidual
}: {
  group: QueueGroup
  month: string
  queueRev: string
  projection?: DurablePreviewProjection
  decision: Decision
  onDecide: (d: Decision) => void
  disabled?: boolean
  nameError?: string
  rawResidual: string | null
  onResidual: (raw: string) => void
}) {
  const { t: uiText } = useI18n()
  const d = decision
  const issue = group.actions.durable_issue
  const waitingForRate = issue?.code === 'missing_rate' && group.actions.allowed.includes('durable')
  const capitalizationBlocked = !group.actions.allowed.includes('durable') || Boolean(issue && !waitingForRate)
  const defaultName = group.default_durable_name
  const residualReady = rawResidual === null || isResidualValid(rawResidual)
  const context = useSyncExternalStore(subscribeReads, readContext)
  const [retry, setRetry] = useState(0)
  const [adjusting, setAdjusting] = useState(rawResidual !== null)
  const projected = projection !== undefined
  const { locator = '', correction_id = '', draft_revision = '' } = projection ?? {}
  const canPreview = adjusting && d.durable === true && !capitalizationBlocked && residualReady
  const {
    durable_method: method = null,
    durable_life_months: life = null,
    durable_residual_rate: residual = null
  } = d
   
   
  const request = useMemo(() => canPreview ? {
    month, group, context,
    projection: projected ? { locator, correction_id, draft_revision } : undefined,
    decision: { durable_method: method, durable_life_months: life, durable_residual_rate: residual }
  } : null, [canPreview, month, group, context, queueRev, retry, projected,
    locator, correction_id, draft_revision, method, life, residual])
  const [result, setResult] = useState<{
    request: NonNullable<typeof request>
    preview?: DurableDraftPreview
    error?: string
    unpriced?: boolean
  } | null>(null)

  useEffect(() => {
    if (!request) return
    const abort = new AbortController()
    const current = () => !abort.signal.aborted && readContext() === request.context
    const timer = window.setTimeout(() => {
      void queueApi.durableDraftPreview(
        request.month, request.group.id, request.decision, abort.signal, request.projection
      )
        .then(preview => {
          if (current()) setResult({ request, preview })
        })
        .catch((error: unknown) => {
          if (!current()) return
          const body = error instanceof ApiError ? error.body as { code?: string } | null : null
          if (body?.code === 'missing_rate') setResult({ request, unpriced: true })
          else setResult({ request, error: error instanceof ApiError ? error.detail : '折旧试算失败，请重试。' })
        })
    }, 160)
    return () => {
      window.clearTimeout(timer)
      abort.abort()
    }
  }, [request])

  const currentResult = result?.request === request ? result : null
  const preview = currentResult?.preview
  const defaults = group.durable_defaults
  const saved = group.durable_preview
  const displayedMethod = (method ?? preview?.method ?? defaults?.method ??
    (group.decision.durable_method == null ? saved?.method : null) ?? null) as Method | null
  const displayedLife = life ?? preview?.life_months ?? defaults?.life_months ??
    (group.decision.durable_life_months == null ? saved?.life_months : null) ?? null
  const displayedRate = residual ?? preview?.residual_rate ?? defaults?.residual_rate ??
    (group.decision.durable_residual_rate == null ? saved?.residual_rate : null)
  const shownResidual = rawResidual ?? (displayedRate == null ? null : residualPercent.format(displayedRate * 100))

  return (
    <div className="mt-3.5 space-y-3">
      {issue && !waitingForRate && <p className="m-0 text-min text-ink-3">{issue.detail}</p>}
      {d.durable === true && (
        <>
          <div className="max-w-xs">
            <Field label={uiText("资产名称", "Asset name")} error={nameError}>
              <Input placeholder={uiText("资产名称", "Asset name")} disabled={disabled}
                value={d.durable_name ?? defaultName ?? ''}
                onChange={(e) => onDecide({ durable_name: e.target.value })} />
            </Field>
          </div>
          <details open={adjusting} onToggle={event => setAdjusting(event.currentTarget.open)} data-adjust-depreciation>
            <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
              {uiText("调整折旧", "Edit depreciation")}
            </summary>
            <fieldset disabled={disabled} className="mt-3 flex flex-wrap items-start gap-2 border-0 p-0">
              <MethodYears method={displayedMethod} lifeMonths={displayedLife} residual={shownResidual}
                onMethod={(m) => onDecide({ durable_method: m })}
                onLifeMonths={(months) => onDecide({ durable_life_months: months })}
                onResidual={onResidual} />
            </fieldset>
            <div className="mt-3 min-h-5 text-min leading-notes text-ink-2" role="status" data-durable-preview>
              {!residualReady && <p className="m-0 text-neg">{uiText("请输入 0～", "Enter a residual value rate from 0 to ")}{RESIDUAL_RATE_MAX} {uiText("之间的残值率。", ".")}</p>}
              {request && !currentResult && <CakeWait compact label={uiText("正在试算折旧…", "Calculating depreciation…")} />}
              {preview && <DepreciationSummary preview={preview} />}
              {currentResult?.unpriced && <p className="m-0">{uiText("折旧金额按正式计价后确定。", "Depreciation will be finalized at valuation.")}</p>}
              {currentResult?.error && (
                <div className="flex flex-wrap items-center gap-2">
                  <p className="m-0 text-neg">{currentResult.error}</p>
                  <Button type="button" variant="outline" size="compact" disabled={disabled}
                    onClick={() => setRetry(attempt => attempt + 1)}>{uiText("重试试算", "Retry preview")}</Button>
                </div>
              )}
            </div>
          </details>
        </>
      )}
      {waitingForRate && d.durable === true && (
        <p role="status" className="m-0 text-min text-warn" data-durable-pricing>
          {projection
            ? `${issue.detail} 请在更正流程补齐计价依据。`
            : group.decision.durable === true
              ? uiText("固定资产登记已保存，金额待结账计价后确定。", "Asset saved. Its value will be determined at closing.")
              : uiText("可以先确认固定资产登记，金额待结账计价后确定。", "Register the asset now. Its value will be determined at closing.")}
          {saved?.estimated && !(adjusting && preview) && (
            <> {uiText("成本估算", "Estimated cost")} <Amount value={saved.cost} ccy={saved.ccy} align="none" tone="none" />。</>
          )}
        </p>
      )}
    </div>
  )
}
