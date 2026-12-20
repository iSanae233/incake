import { useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { reconciliation, type ManagedSource } from '../../api/reconciliation'
import { readContext, subscribeReads } from '../../api/readCache'
import { ApiError } from '../../api/errors'
import { useI18n } from '../../i18n'
import { BASE, navigate } from '../../router'
import { StatementFormats } from '../setup/StatementFormats'
import { ManualCsv } from '../ManualCsv'
import { StatementSummaryView } from '../StatementSummaryView'
import { Button } from '../ui/button'

type Props = {
  month: string
  sources: ManagedSource[]
  disabled: boolean
  onChanged: (changed: boolean) => void
  inline?: boolean
}

function MethodRow({ month, row, disabled, inline, onChanged, duplicate, scope }: Omit<Props, 'sources'> & {
  row: ManagedSource; duplicate: boolean; scope: number
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [stale, setStale] = useState(false)
  const writing = useRef(false)
  const mounted = useRef(false)
  useLayoutEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  const current = () => mounted.current && readContext() === scope
  const manual = row.mode === 'manual'
  const units = row.currencies?.join(' ') || row.currency
  const locked = disabled || busy || stale
  const canSwitch = row.can_switch_mode === true && !row.blocking && row.provider && row.revision
    && (!manual || row.available)
  const change = async () => {
    if (!current() || !canSwitch || locked || writing.current) return
    writing.current = true
    setBusy(true)
    setError('')
    try {
      await reconciliation.method(month, row)
    } catch (reason) {
      if (!current()) return
      const conflict = reason instanceof ApiError && reason.status === 409
      setError(conflict
        ? t('账户或原件已变更，请核对。', 'Account or file changed. Check again.')
        : t('请核实本月的核对方式。', 'Check this month’s reconciliation method.'))
      setStale(conflict)
      onChanged(false)
      return
    } finally {
      writing.current = false
      if (current()) setBusy(false)
    }
    if (current()) {
      setStale(true)
      onChanged(true)
    }
  }

  const switchButton = canSwitch && <Button type="button" size="sm" variant="link" className="h-auto whitespace-normal px-0 py-1"
    disabled={locked} loading={busy} onClick={() => void change()}>
    {manual ? t('本月恢复自动导入', 'Resume automatic import this month') : t('本月手动核对', 'Check manually this month')}
  </Button>
  const warning = row.blocking
    ? t(row.issue || '请先恢复原件并核对账户。', 'Verify the account and restore its original statement first.')
    : row.issue && t(row.issue, 'Automatic import is unavailable this month.')
  const problem = error && <p role="alert" className="m-0 min-w-0 wrap-anywhere text-sm text-neg">
    {error}{' '}
    <Button type="button" size="sm" variant="link" disabled={disabled || busy} onClick={() => onChanged(false)}>
      {t('重新读取', 'Reload')}
    </Button>
  </p>
  if (inline) return switchButton || problem ? <div className="ml-10 flex flex-wrap items-center gap-x-3 gap-y-1">
    {switchButton}{problem}
  </div> : null

  if (!manual && !(row.provider && !row.available && !row.blocking) && !switchButton && !warning && !row.statement_summary && !row.original) return null
  return <div className="grid min-w-0 gap-1.5 py-2" role="group" aria-label={row.name + ' ' + units}>
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
      <span className="min-w-0 wrap-anywhere text-body font-bold">{row.name}</span>
      <span className="text-sm text-ink-3">{row.product === 'credit_card' ? t('信用卡', 'Credit card') : t('存款账户', 'Deposit account')}</span>
      <span className="text-sm text-ink-3">{units}</span>
      {manual && !row.blocking && <span className="text-sm text-ink-2">{t('手动核对', 'Manual review')}</span>}
      {duplicate && <Button type="button" size="sm" variant="link" disabled={disabled || busy}
        onClick={() => navigate(BASE + '/setup?account=' + encodeURIComponent(row.account_id))}>
        {t('查看账户', 'View account')}
      </Button>}
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        {row.provider && !row.available && !row.blocking && <StatementFormats mode="account" initial="check"
          accountId={row.account_id} product={row.product} disabled={locked} returnMonth={month}
          label={t('检查更新', 'Check for updates')} onChanged={linked => { if (current()) onChanged(linked) }}/>}
        {switchButton}
        {manual && !row.blocking && <ManualCsv accountId={row.account_id} month={month}
          disabled={locked} onSaved={() => { if (current()) onChanged(true) }}/>}
      </div>
    </div>
    {warning && <p role={row.blocking ? 'alert' : 'status'} className="m-0 wrap-anywhere text-sm text-warn">{warning}</p>}
    {!row.blocking && (row.original || row.statement_summary) && <div className="min-w-0 space-y-1">
      <p className="m-0 text-min text-ink-3">{t('已保留的账单', 'Retained statement')}</p>
      {row.statement_summary && <StatementSummaryView statement={row.statement_summary}/>}
    </div>}
    {problem}
  </div>
}

export function ManagedSources({ month, sources, disabled, onChanged, inline }: Props) {
  const scope = useSyncExternalStore(subscribeReads, readContext)
  return <>{sources.map(row => {
    const duplicate = sources.some(other => other !== row && other.name === row.name
      && other.product === row.product && other.currency === row.currency)
    return <MethodRow key={JSON.stringify([scope, month, row.account_id, row.currency, row.mode, row.revision])}
      scope={scope} month={month} row={row} duplicate={duplicate} disabled={disabled} inline={inline} onChanged={onChanged}/>
  })}</>
}
