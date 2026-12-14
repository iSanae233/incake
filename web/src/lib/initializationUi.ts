import type { InitAction } from '../api/initializationTypes'
import { BASE } from '../router'

 
export function initializationHref(action: InitAction | null): string {
  if (action?.kind === 'month' && action.month && /^[0-9]{4}-(0[1-9]|1[0-2])$/.test(action.month)) return BASE + '/month/' + action.month
  if (action?.kind === 'resume_setup' || action?.kind === 'recover') return BASE + '/onboarding/accounts'
  if (action?.kind === 'settings') return BASE + '/setup'
  return BASE
}
