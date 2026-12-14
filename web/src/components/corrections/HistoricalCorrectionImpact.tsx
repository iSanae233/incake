import { useI18n } from "../../i18n"
import type { CandidateNotes, CorrectionPreview, CorrectionStatementRow } from '../../api/correctionTypes'
import { validMaterialOpening } from '../../api/correctionDecode'
import { archiveVersionLabel } from '../../lib/archivePresentation'
import { VALUE_CN } from '../../api/labels'
import { BASE } from '../../router'
import { Amount } from '../Amount'
import { Section, SectionBody, SectionHead } from '../layout/Section'

const amountClass = 'whitespace-normal! [overflow-wrap:anywhere]'

function EditionPair({ entry, completed }: { entry: CandidateNotes; completed: boolean }) {
  const { t: uiText } = useI18n()
  const href = (archive: string) => BASE + '/statements?' + new URLSearchParams({ month: entry.month, asof: archive })
  return <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm text-ink-2" data-issue-versions>
    <a className="text-forest underline underline-offset-2" href={href(entry.before_archive)}>{uiText("原发行版", "Original version")} {archiveVersionLabel(entry.before_archive, uiText)}</a>
    {completed ? <a className="text-forest underline underline-offset-2" href={href(entry.after_archive)}>{uiText("已发行", "Issued")} {archiveVersionLabel(entry.after_archive, uiText)}</a>
      : <span>{uiText("拟发行", "Proposed")} {archiveVersionLabel(entry.after_archive, uiText)}</span>}
  </div>
}

function Figure({ label, value, currency }: { label: string; value: string | null; currency: string }) {
  return <div className="min-w-0">
    <dt className="text-min text-ink-3">{label}</dt>
    <dd className="m-0"><Amount raw={value} ccy={currency} align="none" tone="none" className={amountClass} /></dd>
  </div>
}

function Difference({ before, after, delta, unit }: Pick<CorrectionStatementRow, 'before' | 'after' | 'delta' | 'unit'>) {
  const { t: uiText } = useI18n()
  return <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
    <Figure label={uiText("调整前", "Before")} value={before} currency={unit} />
    <Figure label={uiText("调整后", "After")} value={after} currency={unit} />
    <Figure label={uiText("差额", "Difference")} value={delta} currency={unit} />
  </dl>
}

function IssuanceNotes({ entry, completed }: { entry: CandidateNotes; completed: boolean }) {
  const { t: uiText } = useI18n()
  return <details>
    <summary className="cursor-pointer text-sm text-ink-2">{completed ? uiText("发行附注", "Issued notes") : uiText("拟发行附注", "Proposed notes")}</summary>
    {entry.items.map((item, index) => <div key={`${item.id}:${item.kind}:${index}`} className="mt-2 space-y-1">
      <h4 className="m-0 text-sm font-bold">{item.heading}</h4>
      {item.paragraphs.map((paragraph, position) => <p key={position}
        className="m-0 whitespace-pre-wrap text-sm text-ink-2 [overflow-wrap:anywhere]">{paragraph}</p>)}
    </div>)}
  </details>
}

