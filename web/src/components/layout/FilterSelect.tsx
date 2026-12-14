










import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '../ui/select'
import { fieldInvalidProps } from '../Field'

export function FilterSelect({
  value, onChange, placeholder, items, className = 'w-44', disabled, selectedLabel, label, size = 'compact', wrapLabels, 'aria-invalid': invalid,
}: {
   
  value: string
  onChange: (v: string) => void
   
  placeholder: string
  items: { value: string; label: string }[]
   
  className?: string
  disabled?: boolean
  selectedLabel?: string
  label?: string
  size?: 'default' | 'compact'
  wrapLabels?: boolean
  'aria-invalid'?: boolean
}) {
  return (
    <Select size={size} wrapLabels={wrapLabels} items={items} value={value || null} disabled={disabled}
            onValueChange={(v) => onChange(typeof v === 'string' ? v : '')}>
      <SelectTrigger className={className} aria-label={label} {...fieldInvalidProps(invalid)}>
        <SelectValue placeholder={placeholder}>{selectedLabel}</SelectValue>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={null}>{placeholder}</SelectItem>
        {items.map((it) => (
          <SelectItem key={it.value} value={it.value}>{it.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
