import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { displayValue, formatSourceAmount, money, preservesPrecision, signed } from '../lib/presentation/amount'

const SIZE = {
  hero: 'text-hero',
  stat: 'text-stat leading-tight',
  pool: 'text-pool',
  body: 'text-body',
  table: 'text-table',
  sm: 'text-sm',
  min: 'text-min',
  tiny: 'text-tiny',
} as const

type AmountSize = keyof typeof SIZE
type AmountFormat = (value: number | null | undefined, unit?: string, quantity?: boolean) => string

type AmountTone = 'auto' | 'cash' | 'signed' | 'neutral' | 'none'

function toneClass(tone: AmountTone, v: number | null | undefined): string {
  if (tone === 'none') return ''
  if (tone === 'neutral') return 'text-ink-3'
  if (tone === 'cash') return v == null ? 'text-ink-3'
    : v < 0 ? 'text-neg' : v === 0 ? 'text-ink-2' : 'text-ink'
  if (v === null || v === undefined) return ''
  if (tone === 'signed') {
    return v < 0 ? 'text-neg' : v > 0 ? 'text-pos' : ''
  }
  return v < 0 ? 'text-neg' : ''
}

function sourceLabel(value: string, showDirection: boolean, unit?: string, quantity?: boolean) {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(value)
  if (!match) return value
  const [, prefix, digits, fraction = ''] = match
  const grouped = digits!.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  if (!showDirection) return prefix + grouped + (fraction ? '.' + fraction : '')
  const places = preservesPrecision(unit, quantity) ? fraction : fraction.padEnd(2, '0')
  const sign = !/[1-9]/.test(value) ? '' : prefix === '-' ? '−' : '+'
  return sign + grouped + (places ? '.' + places : '')
}

function Ccy({ ccy }: { ccy: string }) {
  return <span data-amount-currency className="ml-1 text-tiny font-normal text-ink-3">{ccy}</span>
}

interface AmountProps {

  weight?: 'normal' | 'medium' | 'strong'

  value?: number | null

  raw?: string | null

  children?: React.ReactNode

  ccy?: string

  unit?: string

  quantity?: boolean

  approx?: boolean
  tone?: AmountTone

  size?: AmountSize

  sub?: React.ReactNode

  subValue?: number | null
  subCcy?: string
  subApprox?: boolean

  subSize?: AmountSize

  align?: 'right' | 'left' | 'none'

  format?: AmountFormat

  subFormat?: AmountFormat
  subTone?: AmountTone
  className?: string
  title?: string

  overflow?: 'scroll'
  scrollLabel?: string
}

function ScrollableAmount({ children, label, align }: { children: ReactNode; label: string; align: string }) {
  const viewport = useRef<HTMLSpanElement>(null)
  const line = useRef<HTMLSpanElement>(null)
  const [overflowing, setOverflowing] = useState(false)

  useLayoutEffect(() => {
    const frame = viewport.current, content = line.current
    if (!frame || !content) return
    const update = () => setOverflowing(content.scrollWidth > frame.clientWidth)
    const observer = new ResizeObserver(update)
    observer.observe(frame)
    observer.observe(content)
    update()
    return () => observer.disconnect()
  }, [])

  return <span ref={viewport} role={overflowing ? 'region' : undefined} aria-label={overflowing ? label : undefined}
    tabIndex={overflowing ? 0 : undefined} className={`block min-w-0 max-w-full text-left ${overflowing
      ? 'overflow-x-auto overflow-y-hidden focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright' : ''}`}>
    <span ref={line} className={`block w-max min-w-full ${align}`}>{children}</span>
  </span>
}

export function Amount({
  value, raw, children, ccy, unit = ccy, quantity, approx, tone = 'auto', size, weight = 'medium',
  sub, subValue, subCcy, subApprox, subSize = 'tiny', subTone = 'neutral',
  align = 'right', format = money, subFormat, className = '', title, overflow, scrollLabel = '原币金额',
}: AmountProps) {
  const fmtSub = subFormat ?? format
  const sourceAmount = raw == null ? raw : formatSourceAmount(raw, unit, quantity)
  const toneValue = sourceAmount === undefined ? (value == null ? value : displayValue(value, unit, quantity)) : sourceAmount === null ? null
    : /^[-+]?0+(?:\.0+)?$/.test(sourceAmount) ? 0 : sourceAmount.startsWith('-') ? -1 : 1
  const sourceText = children != null ? undefined : sourceAmount === undefined
    ? format(value === 0 ? 0 : value, unit, quantity) : sourceAmount === null ? '—'
      : sourceLabel(sourceAmount, format === signed, unit, quantity)
  const main = (
    <>
      {approx && '≈ '}
      {children ?? sourceText}
      {ccy && <Ccy ccy={ccy} />}
    </>
  )
  const alignCls = align === 'right' ? 'text-right' : align === 'left' ? 'text-left' : ''
  const numCls = `${{ normal: 'font-normal', medium: 'font-num', strong: 'font-bold' }[weight]} tnum whitespace-nowrap ${size ? SIZE[size] : ''}`
  const contain = (content: React.ReactElement) => overflow === 'scroll'
    ? <ScrollableAmount label={scrollLabel} align={alignCls}>{content}</ScrollableAmount> : content

  const hasSub = subValue !== undefined || sub !== undefined && sub !== null

  if (!hasSub) {
    return contain(
      <span title={title}
            className={`${overflow === 'scroll' ? 'block' : ''} ${numCls} ${toneClass(tone, toneValue)} ${alignCls} ${className}`.trim()}>
        {main}
      </span>
    )
  }

  return contain(
    <span title={title} className={`${alignCls} ${className}`.trim()}>
      <span className={`block ${numCls} ${toneClass(tone, toneValue)}`.trim()}>
        {main}
      </span>
      <span className={`block font-num tnum ${SIZE[subSize]} ${toneClass(subTone, subValue == null ? subValue : displayValue(subValue, subCcy))}`}>
        {subValue !== undefined
          ? (
            <>
              {subApprox && '≈ '}
              {fmtSub(subValue === 0 ? 0 : subValue, subCcy)}
              {subCcy && <Ccy ccy={subCcy} />}
            </>
          )
          : sub}
      </span>
    </span>
  )
}
