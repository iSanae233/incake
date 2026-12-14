import { createContext, useContext } from 'react'

export const FunctionalCurrency = createContext<string | undefined>(undefined)

export function useFunctionalCurrency() {
  return useContext(FunctionalCurrency) ?? 'CNY'
}
