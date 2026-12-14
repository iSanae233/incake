import { correctionLabel, comparisonLabel } from '../../lib/correctionLabels'
import { reportTableTitle } from '../../lib/reportLanguage'
import { useI18n } from "../../i18n"
import { isPostingQuantity } from '../../lib/presentation/amount'
import { archiveVersionLabel } from '../../lib/archivePresentation'
import { decodeCorrectionPreview, PREVIEW_INCOMPLETE, validAccountingEffect } from '../../api/correctionDecode'
import type { CorrectionPreview as Preview } from '../../api/correctionTypes'
import { Amount } from '../Amount'
import { Section, SectionHead, SectionBody } from '../layout/Section'
import { Banner } from '../layout/Banner'
import { Table, TableHeader, TableBody, TableHead, TableRow, TableCell } from '../ui/table'
import { VersionManager } from './VersionManager'
import { VoucherPostings } from './VoucherPostings'
import { MaterialPriorErrorImpact, PolicyRestatementImpact } from './HistoricalCorrectionImpact'

const CORE = [
  ['assets', '资产'], ['liabilities', '负债'], ['equity', '所有者权益'],
  ['net_profit', '净利润'], ['cash', '现金及等价物'],
] as const
const CHECK_LABELS: Record<string, string> = {
  candidate_ledger: '账本检查', preview_basis: '预览依据', candidate_close: '报表核对',
  report_precision: '金额精度', retention_plan: '版本保留核对',
  capitalization_threshold: '逐件购置确认', issued_booked_facts: '原发行依据',
}
type Check = Preview['checks'][number]


 
export function CorrectionPreview({ value, onRetentionChanged, completed = false, compact = false }: {
  value: Preview; completed?: boolean; compact?: boolean; onRetentionChanged: () => void
}) {
  const { t: uiText } = useI18n()
  const effect = value.accounting_effect
  const checkLabel = (check: Check) => correctionLabel(Object.hasOwn(CHECK_LABELS, check.code) ? CHECK_LABELS[check.code]! : check.label, uiText)
  if (!decodeCorrectionPreview(value).ok) return <Banner tone="warn">{PREVIEW_INCOMPLETE}</Banner>
  const policy = Boolean(value.policy_restatement)
  const material = Boolean(value.material_prior_error)
  const knownPassed = (check: Check) => Object.hasOwn(CHECK_LABELS, check.code) && check.status === 'passed'
  const passed = value.checks.length > 0 && value.checks.every(knownPassed) && value.months.every(month => month.checks.length > 0 && month.checks.every(knownPassed))
  const blocked = value.checks.some(check => check.status === 'blocked') || value.months.some(month => month.checks.some(check => check.status === 'blocked'))
  return <div className="flex flex-col gap-6 [&>section>div+div]:mt-2" data-correction-preview>
    {!completed && (validAccountingEffect(effect) ? <div data-accounting-effect className="space-y-1 text-sm">
      {effect.notice && !['需要重新入账，并更新相关已出报表。', '需要更新相关已出报表。', '需要重新入账。'].includes(effect.notice) && <p className="m-0">{correctionLabel(effect.notice, uiText)}</p>}
      {effect.reapply_months.length > 0 && <p className="m-0">{uiText("将重新入账：", "Months to repost: ")}{effect.reapply_months.join(uiText('、', ', '))}</p>}
      {effect.reissue_months.length > 0 && <p className="m-0">{uiText("将更新已出报表：", "Issued reports to update: ")}{effect.reissue_months.join(uiText('、', ', '))}</p>}
    </div> : <Banner tone="warn">{uiText("请重新预览，核对入账和报表影响后再确认。", "Preview again and review the entries and reports before confirming.")}</Banner>)}
    {!compact && <Section><SectionHead title={completed ? uiText("确认时的影响", "Impact at confirmation") : uiText("影响预览", "Preview changes")} meta={value.affected_months.join(uiText('、', ', '))}/><SectionBody>
      {value.blockers.map((blocker, index) => <Banner key={index} tone="warn">{blocker.month && <span className="mr-2 font-bold">{blocker.month}</span>}{blocker.detail}</Banner>)}
      {value.warnings.map((warning, index) => <Banner key={index} tone="warn">{typeof warning === 'string' ? warning : warning.detail}</Banner>)}
      <p data-check-summary className="m-0 text-sm text-ink-2">{passed ? uiText("检查通过", "Checks passed") : blocked ? uiText("存在未通过的检查", "Some checks failed") : uiText("检查结果待核对", "Review required")}</p>
      {value.checks.filter(check => check.status === 'blocked').map(check => <p key={check.code} className="my-1 text-sm text-neg"><span className="mr-2">{checkLabel(check)}</span>{correctionLabel(check.detail, uiText)}</p>)}
      {value.months.map(month => month.checks.filter(check => check.status === 'blocked').map(check => <p key={month.month + ':' + check.code} className="my-1 text-sm text-neg"><span className="mr-2 tnum">{month.month}</span><span className="mr-2 font-bold">{checkLabel(check)}</span>{correctionLabel(check.detail, uiText)}</p>))}
      <details className="mt-2 text-sm" data-check-details><summary className="cursor-pointer">{uiText("查看检查详情", "View check details")}</summary>
        <div className="mt-2 space-y-1">{value.checks.map(check => <p key={check.code} className="m-0 text-ink-2"><span className="mr-2">{checkLabel(check)}</span>{correctionLabel(check.detail, uiText)}</p>)}
          {value.months.map(month => <div key={month.month}><h3 className="mt-3 mb-1 text-sm font-bold">{month.month}</h3>{month.checks.map(check => <p key={check.code} className="my-1 text-ink-2"><span className="mr-2">{checkLabel(check)}</span>{correctionLabel(check.detail, uiText)}</p>)}</div>)}
        </div>
      </details>
    </SectionBody></Section>}
    {policy && <PolicyRestatementImpact preview={value} completed={completed} />}
    {material && <MaterialPriorErrorImpact preview={value} completed={completed} />}
    {!policy && !material && value.months.map(month => <Section key={month.month}><SectionHead title={month.month} meta={month.closed ? completed ? uiText('已更新报表', 'Reports updated') : uiText('拟更新已结账报表', 'Reports to update') : uiText('未结账月份', 'Open month')}>
      {!compact && <VersionManager month={month.month} onChanged={onRetentionChanged}/>}
    </SectionHead><SectionBody>
      {!month.changed && <p className="text-sm text-ink-3">{uiText("本月已核对，无变化。", "Month reviewed. No changes.")}</p>}
      {compact ? <ChangedReportRows statements={month.statements} /> : <ComparisonTable label={month.month + uiText('核心对比', ' comparison')} rows={CORE.map(([key, label]) => ({ key, label, before: month.before[key], after: month.after[key], delta: month.diff[key], unit: month.unit }))}/>}
      <details className="mt-3 text-sm" data-month-statement-details><summary className="cursor-pointer">{uiText("查看四表详细差异", "Compare all four statements")}</summary>
        <div className="mt-3 space-y-4">{month.statements.map(statement => <div key={statement.kind} data-statement-detail>
          <h3 className="mb-2 text-sm font-bold">{reportTableTitle(statement.kind, uiText)}</h3><ComparisonTable label={month.month + ' ' + reportTableTitle(statement.kind, uiText)} rows={statement.rows}/>
        </div>)}</div>
      </details>
    </SectionBody></Section>)}
    {!policy && (!compact || value.current_balance_effects.length > 0) && <Section><SectionHead title={uiText("科目余额变化", "Balance changes")} meta={uiText('截至 ', 'As of ') + value.current_as_of}/><SectionBody>
      <details data-current-balance-details><summary className="cursor-pointer text-sm">{uiText("查看科目余额变化", "View balance changes")}</summary>
        <div className="mt-3">{value.current_balance_effects.length ? <ComparisonTable label={uiText("更正后科目余额差异", "Account balances after correction")} firstColumn={uiText("科目", "Account")} rows={value.current_balance_effects.map(effect => ({ key: effect.account + ':' + effect.currency, label: effect.name, before: effect.before, after: effect.after, delta: effect.delta, unit: effect.currency, quantity: isPostingQuantity(effect.currency) }))}/>
          : <p className="text-sm text-ink-3">{uiText("本批未列示科目余额变更。", "No balance changes listed.")}</p>}</div>
      </details>
    </SectionBody></Section>}
    {!policy && (!compact || value.operations.some(operation => operation.before || operation.after)) && <Section><SectionHead title={uiText("凭证更改", "Journal entry changes")}/><SectionBody>{value.operations.map(operation => <details key={operation.operation_id} className="mb-2">
      <summary className="cursor-pointer text-sm">{uiText("查看更改前后分录", "Compare postings")}</summary>
      <div className="mt-3 space-y-4">{operation.before ? <div><h3 className="text-sm font-bold">{uiText("更正前", "Before correction")}</h3><VoucherPostings snapshot={operation.before}/></div> : <p className="text-sm text-ink-3">{uiText("未提供更正前分录。", "Original postings unavailable.")}</p>}
        {operation.after ? <div><h3 className="text-sm font-bold">{uiText("更正后", "After correction")}</h3><VoucherPostings snapshot={operation.after}/></div> : <p className="text-sm text-ink-3">{uiText("未提供更正后分录。", "Revised postings unavailable.")}</p>}</div>
    </details>)}</SectionBody></Section>}
    {(!compact || Boolean(value.retention.reclaim.length) || !value.retention.complete) && <Section><SectionHead title={completed ? uiText("确认时的版本保留计划", "Retention plan at confirmation") : uiText("版本保留与回收", "Version retention")}/><SectionBody>
      {value.retention.complete && !value.retention.reclaim.length && <p className="m-0 text-sm text-ink-2">{completed ? uiText("确认时无需回收旧报表", "No versions needed removal at confirmation") : uiText("本次不回收旧报表", "No previous versions will be removed")}</p>}
      {value.retention.reclaim.length > 0 && <div data-reclaim-visible><VersionReferences title={completed ? uiText("当时列为回收", "Previously scheduled for removal") : uiText("将回收", "To be removed")} values={value.retention.reclaim}/></div>}
      {!value.retention.complete && <Banner tone="warn">{completed ? uiText("确认时的版本保留记录不完整。", "The original retention record is incomplete.") : uiText("版本保留计划尚未核对完成，不能确认更新。", "Review retention before confirming the update.")}</Banner>}
      {value.retention.dependency_actions.filter(action => action.status === 'blocked').map((action, index) => <p key={index} className="text-sm text-warn"><span className="mr-2">{action.owner.month} {archiveVersionLabel(action.owner.archive, uiText)}</span>{action.detail}</p>)}
      <details className="mt-2 text-sm" data-retention-keep><summary className="cursor-pointer">{completed ? uiText("查看原计划保留版本", "View original retention plan") : uiText("查看本次保留版本", "View versions to keep")}</summary>
        <div className="mt-2"><VersionReferences title={uiText("保留", "Kept")} values={value.retention.keep}/>{value.retention.dependency_actions.filter(action => action.status === 'ready').map((action, index) => <p key={index} className="text-sm text-ink-2"><span className="mr-2">{action.owner.month} {archiveVersionLabel(action.owner.archive, uiText)}</span>{action.detail}</p>)}</div>
      </details>
    </SectionBody></Section>}
  </div>
}
function ChangedReportRows({ statements }: { statements: Preview['months'][number]['statements'] }) {
  const { t: uiText } = useI18n()
  const changed = statements.map(statement => ({
    ...statement,
    rows: statement.rows.filter(row => row.delta === null ? row.before !== row.after : !/^[-+]?0+(?:\.0+)?$/.test(row.delta)),
  })).filter(statement => statement.rows.length)
  return changed.length ? <div className="space-y-3">
    {changed.map(statement => <section key={statement.kind}>
      <h3 className="m-0 mb-2 text-sm font-bold">{reportTableTitle(statement.kind, uiText)}{uiText("的变化", " changes")}</h3>
      <ComparisonTable label={reportTableTitle(statement.kind, uiText) + uiText('的变化', ' changes')} rows={statement.rows} />
    </section>)}
  </div> : null
}
function ComparisonTable({ label, rows, firstColumn }: { label: string; firstColumn?: string; rows: (Preview['months'][number]['statements'][number]['rows'][number] & { quantity?: boolean })[] }) {
  const { t: uiText } = useI18n()
  const columns = [
    ['before', uiText("更正前", "Before")],
    ['after', uiText("更正后", "After")],
    ['delta', uiText("变化", "Change")],
  ] as const
  const caption = (key: string, text: string) => firstColumn ? text : comparisonLabel(key, text, uiText)
  return <Table className="max-md:block" density="reading" scrollLabel={label}>
    <TableHeader className="max-md:sr-only"><TableRow>
      <TableHead className="text-left">{firstColumn ?? uiText("项目", "Item")}</TableHead>
      {columns.map(([key, title]) => <TableHead key={key}>{title}</TableHead>)}
      <TableHead className="text-left">{uiText("单位", "Unit")}</TableHead>
    </TableRow></TableHeader>
    <TableBody className="max-md:grid max-md:gap-4">
      {rows.map(row => <TableRow key={row.key} className="max-md:grid max-md:grid-cols-[repeat(3,minmax(0,1fr))] max-md:gap-x-2 max-md:items-baseline max-md:[&>td]:px-0 max-md:[&>td]:py-0.5">
        <TableCell className="whitespace-normal wrap-anywhere text-left max-md:col-span-2 max-md:first:pl-0 max-md:font-bold md:min-w-36">{caption(row.key, row.label)}</TableCell>
        {columns.map(([key, title]) => <TableCell key={key} className="max-md:min-w-0 max-md:row-start-2">
          <span className="block text-min text-ink-3 before:content-[attr(data-heading)] md:hidden" aria-hidden="true" data-heading={title} />
          <Amount raw={row[key]} unit={row.unit} quantity={row.quantity} overflow="scroll" scrollLabel={title} />
        </TableCell>)}
        <TableCell className="text-left max-md:col-start-3 max-md:row-start-1 max-md:last:pr-0 max-md:text-right max-md:text-min max-md:text-ink-3">{row.unit}</TableCell>
      </TableRow>)}
    </TableBody>
  </Table>
}
function VersionReferences({ title, values }: { title: string; values: { month: string; archive: string }[] }) {
  const { t: uiText } = useI18n()
  return <div className="mb-2 text-sm"><span className="font-bold">{title}</span><ul className="mt-1 list-none pl-0">{values.map((value, index) => <li key={index}>{value.month} {archiveVersionLabel(value.archive, uiText)}</li>)}</ul>{!values.length && <span className="ml-2 text-ink-3">{uiText("无", "None")}</span>}</div>
}
