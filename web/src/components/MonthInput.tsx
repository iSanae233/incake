import { useI18n } from "../i18n"
import { useRef, useState } from 'react'
import { MonthCalendar, CalendarTrigger, calendarFocus, monthPickerYear } from './CalendarPicker'
import { Button } from './ui/button'
import { Popover, PopoverContent } from './ui/popover'

export { localMonth, MONTH_RE } from '../lib/datePeriod'

export function MonthInput({ value, onChange, min, max, placeholder, label, invalid, disabled, clearable, size = 'default', 'aria-invalid': ariaInvalid }: {
  value: string; onChange: (value: string) => void
  min?: string; max?: string; placeholder?: string; label?: string; invalid?: boolean
  disabled?: boolean; clearable?: boolean; size?: 'default' | 'compact'; 'aria-invalid'?: boolean
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const [year, setYear] = useState(() => monthPickerYear(value, min, max))
  const popup = useRef<HTMLDivElement>(null)
  const choose = (month: string) => { onChange(month); setOpen(false) }
  return <Popover open={open} onOpenChange={next => {
    if (next) setYear(monthPickerYear(value, min, max))
    setOpen(next)
  }}>
    <CalendarTrigger value={value} label={label ?? placeholder ?? uiText("选择月份", "Select month")} placeholder={placeholder ?? uiText("选择月份", "Select month")} disabled={disabled}
      invalid={invalid || ariaInvalid} size={size}/>
    <PopoverContent ref={popup} align="start" positionerClassName="z-overlay" className="w-64 p-3"
      initialFocus={() => calendarFocus(popup.current)}>
      <MonthCalendar year={year} onYear={setYear} value={value} min={min} max={max}
        onPick={choose}/>
      {clearable && value && <Button type="button" size="compact" variant="outline" className="mt-2" onClick={() => choose('')}>{uiText("清除月份", "Clear month")}</Button>}
    </PopoverContent>
  </Popover>
}
