
















const cache = new Map<string, number>()

 
function parseMs(raw: string): number | null {
  const v = raw.trim()
  if (!v) return null
   
  const n = Number.parseFloat(v)
  if (!Number.isFinite(n)) return null
  if (v.endsWith('ms')) return n
  if (v.endsWith('s')) return n * 1000
  return null
}

 
function motionMs(name: string, fallback: number): number {
  const hit = cache.get(name)
  if (hit !== undefined) return hit
  let out = fallback
  try {
    const raw = getComputedStyle(document.documentElement).getPropertyValue(name)
    const ms = parseMs(raw)
    if (ms !== null) out = ms
  } catch {
     
  }
  cache.set(name, out)
  return out
}

 
export const hoverOpenDelay = (): number => motionMs('--delay-hover-open', 120)

 
export const hoverCloseDelay = (): number => motionMs('--delay-hover-close', 220)

 
export const hoverSkipDelay = (): number => motionMs('--delay-hover-skip', 300)

 
export const slowMs = (): number => motionMs('--transition-duration-slow', 250)














 
function bez1(a: number, b: number, u: number): number {
  const v = 1 - u
  return 3 * v * v * u * a + 3 * v * u * u * b + u * u * u
}

const easeCache = new Map<string, (p: number) => number>()

 
const EASE_SOFT_FALLBACK: readonly [number, number, number, number] =
  [0.22, 1, 0.36, 1]






function motionEase(name: string): (p: number) => number {
  const hit = easeCache.get(name)
  if (hit) return hit
  let cp = EASE_SOFT_FALLBACK
  try {
    const raw = getComputedStyle(document.documentElement).getPropertyValue(name)
    const m = /cubic-bezier\(([^)]*)\)/.exec(raw)
    if (m?.[1]) {
      const n = m[1].split(',').map((s) => Number.parseFloat(s))
      if (n.length === 4 && n.every((x) => Number.isFinite(x))) {
        cp = [n[0]!, n[1]!, n[2]!, n[3]!]
      }
    }
  } catch {
     
  }
  const [x1, y1, x2, y2] = cp
  const fn = (p: number): number => {
    if (p <= 0) return 0
    if (p >= 1) return 1
    let lo = 0
    let hi = 1
    let u = p
    for (let i = 0; i < 20; i += 1) {
      const x = bez1(x1, x2, u)
      if (Math.abs(x - p) < 1e-5) break
      if (x < p) lo = u
      else hi = u
      u = (lo + hi) / 2
    }
    return bez1(y1, y2, u)
  }
  easeCache.set(name, fn)
  return fn
}

 
export const softEase = (): ((p: number) => number) => motionEase('--ease-soft')







export function prefersReducedMotion(): boolean {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}
