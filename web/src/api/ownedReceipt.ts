import { fields, token } from './contracts/decode'
import { decodeReadObservation, decodeWriteReceipt, targetReadbackSatisfied,
  type ReadObservation, type ReceiptExpectation, type WriteReceipt } from './contracts/writeReceipt'
import { ApiError } from './errors'
import { invalidateReadPaths } from './readCache'

const WRITE_SCHEMA = 'ledger.write.v1'
const OBSERVATION_SCHEMA = 'ledger.read-observation.v1'
export const ANNOTATE = 'voucher.annotation.save'
export const EXECUTE = 'correction.execute'

export type ReceiptScope = Pick<ReceiptExpectation, 'ledger' | 'target'>
export interface NamedRead {
  receipt_scope: unknown
  receipt: unknown
  observation: unknown
}

export function unverifiedReceipt() {
  return new ApiError(0, '处理结果尚未核实，请重新读取。')
}

export function checkedScope(value: unknown, kind: string, id?: string): ReceiptScope {
  if (!fields(value, ['ledger', 'target']) || !token(value.ledger) ||
      !fields(value.target, ['kind', 'id']) || value.target.kind !== kind ||
      !token(value.target.id) || id !== undefined && value.target.id !== id) throw unverifiedReceipt()
  return { ledger: value.ledger, target: { kind, id: value.target.id } }
}

export function writePath(path: string, binding?: ReceiptScope) {
  return path + '?' + new URLSearchParams({ receipt_schema: WRITE_SCHEMA,
    ...(binding ? { receipt_ledger: binding.ledger } : {}) })
}

export function observationPath(path: string, intent?: string) {
  return path + (path.includes('?') ? '&' : '?') +
    new URLSearchParams({ observation_schema: OBSERVATION_SCHEMA, ...(intent ? { intent_id: intent } : {}) })
}

export function checkedReceipt(value: unknown, binding: ReceiptScope, command: string, intent: string,
  execution: string | null): WriteReceipt {
  const decoded = decodeWriteReceipt(value, { ...binding, intent_id: intent, command, execution_id: execution })
  if (!decoded.ok) throw unverifiedReceipt()
  return decoded.value
}

function checkedObservation(value: unknown, binding: ReceiptScope): ReadObservation {
  const decoded = decodeReadObservation(value, binding)
  if (!decoded.ok) throw unverifiedReceipt()
  return decoded.value
}

export function requirePresentReadback(receipt: WriteReceipt, value: unknown, binding: ReceiptScope) {
  const observation = checkedObservation(value, binding)
  if (observation.disposition !== 'present' || !targetReadbackSatisfied(receipt, observation)) throw unverifiedReceipt()
}

export function invalidateVoucherMetadataReads() {
  invalidateReadPaths('/api/vouchers')
  invalidateReadPaths('/api/transactions')
  invalidateReadPaths('/api/daily-view', path =>
    new URL(path, 'http://ledger.local').searchParams.get('include_transactions') === '1')
}
