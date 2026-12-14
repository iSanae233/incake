import type { MonthStep } from '../api/types'
import type { Translate } from '../i18n'

const steps: Record<MonthStep, string> = {
  1: 'Statements and sources', 2: 'Review and post', 3: 'Month-end close',
}
export const monthStepLabel = (step: MonthStep, label: string, t: Translate) => t(label, steps[step])

const actions: Record<string, string> = {
  extract: 'Select sources and read statements', close: 'Close month and generate reports',
  upload: 'Upload statements', review: 'Review imported entries', balances: 'Reconcile closing balances',
  view_entries: 'View posted entries', reports: 'View monthly reports', prepare_close: 'Go to month-end close',
  apply_investment_funding: 'Update investment postings', investment_funding: 'Review investment funding',
  presentation_review: 'Provide month-end evidence', view_run: 'View active task',
  apply_recovery_month: 'Go to the interrupted month', recover: 'Review and resume task',
  preview: 'Preview',
}
export function monthActionLabel(action: { id: string; label: string }, t: Translate) {
  const english = action.id === 'apply' ? action.label === '重新入账' ? 'Repost entries' : 'Confirm and post'
    : actions[action.id] ?? action.label
  return t(action.label, english)
}

const statuses: Record<string, string> = {
  '处理中': 'In progress', '待恢复': 'Needs recovery', '已结账': 'Closed', '已入账': 'Posted',
  '待重试': 'Needs retry', '资料待更新': 'Sources need updating', '待识别': 'Ready to import',
  '待补资料': 'Missing documents', '待核对': 'Needs review', '待结账': 'Ready to close',
  '待期末计价': 'Pending valuation', '待入账': 'Ready to post', '进行中': 'In progress', '尚未开始': 'Not started',
  '未开始': 'Not started', '待读取': 'Waiting for data', '待处理': 'Open tasks', '资料收集中': 'Collecting statements', '待确认': 'Needs review',
}
export const monthStatusLabel = (label: string, t: Translate) => t(label, statuses[label] ?? label)
