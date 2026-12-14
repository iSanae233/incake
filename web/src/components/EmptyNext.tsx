 
export const EMPTY_BOX = 'py-8 text-center text-sm text-ink-3'

export function EmptyNext({ fallback, className = EMPTY_BOX }: {
  fallback: string
  className?: string
}) {
  return <div className={className}>{fallback}</div>
}
