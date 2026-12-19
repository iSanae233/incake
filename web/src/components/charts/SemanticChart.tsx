import { useEffect, useId, useRef, useState, type PointerEvent } from 'react'
import type { ChartData, ChartReading, SemanticChart, SemanticToken } from '../../api/contracts/chart'
import { useI18n } from '../../i18n'
import { Amount } from '../Amount'
import { ChartBox, ChartPoint, RESERVE, useChartText } from '../ChartBox'

const color: Record<SemanticToken, string> = {
  income: 'var(--color-pos)', expense: 'var(--color-neg)', asset: 'var(--color-cat-2)',
  liability: 'var(--color-warn)', equity: 'var(--color-forest)', transfer: 'var(--color-cat-5)',
  positive: 'var(--color-pos)', negative: 'var(--color-neg)', neutral: 'var(--color-ink-3)',
  accent: 'var(--color-cat-2)',
}

interface Point { id: string; label: string; values: (ChartReading | null)[] }
interface Series { id: string; label: string }
const plotValue = (reading: ChartReading | null) => {
  if (!reading) return null
  const value = Number(reading.amount.exact)
  return Number.isFinite(value) ? value : null
}

function chartAmount({ amount }: ChartReading, axisUnit?: string) {
  const suffix = axisUnit && amount.unit === axisUnit ? ' ' + axisUnit : ''
  return suffix && amount.display.endsWith(suffix) ? amount.display.slice(0, -suffix.length) : amount.display
}

