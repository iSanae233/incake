import { reportAssetGroupLabel } from './reportLanguage.ts'
import type { Translate } from '../i18n'

const words: Record<string, string> = {
  '草稿': 'Draft', '正在预览': 'Previewing', '待确认更新': 'Ready for review', '正在更新': 'Updating',
  '已完成': 'Completed', '修改未完成': 'Update failed', '需要恢复': 'Recovery required', '已取消': 'Cancelled',
  '修改记录': 'Entry correction', '补记一笔': 'Add missing entry', '调整该笔凭证': 'Adjust entry',
  '撤销手工记录': 'Void manual entry', '撤销改判': 'Undo reclassification',
  '新增调整凭证': 'Add adjusting entry', '更正调整凭证': 'Edit adjusting entry', '撤销调整凭证': 'Void adjusting entry',
  '核对手工记录': 'Reconcile manual entry', '调整记账方式': 'Change posting', '修改期末余额': 'Edit closing balance',
  '修订识别结果': 'Correct imported entry', '补充报表列报依据': 'Add reporting evidence',
  '追溯调整会计政策': 'Apply policy retrospectively', '补充已发行月末行情': 'Add closing prices',
  '补记遗漏': 'Missing entry', '更正类别': 'Wrong category', '更正手工记录': 'Incorrect manual entry',
  '处理重复记账': 'Duplicate entry', '调整分录': 'Adjusting entry', '其他原因': 'Other', '重大前期差错': 'Material prior-period error',
  '已保存更正草稿，尚未修改正式账本': 'Draft saved', '已放弃更正草稿，未修改正式账本': 'Draft discarded',
  '已确认更正并发行': 'Correction applied and reports issued', '已保存本批备注': 'Notes saved',
  '已确认保存本批备注': 'Notes confirmed', '账本检查': 'Ledger', '预览依据': 'Preview inputs',
  '报表核对': 'Reports', '金额精度': 'Amount precision', '版本保留核对': 'Retention',
  '逐件购置确认': 'Purchase review', '原发行依据': 'Original issue',
  '完整候选账本加载无错误': 'Ledger validated', '计算前后的账本、来源、程序和运行依据一致': 'Inputs unchanged',
  '版本保留和比较期依赖已核验': 'Retention and comparisons verified',
  '已通过同源出表链校验': 'Reports reconciled', '同源Decimal与输出分位一致': 'Amounts agree to the cent',
  '现有输出无法准确保留分位，不能发行': 'Amount precision prevents issue',
  '需要重新入账，并更新相关已出报表。': 'Repost entries and update issued reports.',
  '需要重新入账。': 'Repost entries.', '需要更新相关已出报表。': 'Update issued reports.',
}

const items: Record<string, string> = {
  '资产': 'Assets', '负债': 'Liabilities', '所有者权益': 'Equity', '净利润': 'Net profit',
  '现金及等价物': 'Cash and cash equivalents', '流动资产': 'Current assets', '非流动资产': 'Non-current assets',
  '流动负债': 'Current liabilities', '非流动负债': 'Non-current liabilities',
  '资产负债核对': 'Balance sheet check', '收入': 'Income', '费用': 'Expenses',
  '生活费用': 'Living expenses', '本期净利润': 'Profit or loss for the period',
  '期初现金及等价物': 'Opening cash and cash equivalents',
  '经营活动现金流量净额': 'Net cash from operating activities',
  '投资活动现金流量净额': 'Net cash from investing activities',
  '筹资活动现金流量净额': 'Net cash from financing activities',
  '现金内部划转与换汇现金流量净额': 'Net cash from internal transfers and currency exchange',
  '其他（权益等）现金流量净额': 'Other net cash flows', '现金净变动': 'Net change in cash',
  '汇率变动对现金及现金等价物的影响': 'Exchange rate effects on cash and cash equivalents',
  '期末现金及等价物': 'Closing cash and cash equivalents', '（核对：账面期末）': 'Closing balance per ledger',
  '期初所有者权益': 'Opening equity', '实际所有者投入': 'Owner contributions', '实际所有者提取': 'Owner withdrawals',
  '直接权益变动（性质待说明）': 'Other direct changes in equity', '列示舍入差异（非账务变动）': 'Presentation rounding',
  '期末所有者权益': 'Closing equity', '变动后的核对末值': 'Calculated closing balance', '未解释核对差额': 'Unexplained difference',
}

export function correctionLabel(text: string, t: Translate) {
  if (Object.hasOwn(words, text)) return t(text, words[text]!)
  const dated = /^(.+?) (\d{4}-\d{2}(?:-\d{2})?)$/.exec(text)
  if (dated && Object.hasOwn(words, dated[1]!)) return t(text, words[dated[1]!] + ' ' + dated[2])
  const checked = /^已核验期间：([\d、-]+)$/.exec(text)
  if (checked) return t(text, 'Verified ' + checked[1]!.replaceAll('、', ', '))
  const confirmed = /^已确认预览并开始更正：([^；]+)(?:；([\s\S]*))?$/.exec(text)
  if (confirmed && Object.hasOwn(words, confirmed[1]!)) {
    const reason = words[confirmed[1]!]!
    return t(text, ['Correction started.', reason + '.', confirmed[2]].filter(Boolean).join(' '))
  }
  return text
}

export function comparisonLabel(key: string, label: string, t: Translate) {
  if (key.includes(':detail:') || key.startsWith('account:')) return label
  return Object.hasOwn(items, label) ? t(label, items[label]!) : reportAssetGroupLabel(label, t)
}
