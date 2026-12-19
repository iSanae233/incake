import type { FeedRow } from '../../api/types'
import { TOLERANCE_BALANCE } from '../../api/constants'

const NF = new Intl.NumberFormat('en-US',
  { minimumFractionDigits: 2, maximumFractionDigits: 2 })

const EXACT_NF = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 21 })
const CURRENCY_NAMES = new Intl.DisplayNames('en', { type: 'currency', fallback: 'none' })

const FIAT_CURRENCY_FALLBACK = new Set(['CNH', 'SLE', 'VED', 'XCG', 'ZWG'])

const CRYPTO_UNITS = new Set(['BTC', 'XBT', 'XXBT', 'ETH', 'XETH', 'ETH2', 'BABY', 'USDT', 'USDC'])
const MAX_EXPONENT_PADDING = 1024

export function isPostingQuantity(unit: string): boolean {
  const code = unit.trim().toUpperCase()
  if (FIAT_CURRENCY_FALLBACK.has(code) || !/^[A-Z][A-Z0-9._'-]*$/.test(code)) return false
  if (CRYPTO_UNITS.has(code)) return true
  return !/^[A-Z]{3}$/.test(code) || CURRENCY_NAMES.of(code) === undefined
}

export function preservesPrecision(unit?: string, quantity?: boolean): boolean {
  return quantity === true || (unit !== undefined && CRYPTO_UNITS.has(unit.trim().toUpperCase()))
}

export function formatSourceAmount(raw: string, unit?: string, quantity?: boolean): string {
  const decimal = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[Ee]([+-]?\d+))?$/.exec(raw)
  if (!decimal) return raw

  const [, rawSign, whole, decimals, leadingFraction, exponent] = decimal
  let sign = rawSign
  let integer = whole ?? '0'
  let fraction = decimals ?? leadingFraction ?? ''
  const exact = preservesPrecision(unit, quantity)
  const digits = integer + fraction
  if (sign === '-' && !/[1-9]/.test(digits)) sign = ''

  if (exponent !== undefined) {
    const point = integer.length + Number(exponent)
    if (!exact && point < -2) return `${sign === '+' ? '+' : ''}0.00`

    if (point < -MAX_EXPONENT_PADDING || point > digits.length + MAX_EXPONENT_PADDING) {
      if (exact) {
        const mantissa = integer + (fraction ? '.' + fraction : '')
        return sign + mantissa + raw.slice(raw.search(/[Ee]/))
      }
      const coefficient = digits.replace(/^0+(?=\d)/, '')
      return coefficient === '0' ? sign + '0' : `${sign}${coefficient}E+${BigInt(exponent) - BigInt(fraction.length)}`
    }
    integer = point <= 0 ? '0' : digits.slice(0, point).padEnd(point, '0').replace(/^0+(?=\d)/, '')
    fraction = point <= 0 ? '0'.repeat(-point) + digits : digits.slice(point)
  }

  if (fraction.length <= 2 || exact) return `${sign}${integer}${fraction ? '.' + fraction : ''}`

  const cents = BigInt(integer + fraction.slice(0, 2)) + (fraction.charAt(2) >= '5' ? 1n : 0n)
  const rounded = cents.toString().padStart(3, '0')
  const prefix = cents === 0n && sign === '-' ? '' : sign
  return `${prefix}${rounded.slice(0, -2)}.${rounded.slice(-2)}`
}

function amountFormatter(unit?: string, quantity?: boolean): Intl.NumberFormat {
  return preservesPrecision(unit, quantity) ? EXACT_NF : NF
}

 
export function displayValue(v: number, unit?: string, quantity?: boolean) {
  return v === 0 || (!preservesPrecision(unit, quantity) && Math.abs(v) < TOLERANCE_BALANCE) ? 0 : v
}

export const money = (v: number | null | undefined, unit?: string, quantity?: boolean) => {
  if (v == null) return '—'
  v = displayValue(v, unit, quantity)
  const formatter = amountFormatter(unit, quantity)
  return v < 0 ? `(${formatter.format(-v)})` : formatter.format(v)
}

export function signed(v: number | null | undefined, unit?: string, quantity?: boolean) {
  if (v == null) return '—'
  v = displayValue(v, unit, quantity)
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}${amountFormatter(unit, quantity).format(Math.abs(v))}`
}

export function cls(v: number, unit?: string, quantity?: boolean) {
  v = displayValue(v, unit, quantity)
  return v < 0 ? 'neg' : v > 0 ? 'pos' : ''
}

export function wiseAmount(v: number, kind: FeedRow['kind'], unit?: string, quantity?: boolean):
  { text: string; tone: string } {
  v = displayValue(v, unit, quantity)
  const n = amountFormatter(unit, quantity).format(Math.abs(v))

  if (v === 0) return { text: n, tone: 'text-ink-2' }

  if (kind === 'fin') return { text: signed(v, unit, quantity), tone: 'text-ink-2' }

  if (kind === 'mut') return { text: n, tone: 'text-ink-2' }
  const inflow = v > 0
  if (kind === 'inc') {
    return inflow ? { text: `+${n}`, tone: 'text-pos' } : { text: `−${n}`, tone: 'text-neg' }
  }

  return inflow ? { text: `+${n}`, tone: 'text-pos' } : { text: n, tone: 'text-ink' }
}

export const tri = (v: number | null | undefined, unit?: string, quantity?: boolean) => {
  if (v === null || v === undefined) return '—'
  const formatter = amountFormatter(unit, quantity)
  if (displayValue(v, unit, quantity) === 0) return formatter.format(0)
  return `${v > 0 ? '▲ ' : '▼ '}${formatter.format(Math.abs(v))}`
}

