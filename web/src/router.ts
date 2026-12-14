





import { useEffect, useState } from 'react'
import type { Locale } from './i18n'

export const BASE = '/app'

export function usePath(): string {
  const [path, setPath] = useState(() => window.location.pathname)
  useEffect(() => {
    const on = () => setPath(window.location.pathname)
    window.addEventListener('popstate', on)
    return () => window.removeEventListener('popstate', on)
  }, [])
  return path
}








export function useQueryParam(name: string): string | null {
  const [value, setValue] = useState(
    () => new URLSearchParams(window.location.search).get(name))
  useEffect(() => {
    const on = () => setValue(new URLSearchParams(window.location.search).get(name))
    window.addEventListener('popstate', on)
     
    on()
    return () => window.removeEventListener('popstate', on)
  }, [name])
  return value
}

type NavigationOptions = { keepScroll?: boolean; replace?: boolean }

export function navigate(to: string, opts?: NavigationOptions) {
  requestLeave(() => performNavigation(to, opts), to)
}
 
export function requestLeave(proceed: () => unknown, to?: string) {
  const event = new CustomEvent('ledger:leave', { cancelable: true, detail: { proceed, to } })
  window.dispatchEvent(event)
  if (!event.defaultPrevented) proceed()
}
 
 
const HISTORY_INDEX = 'ledgerNavigationIndex'
let historyPosition = typeof history.state?.[HISTORY_INDEX] === 'number' ? history.state[HISTORY_INDEX] as number : 0
let restoringTraversal = false, resumeTraversal = false, allowedTraversal = false, traversalDelta = 0
function stampHistory() {
  history.replaceState({ ...history.state, [HISTORY_INDEX]: historyPosition }, '', location.href)
}
stampHistory()
window.addEventListener('popstate', event => {
  if (!event.isTrusted) return
  const target = event.state?.[HISTORY_INDEX]
  if (restoringTraversal) {
    restoringTraversal = false; event.stopImmediatePropagation()
    if (resumeTraversal) { resumeTraversal = false; allowedTraversal = true; history.go(traversalDelta) }
    return
  }
  if (typeof target !== 'number') return
  if (allowedTraversal) { allowedTraversal = false; historyPosition = target; return }
  const delta = target - historyPosition
  if (!delta) return
  let held = false
  const leave = new CustomEvent('ledger:leave', { cancelable: true, detail: { to: location.href, proceed: () => {
    if (!held) return
    if (restoringTraversal) resumeTraversal = true
    else { allowedTraversal = true; history.go(delta) }
  } } })
  window.dispatchEvent(leave)
  if (!leave.defaultPrevented) { historyPosition = target; return }
  held = true; traversalDelta = delta; restoringTraversal = true
  event.stopImmediatePropagation(); history.go(-delta)
}, true)
function performNavigation(to: string, opts?: NavigationOptions) {
  if (opts?.replace) window.history.replaceState({ ...history.state, [HISTORY_INDEX]: historyPosition }, '', to)
  else {
    stampHistory()
    window.history.pushState({ [HISTORY_INDEX]: ++historyPosition }, '', to)
  }
   
   
   
   
   
   
  if (!opts?.keepScroll && !to.includes('#')) window.scrollTo(0, 0)
   
   
   
   
  queueMicrotask(() => window.dispatchEvent(new PopStateEvent('popstate')))
}





export function parse(path: string): { page: string; month: string | null } {
  const rest = path.startsWith(BASE) ? path.slice(BASE.length) : path
  const parts = rest.split('/').filter(Boolean)
  if (parts[0] === 'books') return { page: parts[1] === 'corrections' ? 'book-corrections' : parts[1] === 'report-drill' ? 'book-report-drill' : parts[1] === 'account-balances' ? 'book-balances' : 'book-journal', month: null }
  return { page: parts[0] ?? 'home', month: parts[1] ?? null }
}

export const BRAND = 'incake'







const PAGE_TITLE: Record<string, string> = {
  home: '',
   
  overview: '总览',
  spending: '收支',
  months: '月结',
  statements: '报表',
  'account-balances': '科目余额表',
  'book-balances': '科目余额表',
  'book-journal': '序时账',
  'book-report-drill': '项目构成',
  'book-corrections': '更正记录',
  portfolio: '投资',
   
  setup: '账户',
  assets: '固定资产',
  policy: '会计政策',
  rules: '分类规则',
  booking: '建账登记',
   
  month: '月结',
  upload: '账单上传',
  review: '确认',
   
  login: '登录',
  onboarding: '建账',
  'demo-onboarding': '演示账本',
   
  style: '组件样张',
}

const ENGLISH_PAGE_TITLE: Record<string, string> = {
  'overview': 'Overview',
  'spending': 'Cash activity',
  'portfolio': 'Investments',
  'statements': 'Reports',
  'book-journal': 'Journal',
  'book-balances': 'Account balances',
  'book-report-drill': 'Report details',
  'book-corrections': 'Corrections',
  'setup': 'Accounts',
  'policy': 'Accounting policies',
  'assets': 'Fixed assets',
  'booking': 'Account setup',
  'rules': 'Rules',
  'months': 'Month-end close',
  'month': 'Month-end close',
  'upload': 'Upload statements',
  'review': 'Review',
  'login': 'Sign in',
  'onboarding': 'Set up ledger',
  'demo-onboarding': 'Demo ledger',
  'style': 'Component library',
}

 
export function documentTitle(page: string, locale: Locale = 'zh-CN'): string {
  const titles = locale === 'en' ? ENGLISH_PAGE_TITLE : PAGE_TITLE
  const name = Object.hasOwn(titles, page) ? titles[page] : undefined
  return locale === 'en' ? name ? `${name} (${BRAND})` : BRAND
    : name ? `${name}（${BRAND}）` : BRAND
}
