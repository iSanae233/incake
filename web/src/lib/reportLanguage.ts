import type { ExportTable } from '../api/types'
import type { Locale, Message, Translate } from '../i18n'

 
export const reportLanguage = (locale: Locale): { locale?: 'en' } => locale === 'en' ? { locale } : {}

const tableTitles: Record<ExportTable, Message> = {
  bs: ['资产负债表', 'Balance sheet'],
  is: ['利润表', 'Income statement'],
  cf: ['现金流量表', 'Cash flow statement'],
  equity: ['所有者权益变动表', 'Statement of changes in equity'],
  balances: ['科目余额表', 'Trial balance'],
  rates: ['汇率参考', 'Reference exchange rates'],
  journal: ['序时账', 'Journal'],
  registers: ['审计底表', 'Registers and notes'],
}

export function reportTableTitle(table: string, t: Translate) {
  const title = tableTitles[table as ExportTable]
  return title ? t(...title) : table
}

const balanceGroups: Record<string, string> = {
  '货币资金': 'Cash and cash equivalents',
  '交易性金融资产': 'Trading financial assets',
  '其他应收款': 'Other receivables',
  '预付账款': 'Prepayments',
  '固定资产': 'Fixed assets',
  '无形资产': 'Intangible assets',
  '其他资产': 'Other assets',
  '其他应付款': 'Other payables',
  '长期借款': 'Long-term borrowings',
  '其他负债': 'Other liabilities',
}

export const reportAssetGroupLabel = (name: string, t: Translate) => t(name, balanceGroups[name] ?? name)
