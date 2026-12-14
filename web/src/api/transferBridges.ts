import type { QueuePatched } from './types'
import { requestJson, writeJson } from './transport'

export interface BridgeAccount { account_id: string; account: string; name: string }
export interface BridgeRecord {
  entry_id: string; date: string; source: string; summary: string; account_name: string;
  account_id: string; account: string; amount: string; currency: string
}
interface BridgeCandidate extends BridgeRecord { bridge_accounts: BridgeAccount[] }
export interface BridgeOptions { rev: string; entry: BridgeRecord; candidates: BridgeCandidate[] }
export interface BridgeInput { rev: string; entry_id: string; other_entry_id: string; account_id: string; account: string }
export interface BridgePreview {
  input: BridgeInput; rev: string; token: string; bridge: BridgeAccount; currency: string;
  movements: { date: string; from_name: string; to_name: string; amount: string }[];
  net_change: string; opening_balance: string | null; resulting_balance: string | null
}
const path = (month: string) => `/api/queue/${encodeURIComponent(month)}/transfer-bridge`
export const transferBridges = {
  options: (month: string, entryId: string, signal: AbortSignal) => requestJson<BridgeOptions>(
    `${path(month)}?entry_id=${encodeURIComponent(entryId)}`, { signal }),
  preview: (month: string, input: BridgeInput, signal: AbortSignal) => requestJson<BridgePreview>(path(month), {
    method: 'POST', signal, body: JSON.stringify({ action: 'preview', ...input }),
  }),
  registerAccount: (month: string, input: Pick<BridgeInput, 'rev' | 'entry_id' | 'other_entry_id'>
                    & { name: string; intent_id: string }) => writeJson<{ rev: string; account: BridgeAccount }>(
    path(month), { method: 'POST', body: JSON.stringify({ action: 'register_account', ...input }) }, 'all'),
  save: (month: string, { input, token }: BridgePreview, includeClassified: boolean) => writeJson<QueuePatched | {rev: string; replayed: true}>(
    path(month) + (includeClassified ? '?include_classified=1' : ''),
    { method: 'POST', body: JSON.stringify({ action: 'save', ...input, token }) }, 'all'),
}
