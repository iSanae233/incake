/** Voucher format YYYYMM-NNNN, for example 200001-0001 (synthetic). */
import type { ReactNode } from 'react'

 
export function VoucherChip({ children, decorated = true }: { children: ReactNode; decorated?: boolean }) {
  return (
    <span
      className={'inline-flex items-center whitespace-nowrap text-tiny font-normal tnum'
        + (decorated ? ' rounded-input bg-bg-neutral px-1 py-0.5 ring-1 ring-inset ring-line' : '')}
    >
      {children}
    </span>
  )
}
