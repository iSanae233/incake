import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { reportsApi, accountBalancesPath } from '../api/reports'
import { readReportingJournal, reportingJournalPath } from '../api/reportingCurrency'
import { reportLanguage } from '../lib/reportLanguage'
import { MONTH_RE } from '../components/MonthInput'
import { monthStepHref } from '../lib/monthNavigation'
import type { ReportDrilldown } from '../api/reportTypes'
import { readContext, readPath } from '../api/readCache'
import { useRead, useViewState } from '../api/useRead'
import { useReportSelection } from '../hooks/useReportSelection'
import { BASE, navigate, useQueryParam } from '../router'
import { ChoiceGroup } from '../components/ChoiceGroup'
import { AccountBalanceTree } from '../components/AccountBalanceTree'
import { ExportButton } from '../components/ExportDialog'
import { ReportPeriodControls } from '../components/ReportPeriodControls'
import { ReadNotice } from '../components/ReadNotice'
import { ReportCompleteness } from '../components/ReportCompleteness'
import { Banner } from '../components/layout/Banner'
import { Section, SectionBody, SECTION_GAP, busyFade } from '../components/layout/Section'
import { Button } from '../components/ui/button'
import { Skeleton } from '../components/ui/skeleton'
import { Journal } from '../components/Journal'
import { AdjustmentButton } from '../components/corrections/AdjustmentButton'
import { reclaimedArchive } from '../components/corrections/ArchiveReclaimed'

export function AccountBalancesPage({ journal = false }: { journal?: boolean }) {
  const mode = useQueryParam('journal_only')
  return journal && mode === '1' ? <ReportingJournal /> : <BalancesReader journal={journal} />
}

function ReportingJournal() {
  const { t: uiText } = useI18n()
  const month = useQueryParam('month') ?? ''
  const returnMonth = useQueryParam('return_month') ?? ''
  const period = new URLSearchParams(window.location.search)
  const path = reportingJournalPath(period)
  const read = useRead(MONTH_RE.test(month) ? readPath(path) : null, () => readReportingJournal(path))
  const returnHref = MONTH_RE.test(returnMonth) ? monthStepHref(returnMonth, 3) + '#month-review-issues' : null
  return <div className={SECTION_GAP}>
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h1 className="m-0 text-body font-bold">{month} {uiText("折算相关凭证", "Entries used for conversion")}</h1>
      <Button variant="outline" size="sm" onClick={() => {
        if (returnHref) navigate(returnHref)
        else if (window.history.length > 1) window.history.back()
        else navigate(BASE + '/statements?' + new URLSearchParams({ month, ...(period.get('asof') ? { asof: period.get('asof')! } : {}) }))
      }}>{returnHref ? uiText("返回月末结账", "Back to month-end close") : uiText("返回报表", "Back to reports")}</Button>
    </header>
    <ReadNotice error={read.failure ?? read.error} retained={Boolean(read.data)} retry={read.retry} />
    {read.data?.journal && <Journal months={read.data.journal.months} contextKey={path} />}
    {!read.data && read.busy && <Skeleton className="h-32 w-full" />}
  </div>
}

