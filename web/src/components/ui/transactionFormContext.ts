import { createContext, useContext } from 'react'

 
 
export const TransactionFormContext = createContext(false)
export const useTransactionForm = () => useContext(TransactionFormContext)
export const TRANSACTION_FOCUS = 'focus-visible:border-ink-2 focus-visible:ring-3 focus-visible:ring-form-focus'

