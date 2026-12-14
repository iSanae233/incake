import { correctionLabel } from '../../lib/correctionLabels'
import { useI18n } from "../../i18n"
import { useEffect, useState } from 'react'
import type { CorrectionOptions, CorrectionReason, ReasonCode } from '../../api/correctionTypes'
import { Field } from '../Field'
import { Input } from '../ui/input'
import { Textarea } from '../ui/textarea'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'

const natureLabel = '错报性质'
const evidenceLabel = '原发行时可取得的可靠资料'

function offersMaterialReason(options: CorrectionOptions) {
  const capability = options.capabilities?.material_prior_error
  return capability?.reason_code === 'material_prior_error' && capability.eligibility === 'issued_financial_correction'
    && Array.isArray(capability.required_fields) && capability.required_fields.includes('text') && capability.required_fields.includes('evidence')
}

export function confirmedCorrectionReason(value: CorrectionReason, options?: CorrectionOptions | null) {
  if (!value.code || !value.confirmed) return false
  if (value.code === 'material_prior_error') {
    return Boolean(options && offersMaterialReason(options) && value.text.trim() && value.evidence?.trim())
  }
  return value.code !== 'other' && !options?.reason_options.find(item => item.code === value.code)?.requires_text
    || Boolean(value.text.trim())
}

export function ReasonPicker({ value, options, onChange, disabled, error, allowMaterial = true }: {
  value: CorrectionReason; options: CorrectionOptions; onChange: (value: CorrectionReason) => void
  disabled?: boolean; error?: { field?: string; detail: string }; allowMaterial?: boolean
}) {
  const { t: uiText } = useI18n()
  const [touched, setTouched] = useState(false)
  useEffect(() => setTouched(false), [value.code])
  const material = value.code === 'material_prior_error'
  const enabled = allowMaterial && offersMaterialReason(options)
  const choices = options.reason_options.filter(option => enabled || option.code !== 'material_prior_error')
  const textError = error?.field === 'reason.text' ? error.detail : touched && value.code === 'other' && !value.text.trim() ? uiText('请补充更正原因。', 'Enter a reason.') : undefined
  return <div className="space-y-2" inert={disabled}>
    <span className="block text-min text-ink-3">{uiText("更正原因", "Reason for correction")}</span>
    <FilterSelect size="default" className="w-full" label={uiText("更正原因", "Reason for correction")} value={value.code ?? ''} placeholder={uiText("选择原因", "Select a reason")}
      items={choices.map(option => ({ value: option.code, label: correctionLabel(option.label, uiText) }))}
      onChange={code => onChange(code === 'material_prior_error'
        ? { code, text: value.code === code ? value.text : '', evidence: value.code === code ? value.evidence : '', confirmed: false }
        : { code: code ? code as ReasonCode : null, text: material ? '' : value.text, confirmed: Boolean(code) })} />
    {material ? <>
      <Field label={natureLabel} error={textError}><Textarea aria-label={natureLabel} value={value.text} maxLength={2000}
        onChange={event => onChange({ ...value, text: event.target.value, confirmed: false })} /></Field>
      <Field label={evidenceLabel} error={error?.field === 'reason.evidence' ? error.detail : undefined}>
        <Textarea aria-label={evidenceLabel} value={value.evidence ?? ''} maxLength={2000}
          onChange={event => onChange({ ...value, evidence: event.target.value, confirmed: false })} />
      </Field>
      {value.confirmed ? <p className="m-0 text-sm text-ink-2">{uiText("已认定为重大前期差错", "Classified as a material prior-period error")}</p>
        : <Button type="button" variant="outline" size="sm" disabled={!enabled || !value.text.trim() || !value.evidence?.trim()}
          onClick={() => onChange({ ...value, confirmed: true })}>{uiText("认定为重大前期差错", "Mark as a material prior-period error")}</Button>}
    </> : <>
      {value.code && !value.confirmed && <Button variant="outline" size="sm" onClick={() => onChange({ ...value, confirmed: true })}>{uiText("采用此原因", "Use this reason")}</Button>}
      {options.reason_options.find(option => option.code === value.code)?.requires_text && <Field label={uiText("原因说明", "Reason details")} error={textError}>
        <Input onBlur={() => setTouched(true)} value={value.text} onChange={event => onChange({ ...value, text: event.target.value, confirmed: true })} />
      </Field>}
    </>}
  </div>
}