function BalancesReader({ journal }: { journal: boolean }) {
  const { t: uiText, locale } = useI18n()
  const state = useReportSelection(), { selection, query, error } = state
  const drill = useQueryParam('drill') === '1'
  const focusedAccount = useQueryParam('account')
  const [openingJournal,setOpeningJournal]=useState(false)
  const journalMode = journal || openingJournal
  const scopedJournal = useQueryParam('scope') === '1' || openingJournal
  useEffect(()=>{if(journal)setOpeningJournal(false)},[journal])
  const [scope] = useViewState<ReportDrilldown | null>('reports.drill', null)
  const [journalAccounts, setJournalAccounts] = useViewState<string[]>('reports.journalAccounts', [])
  const [journalUnit, setJournalUnit] = useViewState('reports.journalUnit', '')
  const [balanceUnit, setBalanceUnit] = useViewState<'cny' | 'native'>('reports.balanceUnit', 'cny')

  const missingScope = drill
  const missingJournalScope = journalMode && scopedJournal && journalAccounts.length === 0
  const requestQuery = { ...query, ...reportLanguage(locale), ...(journalMode ? { include_journal: 1 as const } : {}) }
  const read = useRead(error || missingScope || missingJournalScope ? null : readPath(accountBalancesPath(requestQuery)), () => reportsApi.accountBalances(requestQuery))
  const data = reclaimedArchive(read.failure) ? null : read.data
  const returnScroll = useRef<{ top: number; ledger: number } | null>(null)
  useLayoutEffect(() => {
    if (journalMode || !data || !returnScroll.current) return
    const position = returnScroll.current
    returnScroll.current = null
    if (position.ledger !== readContext()) return
    window.scrollTo({ top: position.top, behavior: 'instant' })
  }, [journalMode, Boolean(data)])
  const archive = data?.source === 'as_issued' ? data.archive : null
  const onJournal = (accounts: string[], currency = '') => {
    setJournalAccounts(accounts)
    setJournalUnit(currency)
    setOpeningJournal(true)
    returnScroll.current = { top: window.scrollY, ledger: readContext() }
    const period: Record<string, string> = selection.mode === 'month'
      ? { month: selection.month, ...(selection.asof ? { asof: selection.asof } : {}) }
      : { from: selection.from, to: selection.to }
    const params = new URLSearchParams(period)
    params.set('scope', '1')
    if (drill) params.set('drill', '1')
    navigate(BASE + '/books/journal?' + params)
  }
  if (journalMode) return <div className="flex min-w-0 flex-col gap-4">
    {scopedJournal && <div><Button variant="outline" className="text-ink-2" size="sm" onClick={() => window.history.back()}>{uiText("返回科目余额表", "Back to trial balance")}</Button></div>}
    <ReportPeriodControls state={state} asOf={data?.as_of} sources={data?[{key:'balance',month:data.as_of.slice(0,7),label:'',as_of:data.as_of,source:data.source,archive:data.archive}]:undefined} />
    {error && <Banner tone="bad">{error}</Banner>}
    {(missingScope || missingJournalScope) && <Banner>{uiText("选项已失效，请重新选择科目。", "Selection expired. Select the accounts again.")}</Banner>}
    {(missingScope || missingJournalScope) && <Button variant="outline" className="text-ink-2" size="sm" onClick={() => navigate(BASE + '/books/account-balances')}>{uiText("查看完整科目余额表", "View full trial balance")}</Button>}
    <ReadNotice error={read.failure ?? read.error} retained={Boolean(data)} retry={read.retry} />
    {data && <ReportCompleteness value={data.completeness} onRetry={read.retry} />}
    {data?.journal ? <div className={SECTION_GAP + ' ' + busyFade(read.busy)} aria-busy={read.busy}>
      <Journal key={readPath(accountBalancesPath(requestQuery))+JSON.stringify(scopedJournal?journalAccounts:[])} months={data.journal.months} contextKey={'balance:'+readPath(accountBalancesPath(requestQuery))} initialAccounts={scopedJournal ? journalAccounts : []} initialUnit={scopedJournal ? journalUnit : ''} actions={<AdjustmentButton/>}/>
    </div> : data ? <Banner tone="warn">{uiText("未取得这份序时账，不能使用其他归档替代。", "Journal unavailable for this selection. Other archives cannot be substituted.")}{' '}
      <Button type="button" variant="outline" size="sm" disabled={read.busy} onClick={read.retry}>{uiText("重新读取", "Reload")}</Button>
    </Banner>
      : !error && !missingScope && !missingJournalScope && !read.error ? <Skeleton className="h-32 w-full" /> : null}
  </div>
  return <div className={SECTION_GAP}>
    <ReportPeriodControls state={state} asOf={data?.as_of}
      sources={data?[{key:'balance',month:data.as_of.slice(0,7),label:'',as_of:data.as_of,source:data.source,archive:data.archive}]:undefined}>
      {data && <ChoiceGroup label={uiText("余额显示单位", "Display balances in")} value={balanceUnit}
        options={[{value:'cny',label:uiText('折算 '+data.currency, 'In '+data.currency)},{value:'native',label:uiText('原币', 'Original currency')}]}
        onChange={value => setBalanceUnit(value as 'cny' | 'native')} />}
      <ExportButton mode={selection.mode} month={selection.month} from={selection.from} to={selection.to}
        disabled={Boolean(error || read.busy || read.failure || !data)}
        view={{ layout: 'summary', basis: selection.mode === 'range' ? 'period_defaults' : archive ? 'as_issued' : 'current', ...(archive ? { asof: archive } : {}) }}
        initialTables={['balances']} />
    </ReportPeriodControls>
    {error && <p role="alert" className="text-neg">{error}</p>}
    {missingScope && <Banner>{uiText("请重新打开报表项目。", "Reopen the report item.")}</Banner>}
    <ReadNotice error={read.failure ?? read.error} retained={Boolean(data)} retry={read.retry} />
    {read.error && <Button variant="outline" className="text-ink-2" size="sm" onClick={() => navigate(BASE + '/spending')}>{uiText("查看原始流水", "View original transactions")}</Button>}
    {drill && <div><Button variant="outline" className="text-ink-2" size="sm" onClick={() => navigate(BASE + '/books/account-balances')}>{uiText("查看完整科目余额表", "View full trial balance")}</Button>
      <Button variant="outline" className="text-ink-2" size="sm" onClick={() => window.history.back()}>{uiText("返回报表项目", "Back to report item")}</Button></div>}
    {focusedAccount && !drill && <Button variant="outline" size="sm" onClick={() => navigate(BASE + '/books/account-balances')}>{uiText("查看完整科目余额表", "View full trial balance")}</Button>}
    {data ? <Section><SectionBody className={busyFade(read.busy)} aria-busy={read.busy}>
      <AccountBalanceTree unit={balanceUnit} onRetry={read.retry} key={readPath(accountBalancesPath(query))} data={data}
        scope={drill ? scope : focusedAccount ? { accounts: [focusedAccount] } : null} onJournal={onJournal} />
    </SectionBody></Section> : !error && !missingScope && !read.error ? <div aria-busy>{[0, 1, 2, 3, 4].map(i => <Skeleton key={i} className="my-3 h-9 w-full" />)}</div> : null}
  </div>
}
