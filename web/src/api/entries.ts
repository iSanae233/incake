import type { CreateEntryInput, EntryWriteResult, UpdateEntryInput, UndoEntryInput } from './types'
import { boundWorkspace, requestJson, requireReadContext, writeJson } from './transport'
import { ApiError } from './errors'
import { readContext, savedView, saveView } from './readCache'
import type { DoubleEntryInput, DoubleEntryPreview, DoubleEntryTarget } from './doubleEntry'

type EntryInput = CreateEntryInput | DoubleEntryInput

export function entryAttempt(payload: EntryInput) {
  return { payload: structuredClone(payload), key: crypto.randomUUID(), ledger: readContext() }
}
export type EntryAttempt = ReturnType<typeof entryAttempt>
const pendingKey = () => 'incake.entry.pending.' + boundWorkspace()

 
 
export function rememberAttempt(attempt: EntryAttempt | null) {
  saveView(pendingKey(), attempt)
  if (!boundWorkspace()) return
  try {
    if (attempt) sessionStorage.setItem(pendingKey(), JSON.stringify(attempt))
    else sessionStorage.removeItem(pendingKey())
  } catch {   }
}

export function pendingAttempt(): EntryAttempt | null {
  const cached = savedView<EntryAttempt | null>(pendingKey(), null)
  if (cached) return cached
  if (!boundWorkspace()) return null
  try {
    const value = JSON.parse(sessionStorage.getItem(pendingKey()) || 'null')
    if (typeof value?.key === 'string' && typeof value.payload?.date === 'string'
        && typeof value.payload?.amount === 'string' && typeof value.payload?.kind === 'string')
      return { key: value.key, payload: value.payload, ledger: readContext() }
  } catch {   }
  return null
}
export class EntryUnconfirmed extends ApiError {
  constructor() { super(0, '记账结果尚未确认，请核对回执后重试原提交。') }
}

function errorCode(error: ApiError) {
  return (error.body as { code?: string } | null)?.code
}

function checkedReceipt(value: EntryWriteResult, attempt: EntryAttempt) {
  requireReadContext(attempt.ledger)
  if (typeof value?.id !== 'string' || !value.id || value.source !== 'manual'
      || value.month !== attempt.payload.date.slice(0, 7)
      || (value.voucher_ref && value.voucher_ref.entry_id !== value.id)) throw new EntryUnconfirmed()
  return value
}



export async function submitEntry(attempt: EntryAttempt, retry: boolean): Promise<EntryWriteResult> {
  const { payload, ledger, key } = attempt
  const lookup = async () => {
    requireReadContext(ledger)
    try {
      const result = await writeJson<EntryWriteResult>('/api/entries', {
        method: 'POST', signal: AbortSignal.timeout?.(15000),
        body: JSON.stringify({ receipt_only: true, idempotency_key: key, entry: payload,
           
          prepaid: payload.kind === 'expense' ? payload.prepaid : undefined }),
      }, 'all')
      return checkedReceipt(result, attempt)
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        const code = errorCode(error)
        if (code === 'entry_receipt_missing') return null
        if (code === 'entry_receipt_stale' || code === 'conflict') throw error
      }
      throw new EntryUnconfirmed()
    }
  }
  if (retry) {
    const existing = await lookup()
    if (existing) return existing
  }
  requireReadContext(ledger)
  try {
    return checkedReceipt(await entriesApi.createEntry(payload, key), attempt)
  } catch (error) {
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
      const code = errorCode(error)
      if (error.status !== 408 && error.status !== 429 && code !== 'ledger_busy'
          && code !== 'entry_receipt_missing' && code !== 'manual_voucher_recovery_required') throw error
    }
    const existing = await lookup()
    if (existing) return existing
    throw new EntryUnconfirmed()
  }
}

export const entriesApi = {

  





  

  createEntry: (payload: EntryInput, key?: string) =>
    writeJson<EntryWriteResult>('/api/entries', {
      method: 'POST', signal: key === undefined ? undefined : AbortSignal.timeout?.(30000),
      body: JSON.stringify(key === undefined ? payload : { ...payload, idempotency_key: key }),
    }, 'all'),

  

  updateEntry: (entryId: string, payload: UpdateEntryInput | (DoubleEntryInput & { version: string })) =>
    writeJson<EntryWriteResult>(`/api/entries/${encodeURIComponent(entryId)}`,
      { method: 'PATCH', body: JSON.stringify(payload) }, 'all'),

  previewDoubleEntry: (payload: DoubleEntryInput, target?: DoubleEntryTarget) =>
    requestJson<DoubleEntryPreview>('/api/entries/preview', {
      method: 'POST', body: JSON.stringify({ ...payload, ...target }),
    }),

  





  undoEntryOverride: (entryId: string, version: string) =>
    writeJson<EntryWriteResult>(`/api/entries/${encodeURIComponent(entryId)}`,
      { method: 'PATCH',
        body: JSON.stringify({ version, undo: true } satisfies UndoEntryInput) }, 'all'),

  

  deleteEntry: (entryId: string, version: string) =>
    writeJson<EntryWriteResult>(
      `/api/entries/${encodeURIComponent(entryId)}?version=${encodeURIComponent(version)}`,
      { method: 'DELETE' }, 'all'),
}
