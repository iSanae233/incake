




















import { useEffect, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import {
  CalendarCheck, ClipboardList, FileText, LayoutDashboard, Package,
  PanelLeftClose, PanelLeftOpen, Scale, Tags, TrendingUp, Wallet,
  ArrowRightLeft, BookOpen,
} from 'lucide-react'

import { STATE_BADGE, STATE_CN } from '../../api/labels'
import type { MonthListing } from '../../api/months'
import { scrollElementIntoView } from '../../lib/scroll'
import { BASE, navigate } from '../../router'
import { closingEntryPath, followClosingLink } from '../../lib/monthNavigation'
import { monthStatusLabel } from '../../lib/workflowLanguage'
import { useI18n } from '../../i18n'
import { Badge } from '../ui/badge'
import { Tooltip, TooltipContent, TooltipTrigger } from '../ui/tooltip'



export const STMT_ANCHORS = [
  { id: 'stmt-bs', label: '资产负债表', en: 'Balance sheet' },
  { id: 'stmt-is', label: '利润表', en: 'Income statement' },
  { id: 'stmt-cf', label: '现金流量表', en: 'Cash flow statement' },
  { id: 'stmt-equity', label: '所有者权益变动表', en: 'Changes in equity' },
  { id: 'stmt-notes', label: '附注', en: 'Notes' },
] as const



const STMT_ANCHOR_IDS = STMT_ANCHORS.map((a) => a.id)





const SPY_OFFSET = 72














function useScrollSpy(ids: readonly string[], enabled: boolean): string | null {
  const [cur, setCur] = useState<string | null>(null)

  useEffect(() => {
    if (!enabled) { setCur(null); return }

    let io: IntersectionObserver | null = null
    let bound = ''
    const offset = () => parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || SPY_OFFSET

     
    const pick = () => {
      let hit: string | null = null
      let first: string | null = null
      for (const id of ids) {
        const el = document.getElementById(id)
        if (!el) continue
        if (first === null) first = id
        if (el.getBoundingClientRect().top - 1 <= offset()) hit = id
      }
      setCur(hit ?? first)
    }

    const bind = () => {
      const els = ids.map((id) => document.getElementById(id))
        .filter((el): el is HTMLElement => el !== null)
      const key = els.map((el) => el.id).join('|') + ':' + offset()
      if (key === bound) return
      bound = key
      io?.disconnect()
      io = null
      if (!els.length) { setCur(null); return }
      io = new IntersectionObserver(pick, {
        rootMargin: `-${offset()}px 0px 0px 0px`,
        threshold: [0, 1],
      })
      for (const el of els) io.observe(el)
      pick()
    }

    bind()
    const mo = new MutationObserver(bind)
    mo.observe(document.body, { childList: true, subtree: true })
    const chrome = new MutationObserver(bind)
    chrome.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] })
    return () => { mo.disconnect(); chrome.disconnect(); io?.disconnect() }
  }, [ids, enabled])

  return cur
}

interface NavItem {
  to: string
  label: string
  en: string
  Icon: LucideIcon
}

const NAV_DAILY: NavItem[] = [
  { to: 'overview', label: '总览', en: 'Overview', Icon: LayoutDashboard },
  { to: 'spending', label: '收支', en: 'Cash activity', Icon: ArrowRightLeft },
  { to: 'months', label: '月结', en: 'Month-end close', Icon: CalendarCheck },
  { to: 'statements', label: '报表', en: 'Reports', Icon: FileText },
  { to: 'books/journal', label: '账簿', en: 'Books', Icon: BookOpen },
  { to: 'portfolio', label: '投资', en: 'Investments', Icon: TrendingUp },
]

const NAV_PRO: NavItem[] = [
  { to: 'setup', label: '账户', en: 'Accounts', Icon: Wallet },
  { to: 'assets', label: '固定资产', en: 'Fixed assets', Icon: Package },
  { to: 'policy', label: '会计政策', en: 'Accounting policies', Icon: Scale },
  { to: 'rules', label: '分类规则', en: 'Rules', Icon: Tags },
  { to: 'booking', label: '建账登记', en: 'Ledger setup', Icon: ClipboardList },
]



const IN_FLOW = ['month', 'upload', 'review', 'months']

const ITEM =
  'flex min-h-9 w-full items-center gap-2.5 rounded-input px-2.5 py-2 text-left text-sm'
  + ' no-underline transition-colors focus-visible:ring-3 focus-visible:ring-bright'
  + ' focus-visible:outline-none'
const ITEM_ON = 'bg-bg-neutral font-bold text-forest'
const ITEM_OFF = 'text-ink-2 hover:bg-bg-neutral hover:text-forest'



const ICON_ON = 'text-forest'
const ICON_OFF = 'text-ink-3 group-hover:text-ink-2'




const ANCHOR =
  'rounded-input px-2 py-1 text-min no-underline transition-colors'
  + ' focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none'
const ANCHOR_OFF = 'text-ink-3 hover:bg-bg-neutral hover:text-forest'





function jumpTo(id: string) {
  scrollElementIntoView(document.getElementById(id), { block: 'start' })
}

