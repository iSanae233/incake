import type {
  AccountActionCap, AccountType, IdentifyAction,
  IdentifyReasonCode, MergeRound, ReconcilePrev, ReconcileReason, SetupAccounts, TaskStage,
  TransferEvidenceState,
} from './types'

export const STATE_CN: Record<string, string> = {
  empty: '未开始', collecting: '资料收集中', extracted: '待确认',
  reviewed: '待入账', applied: '待结账', closed: '已结账',
}
export const STATE_BADGE: Record<string, string> = {
  closed: 'ok', extracted: 'bad', reviewed: 'bad',
}

export const STAGE_CN: Record<TaskStage, string> = {
  extract: '识别', apply: '入账', close: '结账',
  book: '入账并出报表', all: '重新入账',
  correction_preview: '影响预览', correction_execute: '更新账本和报表', correction_recover: '恢复更正',
}

export const REASON_CN: Record<string, string> = {
  uncategorized: '待分类',
  'durable-confirm': '可能是固定资产',
  confirm: '待核对',
}
export const REASON_WHY: Record<string, string> = {
  uncategorized: '请选择类别。',
  'durable-confirm': '已达固定资产门槛，请核对用途。',
  confirm: '请核对付款明细。',
}

const MERGE_ROUND_CN: Record<MergeRound, string> = {
  serial: '重复导出', transfer: '账户间划转', n26_bridge_receipt: '已核对 N26 账单',
}
const MERGE_ROUND_WHY: Record<MergeRound, string> = {
  serial: '两份账单中的同一笔交易。',
  transfer: '转出和转入合并为一笔。',
  n26_bridge_receipt: '已关联 N26 账单，只记一笔。',
}

export function mergeRoundCn(round: string): string {
  const hit = MERGE_ROUND_CN[round as MergeRound]
  if (hit) return hit
  console.warn(`未知的合并判据「${round}」，界面只说这是合并的一笔`)
  return '合并识别'
}
export function mergeRoundWhy(round: string): string {
  return MERGE_ROUND_WHY[round as MergeRound]
    ?? '两份账单合并为一笔。'
}

export const REVERSAL_TAG = 'reversal'

const REVERSAL_CN = '已与另一笔互冲'
export const REVERSAL_WHY =
  '收支相抵，合计为零。'

export function reversalParts(counterpartVoucher?: string | null): {
  before: string
  voucher: string | null
  after: string
} {
  return counterpartVoucher
    ? { before: '已与 ', voucher: counterpartVoucher, after: ' 互冲' }
    : { before: REVERSAL_CN, voucher: null, after: '' }
}

export function reversalCn(counterpartVoucher?: string | null): string {
  const { before, voucher, after } = reversalParts(counterpartVoucher)
  return before + (voucher ?? '') + after
}

export const FEED_KIND_CN: Record<string, string> = {
  exp: '支出', inc: '收入', mut: '内部划转', fin: '投资与还款',
}

export const SOURCE_CN: Record<string, string> = {
  manual: '手动记账', bill: '账单导入',
  other: '月末计量 / 历史分录',
}

export const TAG_CN: Record<string, string> = {
  merged: '合并', transfer: '划转', manual: SOURCE_CN.manual!,
}

export const CLOSED_MONTH_CONFIRM =
  '本月已结账，修改将保存为更正草稿。'

export const ENTRY_FIELD_CN: Record<string, string> = {
  date: '日期', amount: '金额', currency: '币种', category: '类别',
  to_account_id: '转入账户', to_sub_account: '转入科目',
  note: '备注', payee: '商户 / 对方',

  add_rule: '以后都这么记',

  transfer_account_id: '改为账户间划转',
}

export const TRANSACTION_KIND_CN: Record<string, string> = {
  security_buy: '证券买入',
  security_sell: '证券卖出',
  repayment: '还款',
  refund: '退回支出',
  borrowing: '借入／往来',
  external_purpose: '按最终用途记账',
  legacy_liability_transfer: '旧版负债资金往来',
}

export const TRANSFER_CN = '账户之间的划转'

export const TRANSFER_EVIDENCE_STATE_CN: Record<TransferEvidenceState, string> = {
  unselected: '尚未选择对方账户',
  user_declared: '已确认单边划转',
  suggested: '有建议账户',
  ambiguous: '有多个可能的账户',
  paired: '已配对',
}

export const UNDO_DECISION_CTA = '撤销确认'
export const UNDO_DECISION_CONFIRM =
  '撤销后将清空已填内容，需重新确认。'

export const NEEDS_REAPPLY_CN =
  '本月已入账，需重新入账才生效。'

export const RECONCILE_REASON_CN: Record<ReconcileReason, string> = {
  removed: '账单被删除',
  replaced: '账单被替换',
  changed: '识别结果变动',
}

export function reconcileReasonCn(reason: string): string {
  return (RECONCILE_REASON_CN as Record<string, string>)[reason] ?? reason
}

