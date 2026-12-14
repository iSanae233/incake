




















































import { useEffect, useRef, useState } from 'react'
import { ChevronRight } from 'lucide-react'




const FALLBACK_MS = 400

export function Collapse({ open, children, className, innerClassName, overflow = 'hidden' }: {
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
     
     
     
    setExiting(!open)
  }
  const mounted = open || exiting

  useEffect(() => {
    if (open) return undefined    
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
  }, [open])

  return (
    <div ref={ref} aria-hidden={!open} inert={!open}
         className={`grid transition-[grid-template-rows] duration-base ease-soft ${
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
                  className={`shrink-0 transition-transform ${
                    open ? 'rotate-90' : ''} ${className ?? ''}`} />
  )
}
