import { useI18n } from '../i18n'
import { Field } from './Field'
import { Input } from './ui/input'

export function AccountNoteField({ value, onChange, disabled }: {
  value: string
  onChange: (note: string) => void
  disabled: boolean
}) {
  const { t } = useI18n()
  return <Field label={t('备注（选填）', 'Note (optional)')}>
    <Input value={value} onChange={event => onChange(event.target.value)}
      disabled={disabled} maxLength={200} placeholder={t('如每月发薪', 'e.g. Monthly payroll')}/>
  </Field>
}