function LineChart({ points, series, label, mode, axisUnit }: {
  points: Point[]; series: Series[]; label: string; mode: 'trend' | 'returns'; axisUnit?: string
}) {
  const { t } = useI18n()
  const { w, h } = mode === 'trend' ? RESERVE.trend : RESERVE.returns
  const { ref, width, style } = useChartText(w)
  const gradient = useId()
  const [active, setActive] = useState(0)
  const [reading, setReading] = useState<'focus' | 'hover' | 'touch' | null>(null)
  const container = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (reading !== 'touch') return
    const dismiss = (event: globalThis.PointerEvent) => {
      if (!container.current?.contains(event.target as Node)) setReading(null)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [reading])
  const current = Math.min(active, points.length - 1)
  const readings = points.flatMap(point => point.values).flatMap(reading => {
    const value = plotValue(reading)
    return reading && value !== null ? [{ reading, value }] : []
  })
  const values = readings.map(item => item.value)

  const scale = Math.max(...values.map(Math.abs)) || 1
  const plot = values.map(v => v / scale)
  if (mode === 'returns') plot.push(0)
  const lo = Math.min(...plot), hi = Math.max(...plot)
  const y = (value: number) => hi === lo ? (h - 10) / 2 : h - 30 - (h - 54) * (value / scale - lo) / (hi - lo)
  const pad = 25
  const x = (i: number) => points.length === 1 ? w / 2 : pad + (w - 2 * pad) * i / (points.length - 1)
  const pointWidth = points.length > 1 ? (w - 2 * pad) / (points.length - 1) : w - 2 * pad
  const marks = new Set([0, points.length - 1])
  if (width >= 400 && points.length > 2) marks.add(Math.floor((points.length - 1) / 2))
  const focus = (i: number) => {
    setActive(i)
    ref.current?.querySelectorAll<SVGGElement>('[data-line-focus] > g[tabindex]')[i]?.focus()
    setReading('focus')
  }
  const onPick = (event: PointerEvent<SVGSVGElement>) => {
    const transform = event.currentTarget.getScreenCTM()
    if (!transform) return
    const { x: px } = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse())
    const i = points.reduce((best, _, index) => Math.abs(x(index) - px) < Math.abs(x(best) - px) ? index : best, 0)
    focus(i)
    setReading(event.pointerType === 'touch' ? reading === 'touch' && current === i ? null : 'touch' : 'hover')
  }
  const readouts = (point: Point) => series.map((s, i) => {
    const value = point.values[i]
    const amount = value?.amount.display ?? '—'
    return series.length === 1 ? amount : `${s.label} ${amount}`
  }).join(t('，', ', '))
  const selected = points[current]
  const maximum = readings.reduce((largest, item) => item.value > largest.value ? item : largest, readings[0]!)
  const minimum = readings.reduce((smallest, item) => item.value < smallest.value ? item : smallest, readings[0]!)
  const ticks = mode === 'trend' && maximum && minimum
    ? maximum.value === minimum.value ? [maximum] : [maximum, minimum]
    : []
  if (mode === 'trend' && ticks.length === 0) {
    return <p className="m-0 text-sm text-ink-3">{t('该期间暂无可用净资产数据。', 'No net worth data for this period.')}</p>
  }
  return (
    <div ref={container} className={mode === 'trend' ? 'relative w-full max-w-[30rem] min-w-0' : 'relative min-w-0'} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setReading(null)
    }}>
      <div className={ticks.length ? 'flex w-full max-w-[30rem] min-w-0 gap-1.5' : undefined}>
        {ticks.length > 0 && <div className="relative max-w-[38%] shrink-0 text-right text-min text-ink-3 tnum"
          data-trend-axis aria-label={t('净资产刻度', 'Net worth scale')}>
          {ticks.map((tick, index) => <div key={index} data-trend-axis-value
            className="relative left-0 flex h-0 items-center justify-end [overflow-wrap:anywhere]"
            style={{ top: `${y(tick.value) / h * 100}%` }}>
            {chartAmount(tick.reading, axisUnit)}
          </div>)}
        </div>}
        <div className="min-w-0 flex-1">
          <ChartBox w={w} h={h} maxWidth={480}>
        <svg ref={ref} role="img" aria-label={label} viewBox={`0 0 ${w} ${h}`} className="block h-full w-full"
          data-chart-kind={mode} data-trend-chart={mode === 'trend' || undefined}
          onPointerUp={onPick} onPointerLeave={() => { if (reading === 'hover') setReading(null) }} onKeyDown={event => {
            if (event.key === 'Escape') { setReading(null); return }
            if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return
            event.preventDefault()
            focus(event.key === 'Home' ? 0 : event.key === 'End' ? points.length - 1 :
              Math.max(0, Math.min(points.length - 1, current + (event.key === 'ArrowLeft' ? -1 : 1))))
          }}>
          <desc>{t('用左右方向键或轻触曲线查看数值。', 'Use the left and right keys or tap the chart for values.')}</desc>
          {mode === 'trend' && <defs><linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor="var(--color-chart-area)" stopOpacity=".22"/>
            <stop offset="1" stopColor="var(--color-chart-area)" stopOpacity="0"/>
          </linearGradient></defs>}
          {mode === 'returns' && values.length > 0 && <line x1={pad} y1={y(0)} x2={w - pad} y2={y(0)} stroke="var(--color-line)"/>}
          {series.map((s, index) => {
            const segments: { x: number; y: number; reading: ChartReading }[][] = [[]]
            points.forEach((point, i) => {
              const reading = point.values[index] ?? null
              const value = plotValue(reading)
              if (value === null || !reading) {
                if (segments.at(-1)!.length) segments.push([])
              } else segments.at(-1)!.push({ x: x(i), y: y(value), reading })
            })
            return <g key={s.id} aria-hidden="true">{segments.filter(segment => segment.length).map(segment => {
              const path = segment.map(p => `${p.x},${p.y}`).join(' ')
              const stroke = color[segment[0]!.reading.token]
              return <g key={segment[0]!.x}>
                {mode === 'trend' && <polygon points={`${segment[0]!.x},${h - 24} ${path} ${segment.at(-1)!.x},${h - 24}`}
                  fill={`url(#${gradient})`}/>}
                <polyline points={path} fill="none" stroke={stroke} strokeWidth="2.5"
                  strokeDasharray={s.id === 'benchmark' ? '4 3' : undefined}/>
                {segment.map(p => <circle key={p.x} cx={p.x} cy={p.y} r="2.75" fill={stroke}/>)}
              </g>
            })}</g>
          })}
          <g data-line-focus>{points.map((point, i) => (
            <ChartPoint key={point.id} label={point.label} value={readouts(point)} readout="external"
              tabIndex={i === current ? 0 : -1}
              onActivate={() => { setActive(i); setReading('focus') }}
              onHover={() => { setActive(i); setReading('hover') }}>
              <rect x={x(i) - pointWidth / 2} y="8" width={pointWidth} height={h - 27} fill="transparent"/>
              {reading && i === current && <line x1={x(i)} x2={x(i)} y1="9" y2={h - 26} stroke="var(--color-line-strong)"/>}
              {marks.has(i) && <text x={x(i)} y={h - 8} style={style}
                data-trend-label={mode === 'trend' ? 'date' : undefined}
                textAnchor={points.length === 1 ? 'middle' : i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle'}
                fill="var(--color-ink-3)">{point.label}</text>}
            </ChartPoint>
          ))}</g>
        </svg>
          </ChartBox>
        </div>
      </div>
      {mode === 'returns' && <div aria-hidden="true" className={series.length > 1 && width < 420 ? 'h-11' : 'h-6'}/>}
      {reading && selected && <div data-trend-readout={mode === 'trend' || undefined} data-chart-readout
          role="status" tabIndex={0} onKeyDown={event => {
            if (event.key === 'Escape') { focus(current); setReading(null) }
          }} className={`pointer-events-none absolute ${mode === 'trend' ? 'top-0 right-0 rounded-input bg-chart-readout px-2 py-1' : 'left-0 bottom-0 py-0.5'} w-fit max-w-full [overflow-wrap:anywhere] text-min text-popover-foreground focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright`}>
          <span className="mr-2">{selected.label}</span><span className="tnum">{readouts(selected)}</span>
        </div>}
    </div>
  )
}

