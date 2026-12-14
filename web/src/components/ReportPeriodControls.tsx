import { useI18n } from "../i18n"
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { monthApi, monthNavigationPath } from '../api/months'
import { reportsApi, closesPath } from '../api/reports'
import { publicErrorMessage } from '../api/errors'
import type { ReportColumn } from '../api/reportTypes'
import { readPath } from '../api/readCache'
import { useRead } from '../api/useRead'
import type { useReportSelection } from '../hooks/useReportSelection'
import { archiveVersionLabel } from '../lib/archivePresentation'
import { FilterSelect } from './layout/FilterSelect'
import { PeriodBar } from './layout/PeriodBar'
import { Button } from './ui/button'
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover'

export function ReportPeriodControls({ state, children, currency, asOf, sources, currencyLabel, fixedMonth = false }: {
  state: ReturnType<typeof useReportSelection>; children?: ReactNode
  currency?: string; asOf?: string; sources?: ReportColumn[]; currencyLabel?: string
  fixedMonth?: boolean
}) {
  const { t: uiText, locale } = useI18n()
  const { selection, setRange, setArchive, error } = state
  const frame = useRef<HTMLDivElement>(null)
  useLayoutEffect(()=>{
    const node=frame.current,root=document.documentElement,topbar=document.querySelector('[data-app-topbar]')
    if(!node)return
    const previous=root.style.scrollPaddingTop,oldHeight=root.style.getPropertyValue('--report-period-height')
    const update=()=>{
      const height=node.getBoundingClientRect().height,top=topbar?.getBoundingClientRect().height??56
      root.style.setProperty('--report-period-height',height+'px')
      root.style.scrollPaddingTop=(top+height+12)+'px'
    }
    const observer=new ResizeObserver(update);observer.observe(node);if(topbar)observer.observe(topbar);update()
    return()=>{observer.disconnect();root.style.scrollPaddingTop=previous
      if(oldHeight)root.style.setProperty('--report-period-height',oldHeight);else root.style.removeProperty('--report-period-height')}
  },[])
  const { month, from, to, mode, asof } = selection
  const catalog = useRead(mode === 'range' ? monthNavigationPath : null, monthApi.months)
  const archivePath = !error && month ? readPath(closesPath(month)) : null
  const archives = useRead(archivePath, () => reportsApi.closes(month))
  const containsOpenMonth = mode === 'range' && sources?.some(column => {
    const status = catalog.data?.months.find(row => row.month === column.month)?.state
    return status != null && status !== 'closed'
  })
  const versions = archives.data?.archives ?? []
  const statusLabel = asOf ? uiText('截至 ' + asOf, 'As of ' + asOf) : containsOpenMonth ? uiText('含未结月份', 'Includes open months') : ''
  const english = locale === 'en'
  const basisLabel = uiText('查看口径', 'Reporting basis')
  return <div ref={frame} data-report-period className="sticky top-14 z-chrome flex min-w-0 flex-wrap items-center gap-2 bg-bg py-2">
    {fixedMonth ? <time dateTime={month} className="text-sm font-bold tnum">{month}</time>
      : <PeriodBar from={from} to={to} onRange={setRange}/>}
    {archivePath && versions.length > 0 && <FilterSelect value={asof}
      className={english ? 'w-28 max-w-full sm:w-36' : 'w-27 sm:w-36'}
      label={uiText('报表版本', 'Report version')} placeholder={uiText('现行口径', 'Current basis')}
      selectedLabel={asof ? archiveVersionLabel(asof, uiText) : undefined}
      items={versions.map(row => ({ value: row.archive, label: archiveVersionLabel(row.archive, uiText) }))}
      disabled={archives.busy || Boolean(archives.error)} onChange={setArchive}/>}
    {archivePath && versions.length === 0 && asof && <span className="text-min text-ink-3">
      {uiText('所选版本：', 'Selected version: ')}{archiveVersionLabel(asof, uiText)}
    </span>}
    {archivePath && (archives.error ? <>
      <span role="alert" className="min-w-0 text-min text-neg [overflow-wrap:anywhere]">
        {uiText('报表版本读取失败。', 'Could not load report versions.')}{' '}
        {publicErrorMessage(archives.failure, '')}
        {versions.length > 0 && <> {uiText('显示上次读取的版本列表。', 'Showing the last loaded versions.')}</>}
      </span>
      <Button type="button" size="compact" variant="outline" onClick={archives.retry}>
        {uiText('重新读取版本', 'Reload versions')}
      </Button>
    </> : archives.busy ? <span role="status" className="text-min text-ink-3">
      {versions.length > 0 ? uiText('正在更新版本列表，暂显示上次结果。', 'Refreshing versions; showing the last loaded list.')
        : uiText('正在读取版本…', 'Loading versions…')}
    </span> : null)}
    <div className={english ? 'order-last flex min-w-0 basis-full flex-wrap items-center gap-2 sm:contents' : 'contents'}>
      {sources?.length ? <Popover>
        <PopoverTrigger render={<Button variant="outline" size="compact" className="text-ink-2" aria-label={basisLabel}/>}>
          {english ? <><span aria-hidden="true" className="sm:hidden">Basis</span>
            <span aria-hidden="true" className="hidden sm:inline">{basisLabel}</span></> : basisLabel}
        </PopoverTrigger>
        <PopoverContent className="w-max max-w-(--available-width)"><ul className="m-0 list-none space-y-2 p-0">{sources.map(column => <li key={column.key} className="flex flex-wrap gap-x-2">
          <time className="whitespace-nowrap tnum" dateTime={column.month}>{english ? column.label || column.month : column.month}</time>
          <span>{column.source === 'unavailable' ? uiText('未提供', 'Unavailable') : column.source === 'as_issued' ? archiveVersionLabel(column.archive, uiText) : uiText('现行口径', 'Current basis')}</span>
          {column.as_of && <span className="text-ink-3">{uiText('截至', 'As of')} <time dateTime={column.as_of} className="whitespace-nowrap tnum">{column.as_of}</time></span>}
        </li>)}</ul></PopoverContent>
      </Popover> : null}
      {currency && <span className="text-min text-ink-3">
        <span className={english ? 'sr-only sm:not-sr-only' : undefined}>{currencyLabel ?? uiText('单位', 'Currency')}{' '}</span>{currency}
      </span>}
      {statusLabel && <span className="whitespace-nowrap text-min text-ink-3 tnum">{statusLabel}</span>}
    </div>
    {children}
  </div>
}
