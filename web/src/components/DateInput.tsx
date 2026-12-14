import { useI18n } from "../i18n"
import { useRef, useState } from 'react'
import { localDate, localMonth, monthDates, shiftMonth } from '../lib/datePeriod'
import { CalendarCell, CalendarGrid, CalendarHeader, CalendarTrigger, MonthCalendar, calendarFocus } from './CalendarPicker'
import { Button } from './ui/button'
import { Popover, PopoverContent } from './ui/popover'

const weekdays = {
  'zh-CN': ['一', '二', '三', '四', '五', '六', '日'],
  en: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
}

function shownMonth(value: string, min?: string, max?: string) {
  const date = value || localDate()
  return (min && date < min ? min : max && date > max ? max : date).slice(0, 7)
}

export function DateInput({ value, onChange, label, min, max, disabled, clearable, invalid, size = 'default', 'aria-invalid': ariaInvalid }: {
  value: string; onChange: (date: string) => void
  label?: string; min?: string; max?: string; disabled?: boolean; clearable?: boolean; invalid?: boolean
  size?: 'default' | 'compact'; 'aria-invalid'?: boolean
}) {
  const { t: uiText, locale } = useI18n()
  const [open, setOpen] = useState(false)
  const [month, setMonth] = useState(localMonth)
  const [monthYear, setMonthYear] = useState<number | null>(null)
  const popup = useRef<HTMLDivElement>(null)
  const first = month + '-01'
  const dateAtStart = new Date(first + 'T12:00:00')
  const offset = (dateAtStart.getDay() + 6) % 7
  const monthTitle = locale === 'en' ? new Intl.DateTimeFormat('en', { month: 'long', year: 'numeric' }).format(dateAtStart)
    : month.replace('-', ' 年 ') + ' 月'
  const days = Number(monthDates(month).to.slice(-2))
  const prior = shiftMonth(month, -1)
  const next = shiftMonth(month, 1)
  const choose = (date: string) => { onChange(date); setOpen(false) }
  return <Popover open={open} onOpenChange={nextOpen => {
    if (nextOpen) { setMonth(shownMonth(value, min, max)); setMonthYear(null) }
    setOpen(nextOpen)
  }}>
    <CalendarTrigger value={value} label={label ?? uiText('选择日期', 'Select date')} placeholder={uiText('选择日期', 'Select date')} disabled={disabled}
      invalid={invalid || ariaInvalid} size={size}/>
    <PopoverContent ref={popup} positionerClassName="z-overlay" align="start" className="w-72 space-y-2 p-3"
      initialFocus={() => calendarFocus(popup.current)}>
      {monthYear === null ? <>
        <CalendarHeader label={monthTitle} unit="month"
          onLabel={() => setMonthYear(Number(month.slice(0, 4)))}
          onPrevious={prior >= (min?.slice(0, 7) ?? '0001-01') ? () => setMonth(prior) : undefined}
          onNext={next <= (max?.slice(0, 7) ?? '9999-12') ? () => setMonth(next) : undefined}/>
        <CalendarGrid columns={7} label={uiText(month + ' 的日期', `Dates in ${monthTitle}`)}>
          {weekdays[locale].map(day => <span key={day} className="py-1 text-center text-min text-ink-3">{day}</span>)}
          {Array.from({ length: offset }, (_, index) => <span key={index} aria-hidden="true"/>)}
          {Array.from({ length: days }, (_, index) => {
            const day = index + 1
            const date = month + '-' + String(day).padStart(2, '0')
            return <CalendarCell key={date} label={date} active={date === value}
              disabled={Boolean(min && date < min || max && date > max)} onPick={() => choose(date)}>{day}</CalendarCell>
          })}
        </CalendarGrid>
      </> : <MonthCalendar year={monthYear} onYear={setMonthYear} value={month} min={min?.slice(0, 7)} max={max?.slice(0, 7)}
        onPick={value => { setMonth(value); setMonthYear(null) }}/>}
      {clearable && value && <Button type="button" size="compact" variant="outline" onClick={() => choose('')}>{uiText("清除日期", "Clear date")}</Button>}
    </PopoverContent>
  </Popover>
}
