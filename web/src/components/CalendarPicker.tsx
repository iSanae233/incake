import type { KeyboardEvent, ReactNode } from 'react'
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react'
import { useI18n } from '../i18n'
import { localMonth, MONTH_RE } from '../lib/datePeriod'
import { fieldInvalidProps } from './Field'
import { Button } from './ui/button'
import { PopoverTrigger } from './ui/popover'

export function calendarFocus(popup: HTMLElement | null) {
  return popup?.querySelector<HTMLButtonElement>('[data-calendar-cell][aria-pressed=true]:not(:disabled)')
    ?? popup?.querySelector<HTMLButtonElement>('[data-calendar-cell]:not(:disabled)') ?? true
}

export function CalendarHeader({ label, unit, onPrevious, onNext, onLabel }: {
  label: string; unit: 'year' | 'month'; onPrevious?: () => void; onNext?: () => void; onLabel?: () => void
}) {
  const { t } = useI18n()
  const previous = unit === 'year' ? t('上一年', 'Previous year') : t('上一月', 'Previous month')
  const next = unit === 'year' ? t('下一年', 'Next year') : t('下一月', 'Next month')
  return <div className="flex items-center justify-between gap-2">
    <Button type="button" variant="ghost" size="icon-sm" aria-label={previous} disabled={!onPrevious} onClick={onPrevious}><ChevronLeft aria-hidden="true"/></Button>
    {onLabel ? <Button type="button" variant="outline" size="compact" onClick={onLabel} className="tnum">{label}</Button>
      : <span aria-live="polite" className="font-bold tnum text-ink">{label}</span>}
    <Button type="button" variant="ghost" size="icon-sm" aria-label={next} disabled={!onNext} onClick={onNext}><ChevronRight aria-hidden="true"/></Button>
  </div>
}

export function CalendarGrid({ columns, label, children }: {
  columns: 4 | 7; label: string; children: ReactNode
}) {
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = ({ ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columns, ArrowDown: columns } as Record<string, number>)[event.key]
    if (!step || !(event.target instanceof HTMLButtonElement)) return
    const cells = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[data-calendar-cell]'))
    const index = cells.indexOf(event.target)
    const next = cells[index + step]
    if (index < 0 || !next || next.disabled) return
    event.preventDefault()
    next.focus()
  }
  return <div role="group" aria-label={label} className={columns === 4 ? 'grid grid-cols-4 gap-1' : 'grid grid-cols-7 gap-1'} onKeyDown={move}>{children}</div>
}

export function CalendarCell({ label, children, active, inRange, disabled, onPick }: {
  label: string; children: ReactNode; active?: boolean; inRange?: boolean; disabled?: boolean; onPick: () => void
}) {
  return <button type="button" data-calendar-cell aria-label={label} aria-pressed={active ?? false} disabled={disabled}
    className={`min-h-8 rounded-input px-1 text-center text-min tnum outline-none focus-visible:ring-3 focus-visible:ring-bright disabled:opacity-disabled ${active ? 'bg-calendar-selected font-bold text-calendar-selected-fg' : inRange ? 'bg-control-selected text-control-selected-fg' : 'text-ink-2 hover:bg-control-hover'}`}
    onClick={onPick}>{children}</button>
}


export function CalendarTrigger({ value, placeholder, label, disabled, invalid, size }: {
  value: string; label: string; placeholder: string; disabled?: boolean; invalid?: boolean; size: 'default' | 'compact'
}) {
  return <PopoverTrigger aria-label={label} disabled={disabled} {...fieldInvalidProps(invalid || undefined)}
    className={`${size === 'compact' ? 'h-8 text-sm' : 'h-10 text-body'} inline-flex w-38 max-w-full items-center justify-between gap-2 rounded-input border border-input bg-field px-3 text-left outline-none focus-visible:ring-3 focus-visible:ring-bright disabled:opacity-disabled aria-invalid:border-neg ${value ? 'text-ink' : 'text-ink-3'}`}>
    <span className="truncate tnum">{value || placeholder}</span><CalendarDays aria-hidden="true" className="size-4 shrink-0 text-ink-3"/>
  </PopoverTrigger>
}

export function MonthCalendar({ year, onYear, value, min, max, from, to, onPick }: {
  year: number; onYear: (year: number) => void; value: string
  min?: string; max?: string; from?: string; to?: string; onPick: (month: string) => void
}) {
  const { locale, t } = useI18n()
  const monthName = new Intl.DateTimeFormat('en', { month: 'short', timeZone: 'UTC' })
  const firstYear = min ? Number(min.slice(0, 4)) : 1
  const lastYear = max ? Number(max.slice(0, 4)) : 9999
  return <div className="space-y-2">
    <CalendarHeader label={t(`${year} 年`, String(year))} unit="year"
      onPrevious={year > firstYear ? () => onYear(year - 1) : undefined}
      onNext={year < lastYear ? () => onYear(year + 1) : undefined}/>
    <CalendarGrid label={t(`${year} 年的月份`, `Months in ${year}`)} columns={4}>
      {Array.from({ length: 12 }, (_, index) => {
        const number = index + 1
        const month = `${String(year).padStart(4, '0')}-${String(number).padStart(2, '0')}`
        const caption = locale === 'en' ? monthName.format(new Date(Date.UTC(2000, index, 1))) : number + '月'
        return <CalendarCell key={month} label={t(`${year}年${number}月`, `${caption} ${year}`)} active={month === value}
          inRange={Boolean(from && to && month >= from && month <= to)}
          disabled={Boolean(min && month < min || max && month > max)} onPick={() => onPick(month)}>{caption}</CalendarCell>
      })}
    </CalendarGrid>
  </div>
}

export function monthPickerYear(value: string, min?: string, max?: string) {
  const month = MONTH_RE.test(value) ? value : localMonth()
  return Number((min && month < min ? min : max && month > max ? max : month).slice(0, 4))
}
