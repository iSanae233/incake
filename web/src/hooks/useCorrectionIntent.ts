import { useCallback, useRef } from 'react'
import { corrections, correctionSaveInput } from '../api/corrections'
import { ApiError } from '../api/errors'
import { readContext } from '../api/readCache'
import { emptyReason, type CorrectionOperation } from '../api/correctionTypes'

 
export function useCorrectionIntent() {
  const keys = useRef(new Map<string, string>())
  return useCallback(async (operation: CorrectionOperation) => {
    const context = readContext(), value = correctionSaveInput({ reason: emptyReason(), operations: [operation] }), intent = JSON.stringify([context, value])
    if (!keys.current.has(intent)) keys.current.set(intent, crypto.randomUUID())
    const result = await corrections.create(value, keys.current.get(intent)!)
    if (context !== readContext()) throw new ApiError(409, '账本已切换，请重新进入更正记录。')
    return result.correction
  }, [])
}
export function correctionRequired(error: unknown) {
  return error instanceof ApiError && error.status === 409 && (error.body as { code?: string } | null)?.code === 'correction_required'
}
