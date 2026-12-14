import type { FundingTarget, AccountCloseResult, AccountCreated, AccountGroup, AccountRenameResult, AccountsTree, BalancesResp, CatalogChannel, CreateAccountInput, Vocab, CredStatus, DeletePlan, DeleteResult, ErasePlan, EraseResult, SetupSaved, SetupSaveMode, SetupState } from './types'
import { requestJson, writeJson } from './transport'
import { invalidateReadPaths } from './readCache'
import type { ReadyAccountInitialization } from './initialization'

export type AccountSetupState = Omit<SetupState, 'initialization'> & {
  initialization: SetupState['initialization'] | ReadyAccountInitialization
}

export const accountsApi = {
  saveFunding: (wallet_id: string, targets: FundingTarget[] | null, revision: string) =>
    writeJson<{revision: string}>('/api/setup/wallet-funding', {
      method: 'PUT', body: JSON.stringify({ wallet_id, targets, revision }),
    }, 'all'),

  


  accounts: () => requestJson<{
    groups: AccountGroup[]; vocab: Vocab; can_create_counter_account?: boolean
  }>('/api/accounts'),

  




  createAccount: (payload: CreateAccountInput) => {
    const init = { method: 'POST', body: JSON.stringify(payload) }
    if (payload.side !== 'counter') return writeJson<AccountCreated>('/api/accounts', init, 'all')
    return requestJson<AccountCreated>('/api/accounts', init, () => {
      invalidateReadPaths('/api/accounts')
      invalidateReadPaths('/api/balances')
      invalidateReadPaths('/api/corrections/options')
    })
  },

  








  accountsTree: () => requestJson<AccountsTree>('/api/accounts/tree'),

  












  balances: (month?: string) =>
    requestJson<BalancesResp>('/api/balances'
      + (month ? `?month=${encodeURIComponent(month)}` : '')),

  














  

  accountRename: (accountId: string, name: string) =>
    writeJson<AccountRenameResult>(`/api/accounts/id/${encodeURIComponent(accountId)}`,
      { method: 'PATCH', body: JSON.stringify({ name }) }, 'all'),

  

  accountClose: (accountId: string, date?: string) =>
    writeJson<AccountCloseResult>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/close`,
      { method: 'POST', body: JSON.stringify(date ? { date } : {}) }, 'all'),

  

  accountReopen: (accountId: string) =>
    writeJson<AccountCloseResult>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/reopen`,
      { method: 'POST' }, 'all'),

  

  accountDeletePlan: (accountId: string) =>
    writeJson<DeletePlan>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/delete-plan`,
      { method: 'POST' }, 'all'),

  

  accountDelete: (accountId: string, token: string, date?: string) =>
    writeJson<DeleteResult>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/delete`,
      { method: 'POST', body: JSON.stringify({ token, ...(date ? { date } : {}) }) }, 'all'),

  


  accountErasePlan: (accountId: string) =>
    writeJson<ErasePlan>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/erase-plan`,
      { method: 'POST' }, 'all'),

   
  accountErase: (accountId: string, token: string, date?: string) =>
    writeJson<EraseResult>(
      `/api/accounts/id/${encodeURIComponent(accountId)}/erase`,
      { method: 'POST', body: JSON.stringify({ token, ...(date ? { date } : {}) }) }, 'all'),

  n26Statement: (accountId: string, input: { start_month: string } | { month: string; confirm_iban_digest: string }) =>
    requestJson<unknown>(`/api/accounts/id/${encodeURIComponent(accountId)}/n26-statement`,
      { method: 'POST', body: JSON.stringify(input) }, () => {
        invalidateReadPaths('/api/setup')
        invalidateReadPaths('/api/months')
      }),

  catalog: () => requestJson<{ channels: CatalogChannel[]; demo_max_instances?: number }>('/api/catalog'),

  setup: () => requestJson<SetupState>('/api/setup'),
  accountSetup: () => requestJson<AccountSetupState>('/api/setup?view=accounts'),

  

  putSetup: (assets: unknown[], mode: SetupSaveMode) =>
    writeJson<SetupSaved>('/api/setup', {
      method: 'PUT',
      body: JSON.stringify(mode.createAccounts
        ? { assets, create_accounts: true, opened_on: mode.openedOn }
        : { assets, create_accounts: false }),
    }, 'all'),

  putCredentials: (channel: string, values: Record<string, string>) =>
    writeJson<CredStatus>(`/api/credentials/${channel}`,
      { method: 'PUT', body: JSON.stringify({ values }) }, 'all'),

  

  verifyCredentials: (channel: string) =>
    requestJson<CredStatus>(`/api/credentials/${channel}/verify`, { method: 'POST', body: '{}' }),

  clearCredentials: (channel: string) =>
    writeJson<CredStatus>(`/api/credentials/${channel}`, { method: 'DELETE' }, 'all'),
}