const standardFlowLabels: Record<string, string> = {
  '工资收入': 'Salary income', '其他收入': 'Other income', '货币资金': 'Cash and cash equivalents',
  '动用存量资金': 'Use of existing funds', '投资净回收': 'Net investment proceeds', '新增借款': 'New borrowings',
  '退回支出': 'Expense refunds', '生活费用': 'Living expenses', '文教娱乐': 'Education and entertainment',
  '其他支出': 'Other expenses', '偿还借款': 'Debt repayments', '投资净投入': 'Net investment contributions',
  '结余留存': 'Surplus', '收入退回': 'Income refunds', '权益资金': 'Equity funding',
  '固定资产': 'Fixed assets', '个人往来': 'Personal transfers', '手续费': 'Fees', '退款': 'Refunds',
  '投资收益': 'Investment income', '还款利息': 'Interest payments', '社交往来': 'Social spending',
}

function FlowChart({ data, label, axisUnit }: { data: ChartData['flow']; label: string; axisUnit?: string }) {
  const { locale, t } = useI18n()
  const flowPercent = new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 1 })
  const caption = (name: string) => t(name === '结余留存' ? '结余' : name === '动用存量资金' ? '动用原有资金' : name,
    standardFlowLabels[name] ?? name)
  const value = (reading: ChartReading) => chartAmount(reading, axisUnit)
  const left = data.nodes.filter(node => node.side === 'left')
  const right = data.nodes.filter(node => node.side === 'right')
  const center = data.nodes.find(node => node.side === 'center')
  const shareLabel = (reading: ChartReading) => {
    if (reading.share === null) return null
    const fraction = Number(reading.share)
    return fraction > 0 && fraction < 0.001 ? '<0.1%' : flowPercent.format(fraction)
  }
  const readout = (reading: ChartReading, share = shareLabel(reading)) =>
    share === null ? reading.amount.display : t(`${reading.amount.display}，占 ${share}`, `${reading.amount.display}, ${share} share`)
  const gutter = Math.max(170, ...data.nodes.map(node => 28 + Math.max(
    caption(node.label).length * 13,
    value(node).length * 9 + (shareLabel(node)?.length ?? 0) * 9 + 24)))
  const w = Math.max(680, 2 * gutter + 320)
  const bar = 12, gap = 8, labelHeight = 34, top = 42
  const count = Math.max(left.length, right.length)
  const band = Math.min(210, Math.max(100, count * 28))
  const pixels = (reading: ChartReading) => Number(reading.share ?? 0) * band
  const rowHeight = (node: ChartReading) => Math.max(labelHeight, pixels(node))
  const stackHeight = (nodes: typeof left) =>
    nodes.reduce((height, node) => height + rowHeight(node), 0) + Math.max(0, nodes.length - 1) * gap
  const body = Math.max(band, stackHeight(left), stackHeight(right))
  const h = top + body + 12
  const positions = new Map<string, { x: number; y: number; height: number }>()
  for (const [nodes, x] of [[left, gutter], [right, w - gutter]] as const) {
    let cursor = top + (body - stackHeight(nodes)) / 2
    for (const node of nodes) {
      const height = pixels(node)
      positions.set(node.id, { x, y: cursor + (rowHeight(node) - height) / 2, height })
      cursor += rowHeight(node) + gap
    }
  }
  if (center) positions.set(center.id, { x: w / 2, y: top + (body - band) / 2, height: band })

  const offsets = (start: 'from' | 'to', end: 'from' | 'to') => {
    const cursor = new Map<string, number>()
    const result = new Map<string, number>()
    for (const link of [...data.links].sort((a, b) => positions.get(a[end])!.y - positions.get(b[end])!.y)) {
      const id = link[start]
      const y = cursor.get(id) ?? positions.get(id)!.y
      result.set(link.id, y)
      cursor.set(id, y + pixels(link))
    }
    return result
  }
  const starts = offsets('from', 'to'), ends = offsets('to', 'from')
  const drawSide = (nodes: typeof left) => nodes.map(node => {
    const { x, y, height } = positions.get(node.id)!
    const mid = y + height / 2
    const left = node.side === 'left'
    const share = shareLabel(node)
    return <ChartPoint key={node.id} label={caption(node.label)} value={readout(node, share)}>
      <rect x={x - bar / 2} y={y} width={bar} height={height} fill={color[node.token]}/>
      <rect x={x - bar / 2} y={mid - labelHeight / 2} width={bar} height={labelHeight} fill="transparent"/>
      <text x={x + (left ? -14 : 14)} y={mid - 2} textAnchor={left ? 'end' : 'start'}
        className="text-min" fill="var(--color-ink)">{caption(node.label)}</text>
      <text x={x + (left ? -14 : 14)} y={mid + 13} textAnchor={left ? 'end' : 'start'}
        className="text-min tnum" fill="var(--color-ink-2)">
        <tspan>{value(node)}</tspan>
        {share !== null && <tspan dx="8">{t(`占 ${share}`, share)}</tspan>}
      </text>
    </ChartPoint>
  })
  return <ChartBox w={w} h={h} minReadableWidth={w} scrollLabel={t(label + '图表', label + ' chart')}>
    <svg viewBox={`0 0 ${w} ${h}`} className="block h-full w-full" role="img" aria-label={label} data-chart-kind="flow">
      {data.links.map(link => {
        const x0 = positions.get(link.from)!.x + bar / 2, x1 = positions.get(link.to)!.x - bar / 2
        const y0 = starts.get(link.id)!, y1 = ends.get(link.id)!, mid = (x0 + x1) / 2
        const thickness = pixels(link)
        const path = `M ${x0} ${y0} C ${mid} ${y0} ${mid} ${y1} ${x1} ${y1} V ${y1 + thickness} C ${mid} ${y1 + thickness} ${mid} ${y0 + thickness} ${x0} ${y0 + thickness} Z`
        return <ChartPoint key={link.id} label={caption(link.label)} value={readout(link)}>
          <path d={path} data-flow-from={link.from} data-flow-to={link.to} fill={color[link.token]} opacity=".38"/>
        </ChartPoint>
      })}
      {drawSide(left)}
      {drawSide(right)}
      {center && <ChartPoint label={t(center.label, center.label === '实际收付' ? 'Cash activity' : 'Funds')} value={center.amount.display}>
        <rect x={w / 2 - bar / 2} y={positions.get(center.id)!.y} width={bar} height={band} fill={color[center.token]}/>
        <text x={w / 2} y="25" textAnchor="middle" className="text-min" fill="var(--color-ink)">
          <tspan>{t(center.label, center.label === '实际收付' ? 'Cash activity' : 'Funds')}</tspan>
          <tspan dx="8" className="tnum">{value(center)}</tspan>
        </text>
      </ChartPoint>}
    </svg>
  </ChartBox>
}

