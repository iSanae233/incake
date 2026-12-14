import { CakeWait } from './CakeWait'
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ApiError, publicErrorMessage } from '../api/errors'
import { fundingConfirmed, invalidateInvestmentMonth, investmentRewardPath, investmentRewards, type InvestmentRewardEvent, type RewardFunding, type RewardKind } from '../api/investmentRewards'
import { useRead } from '../api/useRead'
import { useI18n, type Message } from '../i18n'
import { readContext, subscribeReads } from '../api/readCache'
import { BASE, navigate } from '../router'
import { appHref } from '../lib/correctionUi'
import { enterSubmits } from '../lib/form'
import { focusNavigationAnchor } from '../lib/scroll'
import { Amount } from './Amount'
import { ChoiceGroup } from './ChoiceGroup'
import { monthStepHref } from '../lib/monthNavigation'
import { Field } from './Field'
import { MonthInput } from './MonthInput'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Input } from './ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

export const INVESTMENT_REWARD_EVIDENCE = 'investment-reward-evidence'

const rewardLabels: Record<RewardKind, Message> = {
  cash_rebate_purchase: ['奖励款购入', 'Purchase using a cash reward'],
  noncash_reward: ['非现金奖励', 'Non-cash reward'],
}
const candidateLabels: Record<RewardCandidate['status'], Message> = {
  pending_evidence: ['待补活动依据', 'Missing activity evidence'],
  ambiguous: ['匹配需核对', 'Match needs review'],
  identified: ['已有活动依据', 'Activity evidence recorded'],
  ordinary: ['普通买入', 'Regular purchase'],
} as const

type RewardCandidate = Awaited<ReturnType<typeof investmentRewards.review>>['candidates'][number]
const wrapAmount = 'max-w-full whitespace-normal! [overflow-wrap:anywhere]'

function needsReview(candidate: RewardCandidate) {
  return Boolean(candidate.funding_options) || candidate.status === 'pending_evidence' || candidate.status === 'ambiguous'
}

function CandidateFacts({ candidate }: { candidate: RewardCandidate }) {
  const { t } = useI18n()
  return <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
    <strong className="min-w-0 [overflow-wrap:anywhere]">{candidate.symbol}</strong>
    <time dateTime={candidate.date} className="text-min text-ink-3">{candidate.date}</time>
    {candidate.quantity != null && <span className="min-w-0 max-w-full">
      <Amount raw={candidate.quantity} quantity size="min" align="none" className={wrapAmount} /> {t('股', 'shares')}
    </span>}
    <span className="min-w-0 max-w-full text-min">
      <span className="text-ink-3">{candidate.funding_kind === 'noncash_reward'
        ? t('获赠价值', 'Value received') : t('成交金额', 'Trade amount')}</span>{' '}
      <Amount raw={candidate.amount} ccy={candidate.currency} size="min" align="none" className={wrapAmount} />
    </span>
  </div>
}

function FundingCashBasis({ candidate }: { candidate: RewardCandidate }) {
  const { t } = useI18n()
  if (!candidate.funding_basis) return null
  return <p className="m-0 flex flex-wrap items-baseline gap-x-2 text-min text-ink-3">
    {t('扣款前可用现金', 'Cash available before payment')} <Amount raw={candidate.funding_basis.available} ccy={candidate.currency} size="min"
      align="none" className={wrapAmount} />
  </p>
}

function EventFacts({ item }: { item: InvestmentRewardEvent }) {
  const { t } = useI18n()
  return <div className="min-w-0 max-w-full [overflow-wrap:anywhere] text-sm">
    <strong>{item.label}</strong>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-min text-ink-3">
      <time dateTime={item.date}>{item.date}</time><span>{t(...rewardLabels[item.kind])}</span>
      {item.kind === 'cash_rebate_purchase' && <Amount raw={item.amount} ccy={item.currency} size="min" align="none" className={wrapAmount} />}
      {item.quantity != null && item.symbol && <Amount raw={item.quantity} ccy={item.symbol} quantity size="min"
        align="none" className={wrapAmount} />}
    </div>
  </div>
}

