import type { ComponentProps } from 'react'
import { TransactionFormContext, useTransactionForm } from './ui/transactionFormContext'
export { useTransactionForm, TRANSACTION_FOCUS } from './ui/transactionFormContext'
import { cn } from '../lib/utils'
import { Button } from './ui/button'

export function TransactionForm({ className, children, ...props }: ComponentProps<'div'>) {
  const nested = useTransactionForm()
  if (nested) return <div className={cn('min-w-0 space-y-3', className)} {...props}>{children}</div>
  return <TransactionFormContext.Provider value>
    <div data-transaction-form className={cn('@container/transaction w-full min-w-0 max-w-xl space-y-3 text-sm leading-notes', className)} {...props}>{children}</div>
  </TransactionFormContext.Provider>
}

 
export function TransactionFormRow({ className, children, ...props }: ComponentProps<'div'>) {
  return <div data-transaction-form-row className={cn('grid min-w-0 grid-cols-1 items-start gap-x-4 gap-y-3 @min-[28rem]/transaction:grid-cols-[10rem_minmax(0,1fr)]', className)} {...props}>{children}</div>
}

 
export function TransactionFormGrid({ className, ...props }: ComponentProps<'div'>) {
  return <div className={cn('grid min-w-0 gap-3 @min-[28rem]/transaction:grid-cols-2', className)} {...props}/>
}

 
export function TransactionFormAction({ className, ...props }: ComponentProps<typeof Button>) {
  return <Button data-transaction-form-action {...props} variant="outline" size="compact" className={cn('px-2 font-normal text-ink-2', className)}/>
}
