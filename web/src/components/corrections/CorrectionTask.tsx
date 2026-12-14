import { useI18n } from '../../i18n'
import { useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { monthApi } from '../../api/months'
import { ApiError } from '../../api/errors'
import { correctionPath, corrections } from '../../api/corrections'
import { expireRead, readContext, subscribeReads } from '../../api/readCache'
import type { CorrectionDetail } from '../../api/correctionTypes'
import type { RunMeta } from '../../api/types'
import { readRunHistory, RunLog, useRunLog } from '../RunLog'
import { CakeWait } from '../CakeWait'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'

type Props = { detail: CorrectionDetail; startedRun?: RunMeta | null; reload: () => void }

export function CorrectionTask({ detail, startedRun, reload }: Props) {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  const { id, state } = detail.correction
  const scope = `${ledger}:${id}`
   
  const launch = useRef({ scope, startedRun })
  if (launch.current.startedRun !== startedRun) launch.current = { scope, startedRun }
  const previewing = state === 'previewing'
  return <CorrectionTaskRead key={`${scope}:${previewing}`} detail={detail} reload={reload}
    startedRun={launch.current.scope === scope ? startedRun : null} />
}

function CorrectionTaskRead({ detail, startedRun, reload }: Props) {
  const { id: correctionId, state } = detail.correction
  const previewing = state === 'previewing'
  const launch = startedRun && (!startedRun.correction_id || startedRun.correction_id === correctionId) &&
    (previewing ? startedRun.stage === 'correction_preview' : startedRun.stage === 'correction_execute' || startedRun.stage === 'correction_recover')
    ? startedRun : null
  const [previewRun, setPreviewRun] = useState<string | null>(null)
  const [discovery, setDiscovery] = useState<'reading' | 'unverified' | 'retrying'>('reading')
  const discover = useRef<(() => void) | null>(null)
  const reloadLatest = useRef(reload); reloadLatest.current = reload
  const id = previewing ? launch?.run_id ?? previewRun : detail.execution?.run_id ?? launch?.run_id ?? null
  const ledger = readContext()

  useLayoutEffect(() => {
    if (!previewing || id) return
    let stopped = false, reading = false
    const current = () => !stopped && ledger === readContext()
    const read = async (retrying: boolean) => {
      if (!current() || reading) return
      reading = true
      if (retrying) {
        setDiscovery('retrying')
        expireRead(correctionPath(correctionId) + '/preview')
      }
      try {
        const value = await corrections.previewStatus(correctionId)
        if (!current()) return
        if (value?.run_id) { setPreviewRun(value.run_id); return }
      } catch {   }
      finally { reading = false }
      if (current()) { setDiscovery('unverified'); if (retrying) reloadLatest.current() }
    }
    discover.current = () => { void read(true) }
    void read(false)
    return () => { stopped = true; discover.current = null }
  }, [previewing, id, ledger, correctionId])

  if (!id) return previewing && discovery !== 'reading'
    ? <RunLog stage="correction_preview" meta={null} checking={false} historyLoading={false}
        cancellable={false} cancelling={false} onCancel={() => {}} onClose={() => {}}
        recovery={{ retry: () => discover.current?.(), retrying: discovery === 'retrying', writeLocked: true }} />
    : previewing || state === 'executing' ? <CakeWait /> : null
  return <CorrectionRun key={id} id={id} detail={detail} startedRun={launch?.run_id === id ? launch : null} reload={reload} />
}

function CorrectionRun({ id, detail, startedRun, reload }: Props & { id: string }) {
  const { t: uiText } = useI18n()
  const { id: correctionId, state, months } = detail.correction
  const previewing = state === 'previewing'
  const [error, setError] = useState(''), [cancelling, setCancelling] = useState(false)
  const [recovered, setRecovered] = useState<RunMeta | null>(null)
  const [show, setShow] = useState(true)
  const active = useRef(false), cancelPending = useRef(false), ledger = readContext()
  useLayoutEffect(() => { active.current = true; return () => { active.current = false } }, [])
  const log = useRunLog(id, correctionId, {
    onFinish: (_receipt, row) => { setRecovered(row); reload() },
    readTerminal: runId => readRunHistory(runId, startedRun?.month ?? [...months].sort()[0], row =>
      (previewing ? row.stage === 'correction_preview' : row.stage === 'correction_execute' || row.stage === 'correction_recover') &&
      (!row.correction_id || row.correction_id === correctionId)),
    onRetryUnverified: reload,
  })
  const cancellable = previewing && detail.allowed_actions.includes('cancel')
  const cancel = async () => {
    const current = () => active.current && ledger === readContext()
    if (!cancellable || !log.canCancel() || cancelPending.current || !current()) return
    cancelPending.current = true; setCancelling(true); setError('')
    try { await monthApi.cancelRun(id, 'correction_preview'); if (current()) reload() }
    catch (e) {
      if (current()) setError(e instanceof ApiError ? e.detail : uiText('未能取消任务。', 'Could not cancel the task.'))
    } finally { if (current()) { cancelPending.current = false; setCancelling(false) } }
  }
  if (!show) return <Button variant="outline" size="sm" onClick={() => setShow(true)}>{uiText('查看任务结果', 'View task results')}</Button>
  const writeLocked = previewing || state === 'executing'
  return <div>{error && !log.unverified && <Banner tone="warn">{error}</Banner>}
    <RunLog stage={recovered?.stage ?? startedRun?.stage ?? (previewing ? 'correction_preview' : 'correction_execute')}
      meta={log.meta} historyLoading={false}
      checking={log.meta?.running === false && writeLocked}
      recovery={log.unverified ? { retry: log.retry, retrying: log.retrying, writeLocked } : undefined}
      cancellable={cancellable} cancelling={cancelling} onCancel={() => { void cancel() }} onClose={() => setShow(false)} />
  </div>
}
