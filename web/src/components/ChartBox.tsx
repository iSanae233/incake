import { useI18n } from '../i18n'
/* h-40 */

























import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { Tooltip, TooltipContent, TooltipTrigger } from './ui/tooltip'

 
export const RESERVE = {
   
  trend: { w: 420, h: 130 },
   
  returns: { w: 460, h: 150 },
   
  sankey: { w: 860, h: 300 },
   
  expo: { w: 430, h: 160 },
} as const



export function ChartBox({ w, h, maxWidth, minReadableWidth, scrollLabel = '图表', className = '', children }: {
  w: number
  h: number
   
  maxWidth?: number
   
  minReadableWidth?: number
  scrollLabel?: string
  className?: string
  children: ReactNode
}) {
  if (minReadableWidth !== undefined) {
    return <div role="region" aria-label={scrollLabel} tabIndex={0}
       
       
      className={`min-w-0 max-w-full overflow-x-auto scrollbar-thin [scrollbar-gutter:auto] focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright ${className}`}
      style={{ width: '100%', ...(maxWidth === undefined ? {} : { maxWidth }) }}>
      <div style={{ width: '100%', minWidth: minReadableWidth, aspectRatio: `${w} / ${h}` }}>
        {children}
      </div>
    </div>
  }
  return (
    <div className={className}
         style={{ width: '100%', aspectRatio: `${w} / ${h}`,
                  ...(maxWidth === undefined ? {} : { maxWidth }) }}>
      {children}
    </div>
  )
}



export function useChartText(canvasWidth: number, available = true) {
  const ref = useRef<SVGSVGElement>(null)
  const [width, setWidth] = useState(canvasWidth)
  useLayoutEffect(() => {
    const svg = ref.current
    if (!svg || !available) return
    /* shrink */ 
    const update = (value: number) => setWidth(Math.floor(value) || canvasWidth)
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) update(entry.contentRect.width)
    })
    observer.observe(svg)
    update(parseFloat(getComputedStyle(svg).width))
    return () => observer.disconnect()
  }, [canvasWidth, available])
  const scale = Math.max(1, canvasWidth / width)
  return { ref, width, scale, style: { fontSize: `calc(var(--text-min) * ${scale})` } }
}









export function ChartPoint({ label, value, children, onActivate, onHover, tabIndex = 0, readout = 'tooltip' }: {
   
  label: string
   
  value: string
  children: ReactNode
  onActivate?: () => void
  onHover?: () => void
  tabIndex?: number
   
  readout?: 'tooltip' | 'external'
}) {
  const { t } = useI18n()
  const text = t(`${label}：${value}`, `${label}: ${value}`)
  if (readout === 'external') {
    return <g tabIndex={tabIndex} role="img" aria-label={text} className="cursor-default"
      onFocus={onActivate} onPointerEnter={event => { if (event.pointerType !== 'touch') onHover?.() }}>
      {children}
    </g>
  }
  return (
    <Tooltip>
      <TooltipTrigger onFocus={onActivate} render={<g tabIndex={tabIndex} role="img" aria-label={text} className="cursor-default" />}>
        <title>{text}</title>
        {children}
      </TooltipTrigger>
      <TooltipContent>
        <span className="tnum text-right">{text}</span>
      </TooltipContent>
    </Tooltip>
  )
}
