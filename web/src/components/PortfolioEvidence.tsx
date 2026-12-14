import { useRef, useState } from 'react'
import { ApiError, publicErrorMessage } from '../api/errors'
import { corrections } from '../api/corrections'
import { queueApi } from '../api/queue'
import { readContext } from '../api/readCache'
import { reportsApi } from '../api/reports'
import type { InvestValuationGap, InvestValuationIssue, QuoteReview } from '../api/types'
import { useRead } from '../api/useRead'
import { goCorrection } from '../lib/correctionUi'
import { BASE, navigate } from '../router'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Field } from './Field'
import { Input } from './ui/input'
import { useI18n, type Translate } from '../i18n'

export function QuoteReviews({ reviews }: { reviews: QuoteReview[] }) {
  const { t } = useI18n()
  const [pending, setPending] = useState<string | null>(null)
  const [failure, setFailure] = useState<{ id: string; detail: string } | null>(null)
  const working = useRef(false)
  async function review(row: QuoteReview, decision: 'accept' | 'keep') {
    if (working.current || decision === 'accept' && !row.can_accept) return
    working.current = true
    setPending(row.review_id)
    setFailure(null)
    const context = readContext()
    try {
      await reportsApi.resolveQuoteReview(row.review_id, decision)
    } catch (error) {
      if (readContext() === context) {
        setFailure({ id: row.review_id, detail: publicErrorMessage(error, t('这笔行情未处理，请重试。', 'Could not review this price. Try again.')) })
      }
    } finally {
      working.current = false
      if (readContext() === context) setPending(null)
    }
  }
  if (!reviews.length) return null
  return <Banner tone="warn">
    <h2 className="m-0 text-sm font-bold">{t('待核对行情', 'Prices to review')}</h2>
    <ul className="m-0 mt-2 list-none space-y-4 p-0">
      {reviews.map(row => <li key={row.review_id} className="space-y-2 [overflow-wrap:anywhere]">
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          <span className="font-bold">{row.symbol}/{row.quote}</span><span>{row.provider}</span>
        </div>
        <p className="m-0 tnum">{t('原价', 'Previous price')} {row.old_price} <time dateTime={row.old_date}>{row.old_date}</time></p>
        <p className="m-0 tnum">{t('新价', 'New price')} {row.new_price} <time dateTime={row.date}>{row.date}</time></p>
        {row.issued && <p className="m-0 text-min">{t('该行情属于已发行期间，可从更正记录核对。', 'This price is from an issued period. Review it in Corrections.')}</p>}
        <div className="flex flex-wrap gap-2">
          {row.can_accept && <Button size="sm" variant="outline" loading={pending === row.review_id} disabled={Boolean(pending)}
            onClick={() => { void review(row, 'accept') }}>{t('采用新价', 'Use new price')}</Button>}
          <Button size="sm" variant="outline" disabled={Boolean(pending)}
            onClick={() => { void review(row, 'keep') }}>{t('保留原价', 'Keep previous price')}</Button>
        </div>
        {failure?.id === row.review_id && <p role="alert" className="m-0 text-neg">{failure.detail}</p>}
      </li>)}
    </ul>
  </Banner>
}

