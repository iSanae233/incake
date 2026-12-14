import { useI18n } from "../../i18n"
import { useRef, useState, type ReactNode } from 'react'
import { CalendarDays } from 'lucide-react'
import { localMonth, rangeError, type MonthRange } from '../../lib/datePeriod'
import { MonthCalendar, monthPickerYear } from '../CalendarPicker'
import { Button } from '../ui/button'
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from '../ui/popover'

export { rangeError, shiftMonth, type PeriodMode } from '../../lib/datePeriod'

export function PeriodBar({ from, to, onRange, max = localMonth(), label, children }: MonthRange & {
  onRange: (from: string, to: string) => void; max?: string; label?: string; children?: ReactNode
}) {
  return <div data-month-range className="flex min-w-0 flex-wrap items-center gap-2">
    <MonthRangePicker from={from} to={to} onRange={onRange} max={max} label={label}/>
    {children}
  </div>
}

function MonthRangePicker({ from, to, onRange, max, label }: MonthRange & {
  onRange: (from: string, to: string) => void; max: string; label?: string
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<MonthRange>({ from, to })
  const [picking, setPicking] = useState<'startRange' | 'endRange' | keyof MonthRange>('startRange')
  const endpoint = picking === 'startRange' || picking === 'from' ? 'from' : 'to'
  const [year, setYear] = useState(() => monthPickerYear(from, undefined, max))
  const firstEndpoint = useRef<HTMLButtonElement>(null)
  const begin = (side: keyof MonthRange, month: string) => {
    setPicking(side)
    setYear(monthPickerYear(month, undefined, max))
  }
  const problem = rangeError(draft.from, draft.to, uiText)
  const apply = (period: MonthRange) => {
    onRange(period.from, period.to)
    setOpen(false)
  }
  const current = localMonth()
  const same = (month: string): MonthRange => ({ from: month, to: month })
  const caption = label ?? (from && to ? from === to ? from : uiText(`${from} 至 ${to}`, `${from} to ${to}`) : uiText('选择月份', 'Select months'))
  return <Popover open={open} onOpenChange={next => {
    if (next) { setDraft({ from, to }); setPicking('startRange'); setYear(monthPickerYear(from, undefined, max)) }
    setOpen(next)
  }}>
    <PopoverTrigger render={<Button type="button" variant="outline" size="compact" className="max-w-full whitespace-normal text-ink-2"
      aria-label={uiText(`查询月份 ${caption}`, `Select months: ${caption}`)}/>}>
      <CalendarDays aria-hidden="true" className="size-4 shrink-0"/>
      <span className="min-w-0 tnum">{caption}</span>
    </PopoverTrigger>
    <PopoverContent positionerClassName="z-overlay" align="start" className="w-80 space-y-3" initialFocus={() => firstEndpoint.current ?? true}>
      <PopoverTitle>{uiText("查询月份", "Select months")}</PopoverTitle>
      <div className="grid grid-cols-2 gap-2">
        <Button ref={firstEndpoint} type="button" variant={endpoint === 'from' ? 'secondary' : 'outline'} size="compact"
          aria-pressed={endpoint === 'from'} className="flex-wrap tnum" onClick={() => begin('from', draft.from)}>
          <span>{uiText("开始", "Start")}</span><span>{draft.from || uiText("未选", "Not selected")}</span>
        </Button>
        <Button type="button" variant={endpoint === 'to' ? 'secondary' : 'outline'} size="compact"
          aria-pressed={endpoint === 'to'} className="flex-wrap tnum" onClick={() => begin('to', draft.to)}>
          <span>{uiText("结束", "End")}</span><span>{draft.to || uiText("未选", "Not selected")}</span>
        </Button>
      </div>
      <MonthCalendar year={year} onYear={setYear} value={draft[endpoint]} max={max} from={draft.from} to={draft.to}
        onPick={month => {
          if (picking === 'startRange') {
            setDraft(same(month))
            setPicking('endRange')
          } else if (picking === 'endRange') {
            setDraft(month < draft.from ? { from: month, to: draft.from } : { from: draft.from, to: month })
            setPicking('to')
          } else setDraft({ ...draft, [picking]: month })
        }}/>
      {problem && <p role="alert" className="m-0 text-min text-neg">{problem}</p>}
      <div className="flex flex-wrap justify-between gap-2">
        <Button type="button" size="compact" variant="outline" onClick={() => apply(same(current))} disabled={current > max}>{uiText("本月", "This month")}</Button>
        <Button type="button" size="compact" disabled={Boolean(problem)} onClick={() => apply(draft)}>{uiText("查询", "Apply")}</Button>
      </div>
    </PopoverContent>
  </Popover>
}
