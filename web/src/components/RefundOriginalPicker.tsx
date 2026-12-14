import { useI18n } from "../i18n"
import { archiveVersionLabel } from '../lib/archivePresentation'
import { useId, useMemo, useState } from 'react'

import type {
  RefundCandidatesResp,
  RefundOriginalCandidate,
  RefundOriginalRef,
} from '../api/types'
import { Amount } from './Amount'
import { Button } from './ui/button'
import { DEFAULT_PAGE_SIZE, Pager, usePaged } from './Pager'
import { Input } from './ui/input'

interface RefundOriginalPickerProps {
  data: RefundCandidatesResp | null
  loading: boolean
  error: string | null
  value: RefundOriginalRef | null
  disabled: boolean
  onPick: (value: RefundOriginalRef) => void
  onRetry: () => void
  fieldError?: string | null
  savedOriginal?: RefundOriginalRef | null
  savedSummary?: RefundOriginalCandidate | null
  savedInvalid?: boolean
  accepted?: boolean
  refundAccountName?: string | null
}

function sameRef(a: RefundOriginalRef | null | undefined, b: RefundOriginalRef | null | undefined) {
  return !!a && !!b && a.month === b.month && a.entry_id === b.entry_id && a.basis_revision === b.basis_revision
}

function FactAmount({ label, amount, currency, missing = '原件未提供' }: {
  label: string
  amount: string | null
  currency: string | null
  missing?: string
}) {
  return <span className="flex min-w-0 max-w-full grow flex-col items-start gap-0.5">
    <span className="text-min text-ink-3">{label}</span>
    {amount === null || currency === null
      ? <span className="text-sm text-ink-3">{missing}</span>
      : <Amount raw={amount} tone="none" align="none" className="max-w-full whitespace-normal! [overflow-wrap:anywhere]" ccy={currency} />}
  </span>
}

function SourceDetails({ candidate, mode = 'candidate' }: { candidate: RefundOriginalCandidate; mode?: 'saved' | 'candidate' }) {
  const { t: uiText } = useI18n()
  const state = candidate.source_state === 'queue' ? '待入账'
    : candidate.source_state === 'posted' ? '已入账'
      : candidate.source_state === 'as_issued' ? archiveVersionLabel(candidate.archive) : '来源待核对'
  const provenance = candidate.original_currency_source
  const provider = provenance?.provider_name
  const additionalReason = mode === 'candidate' && candidate.selectable && candidate.reason &&
    candidate.reason !== candidate.recommendation_reason && !candidate.match_basis?.reasons.includes(candidate.reason)
    ? candidate.reason : null
  return <details className="mt-2 min-w-0 text-min text-ink-3">
    <summary className="w-fit cursor-pointer select-none focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
      {uiText("查看来源", "View source")}
    </summary>
    <div className="mt-2 min-w-0 space-y-3 [overflow-wrap:anywhere]">
      <dl className="grid min-w-0 grid-cols-2 gap-x-4 gap-y-2">
        <div><dt>{uiText("入账状态", "Posting status")}</dt><dd className="m-0 text-ink">{state}</dd></div>
        <div><dt>{uiText("来源账户", "Source account")}</dt><dd className="m-0 text-ink">{candidate.account_cn || uiText("账户名称未提供", "Account name unavailable")}</dd></div>
        {candidate.archive && candidate.source_state !== 'as_issued' &&
          <div><dt>{uiText("归档版本", "Archive version")}</dt><dd className="m-0 text-ink">{archiveVersionLabel(candidate.archive)}</dd></div>}
        {candidate.date && candidate.date.slice(0, 7) !== candidate.original.month &&
          <div><dt>{uiText("原支出月份", "Original expense month")}</dt><dd className="m-0 text-ink"><time dateTime={candidate.original.month}>{candidate.original.month}</time></dd></div>}
      </dl>
      {candidate.narration && <div>
        <p className="m-0">{uiText("原摘要", "Original memo")}</p>
        <p className="m-0 whitespace-pre-wrap text-ink">{candidate.narration}</p>
      </div>}
      {provenance && <div className="space-y-1" data-original-currency-source={provenance.kind}>
        <p className="m-0 text-ink">{provenance.kind === 'supplemental'
          ? provider ? uiText(`原币来自 ${provider} 原始记录补充`, `Original currency supplied by ${provider}`) : uiText("原币来自补充记录", "Currency from supporting records")
          : provider ? uiText(`原币来源：${provider} 原始交易凭证`, `Currency source: original ${provider} receipt`) : uiText("原币来自原始交易凭证", "Currency from the original transaction")}</p>
        {provenance.kind === 'supplemental' && <p className="m-0">{uiText("银行实扣金额沿用原账单。", "The bank charge comes from the original statement.")}</p>}
        <p className="m-0 whitespace-pre-wrap">{provenance.detail}</p>
      </div>}
      {additionalReason && <p className="m-0">{additionalReason}</p>}
    </div>
  </details>
}

