import { useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'

const FALLBACK_MS = 400

export function Collapse({ open, children, className, innerClassName, overflow = 'hidden', keepMounted = false }: {
  keepMounted?: boolean
  open: boolean
  children: React.ReactNode

  className?: string

  innerClassName?: string

  overflow?: 'hidden' | 'clip'
}) {
  const ref = useRef<HTMLDivElement>(null)

  const [exiting, setExiting] = useState(false)
  const prevOpen = useRef(open)
  if (prevOpen.current !== open) {
    prevOpen.current = open

    setExiting(!open && !keepMounted)
  }
  const [visited, setVisited] = useState(open)
  if (keepMounted && open && !visited) setVisited(true)
  const mounted = open || exiting || (keepMounted && visited)

  useEffect(() => {
    if (open || keepMounted) return undefined
    const el = ref.current
    if (!el) { setExiting(false); return undefined }
    let done = false
    const finish = () => { if (!done) { done = true; setExiting(false) } }
    const onEnd = (e: TransitionEvent) => {

      if (e.target === el && e.propertyName === 'grid-template-rows') finish()
    }
    el.addEventListener('transitionend', onEnd)
    const timer = window.setTimeout(finish, FALLBACK_MS)
    return () => {
      el.removeEventListener('transitionend', onEnd)
      window.clearTimeout(timer)
    }
  }, [open, keepMounted])

  return (
    <div ref={ref} aria-hidden={!open} inert={!open}
         className={`grid transition-[grid-template-rows] duration-base ease-soft motion-reduce:transition-none ${
           open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'} ${className ?? ''}`}>
      <div className={`min-h-0 ${overflow === 'clip' ? 'overflow-clip' : 'overflow-hidden'} ${innerClassName ?? ''}`}>
        {mounted ? children : null}
      </div>
    </div>
  )
}

export function CollapseChevron({ open, className }: {
  open: boolean
  className?: string
}) {
  return (
    <ChevronRight aria-hidden="true"
                  className={`shrink-0 transition-transform motion-reduce:transition-none ${
                    open ? 'rotate-90' : ''} ${className ?? ''}`} />
  )
}

type DisclosureProps = {
  title: React.ReactNode
  children: React.ReactNode
  meta?: React.ReactNode
  icon?: React.ReactNode
  trailing?: React.ReactNode
  id?: string
  className?: string
  compact?: boolean
  open?: boolean
  defaultOpen?: boolean
  onOpenChange?: (open: boolean) => void
  keepMounted?: boolean
  triggerRef?: React.Ref<HTMLButtonElement>
  triggerProps?: React.ButtonHTMLAttributes<HTMLButtonElement> & Record<`data-${string}`, string>
}

 
export function DisclosureRow({
  title, children, icon, meta, trailing, id, className = '', compact = false,
  open, defaultOpen = false, onOpenChange, keepMounted, triggerRef, triggerProps,
}: DisclosureProps) {
  const generated = useId()
  const panelId = id ?? generated
  const [local, setLocal] = useState(defaultOpen)
  const expanded = open ?? local
  return <div className={`min-w-0 ${className}`}>
    <button {...triggerProps} type="button" ref={triggerRef} aria-controls={panelId} aria-expanded={expanded}
      className={`flex w-full min-w-0 items-center gap-3 rounded-input text-left text-ink transition-colors hover:bg-bg-neutral focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright aria-expanded:text-forest ${compact ? 'min-h-9 px-1 py-1.5 text-sm' : 'min-h-16 px-2 py-2.5 text-body'}`}
      onClick={() => {
        if (open === undefined) setLocal(!expanded)
        onOpenChange?.(!expanded)
      }}>
      {icon && <span aria-hidden="true" className="flex shrink-0 items-center">{icon}</span>}
      <span className="min-w-0 flex-1 whitespace-normal [overflow-wrap:anywhere]">
        <span className={compact ? 'font-normal' : 'font-bold'}>{title}</span>
        {meta && <span className="mt-0.5 block text-sm font-normal text-ink-3">{meta}</span>}
      </span>
      {trailing && <span className="min-w-0 max-w-[46%] text-right">{trailing}</span>}
      <ChevronDown aria-hidden="true" className={`size-4 shrink-0 text-ink-3 transition-transform duration-base ease-soft motion-reduce:transition-none ${expanded ? 'rotate-180' : ''}`}/>
    </button>
    <div id={panelId} hidden={keepMounted && !expanded}>
      <Collapse open={expanded} keepMounted={keepMounted}>{children}</Collapse>
    </div>
  </div>
}
