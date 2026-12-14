import { invalidateReadPaths } from './readCache'
import { requestJson } from './transport'
import type { StatementSourceProvider } from './types'

const path = (id: string) => `/api/accounts/id/${encodeURIComponent(id)}/statement-source`
export const statementSources = {
  attach: (id: string, provider: string, fields: Record<string, string>) => requestJson<{provider: StatementSourceProvider}>(
    path(id), { method: 'POST', body: JSON.stringify({ provider, ...fields }) }, () => {
      invalidateReadPaths('/api/setup')
      invalidateReadPaths('/api/booking')
      invalidateReadPaths('/api/months')
    }),
}
