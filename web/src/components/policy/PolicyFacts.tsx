import { useFunctionalCurrency } from '../../hooks/useFunctionalCurrency'
import { policyChoiceLabel, policyItemLabel, policyUnitLabel } from '../../lib/policyLanguage'
import { useI18n, type Message } from "../../i18n"
import type { PolicyCatalog, PolicyCatalogItem, PolicyCurrencyImpact, PolicyDecisionItem, PolicyDisclosureNote, PolicyProposalPreview, PolicyTier } from '../../api/policyTypes'
import type { RestateReport } from '../../api/types'
import { goCorrection } from '../../lib/correctionUi'
import { Amount } from '../Amount'
import { hiddenMonetaryChange, isMonetaryPolicy, monetaryDisplayRounded, monetaryText, percentageText } from './policyValues'
import { Banner } from '../layout/Banner'
import { Section, SectionHead } from '../layout/Section'
import { Button } from '../ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../ui/table'

const tierLabel: Record<PolicyTier, Message> = {
  immutable: ['不可变', 'Fixed'],
  policy: ['会计政策变更', 'Accounting policy change'],
  estimate: ['会计估计变更', 'Change in accounting estimate'],
  technical: ['技术参数', 'Technical setting'],
}

export const policyDetail = 'w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright'

function valuesByCurrency(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}

function StructuredPolicyValue({ value }: { value: unknown }) {
  const { t: uiText } = useI18n()
  if (value === undefined || value === null) return <span className="text-ink-3">{uiText("未记录", "Not recorded")}</span>
  if (typeof value === 'boolean') return <>{value ? uiText("是", "Yes") : uiText("否", "No")}</>
  if (typeof value !== 'object') return <>{String(value)}</>
  if (Array.isArray(value) && value.every(entry => typeof entry === 'string')) {
    return value.length ? <>{value.join('、')}</> : <span className="text-ink-3">{uiText("未设置", "Not set")}</span>
  }
  const entries = Object.entries(value)
  const array = Array.isArray(value)
  if (!entries.length) return <span className="text-ink-3">{uiText("未设置", "Not set")}</span>
  return <details className="min-w-0">
    <summary className={policyDetail}>{uiText("查看", "View")} {entries.length} {uiText("项配置", "settings")}</summary>
    <dl className="mt-2 mb-0 grid gap-x-3 gap-y-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      {entries.map(([key, value]) => <div key={key} className="contents">
        <dt className="text-min text-ink-3 [overflow-wrap:anywhere]">{array ? '项目 ' + (Number(key) + 1) : key}</dt>
        <dd className="m-0 min-w-0 [overflow-wrap:anywhere]"><StructuredPolicyValue value={value}/></dd>
      </div>)}
    </dl>
  </details>
}

export function PolicyValue({ value, item, policyKey = item?.key, unknown }: {
  value: unknown; item?: PolicyCatalogItem; policyKey?: string; unknown?: string
}) {
  const { t: uiText } = useI18n()
  if (value === undefined || value === null) return <span className="text-ink-3">{unknown ?? uiText('未记录', 'Not recorded')}</span>
  if (item?.editor?.type === 'choice' && typeof value === 'string') {
    return <>{policyChoiceLabel(value, item.editor.options.find(option => option.value === value)?.label ?? value, uiText)}</>
  }
  if (isMonetaryPolicy(policyKey)) {
    const mapped = valuesByCurrency(value)
    if (mapped) return Object.keys(mapped).length ? <span className="inline-flex flex-wrap gap-x-3 gap-y-1" data-policy-fiat>
      {Object.entries(mapped).map(([currency, amount]) => <Amount key={currency} raw={monetaryText(amount) || null} ccy={currency}
        align="none" weight="normal"/>)}
    </span> : <span className="text-ink-3">{uiText("暂无门槛", "No threshold")}</span>
    return <span className="inline-flex flex-wrap gap-x-2" data-policy-fiat>
      <Amount raw={monetaryText(value) || null} align="none" weight="normal"/>
      {policyKey === 'audit.tolerance' && monetaryDisplayRounded(value) && <span className="text-min text-ink-3">{uiText("按两位小数显示", "Shown to two decimal places")}</span>}
    </span>
  }
  if (typeof value === 'number' && item?.editor?.type === 'integer') return <>{value} {policyUnitLabel(item.editor.unit, uiText)}</>
  if (item?.editor?.type === 'decimal' && item.editor.unit === '比率') {
    const percent = percentageText(value)
    if (percent !== null) return <span className="tnum">{percent}</span>
  }
  return <StructuredPolicyValue value={value}/>
}

