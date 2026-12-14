













import type { ReactNode } from 'react'

import { hoverCloseDelay, hoverOpenDelay } from '../../lib/motion'
import { Popover, PopoverContent, PopoverTrigger } from './popover'

export function InfoTip({ children, label = '说明' }: {
  children: ReactNode
  label?: string
}) {
  return (
    <Popover>
      <PopoverTrigger
        openOnHover delay={hoverOpenDelay()} closeDelay={hoverCloseDelay()}
        aria-label={label}
        className="inline-flex items-center rounded-pill p-0.5 text-ink-3 outline-none transition-colors hover:text-forest focus-visible:ring-3 focus-visible:ring-bright">
        <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
          <circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" strokeWidth="1.2" />
          <circle cx="8" cy="4.6" r="0.9" fill="currentColor" />
          <rect x="7.25" y="6.6" width="1.5" height="5" rx="0.75" fill="currentColor" />
        </svg>
      </PopoverTrigger>
      <PopoverContent side="bottom" align="end"
                      className="w-[min(360px,82vw)]">
        {children}
      </PopoverContent>
    </Popover>
  )
}
