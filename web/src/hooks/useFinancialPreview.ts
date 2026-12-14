import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { publicErrorMessage } from '../api/errors'
import { readContext, readGeneration, subscribeReads } from '../api/readCache'

type Request<Input> = { key: string; input: Input }
type Scope = { ledger: number; generation: number; key: string; attempt: number }
type Preview<Input, Output> = { scope: Scope; input: Input; value: Output }
type Result<Input, Output> =
  | { scope: Scope; preview: Preview<Input, Output> }
  | { scope: Scope; error: string }

 
export function useFinancialPreview<Input, Output>(
  request: Request<Input> | null,
  load: (input: Input) => Promise<Output>,
) {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  const generation = useSyncExternalStore(subscribeReads, readGeneration)
  const key = request?.key ?? null
  const [attempt, setAttempt] = useState(0)
   
  const scope = useMemo(() => key === null ? null : { ledger, generation, key, attempt }, [ledger, generation, key, attempt])
  const [result, setResult] = useState<Result<Input, Output> | null>(null)

  useEffect(() => {
    if (!scope || !request) return
     
    let active = true
    const stillCurrent = () => active && readContext() === scope.ledger && readGeneration() === scope.generation
    const timer = window.setTimeout(() => {
      if (!stillCurrent()) return
      load(request.input).then(value => {
        if (stillCurrent()) setResult({ scope, preview: { scope, input: request.input, value } })
      }).catch(error => {
        if (stillCurrent()) setResult({ scope, error: publicErrorMessage(error, '暂时无法试算，请重试。') })
      })
    }, 300)
    return () => { active = false; window.clearTimeout(timer) }
     
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope])

  const matching = result?.scope === scope ? result : null
  const ready = matching && 'preview' in matching ? matching.preview : null
  const error = matching && 'error' in matching ? matching.error : null
  const canSubmit = () => Boolean(ready && readContext() === ledger && readGeneration() === generation)
  return {
    ready, error, pending: Boolean(scope && !matching), canSubmit,
    retry: () => setAttempt(attempt => attempt + 1),
  }
}
