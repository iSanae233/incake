import { useI18n } from "../i18n"
import {useLayoutEffect,useMemo,useRef,useState} from 'react'
import { CakeWait } from './CakeWait'
import { monthApi } from '../api/months'
import {STAGE_CN} from '../api/labels'
import { readContext } from '../api/readCache'
import { requestJson } from '../api/transport'
import type {TaskStage,RunMeta,RunReceipt} from '../api/types'
import {Banner} from './layout/Banner'
import {Section,SectionBody,SectionHead} from './layout/Section'
import {Badge} from './ui/badge'
import {Button} from './ui/button'

export function RunLog({
  stage, meta, checking, historyLoading, cancellable, cancelling, onCancel, onClose, recovery,
}: {
  stage: TaskStage
  meta: Pick<RunReceipt, 'running' | 'exit_code' | 'cancelled' | 'extract_outcome'> | null
  checking: boolean
  historyLoading: boolean
  cancellable: boolean
  cancelling: boolean
  onCancel: () => void
  onClose: () => void
  recovery?: { retry: () => void; retrying: boolean; writeLocked: boolean }
}) {
  const { t: uiText } = useI18n()
  const ended = Boolean(meta && !meta.running)
  const done = ended && !checking && !historyLoading && !recovery
  const failed = Boolean(done && meta && !meta.cancelled && meta.exit_code !== 0)
  const name = uiText(STAGE_CN[stage], {
    extract: 'Import', apply: 'Posting', close: 'Close', book: 'Posting and reporting', all: 'Reposting',
    correction_preview: 'Impact preview', correction_execute: 'Ledger and report update', correction_recover: 'Correction recovery',
  }[stage])
  if (!recovery && !done) return (
    <div id="mo-runlog" className="flex flex-wrap items-center gap-x-5 gap-y-2">
      <CakeWait label={stage === 'correction_preview' && !checking && !historyLoading ? uiText('正在预览', 'Previewing changes') : undefined} />
      {!checking && !historyLoading && (cancellable || cancelling) && (
        <Button size="sm" variant="outline" disabled={cancelling} onClick={onCancel}>
          {cancelling ? uiText('正在取消…', 'Canceling…') : uiText('取消任务', 'Cancel task')}
        </Button>
      )}
    </div>
  )

  return (
    <Section id="mo-runlog">
      <SectionHead title={done ? uiText(`${name}任务`, `${name} task`) : uiText(`${name}详情`, `${name} details`)} />
      <SectionBody>
        <div className={done ? 'mt-3.5 flex flex-wrap items-center gap-3' : undefined}>
          <div role="status" aria-atomic="true">
            {recovery && <Banner>{recovery.retrying
              ? recovery.writeLocked
                ? uiText('正在重新读取任务状态，暂不能继续修改。', 'Checking task status again. Changes are still paused.')
                : uiText('正在重新读取这次任务的结果…', 'Checking this task’s result again…')
              : recovery.writeLocked
                ? uiText('尚未核实任务是否结束，暂不能继续修改。', 'It is not yet clear whether the task has ended. Changes are paused until its status is confirmed.')
                : uiText('尚未核实这次任务的结果。', 'This task’s result has not been verified.')}</Banner>}
            {done && meta && <Badge variant={meta.cancelled ? 'mut' : meta.extract_outcome === 'partial' ? 'warn'
              : meta.exit_code === 0 ? 'ok' : 'bad'}>
              {meta.cancelled ? uiText('已取消', 'Canceled')
                : meta.extract_outcome === 'partial' ? failed ? uiText('已识别部分来源，任务未完成', 'Some sources were processed. The task is incomplete.') : uiText('部分成功', 'Partially completed')
                  : stage === 'extract' && meta.extract_outcome === 'complete' && !failed ? uiText('所选来源已识别', 'Selected sources processed')
                    : meta.exit_code === 0 ? uiText('完成', 'Done') : uiText('任务未完成', 'Task incomplete')}
            </Badge>}
          </div>
          {done && <Button size="sm" variant="secondary" onClick={onClose}>{uiText('关闭', 'Close')}</Button>}
        </div>
        {recovery && <Button className="mt-3.5" size="sm" variant="outline" loading={recovery.retrying} onClick={recovery.retry}>
          {uiText('重新读取任务状态', 'Reload task status')}
        </Button>}
      </SectionBody>
    </Section>
  )
}

