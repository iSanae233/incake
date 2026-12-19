import { useCallback, useEffect, useRef, useState } from 'react'
import type { MonthWorkflow } from '../../api/types'
import { BASE, navigate, useQueryParam } from '../../router'
import { appHref } from '../../lib/correctionUi'
import { scrollElementIntoView } from '../../lib/scroll'
import type { ReviewWriteGuard, ReviewWriteIssue } from '../../lib/reviewWriteGuard'
import { monthStepHref, parseView, STEP_PARAM, type MonthView } from '../../lib/monthNavigation'

export interface MonthNavigationIntent { count: number; view: MonthView }

export function useMonthNavigation(month: string, workflow: MonthWorkflow | null) {
  const stepParam = useQueryParam(STEP_PARAM), sourceId = useQueryParam('source_id')
  const returnStep = useQueryParam('return_step')
  const [landing, setLanding] = useState<MonthView | null>(null)
  const [visited, setVisited] = useState<Set<MonthView>>(() => new Set())
  const [navToken, setNavToken] = useState(0), [reviewIssue, setReviewIssue] = useState<ReviewWriteIssue | null>(null)
  const [leave, setLeave] = useState<{ proceed: () => void; issue: ReviewWriteIssue } | null>(null)
  const review = useRef<ReviewWriteGuard | null>(null), route = useRef(location.href), navCount = useRef(0)
  const facts = useRef<ReviewWriteGuard | null>(null)
  const focusLocal = useRef<2 | 3 | null>(null), focusHash = useRef<string | null>(null)
  route.current = location.href
  const view = parseView(stepParam) ?? landing ?? workflow?.recommended_step ?? 1
  const currentView = useRef(view); currentView.current = view
  useEffect(() => {
    setLanding(null); setVisited(new Set()); setReviewIssue(null); setLeave(null)
    review.current = null; facts.current = null
  }, [month])
  useEffect(() => { if (workflow) setLanding(old => old ?? workflow.recommended_step) }, [workflow])
  useEffect(() => { if (workflow) setVisited(old => old.has(view) ? old : new Set(old).add(view)) }, [view, workflow])
  useEffect(() => {
    let last = location.href
    const moved = () => { if (location.href !== last) { last = location.href; navCount.current++ } }
    window.addEventListener('popstate', moved); return () => window.removeEventListener('popstate', moved)
  }, [])
  const go = (href: string) => {
    const url = new URL(appHref(href) ?? monthStepHref(month, 1), location.origin)
    if (url.pathname === `${BASE}/month/${month}`) {
      const old = new URL(route.current)
      for (const key of ['correction', 'operation', 'group', 'issues'])
        if (!url.searchParams.has(key) && old.searchParams.has(key)) url.searchParams.set(key, old.searchParams.get(key)!)
      if (parseView(url.searchParams.get(STEP_PARAM)) === 1) {
        const origin = currentView.current === 1 ? parseView(old.searchParams.get('return_step')) : currentView.current
        if (origin === 2 || origin === 3) url.searchParams.set('return_step', String(origin))
      }
    }
    const target = url.pathname + url.search + url.hash
    navCount.current++; setNavToken(n => n + 1); focusHash.current = url.hash.slice(1) || null; navigate(target)
  }
  useEffect(() => {
    const check = () => {
      const guard = view === 3 ? facts.current : review.current
      if (focusLocal.current === view && guard) { focusLocal.current = null; guard.focus() }
      const hash = focusHash.current || location.hash.slice(1), target = hash && document.getElementById(hash)
      if (hash === 'month-review-issues' && target && target.querySelector('[data-review-requested]')) {
        focusHash.current = null
        return true
      }
      if (target && !target.closest('[hidden]')) { focusHash.current = null; scrollElementIntoView(target); target.setAttribute('tabindex', '-1'); target.focus({ preventScroll: true }); return true }
      return !hash
    }
    if (check()) return
    const observer = new MutationObserver(() => { if (check()) observer.disconnect() })
    observer.observe(document.body, { subtree: true, childList: true }); return () => observer.disconnect()
  }, [view, navToken, reviewIssue])
  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ to?: string; proceed: () => void }>).detail
      if (detail.to) {
        const url = new URL(detail.to, location.origin), old = new URL(route.current)
        if (url.pathname === `${BASE}/month/${month}` && ['correction', 'operation', 'group'].every(key => url.searchParams.get(key) === old.searchParams.get(key))) return
      }
      const issue = review.current?.read() ?? facts.current?.read()
      if (!issue) return
      event.preventDefault()
      setLeave({ proceed: detail.proceed, issue })
    }
    const beforeUnload = (event: BeforeUnloadEvent) => {
      const issues = [review.current?.read(), facts.current?.read()]
      if (!issues.some(issue => issue && issue.kind !== 'loading')) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('ledger:leave', handler)
    window.addEventListener('beforeunload', beforeUnload)
    return () => {
      window.removeEventListener('ledger:leave', handler)
      window.removeEventListener('beforeunload', beforeUnload)
    }
  }, [month])
  const registerReview = useCallback((guard: ReviewWriteGuard | null) => { review.current = guard }, [])
  const registerFacts = useCallback((guard: ReviewWriteGuard | null) => { facts.current = guard }, [])
  const publishReview = useCallback((issue: ReviewWriteIssue | null) => { setReviewIssue(issue) }, [])
  const locateReview = (issue = reviewIssue) => {
    const step = issue?.target === 'month-review-issues' ? 3 : 2
    focusLocal.current = step
    go(monthStepHref(month, step))
  }
  const reviewIssueNow = () => review.current?.read() ?? facts.current?.read() ?? null
  const showReviewIssue = (issue: ReviewWriteIssue) => { setReviewIssue(issue); locateReview(issue) }
  const captureIntent = (): MonthNavigationIntent => ({ count: navCount.current, view: currentView.current })
  const advanceIfUnmoved = (guide: MonthWorkflow | null, intent: MonthNavigationIntent) => {
    if (navCount.current !== intent.count || currentView.current !== intent.view) return
    const next = guide?.steps.find(s => s.step === guide.recommended_step)
    if (next?.viewable && next.step !== currentView.current) go(next.href)
  }
  const discardAndLeave = () => {
    if (review.current?.read()?.kind === 'saving' || facts.current?.read()?.kind === 'saving') return
    review.current?.discard()
    facts.current?.discard()
    setLeave(null)
    leave?.proceed()
  }
  const returnView = parseView(returnStep)
  const backTo = view === 1 && returnView && returnView !== 1 && workflow?.steps.some(step => step.step === returnView && step.viewable)
    ? returnView : null
  return { view, visited, navToken, sourceId, reviewIssue, backTo, leaving: Boolean(leave),
    leaveIssue: leave?.issue ?? null, go, locateReview,
    registerReview, registerFacts, publishReview, reviewIssueNow, showReviewIssue, captureIntent, advanceIfUnmoved,
    cancelLeave: () => setLeave(null), discardAndLeave }
}
