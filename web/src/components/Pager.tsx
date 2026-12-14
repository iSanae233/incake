




















import { useI18n } from "../i18n"
import { useMemo, useState } from 'react'

import { scrollElementIntoView } from '../lib/scroll'
import { Button } from './ui/button'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from './ui/select'













function scrollTopIfNeeded(topId: string | undefined) {
  const el = topId ? document.getElementById(topId) : null
  if (!el) return
  const rect = el.getBoundingClientRect()
  let pad = 0
  try {
    const raw = getComputedStyle(document.documentElement).scrollPaddingTop
    const n = Number.parseFloat(raw)
    if (Number.isFinite(n)) pad = n
  } catch {   }
  if (rect.top >= pad && rect.top <= window.innerHeight) return
  scrollElementIntoView(el, { block: 'start' })
}

 
export const PAGE_ALL = 0

 
export const CLIENT_PAGE_SIZES = [20, 50, 200, PAGE_ALL]

 
export const SERVER_PAGE_SIZES = [20, 50, 200]

 
export const DEFAULT_PAGE_SIZE = 20

const PAGE_UNITS = {
  item: ['条', 'item', 'items'],
  rule: ['条', 'rule', 'rules'],
  period: ['期', 'period', 'periods'],
  row: ['行', 'row', 'rows'],
  transaction: ['笔', 'transaction', 'transactions'],
  account: ['个', 'account', 'accounts'],
  journalLine: ['行', 'journal line', 'journal lines'],
  manualEntry: ['条手工记录', 'manual entry', 'manual entries'],
  statementEntry: ['条账单记录', 'statement entry', 'statement entries'],
  originalExpense: ['笔原支出', 'original expense', 'original expenses'],
} as const

export function Pager({
  page, pages, total, size, sizes = CLIENT_PAGE_SIZES,
  unit = 'item', className = '', topId, onPage, onSize, showTotal = true,
}: {
   
  page: number
   
  pages: number
   
  total: number
   
  size: number
   
  sizes?: number[]
   
  unit?: keyof typeof PAGE_UNITS
   
  className?: string
  showTotal?: boolean
  



  topId?: string
  onPage: (p: number) => void
  onSize: (n: number) => void
}) {
  const { t: uiText } = useI18n()
  const all = size === PAGE_ALL
  const last = Math.max(pages, 1)
  const p = Math.min(Math.max(page, 1), last)
  const [zhUnit, singular, plural] = PAGE_UNITS[unit]
  const zhCount = `${total} ${zhUnit}`
  const enCount = `${total} ${total === 1 ? singular : plural}`
  const totalLabel = uiText(`共 ${zhCount}`, `Total ${enCount}`)
  const sizeLabel = (n: number) => n === PAGE_ALL ? uiText('全部', 'All') : String(n)
  const items = sizes.map((n) => ({ value: String(n), label: sizeLabel(n) }))

  

  const jumpPage = (v: number) => { onPage(v); scrollTopIfNeeded(topId) }
  const jumpSize = (v: number) => { onSize(v); scrollTopIfNeeded(topId) }

  if (last <= 1 && total <= DEFAULT_PAGE_SIZE) return showTotal && total > 0
    ? <span className={`block text-min text-ink-3 tnum ${className}`}>{totalLabel}</span> : null

  return (
    <div className={`flex flex-wrap items-center justify-center gap-x-3 gap-y-2 ${className}`}>
      {showTotal && <span className="mr-auto text-min text-ink-3 tnum">{totalLabel}</span>}

      <Button type="button" size="sm" variant="secondary"
              disabled={all || p <= 1} onClick={() => jumpPage(p - 1)}>
        {uiText("上一页", "Previous")}
      </Button>
      <span className="text-min text-ink-3 tnum">
        {all
          ? uiText(`全部 ${zhCount}`, `All ${enCount}`)
          : uiText(`第 ${p} / ${last} 页`, `Page ${p} of ${last}`)}
      </span>
      <Button type="button" size="sm" variant="secondary"
              disabled={all || p >= last} onClick={() => jumpPage(p + 1)}>
        {uiText("下一页", "Next")}
      </Button>

      <span className="ml-auto flex items-center gap-1.5 text-min text-ink-3">
        {uiText("每页", "Per page")}
        <Select size="compact" items={items} value={String(size)}
                onValueChange={(v) => jumpSize(Number(v))}>
          <SelectTrigger className="w-20" aria-label={uiText("每页条数", "Rows per page")}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {sizes.map((n) => (
              <SelectItem key={n} value={String(n)}>{sizeLabel(n)}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </span>
    </div>
  )
}




export function usePaged<T>(rows: T[], initialSize: number = DEFAULT_PAGE_SIZE) {
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(initialSize)

  const total = rows.length
  const pages = size === PAGE_ALL ? 1 : Math.max(Math.ceil(total / size), 1)
   
  const p = Math.min(page, pages)
  const slice = useMemo(
    () => (size === PAGE_ALL ? rows : rows.slice((p - 1) * size, p * size)),
    [rows, p, size])

  return {
     
    rows: slice,
    total,
     
    pager: {
      page: p, pages, total, size,
      onPage: setPage,
      onSize: (n: number) => { setSize(n); setPage(1) },
    },
     
    reset: () => setPage(1),
  }
}
