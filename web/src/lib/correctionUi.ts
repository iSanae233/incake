import type { CreateEntryInput, ManualPrepaidTerms } from '../api/types'
import type { CorrectionOperation, CorrectionState, OperationType, EntryEditValues } from '../api/correctionTypes'
import { BASE, navigate } from '../router'

export const CORRECTION_STATE: Record<CorrectionState, string> = {
  draft: '草稿', previewing: '正在预览', ready: '待确认更新', executing: '正在更新', completed: '已完成',
  failed: '修改未完成', recovery_required: '需要恢复', cancelled: '已取消',
}
export const OPERATION_CN: Record<OperationType, string> = {
  manual_create: '补记一笔', manual_update: '修改记录', voucher_update: '调整该笔凭证', manual_void: '撤销手工记录', bill_override: '修改记录',
  bill_undo: '撤销改判', adjustment_create: '新增调整凭证', adjustment_update: '更正调整凭证', adjustment_void: '撤销调整凭证', source_link: '核对手工记录',
  queue_decisions: '调整记账方式',
  queue_balances: '修改期末余额',
  source_correct: '修订识别结果',
  reporting_fact: '补充报表列报依据',
  policy_restatement: '追溯调整会计政策',
  market_review: '补充已发行月末行情',
}
export const SOURCE_RESET_LABEL = '撤销账单修改'
export function patchInitial(value: EntryEditValues | null, fields: string[]): Record<string, string | string[]> {
  const source = (value ?? {}) as Record<string, unknown>
  return Object.fromEntries(fields.map(field => [field, field === 'add_rule' ? Array.isArray(source[field]) ? source[field] : [] : source[field] == null ? '' : String(source[field])]))
}
export function operationTitle(operation: CorrectionOperation) {
  const date = 'entry' in operation ? operation.entry.date : 'voucher' in operation ? operation.voucher.date : 'target' in operation ? operation.target.month : ''
  return operation.summary || (operation.type === 'source_correct' && operation.reset ? SOURCE_RESET_LABEL : OPERATION_CN[operation.type]) + (date ? ' ' + date : '')
}
export const correctionHref = (id?: string) => BASE + '/books/corrections' + (id ? '?' + new URLSearchParams({ correction: id }) : '')
export function goCorrection(id?: string) { navigate(correctionHref(id)) }
 
export function appHref(href: unknown) {
  if (typeof href !== 'string' || !href.startsWith(BASE + '/') || /[\\\r\n]/.test(href)) return null
  try { const url = new URL(href, window.location.origin); return url.origin === window.location.origin && url.pathname.startsWith(BASE + '/') ? url.pathname + url.search + url.hash : null } catch { return null }
}
export function sameJson(a: unknown, b: unknown) { return JSON.stringify(a) === JSON.stringify(b) }

export function sameManualPrepaid(a?: ManualPrepaidTerms | null, b?: ManualPrepaidTerms | null) {
  if (!a || !b) return !a && !b
  return a.expense_account === b.expense_account && a.start_month === b.start_month &&
    a.months === b.months && a.base_amount === b.base_amount
}

export function manualEntryPatch(value: CreateEntryInput, original: EntryEditValues | null, fields: string[]) {
  const initial = patchInitial(original, fields)
  return Object.fromEntries(Object.entries(value).filter(([key, item]) => {
    if (!fields.includes(key)) return false
    if (key === 'prepaid') return !sameManualPrepaid(value.prepaid, original?.prepaid)
    if (key === 'category' && value.prepaid) return false
    if (key === 'category' && original?.prepaid) return true
    return !sameJson(item, initial[key])
  }))
}
