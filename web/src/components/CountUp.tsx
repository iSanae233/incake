













































import { useEffect, useRef, useState } from 'react'

import { money } from '../lib/presentation/amount'
import { prefersReducedMotion, slowMs, softEase } from '../lib/motion'

export function CountUp({ value, format = money, className = '' }: {
   
  value: number
  

  format?: (v: number) => string
  className?: string
}) {
  const [shown, setShown] = useState(value)
  

  const cur = useRef(value)
  const raf = useRef(0)

  useEffect(() => {
    const from = cur.current
    const to = value
    if (from === to) return                       
     
    if (prefersReducedMotion() || document.visibilityState === 'hidden') {
      cur.current = to
      setShown(to)
      return
    }
    const dur = slowMs()
    const ease = softEase()
    const t0 = performance.now()
    const step = (now: number) => {
      const p = Math.min(1, (now - t0) / dur)
      if (p >= 1) {
        raf.current = 0
        cur.current = to
        setShown(to)                              
        return
      }
      const v = from + (to - from) * ease(p)
      cur.current = v
      setShown(v)
      raf.current = requestAnimationFrame(step)
    }
    raf.current = requestAnimationFrame(step)
    return () => {
      if (raf.current) cancelAnimationFrame(raf.current)
      raf.current = 0
    }
  }, [value])

   
  return (
    <span data-countup className={`tnum ${className}`}>{format(shown)}</span>
  )
}