function ExposureChart({ items, label }: { items: ChartReading[]; label: string }) {
  const { t } = useI18n()
  if (!items.length) return <p className="text-sm text-ink-3">{t('暂无可用的币种余额。', 'No currency balances available.')}</p>
  return <figure className="m-0 min-w-0" aria-label={label} data-chart-kind="exposure" data-expo-presentation="list">
    <dl data-expo-values className="m-0 flex min-w-0 flex-col gap-3">{items.map(item => (
      <div key={item.id} data-expo-sign={item.sign} className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,2fr)] items-center gap-x-3 gap-y-1">
        <dt className="break-all text-min text-ink-2">{item.label}</dt>
        <dd className="m-0 min-w-0"><Amount weight="normal" size="table" tone="none"
          overflow="scroll" scrollLabel={t(item.label + '资产减负债', item.label + ' net assets')}>{item.amount.display.replace(' ' + item.amount.unit, '')}</Amount></dd>
        <dd aria-hidden="true" className="m-0 col-span-2 grid h-1.5 grid-cols-2 rounded-pill bg-bg-neutral">
          <span className="flex justify-end">
            {item.sign === 'negative' && <span style={{ width: `${Number(item.share ?? 0) * 100}%`, background: color[item.token] }}/>}
          </span>
          <span>{item.sign === 'positive' && <span className="block h-full"
            style={{ width: `${Number(item.share ?? 0) * 100}%`, background: color[item.token] }}/>}</span>
        </dd>
      </div>
    ))}</dl>
  </figure>
}

