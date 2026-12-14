














 
function prefersReducedMotion(): boolean {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

 
export function scrollBehavior(): ScrollBehavior {
  return prefersReducedMotion() ? 'auto' : 'smooth'
}

 
export function scrollElementIntoView(
  el: Element | null | undefined,
  options: Omit<ScrollIntoViewOptions, 'behavior'> = { block: 'start' },
): void {
  el?.scrollIntoView({ ...options, behavior: scrollBehavior() })
}

 
export function scrollToTop(el?: Element | null): void {
  const opts: ScrollToOptions = { top: 0, behavior: scrollBehavior() }
  if (el) el.scrollTo(opts)
  else window.scrollTo(opts)
}





export function focusNavigationAnchor(el: HTMLElement | null | undefined): void {
  if (!el) return
  el.scrollIntoView({ block: 'start', behavior: 'auto' })
  el.focus({ preventScroll: true })
}
