export const REPORT_ROWS = {
  total: { row: 'group bg-bg border-t border-line-strong [&>td]:bg-inherit', label: 'font-bold text-ink', weight: 'strong' },
  subtotal: { row: 'group bg-bg border-t border-line [&>td]:bg-inherit', label: 'font-bold text-ink-2', weight: 'medium' },
  detail: { row: 'group bg-bg [&>td]:bg-inherit', label: 'font-normal text-ink', weight: 'normal' },
} as const