export function ReportChart({ chart, label, axisUnit }: { chart: SemanticChart; label: string; axisUnit?: string }) {
  const { locale, t } = useI18n()
  if (!chart.data) {
    const empty = {
      trend: 'No net worth data for this period.',
      returns: 'No monthly return can be calculated for this period.',
      exposure: 'No currency balances for this period.',
      flow: 'No cash activity for this period.',
    }[chart.kind]
    return <p className="text-sm text-ink-3">{t(chart.availability.reason ?? '', empty)}</p>
  }
  if (chart.kind === 'trend') return <LineChart mode="trend" label={label} axisUnit={axisUnit} series={chart.data.series}
    points={chart.data.points.map(p => ({ id: p.id, label: p.label, values: p.values.map(value => value.reading) }))}/>
  if (chart.kind === 'returns') {
    const benchmark = chart.data.points.find(point => point.benchmark)?.benchmark
    const series = [{ id: 'portfolio', label: t('月度收益率', 'Monthly return') }]
    if (benchmark) series.push({ id: 'benchmark', label: locale === 'en' ? `Benchmark ${benchmark.label.replace(/^基准（(.*)）$/, '$1')}` : benchmark.label })
    return <LineChart mode="returns" label={label} series={series}
      points={chart.data.points.map(p => ({ id: p.id, label: p.label, values: benchmark ? [p.portfolio, p.benchmark] : [p.portfolio] }))}/>
  }
  if (chart.kind === 'flow') return <FlowChart data={chart.data} label={label} axisUnit={axisUnit}/>
  return <ExposureChart items={chart.data.items} label={label}/>
}