function CandidateSummary({ candidate, mode = 'candidate' }: { candidate: RefundOriginalCandidate; mode?: 'saved' | 'candidate' }) {
  const { t: uiText } = useI18n()
  const date = candidate.date || candidate.original.month
  return <span className="block min-w-0 space-y-2 [overflow-wrap:anywhere]">
    <span className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
      <span className="min-w-0 text-sm font-bold text-ink">{candidate.payee}</span>
      <time dateTime={date} className="text-min text-ink-3">{date}</time>
      {mode === 'candidate' && candidate.recommended && <span className="text-min text-ink-2">{uiText("建议关联", "Suggested match")}</span>}
    </span>
    <span className="flex min-w-0 flex-wrap gap-x-4 gap-y-2">
      <FactAmount label={uiText("商品原币", "Purchase currency")} amount={candidate.original_amount} currency={candidate.original_currency} />
      <FactAmount label={uiText("银行实扣", "Bank charge")} amount={candidate.amount} currency={candidate.currency} />
      <FactAmount label={uiText("已关联", "Matched")} amount={candidate.refunded_amount} currency={candidate.original_currency} missing="未核对" />
      <FactAmount label={uiText("尚可关联", "Available to match")} amount={candidate.remaining_amount} currency={candidate.original_currency} missing="未核对" />
    </span>
    <span className="block text-min text-ink-2">{uiText("类别：", "Category: ")}{candidate.category_cn || uiText("类别未核对", "Category not verified")}</span>
    {mode === 'candidate' && <span className="block space-y-1 text-min text-ink-3">
      {candidate.match_basis?.reasons.map((reason, index) => <span key={index} className="block">{reason}</span>)}
      {candidate.recommendation_reason != null && <span className="block">{candidate.recommendation_reason}</span>}
    </span>}
    {mode === 'candidate' && !candidate.selectable &&
      <span className={'block text-min ' + (candidate.reason ? 'text-neg' : 'text-ink-3')}>{candidate.reason || uiText("原件未核对：当前不可选择。", "Verify the source before selecting.")}</span>}
  </span>
}

function SavedSnapshot({ original, summary }: { original: RefundOriginalRef; summary: RefundOriginalCandidate | null }) {
  const { t: uiText } = useI18n()
  return <section className="min-w-0 space-y-2" aria-label={uiText("已保存原支出", "Original expense saved")}>
    <h4 className="m-0 text-sm font-bold text-ink">{uiText("已保存的原支出", "Saved original expense")}</h4>
    {summary
      ? <><CandidateSummary candidate={summary} mode="saved" /><SourceDetails candidate={summary} mode="saved" /></>
      : <div className="space-y-1 text-min text-ink-3"><time dateTime={original.month}>{original.month}</time><p className="m-0">{uiText("保存的来源摘要未提供。", "Original memo unavailable.")}</p></div>}
  </section>
}

const EMPTY_CANDIDATES: RefundOriginalCandidate[] = []

