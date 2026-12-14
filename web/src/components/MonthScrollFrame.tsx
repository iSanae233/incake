import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import { scrollElementIntoView } from '../lib/scroll'
import { SECTION_GAP } from './layout/Section'

 
export function MonthScrollFrame({ header, compact: compactContent, footer, children }: {
  header: () => ReactNode
  compact: ReactNode
  footer: ReactNode
  children: ReactNode
}) {
  const { t: uiText } = useI18n()
  const root = useRef<HTMLDivElement>(null)
  const full = useRef<HTMLDivElement>(null)
  const small = useRef<HTMLDivElement>(null)
  const bottom = useRef<HTMLElement>(null)
  const [compact, setCompact] = useState(false)
  const active = useRef(compact)
  active.current = compact
  const measure = useRef(() => {})

  useLayoutEffect(() => {
    const host = root.current
    if (!host) return
    const html = document.documentElement
    const variables = ['--month-compact-height', '--month-nav-bottom']
    const previous = variables.map((name) => html.style.getPropertyValue(name))
    const chrome = document.querySelector('[data-app-topbar]')
    const update = () => {
      const top = Math.max(0, chrome?.getBoundingClientRect().bottom ?? 0)
      host.style.setProperty('--month-chrome-top', `${top}px`)
      const edge = full.current?.getBoundingClientRect().bottom ?? top
       
      setCompact((old) => old ? edge <= top + 8 : edge < top - 8)
      html.style.setProperty('--month-compact-height', `${active.current ? small.current?.offsetHeight ?? 0 : 0}px`)
      html.style.setProperty('--month-nav-bottom', `${bottom.current?.offsetHeight ?? 0}px`)
    }
    measure.current = update
    const observer = new ResizeObserver(update)
    observer.observe(host)
    if (chrome) observer.observe(chrome)
    if (small.current) observer.observe(small.current)
    window.addEventListener('scroll', update, { passive: true, capture: true })
    window.addEventListener('resize', update)
    update()
    return () => {
      observer.disconnect()
      window.removeEventListener('scroll', update, true)
      window.removeEventListener('resize', update)
      variables.forEach((name, i) => previous[i] ? html.style.setProperty(name, previous[i]!) : html.style.removeProperty(name))
    }
  }, [])
  useEffect(() => { measure.current() }, [compact, footer])

  return (
    <div ref={root} data-month-scroll-frame onFocusCapture={(event) => {
      const target = event.target as HTMLElement
      const rect = target.getBoundingClientRect()
      const top = compact ? small.current?.getBoundingClientRect().bottom ?? 0 : 0
      const end = bottom.current?.getBoundingClientRect().top ?? window.innerHeight
      if (!small.current?.contains(target) && !bottom.current?.contains(target)
          && (rect.top < top || rect.bottom > end)) scrollElementIntoView(target, { block: 'nearest' })
    }}>
      <div ref={full} data-month-full-header aria-hidden={compact} inert={compact}
           className={compact ? 'invisible' : ''}>{header()}</div>
      <div className="sticky top-(--month-chrome-top) z-sticky h-0">
        <div ref={small} data-month-compact data-active={compact} aria-hidden={!compact} inert={!compact}
             className={`absolute inset-x-0 top-0 flex min-h-12 items-center gap-2 bg-bg px-2 py-2 ${
               compact ? 'visible' : 'invisible pointer-events-none'}`}>
          {compactContent}
        </div>
      </div>
      <div className={`${SECTION_GAP} mt-6`}>{children}</div>
      {footer && <footer ref={bottom} data-month-bottom-nav aria-label={uiText("月份步骤导航", "Month-end steps")}
        className="sticky bottom-0 z-sticky mt-6 flex flex-wrap items-center justify-end gap-2 bg-bg px-2 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
        {footer}
      </footer>}
    </div>
  )
}
