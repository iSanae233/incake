/* vendor：shadcn/ui 的 Table，已过 Wise 重主题。
 *
 * 表格的四条裁定，一条都不是装饰：
 *   直角        表格不圆角——圆角会让第一列与最后一列的数字看着没对齐
 *   发丝横线    行分隔只用 1px var(--color-line)
 *   零竖线      列靠对齐区分，不靠画线。画了竖线，一张表就变成一张网格纸
 *   零斑马纹    金额列自己会对齐；斑马纹是给对不齐的表打的补丁
 *   表头        透明底 + 加重一档的底边线。**不是深色块**：表头是标签
 *                不是内容，给它一整条森绿实底等于让全页最重的一块颜色
 *                落在最不重要的一行上（产品面裁定：表头绿太深，全站退役）。
 *                身份靠字重与那根 line-strong 分界线立，不靠底色。
 *
 * 对齐策略沿用 ARCHITECTURE.md 坑 17：th 与 td 默认一起右对齐，
 * 文本列显式加 `text-left`。只给 th 定默认的年代，表头和数字各靠一边。
 */

import { useI18n } from "../../i18n"
import * as React from "react"

import { cn } from "@/lib/utils"
import { Button } from './button'
import { InfoTip } from './InfoTip'

 
const BOUNDED_HEIGHT = 'max-h-[min(70dvh,40rem,max(8rem,calc(100dvh_-_var(--month-chrome-top,3.5rem)_-_var(--month-compact-height,0px)_-_var(--month-nav-bottom,0px)_-_var(--report-period-height,0px)_-_2rem)))]'

function Table({ className, containerClassName, scrollLabel, height = 'bounded', density = 'standard', ref: forwardedRef, ...props }:
  React.ComponentProps<"table"> & { containerClassName?: string; scrollLabel?: string; height?: 'bounded' | 'content'; density?: 'standard' | 'reading' }) {
  const { t } = useI18n()
  const viewport = React.useRef<HTMLDivElement>(null)
  const rail = React.useRef<HTMLDivElement>(null)
  const table = React.useRef<HTMLTableElement>(null)
  const mirrorWrites = React.useRef(new WeakMap<HTMLDivElement, number>())
  const viewportRange = React.useRef(0)
  const [size, setSize] = React.useState({ content: 0, viewport: 0, vertical: false })
  const width = size.content
  const scrollable = width > 0 || size.vertical
  const regionLabel = scrollLabel ?? props['aria-label'] ?? t('数据表格', 'Data table')
  React.useImperativeHandle(forwardedRef, () => table.current!)
  React.useLayoutEffect(() => {
    const el = viewport.current
    const content = table.current
    if (!el || !content) return
    const update = () => {
      const range = Math.max(0, el.scrollWidth - el.clientWidth)
      const previous = viewportRange.current
      viewportRange.current = range
       
      if (previous > 0 && range > previous && el.scrollLeft >= previous - 1) el.scrollLeft = range
      const content = range > 1 ? el.scrollWidth : 0
      const vertical = el.scrollHeight > el.clientHeight + 1
      setSize(old => old.content === content && old.viewport === el.clientWidth && old.vertical === vertical
        ? old : { content, viewport: el.clientWidth, vertical })
    }
    const observer = new ResizeObserver(update)
    observer.observe(el); observer.observe(content); update()
    return () => observer.disconnect()
  }, [])
  const mirror = (from: HTMLDivElement, to: HTMLDivElement | null) => {
    if (!to) return
    const fromRange = from.scrollWidth - from.clientWidth
    if (fromRange <= 0) return
     
    const toRange = Math.max(0, to.scrollWidth - to.clientWidth)
    const left = from.scrollLeft / fromRange * toRange
    if (Math.abs(to.scrollLeft - left) < 0.5) return
    to.scrollLeft = left
    mirrorWrites.current.set(to, to.scrollLeft)
  }
  React.useLayoutEffect(() => {
    if (viewport.current) mirror(viewport.current, rail.current)
  }, [width, size.viewport])
  const sync = (from: HTMLDivElement, to: HTMLDivElement | null) => {
    const expected = mirrorWrites.current.get(from)
    if (expected !== undefined) {
      mirrorWrites.current.delete(from)
      if (Math.abs(from.scrollLeft - expected) < 0.5) return
    }
    mirror(from, to)
  }
  return (
    <div className="relative isolate min-w-0 w-full [container-type:inline-size]">
      {width > 0 && <div ref={rail} data-table-top-scroll role="region" tabIndex={0}
        aria-label={t(`${regionLabel}顶部横向滚动`, `${regionLabel}: horizontal scroll`)} onScroll={(event) => sync(event.currentTarget, viewport.current)}
        style={{ width: size.viewport, scrollbarGutter: 'auto' }}
        className="h-5 max-w-full overflow-x-auto overflow-y-hidden scrollbar-thin focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none">
        <div style={{ width, height: 1 }} />
      </div>}
    <div ref={viewport} role={scrollable ? 'region' : undefined} tabIndex={scrollable ? 0 : undefined} aria-label={scrollable ? regionLabel : undefined}
      data-slot="table-container"
      style={{ scrollbarGutter: 'auto' }}
      onScroll={(event) => sync(event.currentTarget, rail.current)}
      className={cn("relative min-w-0 w-full overflow-auto scrollbar-thin scroll-mt-20 focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none",
        height === 'bounded' && BOUNDED_HEIGHT, containerClassName)}
    >
      <table ref={table} aria-label={scrollLabel} data-density={density}
        data-slot="table"
        className={cn(
          "w-full caption-bottom border-collapse text-table text-ink",
          density === 'reading' && "text-table [&_[data-slot=table-cell]]:py-2 [&_[data-amount-currency]]:text-min [&_[data-slot=table-row]]:border-0 [&_[data-slot=table-head]]:border-0",
          className
        )}
        {...props}
      />
    </div>
    </div>
  )
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return (
    <thead
      data-slot="table-header"
      className={cn("sticky top-0 z-sticky bg-bg", className)}
      {...props}
    />
  )
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return (
    <tbody
      data-slot="table-body"
      className={cn("[&_tr:last-child]:border-0", className)}
      {...props}
    />
  )
}

