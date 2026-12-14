
























import { Children, cloneElement, isValidElement, useId, type ReactNode } from 'react'
import { useTransactionForm } from './ui/transactionFormContext'

import { formErrorAttrs } from '../lib/form'

export function fieldInvalidProps(value: boolean | undefined) { return { 'aria-invalid': value } }

export function Field({ label, hint, error, children, labelHidden = false, action }: {
  label: string
  hint?: string
   
  error?: string
  children: ReactNode
  labelHidden?: boolean
  action?: ReactNode
}) {
  const transaction = useTransactionForm()
  const controlId = useId()
  const hasAction = action !== undefined
  const invalid = !!error
  const child = Children.map(children, control => isValidElement<Record<string, unknown>>(control)
    ? cloneElement(control, { ...fieldInvalidProps(invalid || undefined), ...(hasAction ? { id: controlId } : {}) })
    : control)

  const Container = hasAction ? 'div' : 'label'
  return (
    <Container className={transaction ? "flex min-w-0 flex-col gap-1" : "flex min-w-0 flex-col gap-1.5"}>
      {hasAction ? <label htmlFor={controlId} className="flex min-h-5 items-center text-min text-ink-3">{label}</label> : <span className={labelHidden ? 'sr-only' : transaction ? 'flex min-h-5 items-center text-min text-ink-3' : 'text-min text-ink-3'}>{label}</span>}
      {hasAction ? <div className="flex min-w-0 items-start gap-2"><div className="min-w-0 flex-1">{child}</div>{action}</div> : child}
      {hint && !error && <span className="text-min text-ink-3">{hint}</span>}
      {error && (
        <span {...formErrorAttrs}
              className="animate-in fade-in-0 duration-quick text-min text-neg">
          {error}
        </span>
      )}
    </Container>
  )
}
