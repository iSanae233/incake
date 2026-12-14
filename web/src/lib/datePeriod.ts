 
export const MONTH_RE = /^(?!0000)[0-9]{4}-(0[1-9]|1[0-2])$/
export const localDate = (date = new Date(Date.now())) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
export const localMonth = () => localDate().slice(0, 7)
export type PeriodMode = 'month' | 'range'
export type MonthRange = { from: string; to: string }

export function shiftMonth(month: string, offset: number) {
  const [year, index] = month.split('-').map(Number)
  const number = index! - 1 + offset
  return `${String(year! + Math.floor(number / 12)).padStart(4, '0')}-${String(((number % 12) + 12) % 12 + 1).padStart(2, '0')}`
}

const monthIndex = (month: string) => Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7))
export const monthSpanLength = (from: string, to: string) => monthIndex(to) - monthIndex(from) + 1

export function rangeError(from: string, to: string, t: (zh: string, en: string) => string = zh => zh) {
  if (!MONTH_RE.test(from) || !MONTH_RE.test(to)) return t('请选择开始月份和结束月份。', 'Select a start and end month.')
  if (to < from) return t('结束月份不能早于开始月份。', 'The end month cannot be before the start month.')
  if (monthSpanLength(from, to) > 24) return t('一次最多查询 24 个月。', 'Select no more than 24 months.')
  return null
}

export function monthDates(month: string) {
  const [year, m] = month.split('-').map(Number)
  const last = new Date(0)
  last.setFullYear(year!, m!, 0)
  return { from: `${month}-01`, to: `${month}-${String(last.getDate()).padStart(2, '0')}` }
}

export function dateShortcut(start: string, kind: 'month' | '30days' | 'today', today = localDate()) {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(start)) return null
  if (kind === 'today') return start <= today ? { from: start, to: today } : null
  if (kind === 'month') return monthDates(start.slice(0, 7))
  const [year, month, day] = start.split('-').map(Number)
  return { from: start, to: localDate(new Date(year!, month! - 1, day! + 29)) }
}