function TableFooter({ className, ...props }: React.ComponentProps<"tfoot">) {
  return (
    <tfoot
      data-slot="table-footer"
      className={cn(
        "border-t border-line font-bold [&>tr]:last:border-b-0",
        className
      )}
      {...props}
    />
  )
}

function TableRow({ className, ...props }: React.ComponentProps<"tr">) {
  return (
    <tr
      data-slot="table-row"
      className={cn(
        "bg-bg border-b border-line data-[state=selected]:text-forest data-[state=selected]:outline data-[state=selected]:outline-1 data-[state=selected]:outline-forest focus-within:outline focus-within:outline-1 focus-within:outline-bright",
        className
      )}
      {...props}
    />
  )
}

function TableHead({ className, ...props }: React.ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      className={cn(
         
         
         
         
        "h-9 border-b border-line-strong px-3 text-right align-middle text-table font-bold text-ink-3 whitespace-nowrap first:pl-4 last:pr-4",
        className
      )}
      {...props}
    />
  )
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return (
    <td
      data-slot="table-cell"
      className={cn(
         
        "border-b-0 px-3 py-2.5 text-right align-middle whitespace-nowrap first:pl-4 last:pr-4",
        className
      )}
      {...props}
    />
  )
}


 
function TableText({ children, width = 'normal', compact = false }: {
  children: React.ReactNode
  width?: 'short' | 'normal' | 'wide'
  compact?: boolean
}) {
  const { t: uiText } = useI18n()
  const [expanded, setExpanded] = React.useState(false)
  const label = React.useRef<HTMLSpanElement>(null)
  const [overflow, setOverflow] = React.useState(false)
  React.useLayoutEffect(() => {
    const node = label.current
    if (!compact || !node) return
    const update = () => setOverflow(node.scrollWidth > node.clientWidth + 1)
    const observer = new ResizeObserver(update)
    observer.observe(node); update()
    return () => observer.disconnect()
  }, [compact, children])
  const id = React.useId()
  const text = typeof children === 'string' ? Array.from(children) : null
  const long = Boolean(text && text.length > 160)
  const size = width === 'short' ? 'w-40' : width === 'wide' ? 'w-72' : 'w-56'
  if (compact) return <div data-table-text className={'flex items-center gap-1 ' + size}>
    <span ref={label} className="min-w-0 flex-1 truncate">{children}</span>
    {overflow && <InfoTip label={uiText("展开全文", "Show full text")}><div className="whitespace-pre-wrap">{children}</div></InfoTip>}
  </div>
  return <div data-table-text className={`whitespace-normal [overflow-wrap:anywhere] ${size}`}>
    <div id={id} className="whitespace-pre-wrap">{long && !expanded ? `${text!.slice(0,160).join('')}…` : children}</div>
    {long && <Button type="button" size="sm" variant="ghost" aria-expanded={expanded} aria-controls={id}
      className="mt-1 h-auto px-0 py-0 text-forest" onClick={() => setExpanded(old => !old)}>
      {expanded ? uiText("收起全文", "Show less") : uiText("展开全文", "Show full text")}
    </Button>}
  </div>
}

 
function TableDetail({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-table-detail className={cn('sticky left-0 w-[calc(100cqw-1rem)] max-w-full whitespace-normal', className)} {...props} />
}

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableText,
  TableDetail,
}