function MonetaryPrecisionNote({ policyKey, before, after }: { policyKey: string; before: unknown; after: unknown }) {
  const { t: uiText } = useI18n()
  if (!isMonetaryPolicy(policyKey)) return null
  const first = valuesByCurrency(before), second = valuesByCurrency(after)
  const changes = first && second
    ? Object.entries(first).flatMap(([currency, value]) => {
      const direction = hiddenMonetaryChange(value, second[currency])
      return direction ? [{currency, direction}] : []
    }) : [{currency: '', direction: hiddenMonetaryChange(before, after)}].filter(item => item.direction)
  return changes.length ? <span className="block text-min text-ink-3" data-policy-subcent>
    {changes.map(({currency, direction}) =>
      `${currency ? currency + ' ' : ''}${direction > 0
        ? uiText('原值增加，差额小于 0.01', 'value increased by less than 0.01')
        : uiText('原值减少，差额小于 0.01', 'value decreased by less than 0.01')}`).join(uiText('；', ', '))}
  </span> : null
}

function Decisions({ items, catalog }: { items: PolicyDecisionItem[]; catalog: ReadonlyMap<string, PolicyCatalogItem> }) {
  const { t: uiText } = useI18n()
  return <dl className="m-0 grid gap-3" data-policy-decision-items>
    {items.map(row => {
      const setting = catalog.get(row.key)
      const nullLabel = setting?.editor?.type === 'symbol' ? uiText('未设置', 'Not set') : uiText('未记录', 'Not recorded')
      return <div key={row.key} className="min-w-0 space-y-1">
        <dt className="font-bold text-ink">{policyItemLabel(row.key, setting?.label ?? row.key, uiText)}</dt>
        <dd className="m-0 flex flex-wrap gap-x-4 gap-y-1">
          <div><span className="mr-2 text-min text-ink-3">{uiText("原值", "Previous value")}</span><PolicyValue value={row.before} item={setting} policyKey={row.key} unknown={nullLabel}/></div>
          <div><span className="mr-2 text-min text-ink-3">{uiText("新值", "New value")}</span><PolicyValue value={row.after} item={setting} policyKey={row.key} unknown={nullLabel}/></div>
        </dd>
        <dd className="m-0"><MonetaryPrecisionNote policyKey={row.key} before={row.before} after={row.after}/></dd>
        <dd className="m-0 flex flex-wrap gap-x-3 gap-y-1 text-min text-ink-3"><span>{uiText(...tierLabel[row.tier])}</span><span>{row.standard}</span></dd>
      </div>
    })}
  </dl>
}

function CurrencyImpact({ rows }: { rows: PolicyCurrencyImpact[] }) {
  const { t: uiText } = useI18n()
  return <dl className="m-0 grid gap-2" data-policy-currency-impact>
    {rows.map(row => <div key={row.currency} className="flex flex-wrap gap-x-4 gap-y-1">
      <dt className="text-ink-3">{row.currency}</dt>
      <dd className="m-0 flex flex-wrap gap-x-3 gap-y-1 tnum">
        <span>{uiText("原", "Previous")} <Amount unit={row.currency} raw={row.before} align="none" weight="normal"/></span>
        <span>{uiText("调整后", "After")} <Amount unit={row.currency} raw={row.after} align="none" weight="normal"/></span>
      </dd>
    </div>)}
  </dl>
}

