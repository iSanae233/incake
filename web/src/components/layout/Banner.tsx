














import type { ComponentProps } from 'react'

export function Banner({ tone = 'warn', children, className = '', role, ...props }: ComponentProps<'div'> & {
  tone?: 'ok' | 'warn' | 'bad' | 'mut'
}) {
  const skin = tone === 'bad' ? 'bg-neg-bg text-neg'
    : tone === 'ok' ? 'bg-pos-bg text-pos'
      : tone === 'mut' ? 'bg-bg-neutral text-ink-2'
        : 'bg-warn-bg text-warn'
  return (
    <div {...props} role={role ?? (tone === 'bad' ? 'alert' : undefined)}
         className={`rounded-input px-3.5 py-2.5 text-sm ${skin} ${className}`}>
      {children}
    </div>
  )
}
