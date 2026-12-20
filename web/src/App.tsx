import { closingContext, closingEntryPath, currentClosingMonth, type MonthIndexRead } from './lib/monthNavigation'
import { useEffect, useState, useSyncExternalStore } from 'react'

import { useRead, useReadRefresh } from './api/useRead'
import { readContext, readGeneration, subscribeReads } from './api/readCache'
import { CorrectionsPage } from './pages/Corrections'
import { monthApi, monthNavigationPath } from './api/months'
import { workspaceApi } from './api/workspaces'
import { accountsApi } from './api/accounts'
import { ApiError, publicErrorMessage } from './api/errors'
import { CakeWait } from './components/CakeWait'
import { MonthHistory } from './components/MonthHistory'
import { monthStepHref } from './components/Pipeline'
import type { MonthView } from './components/Pipeline'
import { BackToTop } from './components/layout/BackToTop'
import { Sidebar } from './components/layout/Sidebar'
import { Brand, TopBar } from './components/layout/TopBar'
import { Button } from './components/ui/button'
import { SettingsMenu } from './components/layout/SettingsMenu'
import { FunctionalCurrency } from './hooks/useFunctionalCurrency'
import { useI18n } from './i18n'
import {
  Sheet, SheetContent, SheetHeader, SheetTitle,
} from './components/ui/sheet'
import { AssetsPage } from './pages/Assets'
import { BookingPage } from './pages/Booking'
import { LoginPage, isAuthed } from './pages/Login'
import { MonthPage } from './pages/Month'
import { OnboardingPage } from './pages/Onboarding'
import { InitializationPage } from './pages/Initialization'
import { initializationState, isReadyAccountInitialization } from './api/initialization'
import { initializationHref } from './lib/initializationUi'
import { OverviewPage } from './pages/Overview'
import { PolicyPage } from './pages/Policy'
import { PortfolioPage } from './pages/Portfolio'
import { RulesPage } from './pages/Rules'
import { SetupPage } from './pages/Setup'
import { SpendingPage } from './pages/Spending'
import { AccountBalancesPage } from './pages/AccountBalances'
import { StatementsPage } from './pages/Statements'
import { ReportDrillPage } from './pages/ReportDrill'
import { StylePage } from './pages/Style'
import { BASE, documentTitle, navigate, parse, usePath, useQueryParam } from './router'

const NAV_KEY = 'ledger.nav.collapsed'
const readCollapsed = () => {
  try { return localStorage.getItem(NAV_KEY) === '1' } catch { return false }
}

export function App() {
  const { locale } = useI18n()
  const path = usePath()
  const { page, month } = parse(path)

  const ledger = useSyncExternalStore(subscribeReads, readContext)
  useEffect(() => { document.title = documentTitle(page, locale) }, [page, locale])
  if (page === 'login') return <><EntryHeader/><main className={BARE}><LoginGate /></main></>
  if (page === 'onboarding' || page === 'demo-onboarding') {
    return <>
      <EntryHeader/>
      <main className={BARE}>
        <OnboardingGate key={ledger + page} step={month ?? 'accounts'} demo={page === 'demo-onboarding'} />
      </main>
    </>
  }
  return <Home key={ledger} path={path} />
}

function Workspace({ path, empty }: { path: string; empty: boolean }) {
  const { t } = useI18n()
  const { page, month } = parse(path)
  const currentMonths = useRead(monthNavigationPath, monthApi.months)
  const current = currentMonths.busy || currentMonths.error ? null : currentClosingMonth(currentMonths.data)
  const monthlyReport = useQueryParam(closingContext) === '1' && (page === 'statements' || page === 'book-report-drill')
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [drawer, setDrawer] = useState(false)

  useEffect(() => {

    void monthApi.months().catch(() => {})
  }, [page])

  useEffect(() => { setDrawer(false) }, [path])

  const toggle = () => {
    setCollapsed((c) => {
      try { localStorage.setItem(NAV_KEY, c ? '0' : '1') } catch {   }
      return !c
    })
  }

  return (
    <>
      <TopBar onMenu={() => setDrawer(true)} />

      <div data-app-shell className="mx-auto flex w-full max-w-(--container-page) gap-8 px-page">
        <aside className={`hidden shrink-0 lg:block ${collapsed ? 'w-14' : 'w-52'}`}>
          <div className="sticky top-14 h-[calc(100dvh-3.5rem)] py-6">
            <Sidebar page={page} cur={current?.summary ?? null} closingHref={current?.href} monthlyReport={monthlyReport} collapsed={collapsed} onToggle={toggle} />
          </div>
        </aside>

        <main id="app-main" tabIndex={-1} className="min-w-0 flex-1 pt-6 pb-2.5 outline-none [&>*]:mx-auto">
          <Routes empty={empty} path={path} page={page} month={month} months={currentMonths} monthlyReport={monthlyReport} />
        </main>
      </div>

      <Sheet open={drawer} onOpenChange={setDrawer}>
        <SheetContent side="left" className="w-72 gap-0 p-4">
          <SheetHeader className="p-0 pb-4">
            <SheetTitle>{t('导航', 'Navigation')}</SheetTitle>
          </SheetHeader>
          <div className="overflow-y-auto">
            <Sidebar page={page} cur={current?.summary ?? null} closingHref={current?.href} monthlyReport={monthlyReport} collapsed={false}
                     onPick={() => setDrawer(false)} />
          </div>
        </SheetContent>
      </Sheet>

      <BackToTop />

      <div className="pb-8" />
    </>
  )
}

