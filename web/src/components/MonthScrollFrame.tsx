import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { useI18n } from '../i18n'
import { scrollElementIntoView } from '../lib/scroll'
import { SECTION_GAP } from './layout/Section'

export function MonthScrollFrame({ header, footer, children }: {
  header: () => ReactNode
  footer: ReactNode
  children: ReactNode
}) {
  const { t } = useI18n()
  const root = useRef<HTMLDivElement>(null)
  const top = useRef<HTMLDivElement>(null)
  const bottom = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const host = root.current, bar = top.current
    if (!host || !bar) return
    const html = document.documentElement
    const chrome = document.querySelector('[data-app-topbar]')
    const variables = ['--month-compact-height', '--month-nav-bottom']
    const previous = variables.map(name => html.style.getPropertyValue(name))
    const measure = () => {
      const offset = Math.max(0, chrome?.getBoundingClientRect().bottom ?? 0)
      const pin = bar.offsetHeight + offset < window.innerHeight * .6
      host.style.setProperty('--month-chrome-top', offset + 'px')
      bar.dataset.active = String(pin)
      html.style.setProperty('--month-compact-height', (pin ? bar.offsetHeight : 0) + 'px')
      html.style.setProperty('--month-nav-bottom', (bottom.current?.offsetHeight ?? 0) + 'px')
    }
    const observer = new ResizeObserver(measure)
    for (const el of [chrome, bar, bottom.current]) if (el) observer.observe(el)
    window.addEventListener('resize', measure)
    measure()
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', measure)
      variables.forEach((name, i) => previous[i] ? html.style.setProperty(name, previous[i]!) : html.style.removeProperty(name))
    }
  }, [])
  return <div ref={root} data-month-scroll-frame onFocusCapture={event => {
    const target = event.target
    if (top.current?.contains(target) || bottom.current?.contains(target)) return
    const rect = target.getBoundingClientRect()
    const upper = Math.max(0, top.current?.getBoundingClientRect().bottom ?? 0)
    if (rect.top < upper || rect.bottom > (bottom.current?.getBoundingClientRect().top ?? window.innerHeight))
      scrollElementIntoView(target, { block: 'nearest' })
  }}>
    <div ref={top} data-month-full-header data-month-compact
      className="data-[active=true]:sticky top-(--month-chrome-top) z-sticky bg-bg py-2">{header()}</div>
    <div className={`${SECTION_GAP} mt-4`}>{children}</div>
    {footer && <footer ref={bottom} data-month-bottom-nav aria-label={t('月份步骤导航','Month-end steps')}
      className="sticky bottom-0 z-sticky mt-6 flex flex-wrap items-center justify-end gap-2 bg-bg px-2 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      {footer}
    </footer>}
  </div>
}