export function RefundOriginalPicker({
  data, loading, error, value, disabled, onPick, onRetry, fieldError,
  savedOriginal = null, savedSummary = null, savedInvalid = false, accepted = false,
  refundAccountName = null,
}: RefundOriginalPickerProps) {
  const { t: uiText } = useI18n()
  const [query, setQuery] = useState('')
  const groupId = 'refund-original-' + useId().replace(/:/g, '')
  const candidates = data?.candidates ?? EMPTY_CANDIDATES
  const searchable = useMemo(() => candidates.map(candidate => [
    candidate.date, candidate.original.month, candidate.payee, candidate.narration,
    candidate.account_cn, candidate.category_cn, candidate.original_amount, candidate.original_currency,
    candidate.amount, candidate.currency
  ].join(' ').toLocaleLowerCase()), [candidates])
  const term = query.trim().toLocaleLowerCase()
  const filtered = useMemo(() => term ? candidates.filter((_, index) => searchable[index]!.includes(term)) : candidates,
    [candidates, searchable, term])
  const page = usePaged(filtered)
  const savedSelected = sameRef(value, savedOriginal)
  const draft = !!value && !savedSelected
  const valueInCandidates = candidates.some((candidate) => sameRef(value, candidate.original))

  return <section className="flex min-w-0 flex-col gap-3 bg-bg" aria-labelledby={`${groupId}-title`}>
    <div>
      <h3 id={`${groupId}-title`} className="m-0 text-body font-bold text-ink">{uiText("这笔退款对应哪笔支出？", "Which expense was refunded?")}</h3>
      <p className="mt-1 mb-0 text-tiny text-ink-3">{uiText("关联后继承原费用类别，下次入账生效。", "The refund will use the original expense category when next posted.")}</p>
    </div>

    {data && <section className="min-w-0 space-y-2 [overflow-wrap:anywhere]" aria-label={uiText("本次退款事实", "Refund details")}>
      <h4 className="m-0 text-sm font-bold text-ink">{uiText("本次退款", "Refund")}</h4>
      <div className="flex min-w-0 flex-wrap gap-x-4 gap-y-2">
        <FactAmount label={uiText("银行到账", "Bank credit")} amount={data.refund.amount} currency={data.refund.currency} />
        <FactAmount label={uiText("退款原币", "Refund currency")} amount={data.refund.original_amount} currency={data.refund.original_currency} />
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-min text-ink-3">
        <div><dt>{uiText("到账日期", "Date received")}</dt><dd className="m-0 text-ink">{data.refund.date ? <time dateTime={data.refund.date}>{data.refund.date}</time> : uiText("原件未提供", "Document unavailable")}</dd></div>
        <div><dt>{uiText("到账账户", "Receiving account")}</dt><dd className="m-0 text-ink">{data.refund.account_cn || refundAccountName || uiText("账户名称未提供", "Account name unavailable")}</dd></div>
      </dl>
    </section>}

    {data?.detail && <p className="m-0 text-min text-ink-2 [overflow-wrap:anywhere]">{data.detail}</p>}

    {savedOriginal && <SavedSnapshot original={savedOriginal} summary={savedSummary ?? null} />}

    {value && !valueInCandidates && <div className="text-sm text-ink-2" role="status">
      {uiText("当前引用的原支出月份：", "Original expense month: ")}{value.month}{uiText("。本次候选中无法核对，引用仍保留。", ". The existing reference is retained but could not be verified here.")}
    </div>}

    {draft && <p className="m-0 text-sm text-ink-2" role="status">
      {accepted ? uiText("关联已保存，正在读取最新结果。", "Match saved. Loading the latest result.") : uiText("当前选择尚未保存。", "Selection not saved.")}
    </p>}

    {fieldError && <div className="text-sm text-neg" role="alert">{fieldError}</div>}
    {error && <p className="m-0 text-sm text-neg" role="alert">{error}</p>}
    {(error || (data && (savedInvalid || fieldError))) &&
      <div>
        <Button type="button" size="sm" variant="outline" disabled={disabled || loading} onClick={onRetry}>
          {loading ? uiText("正在读取…", "Loading…") : uiText("重新读取原支出", "Reload original expenses")}
        </Button>
      </div>}
    {loading && !data && <p className="m-0 text-sm text-ink-3" role="status">{uiText("正在读取原支出…", "Loading original expenses…")}</p>}
    {!loading && !error && !data && <div>
      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={onRetry}>{uiText("读取原支出", "Load original expenses")}</Button>
    </div>}

    {data && <>
      <div className="flex min-w-0 flex-col gap-1.5">
        <label htmlFor={`${groupId}-search`} className="text-min text-ink-3">{uiText("筛选原支出", "Filter expenses")}</label>
        <Input id={`${groupId}-search`} type="search" value={query} disabled={disabled || loading}
          placeholder={uiText("搜索商户、摘要、月份、金额或币种", "Search by merchant, memo, month, amount or currency")}
          onKeyDown={(event) => { if (event.key === 'Enter') event.preventDefault() }}
          onChange={(event) => { setQuery(event.target.value); page.reset() }} />
      </div>

      <div role="radiogroup" aria-labelledby={`${groupId}-title`} className="max-h-96 min-w-0 overflow-y-auto scrollbar-thin">
        {filtered.length === 0 && <p className="m-0 py-2 text-sm text-ink-3">
          {candidates.length ? uiText("没有符合筛选词的原支出。", "No matching expenses.") : uiText("当前没有可显示的原支出候选。", "No eligible original expenses.")}
        </p>}
        {page.rows.map((candidate, index) => {
          const checked = sameRef(value, candidate.original)
          const selectable = candidate.selectable && !disabled && !loading && !error
          const radioId = `${groupId}-candidate-${index}`
          return <div key={`${candidate.original.month}:${candidate.original.entry_id}:${candidate.original.basis_revision}`}
            className={`min-w-0 px-3 py-2 ${checked ? 'bg-bright/10' : 'bg-bg'}`}>
            <label htmlFor={radioId}
              className={`flex min-w-0 items-start gap-2 ${selectable ? 'cursor-pointer' : 'cursor-not-allowed opacity-disabled'}`}>
              <input id={radioId} className="mt-1 size-4 shrink-0 accent-forest focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
                type="radio" name={groupId} checked={checked} disabled={!selectable}
                onChange={() => { if (candidate.selectable) onPick(candidate.original) }} />
              <span className="min-w-0 flex-1">
                <CandidateSummary candidate={candidate} />
              </span>
            </label>
            <div className="pl-6"><SourceDetails candidate={candidate} /></div>
          </div>
        })}
      </div>
      {page.total > DEFAULT_PAGE_SIZE ? <Pager {...page.pager} unit="originalExpense" topId={groupId + '-title'}/> : null}
    </>}
  </section>
}
