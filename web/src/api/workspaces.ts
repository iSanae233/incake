import type { DemoProvisionResult, LedgerDeleted, LedgerList, LedgerRow, WorkspaceList } from './types'
import { requestJson, writeJson } from './transport'

export type LedgerManagementList = Omit<LedgerList, 'ledgers'> & {
  ledgers: (LedgerList['ledgers'][number] & { policy_source_available?: boolean })[]
}

export const workspaceApi = {

  workspaces: () => requestJson<WorkspaceList>('/api/workspaces'),

  setWorkspace: (id: string, invalidation: 'ledger' | 'none' = 'ledger') =>
    writeJson<{ current: string }>('/api/workspace',
      { method: 'POST', body: JSON.stringify({ id }) }, invalidation),

  ledgers: () => requestJson<LedgerManagementList>('/api/ledgers'),

  createLedger: (name: string, policySourceId?: string) =>
    writeJson<LedgerRow>('/api/ledgers',
      { method: 'POST', body: JSON.stringify({ name, policy_source_id: policySourceId }) }, 'all'),

  renameLedger: (id: string, name: string) =>
    writeJson<LedgerRow>(`/api/ledgers/${encodeURIComponent(id)}`,
      { method: 'PATCH', body: JSON.stringify({ name }) }, 'all'),

   
  deleteLedger: (id: string, deleteDir: boolean) =>
    writeJson<LedgerDeleted>(
      `/api/ledgers/${encodeURIComponent(id)}?delete_dir=${deleteDir ? '1' : '0'}`,
      { method: 'DELETE' }, 'ledger'),

  demoProvision: (payload: unknown) =>
    writeJson<DemoProvisionResult>('/api/demo/provision',
      { method: 'POST', body: JSON.stringify(payload) }, 'all'),
}