export function PolicyRestatementImpact({ preview, completed }: { preview: CorrectionPreview; completed: boolean }) {
  const { t: uiText } = useI18n()
  const policy = preview.policy_restatement
  if (!policy) return null
  return <div className="space-y-5" data-policy-restatement-preview={policy.scope}>
    <p className="m-0 text-sm text-ink-2">{uiText("原凭证与主表金额沿用。", "Original entries and primary statement amounts are unchanged.")}</p>
    {policy.notes.map(entry => {
      const month = preview.months.find(value => value.month === entry.month)
      const threshold = month?.capitalization_review
      return <Section key={entry.month}>
        <SectionHead title={entry.month} />
        <SectionBody className="min-w-0 space-y-3">
          <EditionPair entry={entry} completed={completed} />
          {policy.scope === 'portfolio_costs' ? <>
            <h3 className="m-0 text-sm font-bold">{uiText("投资辅助台账成本", "Investment cost basis")}</h3>
            {month?.portfolio_cost_status === 'no_applicable_positions' && <p className="m-0 text-sm text-ink-3">{uiText("本期无适用持仓。", "No applicable holdings this month.")}</p>}
            {Boolean(month?.portfolio_costs?.length) && <ul className="m-0 list-none space-y-3 p-0">
              {month?.portfolio_costs?.map(row => <li key={row.account + ':' + row.symbol} className="space-y-1 [overflow-wrap:anywhere]">
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-sm">
                  <strong>{row.symbol}</strong><span>{row.name}</span>
                  <span className="text-min text-ink-3">{uiText("数量", "Quantity")} <Amount raw={row.quantity} quantity align="none" tone="none" className={amountClass} /></span>
                </div>
                <p className="m-0 text-min text-ink-3">{VALUE_CN[row.method_before] ?? row.method_before} {uiText("改为", "Change to")} {VALUE_CN[row.method_after] ?? row.method_after}</p>
                <Difference before={row.before} after={row.after} delta={row.delta} unit={row.currency} />
              </li>)}
            </ul>}
          </> : threshold && <>
            <h3 className="m-0 text-sm font-bold">{uiText("固定资产确认门槛", "Capitalization threshold")}</h3>
            <dl className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-sm">
              <Figure label={uiText("原门槛", "Previous threshold")} value={threshold.before} currency={threshold.currency} />
              <Figure label={uiText("新门槛", "New threshold")} value={threshold.after} currency={threshold.currency} />
            </dl>
            {([{ label: '期初已确认的资产', rows: threshold.opening }, { label: '本期购置', rows: threshold.purchases }]).map(group =>
              group.rows.length > 0 && <div key={group.label} className="space-y-2">
                <h4 className="m-0 text-sm font-bold">{group.label}</h4>
                <ul className="m-0 list-none space-y-3 p-0">
                  {group.rows.map(row => <li key={row.asset_id} className="space-y-1 [overflow-wrap:anywhere]">
                    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-sm">
                      <strong>{row.name}</strong><time dateTime={row.date}>{row.date}</time>
                    </div>
                    <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                      <Figure label={uiText("原币购置本金", "Purchase amount in original currency")} value={row.original_amount} currency={row.original_currency} />
                      <Figure label={uiText("已确认原值", "Recognized cost")} value={row.cost} currency={row.cost_currency} />
                      <Figure label={uiText("取得时门槛", "Threshold at acquisition")} value={row.before_threshold} currency={row.original_currency} />
                      <Figure label={uiText("本次核对门槛", "Threshold under review")} value={row.after_threshold} currency={row.original_currency} />
                    </dl>
                    <details className="text-min text-ink-3"><summary className="cursor-pointer">{uiText("原购置依据", "Original purchase evidence")}</summary>
                      <p className="m-0">{row.source_month}　{row.source_item}</p>
                    </details>
                  </li>)}
                </ul>
              </div>)}
          </>}
          <IssuanceNotes entry={entry} completed={completed} />
        </SectionBody>
      </Section>
    })}
  </div>
}



export function MaterialPriorErrorImpact({ preview, completed }: { preview: CorrectionPreview; completed: boolean }) {
  const { t: uiText } = useI18n()
  const material = preview.material_prior_error
  const fields = material?.notes[0]?.items[0]?.fields
  if (!material || !fields) return null
  const opening = validMaterialOpening(fields.opening) ? fields.opening : null
  return <div className="space-y-5" data-material-prior-error-preview>
    <Section><SectionHead title={uiText("重大前期差错更正", "Material prior-period error correction")} /><SectionBody className="space-y-2">
      <div><h3 className="m-0 text-min font-bold">{uiText("错报性质", "Nature of misstatement")}</h3>
        <p className="m-0 whitespace-pre-wrap text-sm text-ink-2 [overflow-wrap:anywhere]">{String(fields.nature)}</p></div>
      <div><h3 className="m-0 text-min font-bold">{uiText("原发行时可取得的资料", "Information available at issue")}</h3>
        <p className="m-0 whitespace-pre-wrap text-sm text-ink-2 [overflow-wrap:anywhere]">{String(fields.evidence)}</p></div>
      <p className="m-0 text-sm text-ink-3">{uiText("后续披露月份", "Subsequent disclosure month")} {material.disclosure_month}</p>
    </SectionBody></Section>
    {material.notes.map(entry => {
      const statements = entry.items[0]?.fields?.statements as CorrectionPreview['months'][number]['statements']
      return <Section key={entry.month}><SectionHead title={entry.month} /><SectionBody className="space-y-3">
        <EditionPair entry={entry} completed={completed} />
        {statements.every(table => table.rows.length === 0) && <p className="m-0 text-sm text-ink-3">{uiText("本月列报项目经核对无差额。", "No differences in this month’s reported amounts.")}</p>}
        {statements.map(table => table.rows.length > 0 && <div key={table.kind} className="space-y-2">
          <h3 className="m-0 text-sm font-bold">{table.title}</h3>
          <ul className="m-0 list-none space-y-2 p-0">
            {table.rows.map(row => <li key={row.key} className="space-y-1">
              <p className="m-0 text-sm">{row.label}</p><Difference {...row} />
            </li>)}
          </ul>
        </div>)}
      </SectionBody></Section>
    })}
    {opening && <section className="space-y-2" data-correction-opening>
      <SectionHead title={uiText("最早比较期期初", "Opening of earliest comparative period")} meta={opening.as_of} />
      <SectionBody>
        {!opening.available ? <p className="m-0 text-sm text-warn">{opening.reason}</p>
          : opening.rows.length === 0 ? <p className="m-0 text-sm text-ink-3">{uiText("期初余额经核对无调整。", "No opening balance adjustments.")}</p>
            : <ul className="m-0 list-none space-y-2 p-0">
              {opening.rows.map(row => <li key={row.key} className="space-y-1">
                <p className="m-0 text-sm">{row.label}</p><Difference {...row} />
              </li>)}
            </ul>}
      </SectionBody>
    </section>}
  </div>
}
