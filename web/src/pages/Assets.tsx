import { CakeWait } from '../components/CakeWait'

import { useI18n, type Translate } from "../i18n"
import { Fragment, useRef, useState } from 'react'

import { policyApi } from '../api/policyAssets'
import { ApiError, publicErrorMessage } from '../api/errors'
import { money } from '../lib/presentation/amount'
import { localDate } from '../lib/datePeriod'
import type {
  DurableConflictBody, DurableEstimateInput, DurableItem, DurablesSnapshot,
} from '../api/types'
import { Collapse, CollapseChevron } from '../components/Collapse'
import { STICKY_CELL, STICKY_HEAD, TableIdentity } from '../components/layout/StickyCell'
import { Banner as Alert } from '../components/layout/Banner'
import { shiftMonth } from '../lib/datePeriod'
import { DateInput } from '../components/DateInput'
import {
  Section, SectionBody, SECTION_GAP,
} from '../components/layout/Section'
import { isResidualValid, METHOD_CN, MethodYears } from '../components/MethodYears'
import { Pager, usePaged } from '../components/Pager'
import type { Method } from '../components/MethodYears'
import { MONTH_RE, MonthInput } from '../components/MonthInput'
import { useFinancialPreview } from '../hooks/useFinancialPreview'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Skeleton } from '../components/ui/skeleton'
import { useRead, useViewState } from '../api/useRead'
import { acceptRead, invalidateReadPaths, readContext } from '../api/readCache'
import { ReadNotice } from '../components/ReadNotice'
import { Field } from '../components/Field'
import { Amount } from '../components/Amount'
import {
  Table, TableBody, TableCell, TableDetail, TableHead, TableHeader, TableRow,
} from '../components/ui/table'
import { Textarea } from '../components/ui/textarea'
import { percentageText } from '../components/policy/policyValues'

function methodLabel(method: string, t: Translate) {
  return method === 'straight_line' ? t(METHOD_CN[method], 'Straight-line')
    : method === 'double_declining' ? t(METHOD_CN[method], 'Double declining balance') : method
}

const COLS = 7
const AMOUNT_COLUMN = 'hidden @min-[42rem]:table-cell'
const PERIOD_COLUMN = 'hidden @min-[60rem]:table-cell'

function AssetsRowSkeleton({ head = false }: { head?: boolean }) {
  const h = head ? 'h-3' : 'h-4'
  return (
    <div className={`flex items-center gap-3 px-4 ${
      head ? 'h-9' : 'py-2.5'}`}>
      <Skeleton className={`${h} w-28 shrink-0`} />
      <span className="flex-1" />
      {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((i) => (
        <Skeleton key={i} className={`${h} w-14 shrink-0`} />
      ))}
    </div>
  )
}

function AssetsSkeleton() {
  return (
    <div className={SECTION_GAP} aria-busy>
      <div>
        <Skeleton className="h-5 w-32" />
        <Skeleton className="mt-1.5 h-4 w-64" />
      </div>
      <div>
        <AssetsRowSkeleton head />
        {[0, 1, 2, 3, 4].map((i) => <AssetsRowSkeleton key={i} />)}
      </div>
    </div>
  )
}

