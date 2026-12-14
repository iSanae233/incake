import { useEffect, useMemo, useRef } from 'react'
import { useRead } from '../api/useRead'
import { readContext, readPath, invalidateReads, invalidateReadPaths, setFinancialReadThrough } from '../api/readCache'
import { decodeCorrectionPreview, PREVIEW_INCOMPLETE, RECEIPT_INCOMPLETE, correctionFinancialChange, matchesCorrectionRead, matchesIssuancePreview, validCommittedCorrectionExecution } from '../api/correctionDecode'
import { corrections, correctionPath } from '../api/corrections'
import type { CorrectionDetail } from '../api/correctionTypes'

const committed = new Set<string>()


export function useCorrectionRead(id: string | null) {
  const key = id ? readPath(correctionPath(id)) : null
  const read = useRead(key, () => corrections.get(id!))
  const context = readContext()
   
   
  const received = read.data
  const decoded = useMemo(() => {
    if (!received) return { data: received, receiptError: id && !read.busy && !read.error ? RECEIPT_INCOMPLETE : null, previewError: null, previewIssues: [] as string[] }
    if (!matchesCorrectionRead(received, id)) return { data: null, receiptError: RECEIPT_INCOMPLETE, previewError: null, previewIssues: [] as string[] }
    if (received.correction.state === 'completed' && !validCommittedCorrectionExecution(received.execution)) {
      return { data: null, receiptError: RECEIPT_INCOMPLETE, previewError: null, previewIssues: [] as string[] }
    }
    if (received.preview === null) return { data: received, receiptError: null, previewError: null, previewIssues: [] as string[] }
    const result = decodeCorrectionPreview(received.preview)
     
    return result.ok && matchesIssuancePreview(received)
      ? { data: received, receiptError: null, previewError: null, previewIssues: [] as string[] }
      : { data: { ...received, preview: null }, receiptError: null, previewError: PREVIEW_INCOMPLETE,
        previewIssues: result.ok ? ['preview.issuance_scope'] : result.issues }
  }, [received, id, read.busy, read.error])
  const { data, receiptError, previewError, previewIssues } = decoded
   
   
  const display = useRef<{key:string|null;context:number;data:CorrectionDetail}|null>(null)
  const receiptCurrent = Boolean(id && data && !read.busy && !read.error && !receiptError)
  if (receiptCurrent && data) display.current = {key,context,data}
  const displayData = data ?? (display.current?.key === key && display.current.context === context ? display.current.data : null)

  const fresh = useRef(read.retry); fresh.current = read.retry
  const busy = useRef(read.busy); busy.current = read.busy
  const running = data?.correction.state === 'previewing' || data?.correction.state === 'executing'
  const financialChanged = correctionFinancialChange(data, id)
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => { if (!document.hidden && !busy.current) fresh.current() }, 900)
     
    const background = window.setInterval(() => { if (document.hidden && !busy.current) fresh.current() }, 1800)
    return () => { clearInterval(timer); clearInterval(background) }
  }, [id, running])
  useEffect(() => {
     
     
    if (context !== readContext() || read.busy || read.error) return
    if (receiptError) { if (id) setFinancialReadThrough(true, 'correction:' + id); return }
    if (!data) return
    if (data?.correction.state === 'executing' || data?.correction.state === 'recovery_required') setFinancialReadThrough(financialChanged !== false, 'correction:' + id)
    if (data && ['draft', 'ready', 'failed', 'cancelled'].includes(data.correction.state)) setFinancialReadThrough(false, 'correction:' + id)
    const execution = data?.execution
    if (data.correction.state !== 'completed' || !validCommittedCorrectionExecution(execution)) return
    setFinancialReadThrough(false, 'correction:' + id)
    const identity = context + ':' + execution.execution_id + ':' + (financialChanged === false ? 'metadata' : 'financial')
    if (committed.has(identity)) return
    committed.add(identity)
    if (committed.size > 100) committed.delete(committed.values().next().value!)
    if (financialChanged === false) { invalidateReadPaths('/api/vouchers'); invalidateReadPaths('/api/corrections') }
    else invalidateReads()
  }, [data, read.busy, read.error, context, financialChanged, id, receiptError])
  return { ...read, data, displayData, receiptCurrent, error: read.error ?? receiptError, previewError, previewIssues }
}
