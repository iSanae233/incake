






const CHART_TOKENS = new Set([
  'cat-1', 'cat-2', 'cat-3', 'cat-4', 'cat-5', 'cat-6',
  'pos', 'neg', 'warn', 'forest', 'bright',
  'ink', 'ink-2', 'ink-3', 'line', 'line-strong', 'bg-neutral', 'bg',
])
export function chartColor(name: string): string {
  if (CHART_TOKENS.has(name)) return `var(--color-${name})`
  console.warn(`未知图表色 token「${name}」，回退 cat-6`)
  return 'var(--color-cat-6)'
}

