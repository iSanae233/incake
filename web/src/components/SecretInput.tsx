
















import { useEffect, useState } from 'react'
import { useI18n } from '../i18n'
import { fieldInvalidProps } from './Field'
import { Eye, EyeOff } from 'lucide-react'

import {
  InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput,
} from './ui/input-group'

export function SecretInput({ value, placeholder, onChange, disabled = false, 'aria-invalid': invalid }: {
  value: string
  disabled?: boolean
  'aria-invalid'?: boolean
  placeholder?: string
  onChange: (v: string) => void
}) {
  const { t } = useI18n()
  const [shown, setShown] = useState(false)
  useEffect(() => { if (disabled) setShown(false) }, [disabled])
  const visible = shown && !disabled
  const label = visible ? t('隐藏', 'Hide password') : t('显示', 'Show password')
  return (
    <InputGroup {...fieldInvalidProps(invalid)}>
      <InputGroupInput type={visible ? 'text' : 'password'}
                       autoComplete="new-password" disabled={disabled} {...fieldInvalidProps(invalid)}
                       placeholder={placeholder}
                       value={value}
                       onChange={(e) => onChange(e.target.value)} />
      <InputGroupAddon align="inline-end">
        <InputGroupButton disabled={disabled} size="icon-xs" aria-label={label} title={label}
                          onClick={() => setShown((s) => !s)}>
          {visible ? <EyeOff /> : <Eye />}
        </InputGroupButton>
      </InputGroupAddon>
    </InputGroup>
  )
}
