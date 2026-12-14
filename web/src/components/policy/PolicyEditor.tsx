import { CakeWait } from '../CakeWait'
import { useI18n, type Translate } from "../../i18n"
import { useEffect, useRef, useState } from 'react'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { corrections } from '../../api/corrections'
import { policyApi } from '../../api/policyAssets'
import type { PolicyCatalog, PolicyCatalogItem, PolicyDecisionReceipt, PolicyInputValue, PolicyProposal } from '../../api/policyTypes'
import { readContext, invalidateReadPaths, readPath } from '../../api/readCache'
import { useRead } from '../../api/useRead'
import { useFinancialPreview } from '../../hooks/useFinancialPreview'
import { localDate } from '../../lib/datePeriod'
import { enterSubmits } from '../../lib/form'
import { Field } from '../Field'
import { MonthInput, MONTH_RE } from '../MonthInput'
import { DateInput } from '../DateInput'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'
import { Textarea } from '../ui/textarea'
import { PolicyPreviewFacts, PolicyValue, policyDetail, treatmentEnglish } from './PolicyFacts'
import { applicationBasis, emptyBasis, PolicyBasisFields } from './PolicyBasisFields'
import { policyChoiceLabel, policyItemLabel, policyUnitLabel } from '../../lib/policyLanguage'
import { decimalText, percentageText, ratioFromPercent } from './policyValues'

type FieldDraft = string | Record<string, string>
type DraftValues = Record<string, FieldDraft>
type PreviewInput = { rev: string; viewedMonth: string; proposal: PolicyProposal }
const ratio = /^-?(?:\d+(?:\.\d*)?|\.\d+)$/
const amount = /^(?:0|[1-9][0-9]*)(?:\.([0-9]+))?$/


function currencyText(item: PolicyCatalogItem, edit: FieldDraft | undefined): Record<string, string> {
  if (item.editor?.type !== 'currency_amounts') return {}
  const raw = item.effective_value
  const before = raw !== null && typeof raw === 'object' && !Array.isArray(raw)
    ? Object.fromEntries(Object.entries(raw).map(([currency, value]) => [currency, decimalText(value)]))
    : typeof raw === 'string' || typeof raw === 'number'
      ? { [item.editor.required_currency]: decimalText(raw) }
      : {}
  return { ...before, ...(typeof edit === 'object' ? edit : {}) }
}

function proposalValue(item: PolicyCatalogItem, edit: FieldDraft): PolicyInputValue | undefined {
  const spec = item.editor
  if (!spec) return undefined
  if (spec.type === 'currency_amounts') {
    const entries = Object.entries(currencyText(item, edit)).filter(([, value]) => value !== '')
    if (!entries.some(([currency]) => currency === spec.required_currency)) return undefined
    for (const [currency, value] of entries) {
      const match = amount.exec(value)
      if (!spec.currencies.includes(currency) || !match || value.split('.')[0]!.length > spec.integer_digits
          || (match[1]?.length ?? 0) > spec.fraction_digits) return undefined
    }
    return Object.fromEntries(entries)
  }
  if (typeof edit !== 'string') return undefined
  if (spec.type === 'choice') return spec.options.some(option => option.value === edit) ? edit : undefined
  if (spec.type === 'integer') {
    if (!/^-?\d+$/.test(edit)) return undefined
    const value = Number(edit)
    return Number.isSafeInteger(value) && value >= spec.min && value <= spec.max ? value : undefined
  }
  if (item.key === 'fixed_assets.residual_rate') return ratioFromPercent(edit)
  if (spec.type === 'decimal') return ratio.test(edit) ? edit : undefined
  if (!edit) return spec.type === 'symbol' && spec.nullable ? null : undefined
  return /\s/u.test(edit) ? undefined : edit
}