export function AssetsPage() {
  const { t: uiText } = useI18n()
  const durables = useRead('/api/durables', policyApi.durables)
  const snap = durables.data
  const [err, setErr] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  if (durables.error && !snap) {
    return <ReadNotice error={durables.failure ?? durables.error} retry={durables.retry} />
  }
  if (!snap) return <AssetsSkeleton />
  const unit = snap.items[0]?.ccy
  const commonUnit = unit && snap.items.every(item => item.ccy === unit) ? unit : undefined

  if (snap.policy.treatment === 'expense' && !snap.items.length) {
    return (
      <Section>
        <SectionBody>
          <ReadNotice error={durables.failure ?? durables.error} retained retry={durables.retry} />
          <p className="m-0 text-sm text-ink-3">
            {uiText("大件购置计入当期费用。", "Large purchases are expensed immediately.")}
          </p>
        </SectionBody>
      </Section>
    )
  }

  return (
    <div className={SECTION_GAP}>
      <h1 className="sr-only">{uiText("固定资产台账", "Fixed asset register")}</h1>
      {!snap.items.length && <p className="m-0 text-sm text-ink-3">{uiText("暂无固定资产。可在核对购置交易时登记。", "No assets registered. Register an asset when reviewing its purchase.")}</p>}

      <ReadNotice error={durables.failure ?? durables.error} retained retry={durables.retry} />
      {msg && <Alert tone="ok">{msg}</Alert>}
      {err && <Alert tone="bad">{err}</Alert>}

      {snap.items.length > 0 && (
        <Section id="assets-table">
          <SectionBody>
            <Table density="reading" scrollLabel={uiText("固定资产台账", "Fixed asset register")}>
              <TableHeader>
                <TableRow>
                  <TableHead className={STICKY_HEAD}><TableIdentity width="narrow">{uiText("名称", "Asset")}</TableIdentity></TableHead>
                  <TableHead>{uiText("净值", "Net book value")}{commonUnit && <span className="ml-1 text-min font-normal text-ink-3">{commonUnit}</span>}</TableHead>
                  <TableHead className={AMOUNT_COLUMN}>{uiText("原值", "Cost")}</TableHead>
                  <TableHead className={PERIOD_COLUMN}>{uiText("购于", "Purchased")}</TableHead>
                  <TableHead className={AMOUNT_COLUMN}>{uiText("月折旧", "Monthly depreciation")}</TableHead>
                  <TableHead className={PERIOD_COLUMN}>{uiText("已折旧月数", "Months depreciated")}</TableHead>
                  <TableHead className={AMOUNT_COLUMN}>{uiText("累计折旧", "Total depreciation")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {snap.items.map((it) => {
                  const isOpen = open === it.id
                  return (
                    <Fragment key={it.id}>
                      <TableRow className="group focus-within:outline-none">
                        <TableCell className={`${STICKY_CELL} font-bold text-ink`}>
                          <button type="button" data-asset-toggle={it.id} aria-expanded={isOpen}
                            aria-controls={`asset-details-${it.id}`} onClick={() => setOpen(isOpen ? null : it.id)}
                            className="block rounded-input text-left cursor-pointer focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none">
                            <TableIdentity width="narrow"><span className="inline-flex items-center gap-1"><CollapseChevron open={isOpen} className="size-3.5 shrink-0" />{it.name}</span></TableIdentity>
                          </button>
                          {it.segments.length > 1 && <Badge variant="mut">{uiText("折旧已调整", "Depreciation adjusted")}</Badge>}
                        </TableCell>
                        <TableCell><Amount value={it.net} ccy={commonUnit ? undefined : it.ccy} tone="none" /></TableCell>
                        <TableCell className={AMOUNT_COLUMN}><Amount value={it.cost} ccy={commonUnit ? undefined : it.ccy} tone="none" /></TableCell>
                        <TableCell className={PERIOD_COLUMN}>{it.date.slice(0, 7)}</TableCell>
                        <TableCell className={AMOUNT_COLUMN}><Amount value={it.monthly} ccy={commonUnit ? undefined : it.ccy} tone="none" /></TableCell>
                        <TableCell className={PERIOD_COLUMN}>{it.k}</TableCell>
                        <TableCell className={AMOUNT_COLUMN}><Amount value={it.accum} ccy={commonUnit ? undefined : it.ccy} tone="none" /></TableCell>
                      </TableRow>
                      <TableRow className="hover:bg-transparent focus-within:outline-none">
                        <TableCell colSpan={COLS}
                                   className="bg-bg p-0 text-left first:pl-0 last:pr-0">
                          <TableDetail id={`asset-details-${it.id}`}><Collapse open={isOpen}>
                            <ItemDetail it={it} snap={snap} canRead={!durables.busy && !durables.failure}
                                        onSaved={(m) => { setMsg(m); setErr(null) }}
                                        onErr={(m) => { setErr(m); setMsg(null) }}
                                        onConflict={(doc) => {
                                          invalidateReadPaths('/api/durables')
                                          acceptRead('/api/durables', doc)
                                        }} />
                          </Collapse></TableDetail>
                        </TableCell>
                      </TableRow>
                    </Fragment>
                  )
                })}
              </TableBody>
            </Table>
          </SectionBody>
        </Section>
      )}
    </div>
  )
}

type EstimateDraft = {
  eff?: string; decided?: string; method?: Method; lifeMonths?: number; residual?: string; reason?: string
}

function ItemDetail({ it, snap, canRead, onSaved, onErr, onConflict }: {
  it: DurableItem
  snap: DurablesSnapshot
  canRead: boolean
  onSaved: (msg: string) => void
  onErr: (msg: string) => void
  onConflict: (doc: DurablesSnapshot) => void
}) {
  const { t: uiText } = useI18n()
  const [draft, setDraft] = useViewState<EstimateDraft>('assets.estimate:' + it.id, {})
  const { eff = snap.earliest_effective, decided = '', method: methodEdit, lifeMonths: lifeEdit,
    residual: residualEdit, reason = '' } = draft
  const edit = (patch: EstimateDraft) => setDraft(old => ({ eff, ...old, ...patch }))
  const [busy, setBusy] = useState(false)
  const [conflictMsg, setConflictMsg] = useState<string | null>(null)
  const writing = useRef(false)
  const schedule = usePaged(it.schedule)

  const method = methodEdit ?? it.method as Method
  const lifeMonths = lifeEdit ?? it.life_months
  const residual = residualEdit ?? (percentageText(it.residual_rate)?.slice(0, -1) ?? '')
  const residualRate = residualEdit === undefined ? it.residual_rate : Number(residualEdit) / 100
  const estimate: DurableEstimateInput = {
    from: eff,
    ...(lifeMonths !== it.life_months ? { life_months: lifeMonths } : {}),
    ...(residualRate !== it.residual_rate ? { residual_rate: residualRate } : {}),
    ...(method !== it.method ? { method } : {}),
    reason: reason.trim(),
    ...(decided ? { decided_on: decided } : {}),
  }
  const changed = estimate.life_months !== undefined || estimate.method !== undefined || estimate.residual_rate !== undefined
  const limit = snap.last_issued_month ? shiftMonth(snap.last_issued_month, 1) : undefined
  const scopeError = limit && MONTH_RE.test(eff) && eff < limit
    ? uiText(`最早可选 ${limit}。`, `Choose ${limit} or later.`) : undefined
  const valid = MONTH_RE.test(eff) && !scopeError
    && Number.isInteger(lifeMonths) && lifeMonths > 0
    && isResidualValid(residual)
  const input = { id: it.id, revision: snap.rev, estimate }
  const preview = useFinancialPreview(canRead && changed && valid ? { key: JSON.stringify(input), input } : null,
    async ({ id, estimate }) => {
      const result = await policyApi.durablePreview(id, estimate)
      if (result.id !== id || result.effective_from !== estimate.from || typeof result.can_save !== 'boolean'
          || (result.can_save ? result.save_blocker !== null : !result.save_blocker
            || typeof result.save_blocker.field !== 'string' || typeof result.save_blocker.detail !== 'string'))
        throw new ApiError(0, uiText('折旧试算不完整。', 'Depreciation preview incomplete.'))
      return result
    })
  const ready = preview.ready
  const pv = ready?.value ?? null
  const canSave = Boolean(ready && pv?.can_save && !busy && canRead)
  const blocker = pv?.save_blocker
  const needsDate = eff < localDate().slice(0, 7)
  const dateError = blocker?.field === 'decided_on' || blocker?.field === 'from'
    ? uiText('决议日不能晚于生效月。', 'The decision date must be in or before the effective month.') : undefined

  const save = () => {
    if (!ready || !canSave || writing.current || !preview.canSubmit()) return
    const approved = ready.input
    const owner = readContext()
    writing.current = true
    setBusy(true)
    setConflictMsg(null)
    policyApi.putDurableEstimate(approved.id, approved.revision, approved.estimate)
      .then(() => {
        if (owner !== readContext()) return
        setDraft(old => old === draft ? {} : old)
        onSaved(uiText(`${it.name} 的调整自 ${approved.estimate.from} 起生效`, `${it.name} updated from ${approved.estimate.from}`))
      })
      .catch((e: ApiError) => {
        if (owner !== readContext()) return
        const body = e.body as DurableConflictBody | null
        if (e.status === 409 && body?.doc) {
          setConflictMsg(uiText('资产已更新，请核对后重试。', 'The asset changed. Review it and try again.'))
          onConflict(body.doc)
        } else {
          onErr(publicErrorMessage(e, uiText('折旧调整未保存。', 'Depreciation changes were not saved.')))
        }
      })
      .finally(() => { writing.current = false; setBusy(false) })
  }

  return (
    <div className="my-3 flex min-w-0 flex-col gap-3 px-3 py-2">
      <dl className="m-0 grid grid-cols-2 gap-x-3 gap-y-2 text-sm @min-[42rem]:flex @min-[42rem]:flex-wrap @min-[42rem]:gap-x-6 [&_dt]:text-min [&_dt]:text-ink-3 [&_dd]:m-0">
        <div className="@min-[42rem]:hidden"><dt>{uiText("原值", "Cost")}</dt><dd><Amount value={it.cost} ccy={it.ccy} align="none" tone="none"/></dd></div>
        <div className="@min-[42rem]:hidden"><dt>{uiText("月折旧", "Monthly depreciation")}</dt><dd><Amount value={it.monthly} ccy={it.ccy} align="none" tone="none"/></dd></div>
        <div className="@min-[42rem]:hidden"><dt>{uiText("累计折旧", "Total depreciation")}</dt><dd><Amount value={it.accum} ccy={it.ccy} align="none" tone="none"/></dd></div>
        <div className="@min-[60rem]:hidden"><dt>{uiText("购于", "Purchased")}</dt><dd>{it.date.slice(0, 7)}</dd></div>
        <div className="@min-[60rem]:hidden"><dt>{uiText("已折旧月数", "Months depreciated")}</dt><dd>{it.k}</dd></div>
        <div><dt>{uiText("折旧方法", "Method")}</dt><dd>{methodLabel(it.method, uiText)}</dd></div>
        <div><dt>{uiText("使用年限", "Useful life")}</dt><dd>{it.life_months} {uiText("个月", "months")}</dd></div>
        <div><dt>{uiText("残值率", "Residual value")}</dt><dd>{percentageText(it.residual_rate)}</dd></div>
        {it.dep_end && <div><dt>{uiText("计提至", "Depreciated through")}</dt><dd><time dateTime={it.dep_end}>{it.dep_end}</time></dd></div>}
      </dl>

      {conflictMsg && <Alert tone="warn">{conflictMsg}</Alert>}

      <details id={`asset-schedule-${it.id}`}>
        <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">
          {uiText("逐期折旧明细", "Depreciation by period")} <span className="ml-2 text-min text-ink-3">{it.schedule.length} {uiText("期", "periods")}</span>
        </summary>

        <div className="mt-2 max-w-sm">
          <Table density="reading" scrollLabel={uiText("固定资产折旧计划", "Depreciation schedule")} height="content">
            <TableHeader>
              <TableRow>
                <TableHead className="text-left">{uiText("期间", "Period")}</TableHead>
                <TableHead>{uiText("折旧额", "Depreciation charge")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {schedule.rows.map((r) => (
                <TableRow key={r.month}>
                  <TableCell className="text-left tnum">{r.month}</TableCell>
                  <TableCell><Amount value={r.amount} ccy={it.ccy} tone="none" /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Pager {...schedule.pager} unit="period" className="pt-2.5"
                 topId={`asset-schedule-${it.id}`} />
        </div>
      </details>

      <details>
        <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("调整折旧", "Adjust depreciation")}</summary>
        <fieldset disabled={busy} className="m-0 mt-3 flex min-w-0 flex-col gap-3 border-0 p-0">
          <div role="group" aria-label={uiText("生效月与折旧设置", "Effective month and depreciation terms")} className="flex flex-wrap items-end gap-3">
            <Field label={uiText("生效月份", "Effective month")} error={scopeError}>
              <MonthInput value={eff} min={limit} onChange={value => edit({ eff: value })} placeholder={uiText("生效月份", "Effective month")} />
            </Field>
            <Field label={needsDate ? uiText("决议日", "Decision date") : uiText("决议日（选填）", "Decision date (optional)")} error={dateError}>
              <DateInput label={uiText("决议日", "Decision date")} value={decided} max={localDate()} clearable onChange={value => edit({ decided: value })}/>
            </Field>
          </div>
          <div className="flex flex-wrap items-center gap-3 [&>button:first-of-type]:w-40 [&:lang(en)>button:first-of-type]:w-60 [&>button]:max-w-full">
            <MethodYears method={method} lifeMonths={lifeMonths} residual={residual}
                         onMethod={value => edit({ method: value })} onLifeMonths={value => edit({ lifeMonths: value })}
                         onResidual={value => edit({ residual: value })} />
          </div>
          {preview.error && <Alert tone="bad">
            {preview.error} <Button size="sm" variant="outline" onClick={preview.retry}>{uiText("重试试算", "Retry preview")}</Button>
          </Alert>}
          {preview.pending && <CakeWait compact label={uiText("正在试算…", "Calculating…")} />}
          {pv && <div className="space-y-2 text-sm">
            <p className="m-0 flex flex-wrap items-baseline gap-x-3 font-bold">{uiText("折旧试算", "Depreciation preview")}
              <span className="text-min font-normal text-ink-3">{uiText(`影响 ${pv.months_changed} 期`, pv.months_changed === 1 ? '1 period affected' : `${pv.months_changed} periods affected`)}</span>
            </p>
            <dl className="m-0 grid gap-x-4 gap-y-1 sm:grid-cols-[auto_1fr]">
              <dt className="text-ink-3">{uiText("生效月折旧", "Depreciation in effective month")}</dt><dd className="m-0 flex flex-wrap gap-x-2">
                <span>{uiText("原", "Previous")} <Amount value={pv.monthly_before} ccy={it.ccy} align="none" tone="none"/></span>
                <span>{uiText("调整后", "After")} <Amount value={pv.monthly_after} ccy={it.ccy} align="none" tone="none"/></span>
              </dd>
              {pv.last_period_before !== pv.last_period_after && <>
                <dt className="text-ink-3">{uiText("折旧结束月", "Last depreciation month")}</dt>
                <dd className="m-0">{pv.last_period_before ?? '—'} → {pv.last_period_after ?? '—'}</dd>
              </>}
            </dl>
          </div>}
          <Field label={blocker?.field === 'reason'
            ? uiText('调整理由（至少 5 字）', 'Reason (at least 5 characters)')
            : uiText("调整理由", "Reason for change")}>
            <Textarea className="h-16" value={reason} onChange={(e) => edit({ reason: e.target.value })} />
          </Field>
          {blocker && !['reason', 'from', 'decided_on'].includes(blocker.field) && <Alert tone="warn">{blocker.detail}</Alert>}
          <div className="flex flex-wrap gap-2">
            <Button disabled={!canSave} loading={busy} onClick={save}>{uiText("确认调整", "Confirm changes")}</Button>
            {Object.keys(draft).length > 0 && <Button variant="outline" onClick={() => {
              setDraft({})
              setConflictMsg(null)
            }}>{uiText("放弃草稿", "Discard draft")}</Button>}
          </div>
        </fieldset>
      </details>

      {it.segments.length > 1 && (
        <details>
          <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("历次折旧设置", "Depreciation terms")}</summary>
          <div className="mt-2 flex flex-col gap-1">
            {it.segments.map((s, i) => (
              <p key={i} className="m-0 flex flex-wrap gap-x-3 gap-y-1 text-min text-ink-3">
                <span>{uiText("自", "From")} {s.from_month}</span>
                <span>{methodLabel(s.method, uiText)}</span>
                <span>{s.life_months} {uiText("期", "periods")}</span>
                <span>{uiText("残值", "Residual value")} {percentageText(s.residual_rate)}</span>
                <span>{uiText("首期折旧", "First period")} {money(s.monthly)}</span>
              </p>
            ))}
          </div>
        </details>
      )}

      {it.estimates.length > 0 && (
        <details>
          <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("调整记录", "Adjustment history")}</summary>
          <div className="mt-2 flex flex-col gap-2">
            {it.estimates.map((e, i) => (
              <div key={i} className="space-y-1 text-min text-ink-3">
                <p className="m-0 flex flex-wrap gap-x-3 gap-y-1">
                  {e.decided_on && <span>{uiText("决定于", "Decided on")} {e.decided_on}</span>}
                  <span>{uiText("生效", "Effective")} {e.from}</span>
                  {e.life_months != null && <span>{e.life_months} {uiText("期", "periods")}</span>}
                  {e.method && <span>{methodLabel(e.method, uiText)}</span>}
                  {e.residual_rate != null && <span>{uiText("残值", "Residual value")} {percentageText(e.residual_rate)}</span>}
                </p>
                <p className="m-0 whitespace-pre-wrap text-ink-2">{e.reason}</p>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}
