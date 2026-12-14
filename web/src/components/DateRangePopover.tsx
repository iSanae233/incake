import { useI18n, type Message } from "../i18n"
import { useState } from 'react'
import { dateShortcut, localDate } from '../lib/datePeriod'
import { Button } from './ui/button'
import { DateInput } from './DateInput'
import { Field } from './Field'
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from './ui/popover'

 
export function DateRangePopover({ from, to, onApply, onAll, label, today = localDate() }: {
  from: string; to: string; onApply: (from: string, to: string) => void; onAll?: () => void
  label?: string; today?: string
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState({ from, to })
  const [error, setError] = useState<Message | null>(null)
  const apply = (value = draft) => {
    const problem: Message | null = !value.from || !value.to ? ['请选择开始日期和结束日期。', 'Select a start and end date.']
      : value.from > value.to ? ['开始日期不能晚于结束日期。', 'The start date cannot be after the end date.']
        : value.to > today ? ['日期不能晚于今天。', 'Dates cannot be after today.'] : null
    if (problem) { setError(problem); return }
    onApply(value.from, value.to); setOpen(false)
  }
  const shortcut = (kind: 'month' | '30days' | 'today') => {
    const value = dateShortcut(draft.from, kind, today)
    if (value) apply(kind === 'month' && value.to > today ? { ...value, to: today } : value)
  }
  const update = (side: 'from' | 'to', date: string) => {
    setDraft(old => ({ ...old, [side]: date }))
    setError(null)
  }
  return <Popover open={open} onOpenChange={next => {
    if (next) { setDraft({ from, to }); setError(null) }
    setOpen(next)
  }}>
    <PopoverTrigger render={<Button type="button" variant="outline" size="compact" className="max-w-full whitespace-normal text-ink-2" aria-label={uiText("选择日期范围", "Choose date range")}/>}>
      {label ?? uiText('按日选择', 'By date')}
    </PopoverTrigger>
    <PopoverContent positionerClassName="z-overlay" align="start" className="w-80 space-y-3">
      <PopoverTitle>{uiText("按日选择", "By date")}</PopoverTitle>
      <div className="grid grid-cols-2 gap-2">
        <Field label={uiText("开始日期", "Start date")}><DateInput label={uiText("开始日期", "Start date")} value={draft.from} max={today} size="compact" clearable onChange={value => update('from', value)}/></Field>
        <Field label={uiText("结束日期", "End date")}><DateInput label={uiText("结束日期", "End date")} value={draft.to} max={today} size="compact" clearable onChange={value => update('to', value)}/></Field>
      </div>
      <div role="group" aria-label={uiText("快捷日期", "Quick dates")} className="grid grid-cols-2 gap-2">
        <Button type="button" variant="outline" size="compact" disabled={!draft.from} onClick={() => shortcut('month')}>{uiText("该自然月", "Full month")}</Button>
        <Button type="button" variant="outline" size="compact" disabled={!draft.from} onClick={() => shortcut('30days')}>{uiText('30天', '30 days')}</Button>
        <Button type="button" variant="outline" size="compact" disabled={!draft.from} onClick={() => shortcut('today')}>{uiText("到今天", "Through today")}</Button>
        {onAll && <Button type="button" variant="outline" size="compact" onClick={() => { onAll(); setOpen(false) }}>{uiText("全部期间", "All time")}</Button>}
      </div>
      {error && <p role="alert" className="m-0 text-min text-neg">{uiText(...error)}</p>}
      <div className="flex justify-end"><Button type="button" onClick={() => apply()}>{uiText("查询", "Apply")}</Button></div>
    </PopoverContent>
  </Popover>
}
