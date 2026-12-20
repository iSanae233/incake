import type { StatementSummary, StatementInterval } from '../api/sourceTypes'
import { useI18n } from '../i18n'
import { Amount } from './Amount'

function Balances({ opening, closing, currency }: Pick<StatementSummary, 'opening' | 'closing' | 'currency'>) {
  const { t } = useI18n()
  if (!currency || opening == null && closing == null) return null
  const balances = [
    { label: t('期初余额', 'Opening balance'), value: opening },
    { label: t('期末余额', 'Closing balance'), value: closing },
  ]
  return <div className="flex min-w-0 flex-wrap gap-x-5 gap-y-1">
    {balances.map(({ label, value }) =>
      <div className="flex min-w-0 max-w-full flex-wrap items-baseline gap-x-2" key={label}>
        <span className="text-min text-ink-3">{label}</span>
        <Amount raw={value} ccy={value == null ? undefined : currency} size="sm"
          align="left" overflow="scroll" scrollLabel={label} />
      </div>)}
  </div>
}

export function StatementSummaryView({ statement }: { statement: StatementSummary }) {
  const { t } = useI18n()
  const { declared, observed, transaction_count: count, currency } = statement
  const outside = statement.outside_month_count ?? 0
  const emptySelection = statement.outside_month_count != null && !count && !declared.length
  const card = statement.product === 'credit_card'
  const totals = [
    [card ? t('还款、退款等', 'Repayments, refunds and other credits') : t('流入', 'Inflows'), statement.inflow],
    [card ? t('消费、费用等', 'Purchases, fees and other debits') : t('流出', 'Outflows'), statement.outflow],
  ] as const
  const date = (day: string) => <time className="whitespace-nowrap" dateTime={day}>{day}</time>
  const range = ({ start, end }: StatementInterval) => start === end ? date(start) : <>{date(start)}{t(' 至 ', ' to ')}{date(end)}</>
  return <div data-statement-summary className="min-w-0 space-y-1 text-min text-ink [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      {card && <span>{t('信用卡', 'Credit card')}</span>}
      <span>{currency}</span>
      <span>{outside
        ? t(`本月 ${count} 笔`, `${count} this month`)
        : t(`${count} 笔交易`, count === 1 ? '1 transaction' : `${count} transactions`)}</span>
      {outside > 0 && <span>{t(`月外 ${outside} 笔未计入`, `${outside} outside this month excluded`)}</span>}
      {!emptySelection && !statement.complete && <span className="text-warn">{t('未核实整月覆盖', 'Full month not verified')}</span>}
    </div>
    {!emptySelection && <div className="grid min-w-0 gap-1 empty:hidden">
      {currency ? <div className="flex flex-wrap gap-x-5 gap-y-1 empty:hidden">{totals.map(([label, value]) => value != null && <div key={label} className="flex min-w-0 max-w-full flex-wrap items-baseline gap-x-2">
        <span className="text-ink-3">{label}</span>
        <Amount raw={value} ccy={currency} size="sm" align="left" overflow="scroll" scrollLabel={label} />
      </div>)}</div> : statement.currency_totals?.map(row => (
        <div key={row.currency} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <strong>{row.currency}</strong>
          <span>{t(row.transaction_count + ' 笔', row.transaction_count === 1 ? '1 transaction' : row.transaction_count + ' transactions')}</span>
          <span>{totals[0][0]} <Amount raw={row.inflow} unit={row.currency}/></span>
          <span>{totals[1][0]} <Amount raw={row.outflow} unit={row.currency}/></span>
          {row.closing != null && <span>{t('期末余额','Closing balance')} <Amount raw={row.closing} unit={row.currency}/></span>}
        </div>))}
    </div>}
    {declared.map(period => <div key={period.start + '/' + period.end}>
      <span>{t('结单期间', 'Statement period')} {range(period)}</span>
      <Balances {...period} currency={currency} />
    </div>)}
    {!emptySelection && !declared.length && <div>{observed
      ? <>{t('交易日期', 'Transaction dates')} {range(observed)}</>
      : t('账单未列明期间', 'Statement period not specified')}</div>}
    {statement.gaps?.map(gap => <div key={gap.start + '/' + gap.end} className="text-warn">
      {t('未覆盖', 'Not covered')} {range(gap)}
    </div>)}
    {!declared.length && <Balances {...statement} />}
  </div>
}

export function StatementComparison({ previous, current }: {
  previous?: StatementSummary | null
  current: StatementSummary
}) {
  const { t } = useI18n()
  if (!previous) return <StatementSummaryView statement={current} />
  const facts = (s: StatementSummary) => JSON.stringify([
    s.transaction_count, s.outside_month_count ?? 0, s.currency, s.complete, s.opening, s.closing, s.inflow, s.outflow, s.product,
    s.currency_totals, s.observed?.start, s.observed?.end, s.gaps.map(g => [g.start, g.end]),
    s.declared.map(p => [p.start, p.end, p.opening, p.closing]),
  ])
  const reasons = [
    previous.format_id !== current.format_id && t('格式已变化', 'Format changed'),
    previous.mapping_revision !== current.mapping_revision && t('映射版本已变化', 'Mapping revision changed'),
    previous.mapping_sha256 !== current.mapping_sha256 && t('映射内容已变化', 'Mapping content changed'),
    (previous.schema_version !== current.schema_version || previous.reader_version !== current.reader_version)
      && t('读取规则已变化', 'Reader rules changed'),
    previous.file_sha256 !== current.file_sha256 && t('文件内容已变化', 'File content changed'),
  ].filter(Boolean)
  if (!reasons.length && facts(previous) === facts(current)) return <StatementSummaryView statement={current} />
  return <div className="min-w-0 space-y-2" data-statement-comparison>
    {reasons.length > 0 && <p className="m-0 text-min text-warn">{reasons.join(t('，', ', '))}</p>}
    <div className="flex min-w-0 flex-wrap gap-x-5 gap-y-3">
      {[previous, current].map((summary, index) => (
        <div key={index} className="min-w-0 flex-1 basis-64 space-y-1">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <strong>{index === 0 ? t('原先', 'Previous') : t('本次', 'New')}</strong>
            {summary.mapping_revision != null && <span className="text-min text-ink-3">{t('映射版本', 'Mapping revision')} {summary.mapping_revision}</span>}
          </div>
          <StatementSummaryView statement={summary} />
        </div>
      ))}
    </div>
  </div>
}
