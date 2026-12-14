import { formatSourceAmount } from '../../lib/presentation/amount'

export function decimalText(value: unknown): string {
  if (typeof value === 'string') return value
  if (typeof value !== 'number' || !Number.isFinite(value)) return ''
  const raw = String(value)
  const exponential = /^(-?)(\d+)(?:\.(\d+))?e([+-]?\d+)$/.exec(raw)
  if (!exponential) return raw
  const [, sign, whole = '', fraction = '', exponent = '0'] = exponential
  const digits = whole + fraction
  const pivot = whole.length + Number(exponent)
  if (pivot <= 0) return sign + '0.' + '0'.repeat(-pivot) + digits
  if (pivot >= digits.length) return sign + digits + '0'.repeat(pivot - digits.length)
  return sign + digits.slice(0, pivot) + '.' + digits.slice(pivot)
}


export const isMonetaryPolicy = (key?: string) => key === 'fixed_assets.capitalize_min' || key === 'audit.tolerance'

export function monetaryText(value: unknown): string {
  const raw = decimalText(value)
  return raw.replace(/^([+-]?)\./, (_, sign: string) => sign + '0.').replace(/\.$/, '')
}

function sameDisplay(before: string, after: string) {
  const display = (value: string) => formatSourceAmount(value).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '')
  return display(before) === display(after)
}

function compareDecimal(before: string, after: string): number {
  const parts = (raw: string) => {
    const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(raw)
    return match ? { sign: match[1] === '-' ? -1n : 1n, whole: match[2]!, fraction: match[3] ?? '' } : null
  }
  const left = parts(before), right = parts(after)
  if (!left || !right) return 0
  const decimals = Math.max(left.fraction.length, right.fraction.length)
  const scaled = (value: NonNullable<ReturnType<typeof parts>>) =>
    value.sign * BigInt(value.whole + value.fraction.padEnd(decimals, '0'))
  const first = scaled(left), second = scaled(right)
  return second > first ? 1 : second < first ? -1 : 0
}

 
export function hiddenMonetaryChange(before: unknown, after: unknown): number {
  const first = monetaryText(before), second = monetaryText(after)
  return first && second && sameDisplay(first, second) ? compareDecimal(first, second) : 0
}

export function monetaryDisplayRounded(value: unknown): boolean {
  const raw = monetaryText(value)
  return Boolean(raw && compareDecimal(raw, formatSourceAmount(raw)))
}


 
export function percentageText(value: unknown): string | null {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(monetaryText(value))
  if (!match) return null
  const [, sign, whole = '', fraction = ''] = match
  const percent = (whole + fraction.padEnd(2, '0').slice(0, 2)).replace(/^0+(?=\d)/, '')
  const tail = fraction.slice(2).replace(/0+$/, '')
  return `${sign}${percent}${tail ? '.' + tail : ''}%`
}

 
export function ratioFromPercent(input: string): string | undefined {
  const match = /^(\d{1,3})(?:\.(\d*))?$/.exec(input)
  if (!match) return
  const whole = Number(match[1])
  const fraction = match[2] ?? ''
  if (whole > 100 || (whole === 100 && /[1-9]/.test(fraction))) return
  if (whole === 100) return '1'
  const digits = (String(whole).padStart(2, '0') + fraction).replace(/0+$/, '')
  return digits ? '0.' + digits : '0'
}