const BARE = 'mx-auto max-w-(--container-page) px-page pt-6 pb-2.5'

function EntryHeader() {
  return <header className="sticky top-0 z-chrome bg-bg">
    <div className="mx-auto flex h-14 w-full max-w-(--container-page) items-center justify-between px-page">
      <Brand/><SettingsMenu appearanceOnly/>
    </div>
  </header>
}

function Routes({ empty, path, page, month, months, monthlyReport }: {
  empty: boolean; path: string; page: string; month: string | null; months: MonthIndexRead; monthlyReport: boolean
}) {
  const { t: uiText } = useI18n()

  if (path !== window.location.pathname) return <Placeholder text={uiText("读取中…", "Loading…")} />
  if (page === 'review' && month) {
    return <MonthRedirect month={month} view={2} />
  }
  if (page === 'upload' && month) {
    return <MonthRedirect month={month} view={1} />
  }
  if (page === 'month' && month) return <MonthPage key={month} month={month} months={months} />
  if (page === 'policy') return <PolicyPage />
  if (page === 'assets') return <AssetsPage />
  if (page === 'booking') return <BookingPage />
  if (page === 'setup') return <SetupPage />
  if (page === 'overview') return empty ? <section className="grid justify-items-start gap-5">
    <h1 className="m-0 text-body font-bold">{uiText("尚未添加账户", "No accounts yet")}</h1>
    <Button onClick={() => navigate(BASE + '/setup')}>{uiText("添加账户", "Add account")}</Button>
  </section> : <OverviewPage />
  if (page === 'spending') return <SpendingPage />
  if (page === 'portfolio') return <PortfolioPage />
  if (page === 'statements') return window.location.hash === '#stmt-journal' || new URLSearchParams(window.location.search).get('journal') === '1'
    ? <BookRedirect journalLink /> : <StatementsPage closingMonths={monthlyReport ? months : undefined} />
  if (page === 'account-balances') return <BookRedirect />
  if (page === 'book-balances') return <AccountBalancesPage />
  if (page === 'book-journal') return <AccountBalancesPage journal />
  if (page === 'book-report-drill') return <ReportDrillPage />
  if (page === 'book-corrections') return <CorrectionsPage />
  if (page === 'rules') return <RulesPage />

  if (page === 'style') return <StylePage />
  if (page === 'months') return <ClosingEntry months={months} />
  return <OverviewRedirect />
}

function Placeholder({ text }: { text: string }) {
  return (
    <div className="py-8 text-center text-sm text-ink-3">{text}</div>
  )
}

function MonthRedirect({ month, view }: { month: string; view: MonthView }) {
  const { t: uiText } = useI18n()
  useEffect(() => {
    window.history.replaceState(null, '', monthStepHref(month, view))
    queueMicrotask(() => window.dispatchEvent(new PopStateEvent('popstate')))
  }, [month, view])
  return <Placeholder text={uiText("读取中…", "Loading…")} />
}

function BookRedirect({ journalLink = false }: { journalLink?: boolean }) {
  const { t: uiText } = useI18n()
  useEffect(() => {
    const query = new URLSearchParams(window.location.search)
    const scoped = query.get('journal') === '1'
    const journal = scoped || journalLink
    if (scoped) { query.delete('journal'); query.set('scope', '1') }
    const suffix = query.size ? '?' + query.toString() : ''
    window.history.replaceState(null, '', BASE + '/books/' + (journal ? 'journal' : 'account-balances') + suffix + (window.location.hash === '#stmt-journal' ? '' : window.location.hash))
    queueMicrotask(() => window.dispatchEvent(new PopStateEvent('popstate')))
  }, [])
  return <Placeholder text={uiText("读取中…", "Loading…")} />
}

function LoginGate() {
  const { t: uiText } = useI18n()
  const [publicDemo, setPublicDemo] = useState<boolean | null>(null)
  const [error, setError] = useState(''), [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setError('')
    workspaceApi.workspaces().then(d => { if (active) setPublicDemo(d.public_demo) })
      .catch(e => { if (active) setError(e instanceof ApiError ? e.detail : uiText('读取失败', 'Could not load')) })
    return () => { active = false }
  }, [attempt])

  useEffect(() => {
    if (publicDemo === false) navigate(BASE, { replace: true })
  }, [publicDemo])

  if (error) return <div role="alert">{error}<Button variant="outline" onClick={() => setAttempt(n => n + 1)}>{uiText("重试", "Retry")}</Button></div>
  if (publicDemo !== true) {
    return <CakeWait />
  }
  return <LoginPage />
}