function SnapshotCorrection({ gap, onClose }: { gap: InvestValuationGap; onClose(): void }) {
  const { t } = useI18n()
  const read = useRead('/api/queue/' + gap.month, () => queueApi.queue(gap.month))
  const [amount, setAmount] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const command = useRef<{ amount: string; key: string } | null>(null)
  const inFlight = useRef(false)
  const row = read.data?.manual_rows.find(row => row.account === gap.account_id && row.measurement === 'snapshot')
  const canSave = read.data && row && gap.currency && !read.error && !read.busy && /^\d+(\.\d+)?$/.test(amount.trim())
  async function save() {
    if (!canSave || inFlight.current || !read.data || !row || !gap.currency) return
    const context = readContext()
    const clean = amount.trim()
    if (command.current?.amount !== clean) command.current = { amount: clean, key: crypto.randomUUID() }
    inFlight.current = true
    setSaving(true); setError('')
    try {
      const changed = clean + ' ' + gap.currency
      const previous = Array.isArray(row.value) ? row.value : row.value ? [row.value] : []
      const balances = row.multi ? [
        ...previous.filter(entry => entry.trim() && entry.trim().split(/\s+/).at(-1) !== gap.currency),
        changed,
      ] : changed
      const result = await corrections.create({
        reason: { code: 'other', text: '补充本月持仓净值', confirmed: false },
        operations: [{ type: 'queue_balances', month: gap.month, queue_revision: read.data.rev, snapshot_currency: gap.currency,
          balances: { [gap.account_id]: balances } }],
      }, command.current.key)
      if (context === readContext()) { onClose(); goCorrection(result.correction.id) }
    } catch (failure) {
      if (context === readContext()) {
        setError(publicErrorMessage(failure, t('未能保存更正草稿，请重试。', 'Could not save the correction draft. Try again.')))
        if (failure instanceof ApiError && failure.status === 409) { command.current = null; read.retry() }
      }
    } finally {
      inFlight.current = false
      if (context === readContext()) setSaving(false)
    }
  }
  return <Dialog open onOpenChange={open => { if (!open && !saving) onClose() }}>
    <DialogContent>
      <DialogHeader><DialogTitle>{t(`${gap.month} ${gap.symbol}净值`, `${gap.symbol} NAV for ${gap.month}`)}</DialogTitle></DialogHeader>
      <div className="space-y-3">
        <p className="m-0 text-sm">{gap.account !== gap.symbol && gap.account} {t(`截至 ${gap.as_of}`, `as of ${gap.as_of}`)}</p>
        {read.error && <Banner tone="bad">{read.error}
          <Button size="sm" variant="outline" onClick={read.retry}>{t('重新读取', 'Reload')}</Button></Banner>}
        {read.busy && <p role="status" className="text-sm text-ink-3">{t('正在核对该月余额清单…', 'Checking balances for this month…')}</p>}
        {read.data && !read.busy && !row && <Banner>{t('该账户不在本月可抄录的净值清单。', 'This account has no NAV entry for this month.')}
          <Button size="sm" variant="outline" onClick={() => navigate(BASE + '/month/' + gap.month + '?step=1')}>{t('查看当月资料', 'Open monthly documents')}</Button>
        </Banner>}
        {row && <Field label={t(`结单净值（${gap.currency ?? ''}）`, `Statement NAV (${gap.currency ?? ''})`)}>
          <Input inputMode="decimal" value={amount} disabled={saving} onChange={event => setAmount(event.target.value)} />
        </Field>}
        {error && <Banner tone="bad">{error}</Banner>}
      </div>
      <DialogFooter><Button size="sm" variant="outline" disabled={saving} onClick={onClose}>{t('取消', 'Cancel')}</Button>
        {row && gap.currency && <Button size="sm" loading={saving} disabled={saving || !canSave} onClick={() => { void save() }}>{t('保存后前往更正预览', 'Save and open correction preview')}</Button>}
      </DialogFooter>
    </DialogContent>
  </Dialog>
}

export function valuationIssue(issue: InvestValuationIssue, t: Translate) {
  switch (issue) {
    case 'old_snapshot': case 'missing_snapshot': return t('缺本期净值', 'Missing period NAV')
    case 'old_fx': case 'missing_fx': return t('缺本期汇率', 'Missing period exchange rate')
    default: return t('缺本期行情', 'Missing period market price')
  }
}

