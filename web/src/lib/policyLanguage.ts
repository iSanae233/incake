import type { Translate } from '../i18n'

const groups: Record<string, string> = {
  '记账与列报币种': 'Currencies and reporting', '币种': 'Currencies', '币种与列报': 'Currencies and reporting', '固定资产': 'Fixed assets',
  '固定资产购置': 'Fixed asset acquisition', '固定资产折旧': 'Fixed asset depreciation', '折旧': 'Depreciation', '外币折算': 'Foreign currency translation', '公允价值计量': 'Fair value measurement',
  '加密资产': 'Crypto assets', '质押收益': 'Staking income', '对账控制': 'Reconciliation controls',
  '投资分析': 'Investment analysis', '来源识别': 'Source matching',
}
const labels: Record<string, string> = {
  functional_currency: 'Functional currency', currencies: 'Reporting currencies',
  'fixed_assets.treatment': 'Fixed asset treatment', 'fixed_assets.capitalize_min': 'Capitalization threshold',
  'fixed_assets.capitalize_sources': 'Expense accounts eligible for asset detection', 'fixed_assets.cost_account': 'Fixed asset cost account',
  'fixed_assets.method': 'Default depreciation method', 'fixed_assets.life_months': 'Default useful life',
  'fixed_assets.residual_rate': 'Default residual value rate', 'fixed_assets.start': 'Depreciation start month',
  'fixed_assets.rounding': 'Depreciation rounding',
  'fx.method': 'Foreign currency translation method', 'fx.base_month': 'Opening month for FX revaluation',
  'fx.first_month': 'First month of FX postings', 'fx.pnl_account': 'Exchange gain or loss account',
  'fx.technical_equity': 'FX revaluation offset account',
  'fair_value.first_month': 'First month of fair value measurement', 'fair_value.pnl_account': 'Fair value gain or loss account',
  'fair_value.unit_cost': 'Holdings valued from market prices', 'fair_value.snapshot': 'Holdings valued from snapshots',
  'fair_value.snapshot_window_days': 'Net asset value evidence window', 'fair_value.cost_method': 'Investment cost method',
  'crypto.measurement': 'Crypto valuation method', 'crypto.staking.recognize': 'Staking income recognition',
  'crypto.staking.gross_presentation': 'Staking income presentation', 'crypto.staking.income_account': 'Staking income account',
  'crypto.staking.fee_account': 'Staking fee account', 'crypto.staking.ledger_types': 'Eligible staking transaction types',
  'matching.merge': 'Cross-source transaction matching', 'audit.tolerance': 'Reconciliation tolerance',
  'audit.allow_negative': 'Accounts allowed a negative balance', 'audit.coverage_window_days': 'Statement coverage window',
  'invest.benchmark': 'Investment performance benchmark',
}
const choices: Record<string, string> = {
  weighted_average: 'Weighted average', fifo: 'FIFO', capitalize: 'Capitalize', expense: 'Expense',
  straight_line: 'Straight line', double_declining: 'Double declining balance', declining_balance: 'Declining balance', fair_value: 'Fair value',
  cost: 'Cost', cost_impairment: 'Cost less impairment',
}

export const policyGroupLabel = (value: string, t: Translate) => t(value, groups[value] ?? value)
export const policyItemLabel = (key: string, value: string, t: Translate) => t(value, labels[key] ?? value)
const plainChoices: Record<string, string> = {
  capitalize: '确认后按期折旧', expense: '一次性计入当月支出', fair_value: '按月末市价计量', cost: '按成本计量',
}
export const policyChoiceLabel = (key: string, value: string, t: Translate) => t(plainChoices[key] ?? value, choices[key] ?? value)
export const policyUnitLabel = (value = '', t: Translate) =>
  t(value, value === '月' ? 'months' : value === '天' ? 'days' : value)