function DecisionImpact({ month, amounts, rewritten, children }: {
  month: string; amounts?: PolicyCurrencyImpact[]; rewritten?: number; children?: React.ReactNode
}) {
  const { t: uiText } = useI18n()
  return <section className="mt-4 space-y-2" aria-label={uiText("整项决议影响", "Combined impact")} data-policy-whole-impact>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h4 className="m-0 text-body font-bold">{uiText("整项决议影响", "Combined impact")}</h4>
      <time dateTime={month} className="text-min text-ink-3">{uiText(`${month} 生效`, `Effective ${month}`)}</time>
    </div>
    {amounts?.length ? <div className="space-y-1">
      <p className="m-0 font-bold">{uiText("月折旧（原币）", "Monthly depreciation (original currency)")}</p>
      <CurrencyImpact rows={amounts}/>
    </div> : null}
    {rewritten ? <p className="m-0 text-ink-2">{uiText("折旧变化涉及", "Depreciation changes affect")} {rewritten} {uiText("项计提。", "charges.")}</p> : null}
    {children}
  </section>
}

const decisionBasis: Readonly<Record<string, PolicyTier>> = {
  change_in_policy: 'policy', change_in_estimate: 'estimate', control_param: 'technical',
}

export const treatmentEnglish: Readonly<Record<string, string>> = {
  policy_change: 'Voluntary accounting policy change',
  standard_transition: 'Initial application of a new or amended standard',
  initial_revaluation: 'Initial adoption of an asset revaluation policy',
  prospective_estimate: 'Change in accounting estimate',
  prior_period_error: 'Material prior-period error',
  impracticability: 'Retrospective application is impracticable',
  new_transactions: 'New or substantively different transactions',
  supplemental_cost_basis: 'Supplemental investment cost basis',
  technical_configuration: 'Technical setting',
  fixed_rule: 'Fixed or read-only policy',
}

const applicationBasisEnglish: Readonly<Record<string, string>> = {
  no_prior_period_effect: 'No effect on prior-period comparatives',
  required_transition: 'The standard requires prospective application under its transition provisions',
  earliest_practicable: 'Applies from the earliest practicable period',
}

function ApplicationBasisFact({ value, catalog }: { value: unknown; catalog: ReadonlyMap<string, PolicyCatalogItem> }) {
  const { t: uiText } = useI18n()
  if (!value || typeof value !== 'object' || !('code' in value) || typeof value.code !== 'string') return null
  const option = [...catalog.values()].flatMap(item => item.availability.application_basis?.options ?? [])
    .find(item => item.code === value.code)
  return <div className="space-y-1">
    <p className="m-0">{uiText(option?.label ?? value.code, applicationBasisEnglish[value.code] ?? value.code)}</p>
    {'standard_reference' in value && typeof value.standard_reference === 'string' &&
      <p className="m-0 whitespace-pre-wrap">{uiText("适用条款", "Applicable guidance")} {value.standard_reference}</p>}
    {'earliest_practicable_from' in value && typeof value.earliest_practicable_from === 'string' &&
      <p className="m-0">{uiText("最早切实可行月份", "Earliest practicable month")} {value.earliest_practicable_from}</p>}
    {'reason' in value && typeof value.reason === 'string' && <p className="m-0 whitespace-pre-wrap">{value.reason}</p>}
  </div>
}

