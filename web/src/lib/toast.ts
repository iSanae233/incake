





















import { ApiError } from '../api/errors'
import { toast } from './notifications'

export const TOAST_SHORT = 3000
export const TOAST_LONG = 8000

 
function isUnexpectedFailure(e: unknown): e is ApiError {
  return e instanceof ApiError && (e.status === 0 || e.status >= 500)
}






export function toastUnexpectedFailure(e: unknown, title = '没保存上') {
  if (!isUnexpectedFailure(e)) return
  toast.add({ type: 'error', timeout: TOAST_LONG, title, description: e.detail })
}