export function terminalRun(value: RunReceipt | null | undefined, id: string): boolean {
  return value?.run_id === id && value.running === false && typeof value.cancelled === 'boolean' &&
    (value.cancelled || Number.isInteger(value.exit_code))
}

 
export async function readRunHistory(id: string, month: string | undefined, owns: (row: RunMeta) => boolean) {
  const result = await requestJson<{ runs: RunMeta[] }>(month ? `/api/runs?month=${encodeURIComponent(month)}` : '/api/runs', { cache: 'no-store' })
  return Array.isArray(result?.runs)
    ? result.runs.find(row => terminalRun(row, id) && (!month || row.month === month) && owns(row)) ?? null
    : null
}

type RunRead = { meta: RunReceipt | null; phase: 'reading' | 'observed' | 'unverified' | 'retrying'; retried?: boolean }

export function useRunLog(runId: string | null, scope: string, options: {
  onFinish: (receipt: RunReceipt, recovered: RunMeta | null, retried: boolean) => void
  readTerminal: (id: string, current: () => boolean) => Promise<RunMeta | null>
  onRetryUnverified?: () => void
}) {
  const ledger = readContext()
  const owner = useMemo(() => ({}), [runId, scope, ledger])
  const [read, setRead] = useState<(RunRead & { owner: object }) | null>(null)
  const callbacks = useRef(options); callbacks.current = options
  const session = useRef<{ owner: object; retry: () => void; canCancel: () => boolean } | null>(null)

  useLayoutEffect(() => {
    if (!runId) return
    let stopped = false, timer = 0, retried = false
    let state: RunRead = { meta: null, phase: 'reading' }
    const current = () => !stopped && ledger === readContext()
    const publish = (next: RunRead) => { state = next; setRead({ ...next, owner }) }
    const poll = async (retrying = false) => {
      if (!current()) return
      let receipt: RunReceipt | null = null, recovered: RunMeta | null = null
      try {
        const status = await monthApi.runStatus(runId)
        if (status?.run_id === runId && (status.running === true || terminalRun(status, runId))) {
          receipt = status
        }
      } catch {   }
      if (!current()) return
      if (!receipt && retrying) {
        try {
          const row = await callbacks.current.readTerminal(runId, current)
          if (terminalRun(row, runId)) receipt = recovered = row
        } catch {   }
      }
      if (!current()) return
      if (!receipt) {
        publish({ meta: null, phase: 'unverified' })
        if (retrying) callbacks.current.onRetryUnverified?.()
        return
      }
      publish({ meta: receipt, phase: 'observed', retried })
      if (receipt.running) timer = window.setTimeout(() => { void poll() }, 700)
      else callbacks.current.onFinish(receipt, recovered, retried)
    }
    session.current = { owner, retry: () => {
      if (!current() || state.phase !== 'unverified') return
      retried = true
      publish({ meta: null, phase: 'retrying' })
      void poll(true)
    }, canCancel: () => current() && (state.phase === 'reading' || (state.phase === 'observed' && state.meta?.running === true)) }
    void poll()
    return () => { stopped = true; window.clearTimeout(timer); session.current = null }
  }, [owner, runId, ledger])

  const active = read?.owner === owner ? read : null
  return {
    meta: active?.meta ?? null,
    unverified: active?.phase === 'unverified' || active?.phase === 'retrying',
    retrying: active?.phase === 'retrying',
    retried: active?.retried ?? false,
    retry: () => { if (session.current?.owner === owner) session.current.retry() },
    canCancel: () => session.current?.owner === owner && session.current.canCancel(),
  }
}