export function PolicyHistory({ snapshot, catalog }: { snapshot: PolicyCatalog; catalog: ReadonlyMap<string, PolicyCatalogItem> }) {
  const { locale, t: uiText } = useI18n()
  const { genesis } = snapshot
  return <Section>
    <SectionHead title={uiText("变更记录", "Change history")}/>
    <div className="mt-3 grid gap-3 text-sm" data-policy-timeline>
      {genesis && <div className="space-y-1">
        <p className="m-0 flex flex-wrap gap-x-3"><span className="font-bold">{uiText("建账口径", "Initial policy")}</span>
          {genesis.month && <time dateTime={genesis.month} className="text-ink-3">{genesis.month}</time>}
        </p>
      </div>}
      {snapshot.amendments.map(decision => {
        const changes = decision.items ?? decision.changes
        const names = changes.map(({key}) => policyItemLabel(key, catalog.get(key)?.label ?? key, uiText))
        const title = locale === 'en'
          ? names.join(', ') || 'No policy settings specified'
          : changes.some(item => isMonetaryPolicy(item.key)) ? names.join('、') : decision.summary || decision.id
        const treatment = decision.change_treatment
        const basis = decision.basis && decisionBasis[decision.basis]
        const category = treatment === 'mixed' ? uiText('多类变更', 'Mixed changes')
          : treatment ? uiText(snapshot.change_treatments.find(item => item.code === treatment)?.label ?? treatment,
            treatmentEnglish[treatment] ?? treatment)
          : basis ? uiText(...tierLabel[basis]) : decision.basis
        return <details key={decision.id} className="min-w-0 [overflow-wrap:anywhere]" data-policy-decision={decision.id}>
        <summary className={policyDetail}>
          <span className="ml-1 font-bold text-ink">{title}</span>
          <time dateTime={decision.effective_from} className="ml-2 text-min text-ink-3">{uiText(`${decision.effective_from} 生效`, `Effective ${decision.effective_from}`)}</time>
        </summary>
        <div className="mt-2 space-y-3 pl-3">
          <p className="m-0 flex flex-wrap gap-x-3 gap-y-1 text-min text-ink-3">
            {decision.recorded_at && <time dateTime={decision.recorded_at}>{uiText("登记", "Recorded")} {decision.recorded_at}</time>}
            {decision.decided_on && <time dateTime={decision.decided_on}>{uiText("决议", "Decision")} {decision.decided_on}</time>}
            {category && <span>{category}</span>}
            {decision.apply && <span>{decision.apply === 'retrospective' ? uiText("追溯适用", "Retrospective application") : uiText("未来适用", "Prospective application")}</span>}
          </p>
          {decision.items ? <Decisions items={decision.items} catalog={catalog}/> :
            <dl className="m-0 grid gap-2" data-policy-legacy-history>
              {decision.changes.map(change => <div key={change.key}>
                <dt className="font-bold">{policyItemLabel(change.key, catalog.get(change.key)?.label ?? change.key, uiText)}</dt>
                <dd className="m-0 flex flex-wrap gap-x-3">
                  <div>{uiText("原值", "Previous value")} <PolicyValue value={change.from} item={catalog.get(change.key)} policyKey={change.key}/></div>
                  <div>{uiText("新值", "New value")} <PolicyValue value={change.to} item={catalog.get(change.key)} policyKey={change.key}/></div>
                </dd>
                <dd className="m-0"><MonetaryPrecisionNote policyKey={change.key} before={change.from} after={change.to}/></dd>
                {change.affected_accounts?.length ? <dd className="m-0 text-min text-ink-3">{change.affected_accounts.join('、')}</dd> : null}
              </div>)}
            </dl>}
          {decision.reason && <div><p className="m-0 text-min text-ink-3">{uiText("调整理由", "Reason for change")}</p>
            <p className="m-0 whitespace-pre-wrap">{decision.reason}</p></div>}
          {decision.application_basis && <div className="space-y-1">
            <p className="m-0 text-min text-ink-3">{uiText("登记的适用依据", "Recorded basis of application")}</p>
            <ApplicationBasisFact value={decision.application_basis} catalog={catalog}/>
          </div>}
          {decision.effect && (Boolean(decision.effect.monthly_by_currency?.length) || Boolean(decision.effect.entries_rewritten)
              || Boolean(decision.effect.restatement)) && <DecisionImpact month={decision.effective_from}
                amounts={decision.effect.monthly_by_currency} rewritten={decision.effect.entries_rewritten}>
            {decision.effect.restatement && <details>
              <summary className={policyDetail}>{uiText("登记的报表差异", "Recorded statement differences")}</summary>
              <RestatementRows rows={decision.effect.restatement.months}/>
            </details>}
          </DecisionImpact>}
          {decision.issued_restatement && <div className="space-y-2">
            <p className="m-0 font-bold">{uiText("发行记录", "Issue history")}</p>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-min text-ink-3">
              {decision.issued_restatement.months.map(month => <span key={month}>{month}
                {decision.issued_restatement?.before_archives[month] &&
                  ` ${uiText("原版", "Original version")} ${decision.issued_restatement.before_archives[month]}`}
              </span>)}
            </div>
            <Button type="button" variant="outline" size="sm" onClick={() => goCorrection(decision.issued_restatement!.correction_id)}>
              {uiText("查看更正记录", "View corrections")}
            </Button>
          </div>}
        </div>
      </details>})}
      {!genesis && !snapshot.amendments.length && <p className="m-0 text-ink-3">{uiText("暂无政策变更记录。", "No policy changes yet.")}</p>}
    </div>
  </Section>
}