export function Sidebar({ page, cur, closingHref = closingEntryPath, monthlyReport = false, collapsed, onToggle, onPick }: {
  page: string
   
  cur: MonthListing | null
  closingHref?: string
  monthlyReport?: boolean
  collapsed: boolean
   
  onToggle?: () => void
   
  onPick?: () => void
}) {
  const { t } = useI18n()
  const monthLabel = cur && monthStatusLabel(
    'label' in cur ? cur.label : cur.workflow?.label ?? (cur.state === 'applied' ? '已入账' : STATE_CN[cur.state]) ?? cur.state,
    t,
  )
  const go = (to: string) => { navigate(`${BASE}/${to}`); onPick?.() }

   
  const spy = useScrollSpy(STMT_ANCHOR_IDS, page === 'statements' && !collapsed)

  const item = (n: NavItem) => {
    const monthly = n.to === 'months'
    const href = monthly ? closingHref : BASE + '/' + n.to
    const active = monthly ? IN_FLOW.includes(page) || monthlyReport
      : !monthlyReport && (page === n.to || (n.to === 'books/journal' && page.startsWith('book-')))
    const title = monthly && cur
      ? `${t(n.label, n.en)} ${cur.month} ${monthLabel}`
      : t(n.label, n.en)
    const link = (
      <a data-primary-nav={n.to} href={href} title={collapsed ? title : undefined}
         aria-label={collapsed ? title : undefined}
         aria-current={active ? 'page' : undefined}
         className={`group ${ITEM} ${active ? ITEM_ON : ITEM_OFF} ${
           collapsed ? 'justify-center px-0' : monthly ? 'h-auto min-h-14' : ''}`}
         onClick={event => followClosingLink(event, () => {
           if (href !== window.location.pathname + window.location.search + window.location.hash) navigate(href)
           onPick?.()
         })}>
        <n.Icon className={`size-4 shrink-0 transition-colors ${
          active ? ICON_ON : ICON_OFF}`} aria-hidden="true" />
        {!collapsed && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block whitespace-normal">{t(n.label, n.en)}</span>
              {monthly && <span className="mt-1 flex min-h-7 flex-wrap items-center gap-1.5">
                <span className="text-tiny font-normal text-ink-3 tnum">{cur?.month ?? ' '}</span>
                {cur && <Badge variant={(STATE_BADGE[cur.state] ?? 'mut') as 'ok' | 'bad' | 'mut'}>{monthLabel}</Badge>}
              </span>}
            </span>
          </>
        )}
      </a>
    )

    return (
      <div key={n.to}>
        {


}
        {collapsed
          ? (
            <Tooltip>
              <TooltipTrigger render={link} />
              <TooltipContent side="right">{title}</TooltipContent>
            </Tooltip>
          )
          : link}

        {!collapsed && n.to === (monthlyReport ? 'months' : 'statements') && page === 'statements' && (
          <div data-nav-context="statements" className="ml-4 flex flex-col gap-0.5 py-1 pl-2">
            {STMT_ANCHORS.map(a => <a key={a.id} href={'#' + a.id}
              aria-current={a.id === spy ? 'location' : undefined}
              className={`${ANCHOR} ${a.id === spy ? ITEM_ON : ANCHOR_OFF}`}
              onClick={event => { event.preventDefault(); jumpTo(a.id); onPick?.() }}>{t(a.label, a.en)}</a>)}
          </div>
        )}
        {!collapsed && !monthlyReport && n.to === 'books/journal' && page.startsWith('book-') && (
          <div data-nav-context="books" className="ml-4 flex flex-col gap-0.5 py-1 pl-2">
            {[{to:'journal',label:'序时账',en:'Journal',page:'book-journal'},{to:'account-balances',label:'科目余额表',en:'Account balances',page:'book-balances'}].map(book => <a
              key={book.to} href={BASE+'/books/'+book.to} aria-current={page === book.page ? 'page' : undefined}
              className={ANCHOR+' '+(page === book.page ? ITEM_ON : ANCHOR_OFF)}
              onClick={event=>{event.preventDefault();go('books/'+book.to)}}>{t(book.label,book.en)}</a>)}
          </div>
        )}
      </div>
    )
  }

  return (
    <nav className="flex h-full min-h-0 flex-col gap-5" aria-label={t('主导航', 'Main navigation')}>
      <div data-nav-scroll className="min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
        <div className="flex flex-col gap-5">
          <Group label={t('日常', 'Daily')} collapsed={collapsed}>{NAV_DAILY.map(item)}</Group>
          <Group label={t('专业', 'Advanced')} collapsed={collapsed}>{NAV_PRO.map(item)}</Group>
        </div>
      </div>
      {onToggle && (
        <button type="button" onClick={onToggle}
                title={collapsed ? t('展开导航', 'Expand navigation') : t('收起导航', 'Collapse navigation')}
                aria-label={collapsed ? t('展开导航', 'Expand navigation') : t('收起导航', 'Collapse navigation')}
                className={`${ITEM} ${ITEM_OFF} mt-auto shrink-0 ${
                  collapsed ? 'justify-center px-0' : ''}`}>
          {collapsed
            ? <PanelLeftOpen className="size-4 shrink-0" aria-hidden="true" />
            : <PanelLeftClose className="size-4 shrink-0" aria-hidden="true" />}
          {!collapsed && <span className="text-min">{t('收起', 'Collapse')}</span>}
        </button>
      )}
    </nav>
  )
}

function Group({ label, collapsed, children }: {
  label: string; collapsed: boolean; children: React.ReactNode
}) {
  return (
    <div className="flex shrink-0 flex-col gap-0.5">
      {!collapsed && <span className="px-2.5 pb-1 text-tiny tracking-[1px] text-ink-3">
        {label}
      </span>}
      {children}
    </div>
  )
}