export function reconcilePrevCn(prev: ReconcilePrev): string | null {
  if (!prev) return null
  if ('category_cn' in prev && prev.category_cn) return prev.category_cn
  if ('transfer_account_cn' in prev && prev.transfer_account_cn) {
    return prev.transfer_account_cn
  }
  return null
}

const RECONFIRM_CN = '账单变动，需重新确认'

export const RECONFIRM_BADGE_CN = '需重新确认'

export function reconfirmCn(prev: ReconcilePrev): string {
  const was = reconcilePrevCn(prev)
  return was ? `${RECONFIRM_CN}；原来记为「${was}」。` : `${RECONFIRM_CN}。`
}

export const LOCKED_WHY: Record<string, string> = {
  functional_currency:
    '如需更换本位币，请新建账本。',
}

export const KEY_CN: Record<string, string> = {
  functional_currency: '记账本位币',
  'fixed_assets.treatment': '固定资产购置',
  'fixed_assets.capitalize_min': '固定资产确认门槛',
  'crypto.measurement': '加密资产计量',
  'fair_value.cost_method': '投资成本法',
}
export const VALUE_CN: Record<string, string> = {
  capitalize: '资本化，按期折旧',
  expense: '一次性计入费用',
  fair_value: '按月末市价计量',
  cost: '按买入成本计量',
  CNY: '人民币（CNY）',
  weighted_average: '加权平均法',
  fifo: '先进先出法',
}

export type Method = 'straight_line' | 'double_declining'

export const METHOD_CN: Record<Method, string> = {
  straight_line: '直线法',
  double_declining: '双倍余额递减法',
}

export const RESIDUAL_RATE_MAX = 90

export const ROOT_CN: Record<string, string> = {
  Assets: '资产', Liabilities: '负债', Equity: '权益',
  Income: '收入', Expenses: '费用',
}

export const ROOT_SIGN_FLIP: ReadonlySet<string> =
  new Set(['Liabilities', 'Equity', 'Income'])

export const MEASURE_ATTR = {

  cost: '成本',

  fairValue: '公允价值变动',

  original: '原值',

  accumDep: '减：累计折旧',
} as const

export const ACCOUNT_TYPE_CN: Record<AccountType, string> = {
  cash: '现金 / 钱包', bank: '银行', broker: '证券 / 基金',
  crypto: '加密资产', credit: '信用 / 借贷', other: '其他',
}

export const ACCOUNT_STATUS_CN: Record<string, string> = {
  active: '在用', closed: '已停用', deleted: '已删除',
}

export const ACCOUNT_STATUS_BADGE: Record<string, 'ok' | 'mut' | 'bad'> = {
  active: 'ok', closed: 'mut', deleted: 'bad',
}

export const ACCOUNT_ACTION_CN: Record<AccountActionCap, string> = {
  can_rename: '改名', can_close: '停用', can_reopen: '启用', can_delete: '删除',
}

export const ACCOUNT_SOURCE_CN: Record<string, string> = {
  channel: '建账时添加的来源', manual: '手工科目',
}

export const DELETE_MODE_CN: Record<string, string> = {
  drop: '直接删除', forward: '按日期删除',
}
export const DELETE_MODE_WHY: Record<string, string> = {
  drop: '没有关联记录。',
  forward: '从删除日起停止记账，保留历史记录。',
}

export const DROP_MODE_CN: Record<string, string> = {
  written: '已删除', absent: '无此记录',
  manual: '需手动删除科目',
}

export const WRITE_MODE_CN: Record<string, string> = {
  written: '已写入', snippet: '需手动添加科目', unchanged: '无变化',
}

export const ACCOUNT_NAME_MAX = 60

export const AMENDMENT_BASIS_CN: Record<string, string> = {
  change_in_policy: '会计政策变更',
  change_in_estimate: '会计估计变更',
}

const IDENTIFY_REASON_CN: Record<IdentifyReasonCode, string> = {
  ok: '可读取',
  pdf_locked: '需要密码',
  xlsx_unparseable: '无法读取表格',
  unsupported: '格式不支持',
  period_mismatch: '月份不符',
  parse_failed: '读取失败',

  ocr_unavailable: '文字识别不可用',
}

export function identifyReasonCn(code: string): string {
  return (IDENTIFY_REASON_CN as Record<string, string>)[code] ?? code
}

export const IDENTIFY_ACTION_CN: Record<Exclude<IdentifyAction, 'update_app'>, string> = {
  update_password: '更新密码',
  reupload: '重新上传',
}

export function setupAccountsCn(acc: SetupAccounts | null): string {
  if (!acc) return '已添加'
  if (acc.mode === 'snippet') return '已添加账户，请手动添加科目'
  if (acc.created.length) return '已添加'
  if (acc.skipped.length) return '已添加账户，沿用已有科目'
  return '已添加'
}