function RestatementRows({ rows }: { rows: RestateReport['months'] }) {
  const base = useFunctionalCurrency()
  const { t: uiText } = useI18n()
  return <Table density="reading" scrollLabel={uiText("报表前后差异", "Statement comparison")}>
    <TableHeader><TableRow>
      <TableHead className="text-left">{uiText("月份", "Month")}</TableHead><TableHead>{uiText("净利润差额", "Change in net profit")}</TableHead>
      <TableHead>{uiText("资产差额", "Change in assets")}</TableHead><TableHead>{uiText("负债差额", "Change in liabilities")}</TableHead><TableHead>{uiText("权益差额", "Change in equity")}</TableHead>
    </TableRow></TableHeader>
    <TableBody>{rows.map(row => <TableRow key={row.month}>
      <TableCell className="text-left"><time dateTime={row.month}>{row.month}</time></TableCell>
      {row.available ? <>
        <TableCell><Amount value={row.net_delta} ccy={base}/></TableCell>
        <TableCell><Amount value={row.assets_delta} ccy={base}/></TableCell>
        <TableCell><Amount value={row.liabs_delta} ccy={base}/></TableCell>
        <TableCell><Amount value={row.equity_delta} ccy={base}/></TableCell>
      </> : <TableCell colSpan={4} className="text-left text-ink-3">{uiText("缺少可比较的报表", "No comparable statements")}</TableCell>}
    </TableRow>)}</TableBody>
  </Table>
}

function DisclosureNote({ note, snapshot, catalog }: {
  note: PolicyDisclosureNote; snapshot: PolicyCatalog; catalog: ReadonlyMap<string, PolicyCatalogItem>
}) {
  const fields = note.fields ?? {}
  const format = snapshot.note_formats[note.kind] ?? []
  return <div className="space-y-2" data-policy-note-kind={note.kind}>
    <p className="m-0 font-bold">{note.heading}</p>
    {format.length ? <dl className="m-0 grid gap-y-2">
      {format.map(spec => {
        const value = fields[spec.key]
        let fact
        switch (spec.type) {
          case 'policy_items':
            if (Array.isArray(value) && value.length) fact = <Decisions items={value as PolicyDecisionItem[]} catalog={catalog}/>
            break
          case 'application_basis':
            if (value) fact = <ApplicationBasisFact value={value} catalog={catalog}/>
            break
          case 'text_list':
            if (Array.isArray(value) && value.length && value.every(row => typeof row === 'string'))
              fact = <ul className="m-0 list-none space-y-1 p-0">{value.map((row, index) => <li key={index}>{row}</li>)}</ul>
            break
          case 'code':
            if (typeof value === 'string') fact = snapshot.change_treatments.find(item => item.code === value)?.label ?? value
            break
          case 'text':
          case 'date':
          case 'month':
          case 'edition':
            if (typeof value === 'string' && value) fact = value
            break
        }
        return fact ? <div key={spec.key} className="min-w-0 space-y-1">
          <dt className="text-min text-ink-3">{spec.label}</dt>
          <dd className="m-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{fact}</dd>
        </div> : null
      })}
    </dl> : note.paragraphs.map((paragraph, index) => <p key={index} className="m-0 whitespace-pre-wrap">{paragraph}</p>)}
  </div>
}

