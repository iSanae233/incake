import { useI18n } from "../i18n"
import { useState } from 'react'
import { BASE } from '../router'
import { currentClosingMonth, followClosingLink, monthListEntry, type MonthIndexRead } from '../lib/monthNavigation'
import { archiveVersionLabel } from '../lib/archivePresentation'
import { monthStatusLabel } from '../lib/workflowLanguage'
import { MONTH_RE, MonthInput } from './MonthInput'
import { Button } from './ui/button'
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from './ui/popover'

export function MonthHistory({ selected, read, onPick }: {
  selected?: string | null
  read: MonthIndexRead
  onPick: (href: string) => void
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const [lookup, setLookup] = useState(selected ?? '')
  const current = read.busy || read.error ? null : currentClosingMonth(read.data)
  const previous = read.busy || read.error ? [] : (read.data?.months ?? [])
    .filter(item => item.month !== current?.month)
    .sort((first, second) => second.month.localeCompare(first.month))
  const currentSelected = current?.month === selected
  const pick = (href: string) => {
    setOpen(false)
    if (href !== window.location.pathname + window.location.search + window.location.hash) onPick(href)
  }
  const openLookup = () => {
    if (!MONTH_RE.test(lookup) || read.busy || read.error) return
    const known = previous.find(item => item.month === lookup)
    pick(current?.month === lookup ? current.href : known ? monthListEntry(known).href : BASE + '/month/' + lookup)
  }
  return <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-min">
    {selected && currentSelected && <span className="text-ink-3" data-month-context>
      {uiText("当前结账期", "Current period")}
    </span>}
    {selected && current && !currentSelected && <a href={current.href}
      className="inline-flex min-h-8 items-center rounded-input px-2 text-forest underline underline-offset-2 focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
      onClick={event => followClosingLink(event, () => pick(current.href))}>
      {uiText("当前月结", "Current close")} <time className="ml-1.5 tnum" dateTime={current.month}>{current.month}</time>
    </a>}
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger render={<Button type="button" variant="outline" size="compact" />}>{uiText("历史月份", "Previous months")}</PopoverTrigger>
      <PopoverContent align="end" className="w-[min(22rem,calc(100vw-2rem))] space-y-3 overflow-y-auto">
        <PopoverTitle>{uiText("历史月份", "Previous months")}</PopoverTitle>
        {read.error ? <div role="alert" className="space-y-2 text-sm">
          <p className="m-0">{read.error}</p>
          <Button type="button" size="sm" variant="outline" onClick={read.retry}>{uiText("重试读取月份", "Reload months")}</Button>
        </div> : read.busy ? <p role="status" className="m-0 text-sm text-ink-3">{uiText("正在读取月份…", "Loading months…")}</p> :
          previous.length ? <ul className="m-0 max-h-[14rem] list-none space-y-1 overflow-y-auto p-0">
            {previous.map(item => {
              const entry = monthListEntry(item)
              const version = entry.archive
              return <li key={item.month}>
                <a href={entry.href} aria-current={item.month === selected ? 'page' : undefined} data-month-entry={item.month}
                  className="flex flex-wrap items-baseline gap-x-3 rounded-input px-2 py-2 text-sm text-ink no-underline hover:bg-bg-neutral focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
                  onClick={event => followClosingLink(event, () => pick(entry.href))}>
                  <time dateTime={item.month} className="tnum">{item.month}</time>
                  <span className="text-min text-ink-2">{monthStatusLabel(entry.status, uiText)}</span>
                  {version && <span className="text-min text-ink-3">{archiveVersionLabel(version, uiText)}</span>}
                  <span className="ml-auto text-min text-forest">{entry.href.startsWith(BASE + '/statements?') ? uiText(entry.label, 'View reports') : uiText(entry.label, 'Open month')}</span>
                </a>
              </li>
            })}
          </ul> : <p className="m-0 text-sm text-ink-3">{uiText("暂无历史月份。", "No previous months.")}</p>}
        <form className="flex flex-wrap items-center gap-2" onSubmit={event => { event.preventDefault(); openLookup() }}>
          <MonthInput value={lookup} onChange={setLookup} placeholder={uiText("选择其他月份", "Select month")} size="compact" />
          <Button type="submit" variant="outline" size="compact" disabled={!MONTH_RE.test(lookup) || read.busy || Boolean(read.error)}>{uiText("打开月份", "Open month")}</Button>
        </form>
      </PopoverContent>
    </Popover>
  </div>
}
