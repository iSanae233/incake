import { downloadBlob, postForm, requestJson } from './transport'
import { ApiError } from './errors'
import { invalidateReads } from './readCache'
import type { ManagedProduct } from './accountRegistration'

const base = '/api/entries/manual-csv'
export type ManualTarget = { account_id: string; product: ManagedProduct; name: string; currencies: string[] }
export type Purpose = 'income' | 'expense' | 'refund' | 'transfer' | 'skip'
export type Decision = { row: number; kind: Purpose; category?: string; to_account?: string }
export type ManualLine = {
  row: number; date: string; description: string; amount: string; duplicate: boolean
  comparison?: 'new' | 'same' | 'changed' | 'ambiguous'
  candidates?: Pick<ManualLine,'date'|'amount'|'description'|'row'>[]
  choices: { kind: Purpose; options: { value: string; label: string }[] }[]
}
export type Batch = {
  mode: 'review' | 'post' | 'correction' | 'posted' | 'draft'
  rows: ManualLine[]; batch_id: string; preview_token: string | null
  affected_months: string[]; entry_ids: string[]; correction_id?: string
  previous_batches?: {batch_id:string; count:number; created_at:string}[]
  compare_batch_id?: string | null; missing?: ManualLine['candidates']
  recovery?: {decisions:Decision[];reason:string;completed_rows:number[];remaining_rows:number[]}
}

export const manualTargets = (month: string) =>
  requestJson<{accounts: ManualTarget[]}>(base + '/options?month=' + encodeURIComponent(month))

export async function manualTemplate(lang: 'zh' | 'en') {
  const native = window.pywebview?.api?.save_manual_template
  if (native) {
    const status = await native(lang)
    if (status !== 'unavailable') return status
  }
  const {blob} = await downloadBlob(base + '/template?lang=' + lang, {method: 'GET'})
  if (!blob.size || !blob.type.startsWith('text/csv')) throw new ApiError(502, '未取得标准表，请重试。')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = 'incake-' + lang + '.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  return 'saved'
}

export async function readBatch(action: 'preview' | 'confirm' | 'receipt', input: {
  month: string; target: ManualTarget; currency: string; file: File; decisions: Decision[]
  reason: string; preview?: Batch; compare?: string
}) {
  const data = new FormData()
  data.set('file', input.file)
  data.set('month', input.month)
  data.set('account_id', input.target.account_id)
  data.set('product', input.target.product)
  data.set('currency', input.currency)
  data.set('decisions', JSON.stringify(input.decisions))
  data.set('reason', input.reason)
  if (input.compare !== undefined || input.preview?.compare_batch_id !== undefined)
    data.set('compare_batch_id', input.compare ?? input.preview?.compare_batch_id ?? '')
  if (action !== 'preview') {
    data.set('preview_token', input.preview?.preview_token ?? '')
    data.set(action === 'receipt' ? 'receipt_only' : 'confirmed', 'true')
  }
  const result = await postForm<Batch>(base + (action === 'preview' ? '/preview' : '/confirm'), data, () => {})
  if (!result?.batch_id || !Array.isArray(result.rows) || !Array.isArray(result.affected_months)
    || !['review','post','correction','posted','draft'].includes(result.mode)
    || (input.preview && result.batch_id !== input.preview.batch_id)
    || (result.mode === 'draft' && !result.correction_id)
    || (result.mode === 'posted' && (!Array.isArray(result.entry_ids) || !result.entry_ids.length
      || result.entry_ids.some(id => typeof id !== 'string' || !id)
      || new Set(result.entry_ids).size !== result.entry_ids.length))
    || (action !== 'preview' && (input.preview?.mode === 'correction' ? result.mode !== 'draft'
      : result.mode !== 'posted' || result.entry_ids.length !== input.decisions.filter(d => d.kind !== 'skip').length))
    || (action !== 'preview' && result.mode !== 'posted' && result.mode !== 'draft'))
    throw new ApiError(502, '未取得完整回执，请核实本次补记。')
  if (result.mode === 'draft' || result.mode === 'posted') invalidateReads()
  return result
}
