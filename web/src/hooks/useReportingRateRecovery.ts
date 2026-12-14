import { useEffect, useSyncExternalStore } from 'react'
import { ApiError, publicErrorMessage } from '../api/errors'
import { readContext, subscribeReads } from '../api/readCache'
import { fetchReportingRate, refreshReportingReads, type ReportingCurrencyIssue } from '../api/reportingCurrency'

type Attempt = { kind: 'pending'; owner: string } | { kind: 'complete' } | { kind: 'failed'; message: string }

let currentContext = readContext()
let version = 0
const attempts = new Map<string, Attempt>()
const observedGaps = new Map<string, Set<string>>()
const listeners = new Set<() => void>()
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } }
const observe = () => version
const publish = () => { version++; for (const listener of listeners) listener() }

function key(ledger: string, issue: ReportingCurrencyIssue) {
  const fixing = issue.use.fetch
  return JSON.stringify([ledger, fixing?.date, issue.use.currency, fixing?.quote_currency])
}

function failureMessage(error: unknown, issue: ReportingCurrencyIssue) {
  const fixing = issue.use.fetch!
  if (error instanceof ApiError && (error.body as { code?: string } | null)?.code === 'historical_rate_unavailable') {
    return `暂未取得 ${fixing.date} 的 ${issue.use.currency}/${fixing.quote_currency} 汇率。请稍后再试。`
  }
  return publicErrorMessage(error, '汇率未能补齐，请重试。')
}

function get(ledger: string, issue: ReportingCurrencyIssue) {
  return readContext() === currentContext ? attempts.get(key(ledger, issue)) : undefined
}

function busy(owner: string) {
  return readContext() === currentContext
    && [...attempts.values()].some(attempt => attempt.kind === 'pending' && attempt.owner === owner)
}

function start(ledger: string, issue: ReportingCurrencyIssue, context: number, owner: string, retry: boolean) {
  if (context !== readContext() || busy(owner)) return
  const identity = key(ledger, issue)
  const previous = attempts.get(identity)
  if (previous && (!retry || previous.kind !== 'failed')) return
  attempts.set(identity, { kind: 'pending', owner })
  publish()
  void fetchReportingRate(issue, ledger).then(() => {
    if (context !== readContext()) return
    attempts.set(identity, { kind: 'complete' })
    refreshReportingReads()
    publish()
  }, error => {
    if (context !== readContext()) return
    attempts.set(identity, { kind: 'failed', message: failureMessage(error, issue) })
    publish()
  })
}



export function useReportingRateRecovery({ ledger, issues, enabled, readKey, settled }: {
  ledger: string | undefined; issues: ReportingCurrencyIssue[]; enabled: boolean; readKey: string; settled: boolean
}) {
  const context = useSyncExternalStore(subscribeReads, readContext)
  const revision = useSyncExternalStore(subscribe, observe)
  const eligible = (issue: ReportingCurrencyIssue) => Boolean(ledger && issue.code === 'missing_exchange_rate'
    && issue.use.fetch && !issue.archive && !issue.use.fetch_blocked)
  const owner = JSON.stringify([ledger, readKey])
  const pending = busy(owner)
  useEffect(() => {
    if (context !== readContext()) return
    if (currentContext !== context) {
      currentContext = context
      attempts.clear()
      observedGaps.clear()
    }
     
     
    const known = observedGaps.get(readKey) ?? new Set<string>()
    const seen = new Set(ledger ? issues.filter(eligible).map(issue => key(ledger, issue)) : [])
    let changed = false
    for (const identity of known) {
      const attempt = attempts.get(identity)
      if (settled && !seen.has(identity) && attempt?.kind !== 'pending') {
        if (attempts.delete(identity)) changed = true
        known.delete(identity)
      }
    }
    for (const identity of seen) known.add(identity)
    if (known.size) observedGaps.set(readKey, known)
    else observedGaps.delete(readKey)
    if (changed) publish()
    if (!enabled || !ledger || busy(owner)) return
    const next = issues.find(issue => eligible(issue) && !get(ledger, issue))
    if (next) start(ledger, next, context, owner, false)
  }, [context, enabled, issues, ledger, owner, readKey, revision, settled])

  const state = (issue: ReportingCurrencyIssue) => ledger && eligible(issue) ? get(ledger, issue) : undefined
  const visible = (issue: ReportingCurrencyIssue) => !eligible(issue) || ['failed', 'complete'].includes(state(issue)?.kind ?? '')
  return { visible, state, pending,
    retry: (issue: ReportingCurrencyIssue) => { if (enabled && ledger && eligible(issue)) start(ledger, issue, context, owner, true) } }
}