function errorFor(item: PolicyCatalogItem, t: Translate) {
  const spec = item.editor
  switch (spec?.type) {
    case 'currency_amounts': return t(`请保留 ${spec.required_currency} 并核对金额。`, `Keep ${spec.required_currency} and check the amounts.`)
    case 'integer': return t(`请输入 ${spec.min} 至 ${spec.max} 之间的整数。`, `Enter a whole number from ${spec.min} to ${spec.max}.`)
    case 'decimal': return t('请输入十进制数。', 'Enter a decimal number.')
    case 'symbol': return t('代码不能含空格。', 'Remove spaces from the symbol.')
    default: return t('请选择有效的新值。', 'Select a valid value.')
  }
}

function ValueEditor({ item, draft, invalid, change }: {
  item: PolicyCatalogItem; draft?: FieldDraft; invalid: boolean; change: (draft: FieldDraft) => void
}) {
  const { t: uiText } = useI18n()
  const spec = item.editor
  if (!item.editable || !spec) return <Banner tone="warn">{item.availability.message ?? uiText("此项当前不可调整。", "This setting cannot be changed currently.")}</Banner>
  const isPercent = item.key === 'fixed_assets.residual_rate'
  const error = !invalid ? undefined : isPercent
    ? uiText('请输入 0 到 100 之间的百分数。', 'Enter a percentage from 0 to 100.') : errorFor(item, uiText)
  const label = policyItemLabel(item.key, item.label, uiText) + uiText('新值', ' – new value')
  if (spec.type === 'currency_amounts') {
    const values = currencyText(item, draft)
    const currencies = [...new Set([...spec.currencies, ...Object.keys(values)])]
    return <fieldset className="m-0 min-w-0 space-y-2 border-0 p-0" data-policy-currency-editor>
      <legend className="sr-only">{label}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {currencies.map(currency => {
          const available = spec.currencies.includes(currency)
          return <Field key={currency} label={currency + (currency === spec.required_currency ? uiText('（必填）', ' (required)') : '')}
                        error={!available && values[currency] ? uiText('请清空已停用币种的金额。', 'Clear the amount for the inactive currency.') : undefined}>
            <Input inputMode="decimal" value={values[currency] ?? ''}
              onChange={event => change({ ...(typeof draft === 'object' ? draft : {}), [currency]: event.target.value })}/>
          </Field>
        })}
      </div>
      {error && <p className="m-0 text-min text-neg" role="alert">{error}</p>}
    </fieldset>
  }
  const value = typeof draft === 'string' ? draft : (typeof item.effective_value === 'string'
    ? item.effective_value : decimalText(item.effective_value))
  if (isPercent) return <div className="max-w-xs"><Field label={label + ' (%)'} error={error}>
    <Input value={typeof draft === 'string' ? draft : percentageText(item.effective_value)?.slice(0, -1) ?? ''}
      inputMode="decimal" onChange={event => change(event.target.value)}/>
  </Field></div>
  const options = spec.type === 'choice' ? spec.options.map(option => ({
    ...option, label: policyChoiceLabel(option.value, option.label, uiText),
  })) : []
  if (spec.type === 'choice') return <div className="max-w-sm space-y-1">
    <p className="m-0 text-min text-ink-3">{uiText("新值", "New value")}</p>
    <Select items={options} value={value || null} onValueChange={next => { if (next !== null) change(next) }} wrapLabels>
      <SelectTrigger className="w-full" aria-label={label}><SelectValue placeholder={uiText("选择新值", "Choose a value")}/></SelectTrigger>
      <SelectContent>{options.map(option => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
    </Select>
  </div>
  const range = spec.type === 'integer' || spec.type === 'decimal'
    ? `${spec.min}–${spec.max} ${policyUnitLabel(spec.unit, uiText)}`
    : undefined
  return <div className="max-w-xs"><Field label={label} hint={range} error={error}>
    <Input value={value} inputMode={spec.type === 'integer' ? 'numeric' : spec.type === 'decimal' ? 'decimal' : undefined}
           onChange={event => change(event.target.value)}/>
  </Field></div>
}

export function PolicyEditor({ catalog, selection, initialMonth, viewBusy, onDirty, onBusy, onRemove, onCancel, onReadback, onCorrection, onConflict, onRecovery }: {
  catalog: PolicyCatalog; selection: string[]; initialMonth: string; viewBusy: boolean
  onDirty: (value: boolean) => void; onBusy: (value: boolean) => void
  onRemove: (key: string) => void; onCancel: () => void
  onReadback: (receipt: PolicyDecisionReceipt) => Promise<void>; onCorrection: (id: string) => void
  onConflict: () => void; onRecovery: () => void
}) {
  const { t: uiText } = useI18n()
  const [effective, setEffective] = useState(initialMonth)
  const [reason, setReason] = useState('')
  const [decided, setDecided] = useState('')
  const [allowPrior, setAllowPrior] = useState(false)
  const [basisDraft, setBasisDraft] = useState(emptyBasis)
  const [draft, setDraft] = useState<DraftValues>({})
  const [reviewed, setReviewed] = useState<PreviewInput | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState<PolicyDecisionReceipt | null>(null)
  const writing = useRef(false)
  const correctionKeys = useRef(new Map<string, string>())
  const dateRead = useRead(MONTH_RE.test(effective) && effective !== catalog.value_month ? readPath('/api/policy', {month: effective}) : null,
    () => policyApi.policy(effective))
  const basis = effective === catalog.value_month ? catalog : dateRead.data
  const current = basis?.value_month === effective && basis.rev === catalog.rev && !dateRead.busy && !dateRead.error && !viewBusy
  const items = new Map((basis ?? catalog).keys.map(item => [item.key, item]))
  const selected = selection.flatMap(key => items.get(key) ?? [])
  const changed = selected.filter(item => Object.hasOwn(draft, item.key))
  const active = changed.length ? changed : selected
  const supportsPrior = active.length > 0 && active.every(item => item.availability.apply_modes.includes('retrospective'))
  const frontier = catalog.last_issued_month
  const isPrior = Boolean(frontier && MONTH_RE.test(effective) && effective <= frontier)
  const earliestFixed = active.find(item => item.mode === 'opening_basis')?.availability.effective_from
  const issues = new Set(changed.filter(item => !item.editable || proposalValue(item, draft[item.key]!) === undefined).map(item => item.key))
  const isProtected = Boolean(isPrior && (catalog.archived_through && effective <= catalog.archived_through
    || frontier && (!catalog.last_closed_month || frontier > catalog.last_closed_month)))
  const eligible = catalog.policy_restatement?.eligible_keys
  const unsupportedIssued = isProtected && eligible && active.some(item => !eligible.includes(item.key))
  const basisSpec = isPrior ? undefined : changed.find(item => item.availability.application_basis?.required)?.availability.application_basis
  const basisValue = basisSpec ? applicationBasis(basisSpec.options, basisDraft, effective) : undefined
  const monthError = earliestFixed && effective !== earliestFixed ? uiText(`请选择建账月 ${earliestFixed}。`, `Choose the opening month, ${earliestFixed}.`)
    : isPrior && (!allowPrior || !supportsPrior) ? uiText('请选择可用的生效月份。', 'Choose an available month.')
    : unsupportedIssued ? uiText('请选择未出报表的月份。', 'Choose a month without an issued report.')
    : !isPrior && catalog.earliest_effective && effective < catalog.earliest_effective ? uiText(`请选择 ${catalog.earliest_effective} 或之后的月份。`, `Choose ${catalog.earliest_effective} or later.`) : undefined
  const input: PreviewInput | null = current && changed.length && issues.size === 0 && MONTH_RE.test(effective) && !monthError
    && (!basisSpec || basisValue) ? {
    rev: catalog.rev, viewedMonth: catalog.value_month,
    proposal: {
      set: Object.fromEntries(changed.map(item => [item.key, proposalValue(item, draft[item.key]!)!])),
      effective_from: effective, apply: isPrior ? 'retrospective' : 'prospective', reason, ...(decided ? {decided_on: decided} : {}),
      ...(basisValue ? {application_basis: basisValue} : {}),
    },
  } : null
  const key = input ? JSON.stringify(input) : ''
  const request = reviewed && JSON.stringify(reviewed) === key ? { key, input: reviewed } : null
  const activeRequest = useRef<PreviewInput | null>(null)
  activeRequest.current = request?.input ?? null
  useEffect(() => () => { activeRequest.current = null }, [])
  const preview = useFinancialPreview(request, async expected => {
    const owner = readContext()
    const result = await policyApi.policyPreview(expected.proposal)
    if (result.rev === expected.rev) return result
    if (activeRequest.current === expected && owner === readContext()) {
      setReviewed(null)
      setError('试算时政策已更新，草案已保留。请核对后重新试算。')
      invalidateReadPaths('/api/policy')
    }
    throw new ApiError(409, '试算时政策已更新，请重新试算。')
  })
  const receipt = preview.ready
  const result = receipt?.value
  const [acknowledged, setAcknowledged] = useState<typeof receipt>(null)
  const acknowledge = Boolean(receipt && receipt === acknowledged)
  const needsCorrection = isProtected || Boolean(result?.blocking.some(item => item.code === 'issued_policy_restatement'))
  const needPolicyReason = active.some(item => item.tier === 'policy')
  const needEstimateReason = active.some(item => item.tier === 'estimate')
  const decisionRequired = needEstimateReason && !isPrior && Boolean(catalog.genesis) && effective < localDate().slice(0, 7)
  const decisionBlocked = result?.blocking.some(item => item.code === 'estimate_decision_month')
  const decisionRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (decisionBlocked) decisionRef.current?.scrollIntoView({ block: 'center' })
  }, [decisionBlocked])
  const reasonOk = needPolicyReason ? Array.from(reason.trim()).length >= 20 : !needEstimateReason || Boolean(reason.trim())
  const canSave = Boolean(receipt && result && !needsCorrection && !result.correction && !result.blocking.length && reasonOk
    && !saved && !busy && current && (!isPrior || (result.restate?.ok && !result.restate.unavailable.length && acknowledge)))
  const canCreate = Boolean(receipt && result?.correction && isPrior && reasonOk && current && !saved && !busy)

  const edit = (action: () => void) => {
    if (writing.current || saved) return
    setError(null)
    setReviewed(null)
    onDirty(true)
    action()
  }
  const finishReadback = async (response: PolicyDecisionReceipt) => {
    const owner = readContext()
    try {
      await onReadback(response)
    } catch (failure) {
      if (owner === readContext()) setError(publicErrorMessage(failure, '修订已登记，暂未读回，请重试读取。'))
    }
  }
  const save = async () => {
    if (!receipt || !canSave || writing.current || !preview.canSubmit()) return
    const owner = readContext()
    writing.current = true
    setBusy(true)
    onBusy(true)
    setError(null)
    try {
      const saved = await policyApi.putPolicy(receipt.input.rev, receipt.input.proposal, acknowledge)
      if (owner !== readContext()) return
      setSaved(saved)
      if (saved.amendment.effective_from !== receipt.input.proposal.effective_from)
        throw new ApiError(0, '登记回执的生效月不同，请重新读取。')
      await finishReadback(saved)
    } catch (failure) {
      if (owner !== readContext()) return
      setReviewed(null)
      if (failure instanceof ApiError && failure.status === 409) {
        setError('政策已更新，草案已保留。请核对最新口径后重新试算。')
        invalidateReadPaths('/api/policy')
        onConflict()
      } else if (failure instanceof ApiError && failure.status === 503
          && (failure.body as { code?: string } | null)?.code === 'policy_recovery_required') {
        onRecovery()
      } else setError(publicErrorMessage(failure, '未能确认登记结果，请重新读取。'))
    } finally {
      if (owner === readContext()) {
        writing.current = false
        setBusy(false)
        onBusy(false)
      }
    }
  }
  const createCorrection = async () => {
    const offer = receipt?.value.correction
    if (!receipt || !offer || !canCreate || writing.current || !preview.canSubmit()) return
    const owner = readContext()
    const value = { reason: { code: 'other' as const, text: receipt.input.proposal.reason.trim(), confirmed: true }, operations: [offer.operation] }
    const intent = JSON.stringify([owner, value])
    let idempotency = correctionKeys.current.get(intent)
    if (!idempotency) {
      idempotency = crypto.randomUUID()
      correctionKeys.current.set(intent, idempotency)
    }
    writing.current = true
    setBusy(true)
    onBusy(true)
    setError(null)
    let correctionId: string | undefined
    try {
      const response = await corrections.create(value, idempotency)
      correctionId = response.correction?.id
      if (!correctionId) throw new ApiError(0, '更正草稿尚未读回，可重试建立。')
    } catch (failure) {
      if (owner !== readContext()) return
      if (failure instanceof ApiError && failure.status === 409) {
        setReviewed(null)
        invalidateReadPaths('/api/policy')
        onConflict()
      }
      setError(publicErrorMessage(failure, '更正草稿暂未建立，可重试。'))
    } finally {
      if (owner === readContext()) {
        writing.current = false
        setBusy(false)
        onBusy(false)
      }
    }
    if (correctionId && owner === readContext()) onCorrection(correctionId)
  }

  const submit = enterSubmits(() => { void save() }, !canSave)
  return <div className="space-y-4" data-policy-draft>
    <form onSubmit={submit.onSubmit} onKeyDown={event => {
      submit.onKeyDown(event)
      if (event.key === 'Enter' && event.target instanceof HTMLInputElement) event.preventDefault()
    }}>
      <fieldset disabled={busy || Boolean(saved)} className="m-0 grid min-w-0 gap-4 border-0 p-0">
        <div className="flex flex-wrap items-end gap-3">
          <Field label={uiText("生效月份", "Effective month")} error={monthError}>
            <MonthInput value={effective} onChange={value => edit(() => {
                          setEffective(value)
                          setBasisDraft(old => ({...old, confirmed: false}))
                        })}
                        min={allowPrior ? undefined : earliestFixed ?? catalog.earliest_effective ?? undefined}
                        max={earliestFixed ?? undefined} invalid={Boolean(monthError)}/>
          </Field>
          <div ref={decisionRef} className="max-w-xs"><Field
            label={decisionRequired ? uiText("决议日", "Decision date") : uiText("决议日（选填）", "Decision date (optional)")}
            error={decisionBlocked ? uiText("请选择生效月或更早的决议日。", "Choose a decision date in or before the effective month.") : undefined}>
            <DateInput label={uiText("决议日", "Decision date")} value={decided} max={localDate()} clearable onChange={date => edit(() => setDecided(date))}/>
          </Field></div>
        </div>
        {frontier && supportsPrior && <label className="flex w-fit items-center gap-2 text-sm">
          <input type="checkbox" checked={allowPrior} onChange={event => edit(() => setAllowPrior(event.target.checked))}/>
          {uiText("允许选择已发行期间", "Include issued periods")}
        </label>}
        {isPrior && allowPrior && supportsPrior && <p className="m-0 text-min text-ink-3">{uiText("追溯适用", "Retrospective application")}</p>}
        {dateRead.error && <Banner tone="bad">{dateRead.error}
          <Button type="button" variant="outline" size="sm" className="ml-2" onClick={dateRead.retry}>{uiText("重新读取生效月", "Reload effective month")}</Button>
        </Banner>}
        {dateRead.busy && <p role="status" className="m-0 text-min text-ink-3">{uiText("正在读取生效月口径…", "Loading effective policy…")}</p>}
        {selected.map(item => <section key={item.key} className="min-w-0 space-y-2" data-policy-edit-key={item.key}>
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="m-0 font-bold text-ink">{policyItemLabel(item.key, item.label, uiText)}</h3>
            <Button type="button" size="sm" variant="outline" onClick={() => edit(() => {
              onRemove(item.key)
              setDraft(old => Object.fromEntries(Object.entries(old).filter(([key]) => key !== item.key)))
            })} aria-label={uiText('移除 ', 'Remove ') + policyItemLabel(item.key, item.label, uiText)}>{uiText("移除", "Remove")}</Button>
          </div>
          {current && <>
            <div className="text-sm text-ink-2"><span className="mr-2 text-min text-ink-3">{uiText("生效月原值", "Previous value in effective month")}</span>
              <PolicyValue value={item.effective_value} item={item} unknown={item.editor?.type === 'symbol' ? uiText('未设置', 'Not set') : uiText('未记录', 'Not recorded')}/>
            </div>
            <ValueEditor item={item} draft={draft[item.key]} invalid={issues.has(item.key)}
              change={value => edit(() => {
                setDraft(old => ({...old, [item.key]: value}))
                if (item.availability.application_basis?.required) setBasisDraft(old => ({...old, confirmed: false}))
              })}/>
            {(item.basis || item.treatment_code) && <details>
              <summary className={policyDetail}>{uiText("适用依据", "Basis of application")}</summary>
              {item.basis && <p className="mt-1 mb-0 text-min text-ink-3">{item.basis}</p>}
              {catalog.change_treatments.filter(treatment => treatment.code === item.treatment_code).map(treatment =>
                <p key={treatment.code} className="mt-1 mb-0 text-min text-ink-3">{uiText(treatment.label, treatmentEnglish[treatment.code] ?? treatment.label)}</p>)}
            </details>}
          </>}
        </section>)}
        <div className="space-y-1">
          <Field label={needPolicyReason || needEstimateReason ? uiText("调整理由", "Reason for change") : uiText("调整理由（选填）", "Reason for change (optional)")}>
            <Textarea className="h-20" value={reason} aria-describedby={needPolicyReason && !reasonOk ? 'policy-reason-limit' : undefined}
              onChange={event => edit(() => setReason(event.target.value))}/>
          </Field>
          {needPolicyReason && !reasonOk && <p className="m-0 text-min text-ink-3" id="policy-reason-limit">{uiText("至少 20 字", "At least 20 characters")}</p>}
        </div>
        {basisSpec && current && <PolicyBasisFields options={basisSpec.options} draft={basisDraft} effective={effective}
          change={value => edit(() => setBasisDraft(value))}/>}
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" onClick={onCancel}>{uiText("取消调整", "Cancel changes")}</Button>
          <Button type="button" disabled={!input || busy || preview.pending}
                  onClick={() => { if (input) { setError(null); setReviewed(input); preview.retry() } }}>{uiText("试算影响", "Preview impact")}</Button>
        </div>
      </fieldset>

      <div className="mt-3 space-y-3" aria-busy={preview.pending || busy}>
        {preview.pending && <CakeWait compact label={uiText("正在试算…", "Calculating…")} />}
        {preview.error && <Banner tone="bad">{preview.error}
          <div className="mt-2 flex flex-wrap gap-2">
            <Button type="button" size="sm" variant="outline" onClick={() => {
              setReviewed(null)
              invalidateReadPaths('/api/policy')
            }}>{uiText("重新读取政策", "Reload policy")}</Button>
            <Button type="button" size="sm" variant="outline" onClick={preview.retry}>{uiText("重试试算", "Retry preview")}</Button>
          </div>
        </Banner>}
        {error && <Banner tone="warn">{error}</Banner>}
        {result && (!decisionBlocked || result.blocking.length > 1) && <PolicyPreviewFacts preview={result} catalog={items} snapshot={catalog} protectedPeriod={needsCorrection}/>}
        {result?.restate?.ok && !needsCorrection && result.restate.unavailable.length === 0 && (
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={acknowledge}
            onChange={event => setAcknowledged(event.target.checked ? receipt : null)}/>{uiText("已核对报表差异", "Statement differences reviewed")}</label>
        )}
        {result && !decisionBlocked && !needsCorrection && <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <Button type="submit" loading={busy} disabled={!canSave}>{uiText("确认登记政策变更", "Confirm policy change")}</Button>
        </div>}
        {result?.correction && <div>
          <Button type="button" loading={busy} disabled={!canCreate} onClick={() => { void createCorrection() }}>{uiText("建立更正草稿", "Create correction draft")}</Button>
        </div>}
        {saved && <Button type="button" variant="outline" disabled={busy} onClick={() => { void finishReadback(saved) }}>{uiText("重新读取已登记变更", "Reload recorded changes")}</Button>}
      </div>
    </form>
  </div>
}