function OnboardingGate({ step, demo }: { step: string; demo: boolean }) {
  const { t: uiText } = useI18n()
  const [show, setShow] = useState<'own' | 'demo' | null>(null)
  const [draftScope, setDraftScope] = useState('')
  const [sampleId, setSampleId] = useState<string>()
  const [error, setError] = useState(''), [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setShow(null); setError('')
    workspaceApi.workspaces()
      .then(async w => {
        if (!active) return
        if (w.public_demo && !isAuthed()) { navigate(BASE + '/login', { replace: true }); return }
        if (demo || w.public_demo) {
          setSampleId(w.workspaces?.find(row => row.role === 'sample' && row.exists)?.id)
          setDraftScope(w.current)
          setShow('demo')
          return
        }
        const s = await accountsApi.accountSetup()
        if (!active) return
        if (isReadyAccountInitialization(s.initialization)) { navigate(BASE, { replace: true }); return }
        const state = initializationState(s.initialization)
        if (!state.required || state.mode !== 'own') { navigate(BASE, { replace: true }); return }
        setShow('own')
      })
      .catch(e => { if (active) setError(e instanceof ApiError ? e.detail : uiText('无法读取建账进度', 'Could not load setup progress')) })
    return () => { active = false }
  }, [demo, attempt])

  if (error) return <div role="alert" className="mx-auto flex w-full max-w-2xl flex-wrap items-center gap-3">
    <span>{error}</span><Button variant="outline" onClick={() => setAttempt(n => n + 1)}>{uiText("重新读取", "Reload")}</Button>
  </div>
  if (!show) {
    return <CakeWait />
  }
  return show === 'own' ? <InitializationPage step={step} /> : <OnboardingPage key={draftScope} draftScope={draftScope} sampleId={sampleId} step={step} routeBase={demo ? BASE + '/demo-onboarding' : BASE + '/onboarding'} />
}

function OverviewRedirect() {
  useEffect(() => { navigate(BASE + '/overview', { replace: true }) }, [])
  return <CakeWait />
}

function Home({ path }: { path: string }) {
  const [ready, setReady] = useState<{ empty: boolean; currency?: string; generation: number; attempt: number } | null>(null)
  const { t: uiText } = useI18n()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  useReadRefresh(() => { if (!ready || ready.empty) setAttempt(n => n + 1) })

  useEffect(() => {
    if (ready && (path !== BASE + '/overview' || ready.generation === readGeneration() && ready.attempt === attempt)) return
    let mounted = true
    const current = () => mounted && ledger === readContext() && path === window.location.pathname
    const land = (href: string) => navigate(href, { replace: true })
    const run = async () => {
      setError('')
      try {
        const workspace = await workspaceApi.workspaces()
        if (!current()) return
        if (workspace.public_demo && !isAuthed()) return land(BASE + '/login')
        const setup = workspace.public_demo ? await accountsApi.setup() : await accountsApi.accountSetup()
        if (!current()) return
        if (workspace.public_demo) {
          if (!setup.configured) return land(BASE + '/demo-onboarding/accounts')
        } else if (!isReadyAccountInitialization(setup.initialization)) {
          const initialization = initializationState(setup.initialization)
          if (initialization.required) return land(initializationHref(initialization.next_action))
        }
        const empty = setup.initialization.mode === 'own' && setup.initialization.status === 'ready'
          && setup.accounts?.length === 0 && setup.managed_accounts?.accounts?.length === 0
        setReady({ empty, currency: setup.functional_currency, generation: readGeneration(), attempt })
      } catch (e) {
        if (current()) setError(publicErrorMessage(e, uiText('无法打开账本', 'Could not open the ledger')))
      }
    }
    void run()
    return () => { mounted = false }
  }, [attempt, ledger, path])

  if (ready) return <FunctionalCurrency value={ready.currency}>
    <Workspace path={path} empty={ready.empty}/>
  </FunctionalCurrency>

  if (error) return (
    <div className="py-8 text-center text-sm text-ink-3" role="alert">
      <p>{error}</p>
      <Button className="mt-3" variant="secondary" onClick={() => {
        setError('')
        setAttempt((n) => n + 1)
      }}>{uiText("重试", "Retry")}</Button>
    </div>
  )
  return <CakeWait />
}

function ClosingEntry({ months }: { months: MonthIndexRead }) {
  const { t: uiText } = useI18n()
  const current = months.busy || months.error ? null : currentClosingMonth(months.data)
  const href = current?.href
  useEffect(() => {
    if (href && window.location.pathname === closingEntryPath) navigate(href, { replace: true })
  }, [href])

  if (months.error) return <div className="space-y-3 text-sm" role="alert">
    <p className="m-0">{months.error}</p>
    <Button type="button" variant="outline" onClick={months.retry}>{uiText("重新加载月份", "Reload months")}</Button>
  </div>
  if (months.busy || !months.data || href) return <CakeWait />
  return <section className="month-list-page space-y-3">
    <h1 className="m-0 text-body font-bold">{uiText("暂无待结账月份", "No current period")}</h1>
    <MonthHistory read={months} onPick={navigate} />
  </section>
}
