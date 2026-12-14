import type { DurableEstimateInput, DurableItem, DurablePreviewOut, DurablesSnapshot, PolicyRecovery } from './types'
import type { CreateSetupAssetInput, SetupAssetCreated } from './types'
import { requestJson, writeJson } from './transport'
import type { PolicyProposal } from './policyTypes'
import { decodePolicyCatalog, decodePolicyPreview, decodePolicyReceipt } from './policyDecode'

export const policyApi = {
  createSetupAsset: (payload: CreateSetupAssetInput) => writeJson<SetupAssetCreated>('/api/setup/assets', { method: 'POST', body: JSON.stringify(payload) }, 'all'),

  policy: (month?: string) => requestJson<unknown>('/api/policy' + (month ? '?' + new URLSearchParams({ month }) : ''))
    .then(value => decodePolicyCatalog(value, month)),

  policyPreview: (amendment: PolicyProposal) =>
    requestJson<unknown>('/api/policy/preview',
      { method: 'POST', body: JSON.stringify(amendment) }).then(value => decodePolicyPreview(value, amendment)),

  putPolicy: (rev: string, amendment: PolicyProposal, confirmRestate = false) =>
    writeJson<unknown>('/api/policy', {
      method: 'PUT', body: JSON.stringify({ rev, amendment, ...(confirmRestate ? { confirm_restate: true } : {}) }),
    }, 'all').then(decodePolicyReceipt),

  policyRecovery: () => requestJson<{ pending: PolicyRecovery | null }>('/api/policy/recovery'),

  finishPolicyRecovery: (token: string) => writeJson<unknown>(
    '/api/policy/recovery', { method: 'POST', body: JSON.stringify({ token }) }, 'all').then(decodePolicyReceipt),

  durables: () => requestJson<DurablesSnapshot>('/api/durables'),

  durablePreview: (id: string, estimate: DurableEstimateInput) =>
    requestJson<DurablePreviewOut>('/api/durables/preview',
      { method: 'POST', body: JSON.stringify({ id, estimate }) }),

  putDurableEstimate: (id: string, rev: string, estimate: DurableEstimateInput) =>
    writeJson<{ rev: string; item: DurableItem }>(
      `/api/durables/${encodeURIComponent(id)}/estimates`,
      { method: 'PUT', body: JSON.stringify({ rev, estimate }) }, 'all'),
}