function RecordedPurchases({ candidates }: { candidates: RewardCandidate[] }) {
  const { t } = useI18n()
  const groups = new Map<string, Map<string, RewardCandidate[]>>()
  for (const candidate of candidates) {
    const covered = candidate.status === 'ordinary' && candidate.funding_basis?.eligible === true
    const status = candidate.funding_kind === 'noncash_reward' ? t('券商赠送的股票', 'Shares received from the broker')
      : candidate.funding_kind === 'self_funded' ? t('自己出资买入', 'Bought with personal funds')
        : t(...candidateLabels[candidate.status])
    const details = groups.get(status) ?? new Map<string, RewardCandidate[]>()
    const redundant = covered || (candidate.funding_kind === 'self_funded' && candidate.detail === '已确认由本人资金支付。') ||
      (candidate.funding_kind === 'noncash_reward' && candidate.detail === '已保留本笔逐笔确认。')
    const detail = redundant ? '' : candidate.detail
    const entries = details.get(detail) ?? []
    entries.push(candidate)
    details.set(detail, entries)
    groups.set(status, details)
  }
  return <div className="space-y-4" data-investment-purchase-history>
    {[...groups].map(([status, details]) => <div key={status} className="space-y-2">
      <h3 className="m-0 text-sm font-bold">{status}</h3>
      {[...details].map(([detail, entries]) => <div key={detail} className="space-y-1">
        {detail && <p className="m-0 whitespace-pre-wrap text-min text-ink-3 [overflow-wrap:anywhere]">{detail}</p>}
        <ul className="m-0 list-none space-y-2 p-0">
          {entries.map((candidate, index) => <li key={`${candidate.id}:${index}`}>
            <CandidateFacts candidate={candidate} />
            {candidate.status === 'ordinary' && candidate.funding_basis?.eligible && <FundingCashBasis candidate={candidate} />}
          </li>)}
        </ul>
      </div>)}
    </div>)}
  </div>
}

export function InvestmentActivities({ month }: { month: string }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  return <details data-investment-activities onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer py-2 text-sm font-bold text-ink marker:text-ink-3">{t('投资活动', 'Investment activity')}</summary>
    {open && <div className="mt-2"><InvestmentRewardEvidence month={month} linked={false} /></div>}
  </details>
}

export function InvestmentRewardEvidence(props: { month: string; linked: boolean }) {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <InvestmentRewardMonth key={`${ledger}:${props.month}`} {...props} />
}

