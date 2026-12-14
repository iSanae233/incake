import { useI18n } from "../../i18n"
import type { PolicyApplicationBasis, PolicyBasisOption } from '../../api/policyTypes'
import { Field } from '../Field'
import { MonthInput } from '../MonthInput'
import { Input } from '../ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'
import { Textarea } from '../ui/textarea'

export interface BasisDraft {
  code: string
  reason: string
  confirmed: boolean
  standard_reference: string
  earliest_practicable_from: string
}

export const emptyBasis: BasisDraft = {
  code: '', reason: '', confirmed: false, standard_reference: '', earliest_practicable_from: '',
}

const fieldLabels = {
  reason: '适用依据说明',
  confirmed: '确认适用依据',
  standard_reference: '适用准则及过渡条款',
  earliest_practicable_from: '最早切实可行月份',
} satisfies Record<Exclude<keyof BasisDraft, 'code'>, string>

export function applicationBasis(options: PolicyBasisOption[], draft: BasisDraft, effective: string): PolicyApplicationBasis | undefined {
  const option = options.find(item => item.code === draft.code)
  if (!option || !draft.confirmed || !draft.reason.trim()
      || option.required_fields.some(field => !Object.hasOwn(fieldLabels, field))) return
  const standard = option.required_fields.includes('standard_reference')
  const earliest = option.required_fields.includes('earliest_practicable_from')
  if ((standard && !draft.standard_reference.trim()) || (earliest && draft.earliest_practicable_from !== effective)) return
  return {
    code: option.code, reason: draft.reason.trim(), confirmed: true,
    ...(standard ? { standard_reference: draft.standard_reference.trim() } : {}),
    ...(earliest ? { earliest_practicable_from: draft.earliest_practicable_from } : {}),
  }
}

export function PolicyBasisFields({ options, draft, effective, change }: {
  options: PolicyBasisOption[]; draft: BasisDraft; effective: string; change: (draft: BasisDraft) => void
}) {
  const { t: uiText } = useI18n()
  const option = options.find(item => item.code === draft.code)
  const fields = option?.required_fields ?? []
  const disabled = fields.some(field => !Object.hasOwn(fieldLabels, field))
  return <fieldset className="m-0 min-w-0 max-w-2xl space-y-2 rounded-input border border-line p-3" data-policy-application-basis>
    <legend className="px-1 text-sm font-bold">{uiText("未来适用依据", "Basis for prospective application")}</legend>
    <Select items={options.map(({code, label}) => ({value: code, label}))} value={option?.code ?? null}
      onValueChange={code => { if (code && code !== draft.code) change({...emptyBasis, code}) }} wrapLabels>
      <SelectTrigger className="w-full max-w-lg" aria-label={uiText("未来适用依据", "Basis for prospective application")}><SelectValue placeholder={uiText("选择适用依据", "Select basis")}/></SelectTrigger>
      <SelectContent>{options.map(item => <SelectItem key={item.code} value={item.code}>{item.label}</SelectItem>)}</SelectContent>
    </Select>
    {option && (disabled
      ? <p className="m-0 text-sm text-warn">{uiText("当前页面无法填写所选依据的全部项目。", "This page cannot capture all required information for that basis.")}</p>
      : <>
          {fields.includes('reason') && <Field label={fieldLabels.reason}
            hint={draft.code === 'earliest_practicable' ? uiText("说明已做的核对以及为何仍无法完整追溯。", "Explain the checks performed and why full retrospective application is impracticable.") : undefined}>
            <Textarea className="h-16" value={draft.reason} onChange={event => change({...draft, reason: event.target.value, confirmed: false})}/>
          </Field>}
          {fields.includes('standard_reference') && <Field label={fieldLabels.standard_reference}>
            <Input value={draft.standard_reference} onChange={event => change({...draft, standard_reference: event.target.value, confirmed: false})}/>
          </Field>}
          {fields.includes('earliest_practicable_from') && <Field label={fieldLabels.earliest_practicable_from}
            hint={effective ? `与生效月份 ${effective} 一致。` : undefined}>
            <MonthInput value={draft.earliest_practicable_from} placeholder={fieldLabels.earliest_practicable_from}
              onChange={value => change({...draft, earliest_practicable_from: value, confirmed: false})}/>
          </Field>}
          {fields.includes('confirmed') && <label className="flex w-fit items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.confirmed} onChange={event => change({...draft, confirmed: event.target.checked})}/>
            {fieldLabels.confirmed}
          </label>}
        </>)}
  </fieldset>
}