export function PortfolioValuationGaps({ gaps }: { gaps: InvestValuationGap[] }) {
  const { t } = useI18n()
  const [editing, setEditing] = useState<InvestValuationGap | null>(null)
  const [marketError, setMarketError] = useState('')
  const working = useRef(false)
  const keys = useRef(new Map<string, string>())
  async function startMarketReview(month: string) {
    if (working.current) return
    const context = readContext()
    if (!keys.current.has(month)) keys.current.set(month, crypto.randomUUID())
    working.current = true; setMarketError('')
    try {
      const draft = await corrections.create({
        reason: { code: 'other', text: '补充已发行期间的月末行情', confirmed: false },
        operations: [{ type: 'market_review', month }],
      }, keys.current.get(month)!)
      if (context === readContext()) goCorrection(draft.correction.id)
    } catch (error) {
      if (context === readContext()) setMarketError(publicErrorMessage(error, t('未能打开行情更正，请重试。', 'Could not open the price correction. Try again.')))
    } finally {
      working.current = false
    }
  }
  const [first, ...more] = gaps
  if (!first) return null

  const gapRow = (gap: InvestValuationGap) => {
    const snapshot = gap.valuation_issue === 'old_snapshot' || gap.valuation_issue === 'missing_snapshot'
    const fx = gap.valuation_issue === 'old_fx' || gap.valuation_issue === 'missing_fx'
    const marketDraft = gap.issued && gap.currency
    const href = fx ? BASE + '/statements?' + new URLSearchParams({ month: gap.month })
      : gap.issued ? BASE + '/books/corrections?' + new URLSearchParams({ month: gap.month })
      : BASE + '/month/' + gap.month + (snapshot ? '?step=2#rv-balances' : '?step=3#month-review-issues')
    const action = snapshot ? (gap.issued ? t('补记净值', 'Add NAV') : t('核对当月余额', 'Review monthly balances'))
      : fx ? t('核对折算', 'Review currency conversion')
        : marketDraft ? t('建立行情更正草稿', 'Draft price correction') : t('核对当月行情', 'Review monthly prices')
    return <li key={JSON.stringify([gap.month, gap.account_id, gap.symbol, gap.currency])}
      className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <div className="min-w-0 flex-1 basis-40 text-min [overflow-wrap:anywhere]">
        <p className="m-0 flex flex-wrap gap-x-2">
          <time dateTime={gap.as_of} className="tnum">{gap.month}</time><span>{gap.symbol}</span>
          {gap.currency && <span>{gap.currency}</span>}
          <span className="text-ink-2">{valuationIssue(gap.valuation_issue, t)}</span>
        </p>
        {(gap.account !== gap.symbol || gap.observation) && <p className="m-0 flex flex-wrap gap-x-2 text-ink-3">
          {gap.account !== gap.symbol && <span>{gap.account}</span>}
          {gap.observation && <span>{t(`最近观测 ${gap.observation}`, `Last observed ${gap.observation}`)}</span>}
        </p>}
      </div>
      <Button size="sm" variant="outline" onClick={() => {
        if (snapshot && gap.issued) setEditing(gap)
        else if (!snapshot && !fx && marketDraft) { void startMarketReview(gap.month) }
        else navigate(href)
      }}>{action}</Button>
    </li>
  }
  return <div className="space-y-1.5" id="pf-valuation-gaps">
    <h3 className="sr-only">{t('待补估值资料', 'Valuation gaps')}</h3>
    <ul className="m-0 list-none p-0">{gapRow(first)}</ul>
    {more.length > 0 && <details className="text-min text-ink-2">
      <summary className="w-fit cursor-pointer py-1">{t(`另有 ${more.length} 项估值缺口`,
        more.length === 1 ? '1 more valuation gap' : `${more.length} more valuation gaps`)}</summary>
      <ul className="m-0 list-none space-y-2 p-0">{more.map(gapRow)}</ul>
    </details>}
    {marketError && <Banner tone="bad">{marketError}</Banner>}
    {editing && <SnapshotCorrection key={JSON.stringify([editing.month, editing.account_id, editing.currency])} gap={editing} onClose={() => setEditing(null)} />}
  </div>
}