export function PolicyPreviewFacts({ preview, catalog, snapshot, protectedPeriod }: {
  preview: PolicyProposalPreview; catalog: ReadonlyMap<string, PolicyCatalogItem>; snapshot: PolicyCatalog; protectedPeriod: boolean
}) {
  const { t: uiText } = useI18n()
  return <div className="space-y-3 text-sm" data-policy-preview>
    <h3 className="m-0 text-body font-bold">{uiText("变更试算", "Preview changes")}</h3>
    {preview.correction && <div className="space-y-1" data-policy-correction-offer>
      <p className="m-0 font-bold">{uiText("待核对的已发行月份", "Issued months to review")}</p>
      <p className="m-0 flex flex-wrap gap-x-3 gap-y-1 text-ink-2">{preview.correction.affected_months.map(month =>
        <time key={month} dateTime={month}>{month}</time>)}</p>
    </div>}
    {protectedPeriod && !preview.correction && !preview.blocking.length &&
      <Banner tone="warn">{uiText("涉及已出报表的月份，本次试算无法生成更正草稿。", "This preview can’t create a correction draft for issued periods.")}</Banner>}
    {preview.blocking.filter(item => item.code !== 'estimate_decision_month').map((item, index) =>
      <Banner key={index} tone="warn">{item.msg}</Banner>)}
    {preview.items.length > 0 && <Decisions items={preview.items} catalog={catalog}/>}
    {Boolean(preview.deltas.monthly_by_currency?.length || preview.entries.rewritten || preview.notes.length
      || (!protectedPeriod && preview.periods.length) || preview.restate) &&
      <DecisionImpact month={preview.effective_from} amounts={preview.deltas.monthly_by_currency} rewritten={preview.entries.rewritten}>
    {preview.notes.length > 0 && <details>
      <summary className={policyDetail}>{uiText("影响说明", "Impact")}</summary>
      {preview.notes.map(note => <p key={note.key} className="mt-2 mb-0 whitespace-pre-wrap text-ink-3">{note.text}</p>)}
    </details>}
    {!protectedPeriod && preview.periods.length > 0 && <details>
      <summary className={policyDetail}>{uiText("逐月影响", "Monthly impact")}</summary>
      <dl className="mt-2 mb-0 grid gap-x-3 gap-y-2 sm:grid-cols-[auto_1fr]">{preview.periods.map(row =>
        <div key={row.month} className="contents"><dt className="text-ink-3">{row.month}</dt><dd className="m-0">{row.effect}</dd></div>)}</dl>
    </details>}
    {preview.restate && <section className="space-y-2" aria-label={uiText("报表差异报告", "Statement differences")}>
      <h4 className="m-0 font-bold">{uiText("报表差异报告", "Statement differences")}</h4>
      {preview.restate.ok ? <RestatementRows rows={preview.restate.months}/> :
        <Banner tone="warn">{preview.restate.error ?? uiText("报表差异暂无法读取。", "Could not load statement differences.")}</Banner>}
    </section>}
    </DecisionImpact>}
    {preview.disclosure_notes.some(row => row.items.length > 0) && <details data-policy-disclosure-notes>
      <summary className={policyDetail}>{uiText("附注预览", "Preview notes")}</summary>
      <div className="mt-2 grid max-w-3xl gap-4 pl-3">{preview.disclosure_notes.map(row => row.items.length > 0 && <section
        key={row.month} className="space-y-2">
        <h4 className="m-0 font-bold"><time dateTime={row.month}>{row.month}</time> {uiText("报表附注", "Notes to the financial statements")}</h4>
        {row.items.map((note, index) => <DisclosureNote key={`${note.id ?? ''}:${index}`} note={note} snapshot={snapshot} catalog={catalog}/>)}
      </section>)}</div>
    </details>}
  </div>
}
