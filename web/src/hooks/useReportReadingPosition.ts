import { useLayoutEffect, useRef } from 'react'
import { readContext, saveView, savedView } from '../api/readCache'
import { useReadRefresh } from '../api/useRead'

type ReadingPoint = { id: string | null; offset: number; top: number; row?: string; rowOffset?: number
  drill?: { key: string; left: number; top: number }
}
type ReturnPoint = { contextKey: string; ledger: number; point: ReadingPoint }
const RETURN_KEY = 'reports.return-point'

function inset(root: HTMLElement | null) {
  const documentStyle = getComputedStyle(document.documentElement)
  const padding = Number.parseFloat(documentStyle.scrollPaddingTop) || 72
  const published = Number.parseFloat(documentStyle.getPropertyValue('--report-period-height'))
  const period = root?.querySelector('[data-report-period]')

  return period && Number.isFinite(published)
    ? padding - published + period.getBoundingClientRect().height
    : padding
}

export function useReportReadingPosition(contextKey: string, ready: boolean, returnKey = contextKey) {
  const root = useRef<HTMLDivElement>(null)
  const ledger = readContext()
  const previous = useRef({ contextKey, ledger })
  const captured = useRef<ReadingPoint | null>(null)
  const pending = useRef<ReadingPoint | null>(null)
  const initial = useRef(true)
  const snapshot = (): ReadingPoint => {
    const header = inset(root.current)
    const sections = [...(root.current?.querySelectorAll<HTMLElement>('section[id]') ?? [])]
    const marker = sections.filter(node => node.getBoundingClientRect().top <= header + 1).at(-1)
    const viewport = marker?.querySelector<HTMLElement>('[data-slot=table-container]')
    const edge = Math.max(header, viewport?.querySelector('thead')?.getBoundingClientRect().bottom ?? header)
    const visible = viewport && [...viewport.querySelectorAll<HTMLElement>('[data-report-row]')]
      .find(row => row.getBoundingClientRect().bottom > edge && row.getBoundingClientRect().top < Math.min(innerHeight, viewport.getBoundingClientRect().bottom))
    return { id: marker?.id ?? null, offset: marker ? marker.getBoundingClientRect().top - header : 0, top: window.scrollY,
      ...(visible && viewport ? { row: visible.dataset.reportRow!, rowOffset: visible.getBoundingClientRect().top - viewport.getBoundingClientRect().top } : {}) }
  }
  const capture = () => {

    if (!pending.current) captured.current = snapshot()
  }
  const saveReturn = (trigger: HTMLButtonElement) => {
    const point = snapshot()
    const key = trigger.dataset.reportDrill
    const table = trigger.closest('[data-slot=table-container]')
    if (key && table) point.drill = { key, left: table.scrollLeft, top: table.scrollTop }
    saveView<ReturnPoint>(RETURN_KEY, { contextKey: returnKey, ledger, point })
  }
  useReadRefresh(() => { if (ready && !pending.current) pending.current = snapshot() }, true)
  useLayoutEffect(() => {
    if (initial.current) {
      initial.current = false
      const back = savedView<ReturnPoint | null>(RETURN_KEY, null)
      saveView(RETURN_KEY, null)
      if (back?.contextKey === returnKey && back.ledger === ledger) pending.current = back.point
      else if (window.location.hash) pending.current = { id: window.location.hash.slice(1), offset: 0, top: Math.max(2, window.scrollY) }
    }
    if (previous.current.ledger !== ledger) { captured.current = null; pending.current = null }
    else if (previous.current.contextKey !== contextKey) pending.current ??= captured.current ?? snapshot()
    previous.current = { contextKey, ledger }
    if (!ready || !pending.current) return
    const position = pending.current
    const restore = () => {
      if (pending.current !== position) return
      const node = position.id ? document.getElementById(position.id) : null
      const row = position.row && node?.querySelector<HTMLElement>('[data-report-row="' + CSS.escape(position.row) + '"]')
      const offset = position.row && !row ? 0 : position.offset
      const top = position.top <= 1 ? 0 : node
        ? window.scrollY + node.getBoundingClientRect().top - inset(root.current) - offset : position.top
      window.scrollTo({ top: Math.max(0, top), behavior: 'instant' })
      const viewport = node?.querySelector<HTMLElement>('[data-slot=table-container]')
      if (viewport && position.row) {
        if (row) viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top - (position.rowOffset ?? 0)
        else viewport.scrollTop = 0
      }
      if (position.drill && document.activeElement === document.body) {
        const trigger = root.current?.querySelector<HTMLButtonElement>('[data-report-drill="' + CSS.escape(position.drill.key) + '"]')
        const table = trigger?.closest('[data-slot=table-container]')
        if (table) {
          table.scrollLeft = position.drill.left
          if (table !== viewport || !row) table.scrollTop = position.drill.top
        }
        trigger?.focus({ preventScroll: true })
      }
    }
    restore()

    const frame = root.current?.querySelector('[data-report-period]') ?? root.current
    if (!frame) return
    let current = true
    let measured = false
    let fontsReady = false
    const settle = () => {
      if (!current || pending.current !== position) { observer.disconnect(); return }
      if (!measured || !fontsReady) return
      restore()
      pending.current = null
      captured.current = snapshot()
      observer.disconnect()
    }
    const observer = new ResizeObserver(() => { measured = true; settle() })
    observer.observe(frame)
    void document.fonts.ready.then(() => { fontsReady = true; settle() })
    return () => { current = false; observer.disconnect() }
  }, [contextKey, ready, ledger])
  useLayoutEffect(() => {
    const remember = () => { if (!pending.current) captured.current = snapshot() }
    const cancel = () => { pending.current = null; captured.current = snapshot() }
    const scrollbar = (event: PointerEvent) => {
      if (event.button === 1 || event.clientX >= document.documentElement.clientWidth) cancel()
    }
    const key = (event: KeyboardEvent) => {
      if (!event.defaultPrevented && ['PageDown', 'PageUp', 'Home', 'End', 'ArrowDown', 'ArrowUp', ' '].includes(event.key)
        && !(event.target instanceof Element && event.target.closest('input,textarea,select,[role=combobox],[role=radio]'))) cancel()
    }
    window.addEventListener('scroll', remember, { passive: true })
    window.addEventListener('wheel', cancel, { passive: true })
    window.addEventListener('touchmove', cancel, { passive: true })
    window.addEventListener('keydown', key)
    window.addEventListener('pointerdown', scrollbar, { passive: true })
    remember()
    return () => {
      window.removeEventListener('scroll', remember); window.removeEventListener('wheel', cancel)
      window.removeEventListener('touchmove', cancel); window.removeEventListener('keydown', key)
    }
  }, [])
  return { root, capture, saveReturn }
}
