import { useCallback, useEffect, useRef, useState } from 'react'
import { monthApi } from '../../api/months'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { useReadRefresh } from '../../api/useRead'
import type { MonthDetail, MonthWorkflow } from '../../api/types'
import type { SourceDirectory } from '../../api/sourceTypes'

export const monthWorkflow = (data: MonthDetail | null): MonthWorkflow | null =>
  data?.workflow?.version === 1 ? data.workflow : null
export const postingRecovery = (workflow: MonthWorkflow | null) =>
  workflow?.blockers.find(item => item.id === 'root_write' && item.code === 'apply_recovery_required')
export const monthlyRun = (run: { stage: string }) => !run.stage.startsWith('correction_')



export function useMonthData(month: string) {
  const [status, setStatus] = useState<MonthDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true), [failed, setFailed] = useState(false)
  const [directory, setDirectory] = useState<SourceDirectory | null>(null)
  const [directoryError, setDirectoryError] = useState<string | null>(null)
  const monthNow = useRef(month), statusSeq = useRef(0), sourceSeq = useRef(0)
  const locked = useRef(true), completed = useRef(new Set<string>())
  monthNow.current = month
  useEffect(() => () => { locked.current = true; statusSeq.current++; sourceSeq.current++ }, [])
  useEffect(() => { setStatus(null); setDirectory(null); completed.current.clear(); locked.current = true }, [month])
  const reload = useCallback(async () => {
    const seq = ++statusSeq.current, context = readContext()
    const current = () => monthNow.current === month && seq === statusSeq.current && context === readContext()
    locked.current = true; setLoading(true); setFailed(false)
    try {
      let data = await monthApi.month(month)
      if (!current()) return null
      if (data.active_run && completed.current.has(data.active_run.run_id)) data = { ...data, active_run: null }
      setStatus(data); setError(null); locked.current = false
      return data
    } catch (failure) {
      if (current()) { setFailed(true); setError(publicErrorMessage(failure, '暂时无法读取月份状态，请重试。')) }
      return null
    } finally { if (current()) setLoading(false) }
  }, [month])
  const readSources = useCallback(async () => {
    const seq = ++sourceSeq.current, context = readContext()
    const current = () => monthNow.current === month && seq === sourceSeq.current && context === readContext()
    setDirectoryError(null)
    try { const data = await monthApi.sources(month); if (current()) { setDirectory(data); return data } }
    catch (failure) { if (current()) setDirectoryError(failure instanceof ApiError ? failure.detail : '来源目录读取失败，请重试。') }
    return null
  }, [month])
  useEffect(() => { void reload() }, [reload])
  useReadRefresh(() => reload())
  const acknowledgeRun = useCallback((id: string) => { completed.current.add(id) }, [])
  const canStart = () => monthNow.current === month && !locked.current
  return { status, workflow: monthWorkflow(status), error, loading, failed, directory, directoryError,
    reload, readSources, acknowledgeRun, canStart, clearError: () => setError(null) }
}