function InvestmentRewardMonth({ month, linked }: { month: string; linked: boolean }) {
  const { t } = useI18n()
  const read = useRead(investmentRewardPath(month), () => investmentRewards.review(month))
  const data = read.data?.month === month ? read.data : null
  const anchor = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const nextFundingTrigger = useRef<HTMLButtonElement>(null)
  const returnButton = useRef<HTMLButtonElement>(null)
  const [draft, setDraft] = useState<{ event: InvestmentRewardEvent } | { candidateId: string } | null>(null)
  const [endMonth, setEndMonth] = useState('')
  const [income, setIncome] = useState('')
  const [funding, setFunding] = useState<RewardFunding | ''>('')
  const [fundingSource, setFundingSource] = useState('')
  const [fundingSaved, setFundingSaved] = useState(false)
  const [fundingReadRequired, setFundingReadRequired] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const saving = useRef(false)
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  useLayoutEffect(() => {
    if (linked) focusNavigationAnchor(heading.current)
  }, [linked, month])

  const pendingCandidates = data?.candidates.filter(needsReview) ?? []
  const pendingFunding = pendingCandidates.filter(item => item.funding_options)
  const recordedCandidates = data?.candidates.filter(candidate => !needsReview(candidate)) ?? []
  const confirmedEvents = new Set(data?.programs.map(program => program.source_event_id))
  const confirmableEvents = data && !data.read_only
    ? data.events.filter(item => item.can_confirm === true && !confirmedEvents.has(item.id)) : []
  const recordedEvents = data?.events.filter(item => !confirmableEvents.includes(item)) ?? []
  const event = draft && 'event' in draft ? draft.event : null
  const selectingFunding = Boolean(draft && 'candidateId' in draft)
  const active = confirmableEvents.find(item => item.id === event?.id && item.kind === event.kind)
  const candidate = !data?.read_only && draft && 'candidateId' in draft
    ? pendingCandidates.find(item => item.id === draft.candidateId && item.funding_options) : null
  const selfFunding = candidate?.funding_options?.self_funded
  const fundingEvidenceHref = selfFunding?.href && appHref(selfFunding.href)
  const incomeAccounts = active?.income_accounts ?? candidate?.funding_options?.income_accounts ?? []
  const needsIncome = active?.kind === 'noncash_reward' || (Boolean(candidate) && funding === 'noncash_reward')
  const fundingEligible = funding === 'noncash_reward' || (funding === 'self_funded' && selfFunding?.eligible === true)
  const ready = Boolean(!busy && !data?.read_only && !read.busy && !read.error
    && (selectingFunding
      ? candidate && !fundingReadRequired && fundingEligible && (!needsIncome || fundingSource.trim())
      : active && (!endMonth || endMonth >= month))
    && (!needsIncome || incomeAccounts.some(option => option.account === income)))
  const save = async () => {
    if (saving.current || !ready) return
    saving.current = true
    const context = readContext()
    const current = () => mounted.current && readContext() === context
    setBusy(true)
    setError(null)
    try {
      if (candidate && funding) {
        await investmentRewards.confirmFunding(month, candidate.id, funding === 'self_funded' ? { kind: funding }
          : { kind: funding, source: fundingSource.trim(), income_account: income })
        if (current()) setFundingSaved(true)
      } else if (active) {
        await investmentRewards.confirm(month, active, endMonth, needsIncome ? income : '')
      }
      if (current()) setDraft(null)
    } catch (reason) {
      if (current()) {
        setError(publicErrorMessage(reason, t('未能确认保存结果，请重新读取。', 'Could not verify the save. Reload and check the result.')))
        if (selectingFunding && (!(reason instanceof ApiError) || reason.status === 0 || reason.status === 409 || reason.status >= 500)) {
          setFundingReadRequired(true)
        }
      }
    } finally {
      saving.current = false
      if (current()) setBusy(false)
    }
  }
  const readFundingResult = async () => {
    if (saving.current || !draft || !('candidateId' in draft)) return
    saving.current = true
    const context = readContext()
    const current = () => mounted.current && readContext() === context
    setBusy(true)
    setError(null)
    try {
      const fresh = await investmentRewards.reread(month)
      if (!current()) return
      setFundingReadRequired(false)
      if (funding && fundingConfirmed(fresh, draft.candidateId, funding)) {
        invalidateInvestmentMonth(month)
        setFundingSaved(true)
        setDraft(null)
      }
    } catch (reason) {
      if (current()) setError(publicErrorMessage(reason, t('未能读取购股资金，请重试。', 'Could not load purchase funding. Try again.')))
    } finally {
      saving.current = false
      if (current()) setBusy(false)
    }
  }
  const dismiss = () => {
    if (saving.current) return
    if (selectingFunding && fundingReadRequired) read.retry()
    setDraft(null)
  }
  const closeHref = monthStepHref(month, 3) + '#month-review-issues'
  const fundingComplete = !read.busy && !read.error && !data?.read_only && !pendingFunding.length
    && (fundingSaved || (linked && recordedCandidates.some(item => item.funding_kind)))
  const fundingAwaitingPosting = fundingComplete && data?.posting_required === true
  const dialogDate = event?.date
  const issues = data?.issues.filter(issue =>
    !fundingAwaitingPosting || issue.code !== 'investment_reward_funding' || issue.candidate_ids.length > 0) ?? []
  const fundingIssues = issues.filter(issue => issue.code === 'investment_reward_funding' && issue.candidate_ids.length)
  const fundingDetails = new Set(fundingIssues.map(issue => issue.detail))
  const fundingIssueCandidates = new Set(fundingIssues.flatMap(issue => issue.candidate_ids))
  const candidateDetails = new Set(pendingCandidates.filter(item => !fundingIssueCandidates.has(item.id)).map(item => item.detail))
  const issueDetails = [...new Set(issues.map(issue => issue.detail))].filter(detail => !candidateDetails.has(detail))
  const pending = pendingCandidates.length > 0 || confirmableEvents.length > 0 || issueDetails.length > 0
  return (
    <section ref={anchor} id={linked ? undefined : INVESTMENT_REWARD_EVIDENCE} data-investment-reward-review
      tabIndex={-1} aria-label={t('投资活动依据', 'Investment activity evidence')}
      aria-busy={read.busy || busy} className="space-y-3">
      {linked && <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 ref={heading} id={INVESTMENT_REWARD_EVIDENCE} tabIndex={-1}
          className="m-0 rounded-input text-body font-bold focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">{t('投资活动依据', 'Investment activity evidence')}</h1>
        <time dateTime={month} className="text-min text-ink-3 tnum">{month}</time>
        {data?.read_only && <span className="text-min text-ink-3">{t('已结账', 'Closed')}</span>}
        {data && !read.busy && !read.error && !pendingFunding.length && !fundingComplete && (
          <Button className="ml-auto" type="button" variant="outline" size="sm" onClick={() => navigate(closeHref)}>
            {t('返回月末结账', 'Back to month-end close')}
          </Button>
        )}
      </div>}
      {read.error && <Banner tone="warn">{t(read.error, 'Could not load investment activity.')} <Button size="sm" variant="outline" onClick={read.retry}>{t('重试读取', 'Reload')}</Button></Banner>}
      {!data && read.busy && <CakeWait compact label={t('正在读取活动依据…', 'Loading activity evidence…')} />}
      {data && <>
        {fundingComplete && <Banner tone="ok" className="flex flex-wrap items-center justify-between gap-2">
          <span role="status">{fundingAwaitingPosting ? t('购股确认已保存，待更新入账。', 'Purchase funding saved. Update posting to apply it.') : t('本月购股资金已核对。', 'This month’s purchase funding has been reviewed.')}</span>
          <Button ref={returnButton} type="button" variant="outline" size="sm" onClick={() => navigate(closeHref)}>
            {t('返回月末结账', 'Back to month-end close')}
          </Button>
        </Banner>}
        {fundingSaved && pendingFunding.length > 0 && !fundingDetails.size && (
          <p role="status" className="m-0 text-sm text-ink-2">{t('还有 ' + pendingFunding.length + ' 笔购股资金待核对。', pendingFunding.length + ' purchases still need funding review.')}</p>
        )}
        {!pending && !recordedEvents.length && !recordedCandidates.length && !data.programs.length && <p className="m-0 text-sm text-ink-2">{t('本月暂无投资活动记录。', 'No investment activity recorded this month.')}</p>}
        {pending && <div className="space-y-2" data-investment-pending>
          <h2 className="m-0 text-sm font-bold">{data.read_only ? t('来源待核实', 'Unverified sources') : t('待核对', 'Needs review')}</h2>
          {issueDetails.map(detail => <p key={detail} role={fundingSaved && fundingDetails.has(detail) ? 'status' : undefined}
            className="m-0 whitespace-pre-wrap text-sm text-ink-2 [overflow-wrap:anywhere]">{detail}</p>)}
          {pendingCandidates.length > 0 && <ul className="m-0 list-none space-y-3 p-0">
            {pendingCandidates.map((candidate, index) => (
              <li key={`${candidate.id}:${index}`} className="space-y-1 text-sm">
                <CandidateFacts candidate={candidate} />
                {!fundingIssueCandidates.has(candidate.id) && (
                  <p className="m-0 whitespace-pre-wrap text-min text-ink-3 [overflow-wrap:anywhere]">
                    {candidate.detail || t(...candidateLabels[candidate.status])}
                  </p>
                )}
                {!data.read_only && candidate.funding_options && (
                  <Button ref={candidate.id === pendingFunding[0]?.id ? nextFundingTrigger : undefined}
                    type="button" variant="outline" size="sm" disabled={read.busy || Boolean(read.error)}
                    aria-label={t('确认这笔购股资金，' + candidate.symbol + ' ' + candidate.date, 'Confirm purchase funding: ' + candidate.symbol + ' ' + candidate.date)}
                    onClick={e => {
                      trigger.current = e.currentTarget
                      setIncome('')
                      setFunding('')
                      setFundingSource('')
                      setFundingReadRequired(false)
                      setError(null)
                      setDraft({ candidateId: candidate.id })
                    }}>{t('确认这笔购股资金', 'Confirm purchase funding')}</Button>
                )}
              </li>
            ))}
          </ul>}
          {!data.read_only && pendingCandidates.some(candidate => !candidate.funding_options) && (
            <Button type="button" variant="outline" size="sm" onClick={() => navigate(`${BASE}/month/${month}?step=1#month-uploads`)}>{t('去补传投资资料', 'Add investment documents')}</Button>
          )}
          {confirmableEvents.length > 0 && <ul className="m-0 list-none space-y-3 p-0">
            {confirmableEvents.map(item => (
              <li key={item.id} className="flex flex-wrap items-start justify-between gap-2">
                <EventFacts item={item} />
                  <Button type="button" variant="outline" size="sm" disabled={read.busy || Boolean(read.error)}
                    aria-label={t('确认活动依据，' + item.label + ' ' + item.date, 'Confirm activity evidence: ' + item.label + ' ' + item.date)}
                    onClick={e => {
                      trigger.current = e.currentTarget
                      setEndMonth('')
                      setIncome(item.income_account ?? '')
                      setError(null)
                      setDraft({ event: item })
                    }}>{t('确认活动依据', 'Confirm activity evidence')}</Button>
              </li>
            ))}
          </ul>}
        </div>}
        {recordedCandidates.length > 0 && <RecordedPurchases candidates={recordedCandidates} />}
        {recordedEvents.length > 0 && <ul className="m-0 list-none space-y-3 p-0">
          {recordedEvents.map((item, index) => <li key={`${item.id}:${index}`}><EventFacts item={item} /></li>)}
        </ul>}
        {data.programs.length > 0 && <details className="text-sm">
          <summary className="cursor-pointer">{t('已确认活动（' + data.programs.length + '）', 'Confirmed activities (' + data.programs.length + ')')}</summary>
          <ul className="m-0 list-none space-y-1 p-0 pt-2">
            {data.programs.map(program =>
              <li key={program.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="min-w-0 [overflow-wrap:anywhere]">{program.label}</span>
                <span className="text-min text-ink-3">
                  <time dateTime={program.start_month}>{program.start_month}</time>
                  {program.end_month ? <> {t('至', 'to')} <time dateTime={program.end_month}>{program.end_month}</time></> : t(' 起持续有效', ' onward')}
                </span>
              </li>)}
          </ul>
        </details>}
      </>}
      <Dialog open={draft !== null} onOpenChange={open => { if (!open) dismiss() }}>
        <DialogContent scrollable showCloseButton={!busy} finalFocus={() =>
          trigger.current?.getClientRects().length ? trigger.current
            : nextFundingTrigger.current ?? returnButton.current ?? heading.current ?? anchor.current}>
          <DialogHeader>
            <DialogTitle className="m-0 pr-8">{selectingFunding ? t('确认购股资金', 'Confirm purchase funding') : t('确认活动依据', 'Confirm activity evidence')}</DialogTitle>
            <DialogDescription className="m-0 flex flex-wrap items-baseline gap-x-3 gap-y-1 pr-8">
              <span className="min-w-0 [overflow-wrap:anywhere]">{candidate?.symbol ?? event?.label}</span>
              {candidate && <>
                <Amount raw={candidate.amount} ccy={candidate.currency} size="min" align="none" className={wrapAmount} />
                <time dateTime={candidate.settlement_date}>{t('交收', 'Settlement')} {candidate.settlement_date}</time>
              </>}
              {dialogDate && <time dateTime={dialogDate}>{dialogDate}</time>}
            </DialogDescription>
          </DialogHeader>
          <form className="space-y-3" {...enterSubmits(() => { void save() }, !ready)}>
            {selectingFunding ? candidate && <>
              <div className="space-y-1">
                {!selfFunding?.eligible && <p className="m-0 text-sm font-bold">{t('本人出资待证实', 'Personal funding needs evidence')}</p>}
                <p className="m-0 text-sm text-ink-2 [overflow-wrap:anywhere]">
                  {selfFunding?.detail || t('补充能对应这笔交收的券商现金明细或入金记录后，可重新核对。', 'Add the broker cash statement or deposit that supports this settlement, then review again.')}
                </p>
                <FundingCashBasis candidate={candidate} />
                {!selfFunding?.eligible && fundingEvidenceHref && (
                  <Button type="button" size="sm" variant="outline" disabled={busy}
                    onClick={() => navigate(fundingEvidenceHref)}>{selfFunding?.label || t('补充券商资金资料', 'Add broker funding evidence')}</Button>
                )}
              </div>
              <ChoiceGroup label={t('购股资金从哪里来', 'How was this purchase funded?')} value={fundingEligible ? funding : ''} disabled={busy || fundingReadRequired} wrap
                options={[
                  ...(selfFunding?.eligible === true ? [{ value: 'self_funded', label: t('本人资金', 'Personal funds') }] : []),
                  { value: 'noncash_reward', label: t('券商赠送证券', 'Securities from the broker') },
                ]}
                onChange={value => { setFunding(value as RewardFunding); setFundingSource(''); setError(null) }} />
              {funding === 'noncash_reward' && <Field label={t('赠送依据', 'Reward evidence')}
                hint={t('填写能对应本笔的赠送记录或活动条款。', 'Add the reward confirmation or terms that identify this purchase.')}>
                <Input value={fundingSource} maxLength={500} disabled={busy || fundingReadRequired}
                  onChange={change => setFundingSource(change.target.value)} />
              </Field>}
            </> : <Field label={t('活动结束月', 'Last month of activity')} hint={t('留空时自本月起持续有效。', 'Leave blank if the activity has no end month.')}>
              <MonthInput label={t('活动结束月', 'Last month of activity')} min={month} value={endMonth} disabled={busy} clearable onChange={setEndMonth}/>
            </Field>}
            {needsIncome && <Field label={t('奖励收入科目', 'Reward income account')}>
              <Select items={incomeAccounts.map(option => ({ value: option.account, label: option.name }))}
                value={income || null} disabled={busy || (selectingFunding && fundingReadRequired) || !incomeAccounts.length}
                onValueChange={option => { if (typeof option === 'string') setIncome(option) }}>
                <SelectTrigger className="w-full"><SelectValue placeholder={t('选择奖励收入科目', 'Select a reward income account')} /></SelectTrigger>
                <SelectContent>{incomeAccounts.map(option => <SelectItem key={option.account} value={option.account}>{option.name}</SelectItem>)}</SelectContent>
              </Select>
            </Field>}
            {needsIncome && !incomeAccounts.length && <Banner tone="warn">
              {t('本期没有可用于这项奖励的收入科目。', 'No income account is available for this reward in this period.')}
              <Button type="button" variant="outline" size="sm" onClick={() => navigate(BASE + '/booking')}>{t('去科目登记', 'Open account registration')}</Button>
            </Banner>}
            {read.error && !fundingReadRequired && (
              <Banner tone="warn" className="flex flex-wrap items-center gap-2">
                {read.error}
                <Button type="button" size="sm" variant="outline" disabled={busy} onClick={read.retry}>{t('重试读取', 'Reload')}</Button>
              </Banner>
            )}
            {!(selectingFunding ? candidate : active) && !busy && !read.busy && !read.error && <Banner tone="warn">{t('活动依据已有变化，请返回核对本月记录。', 'The evidence changed. Review this month again.')}</Banner>}
            {(error || (selectingFunding && fundingReadRequired)) && (
              <Banner tone="bad" className="flex flex-wrap items-center gap-2">
                {error ?? t('请重新读取购股资金，核对本笔保存结果。', 'Reload purchase funding to verify whether the confirmation was saved.')}
                {selectingFunding && fundingReadRequired && (
                  <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => { void readFundingResult() }}>
                    {t('重新读取购股资金', 'Reload purchase funding')}
                  </Button>
                )}
              </Banner>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" disabled={busy} onClick={dismiss}>{selectingFunding ? t('暂不确认', 'Not now') : t('取消', 'Cancel')}</Button>
              <Button type="submit" disabled={!ready} loading={busy}>{selectingFunding ? t('保存购股资金', 'Save purchase funding') : t('保存活动依据', 'Save activity evidence')}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </section>
  )
}
