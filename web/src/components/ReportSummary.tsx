import { useI18n } from "../i18n"
import { useMemo } from 'react'
import type { DrillCapability, ReportColumn, ReportViewRow } from '../api/reportTypes'
import { Amount } from './Amount'
import { REPORT_ITEM_WIDTH, reportHierarchy, useReportOutline } from './ReportOutline'
import { REPORT_ROWS } from './layout/reportRows'
import { STICKY_CELL, STICKY_HEAD } from './layout/StickyCell'
import { Section, SectionBody, SectionHead } from './layout/Section'
import { ArrowUpRight } from 'lucide-react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table'

export function ReportSummary({ id, title, rows, columns, currency, range, onDrill, contextKey }: {
  id: string; title: string; rows: ReportViewRow[]; columns: ReportColumn[]
  currency: string; range: boolean; onDrill?: (scope: DrillCapability, trigger: HTMLButtonElement) => void
  contextKey: string
}) {
  const { t: uiText, locale } = useI18n()
  rows = rows.filter(row => row.id !== 'Assets:rounding' && row.id !== 'Liabilities:rounding')
  const structure = useMemo(() => reportHierarchy(rows), [rows])
  const outline = useReportOutline(1, 'report-outline:' + contextKey + ':' + id,
    rows.map(row => structure.ancestors(row).length))
  const linkedColumns = new Set(columns.filter(column => rows.some(row => row.drilldowns?.[column.key]?.enabled)).map(column => column.key))
  return <Section id={id}>
    <SectionHead title={title} meta={<span className="sr-only">{currency}</span>}><span className="inline-flex min-h-9 max-w-full items-center">{outline.controls}</span></SectionHead>
    <SectionBody>
      <Table density="reading" scrollLabel={title}>
        <TableHeader><TableRow>
          <TableHead className={STICKY_HEAD}><span className={`block ${REPORT_ITEM_WIDTH}`}>{uiText("项目", "Item")}</span></TableHead>
          {columns.map(column => <TableHead key={column.key} className="min-w-32">
            <time dateTime={column.month} className="block whitespace-nowrap tnum">{locale === 'en' ? column.label : column.month}</time>
            {column.source === 'unavailable' && <span className="block text-min font-normal text-ink-3">{uiText('未提供', 'Unavailable')}</span>}
          </TableHead>)}
          {range && <TableHead className="min-w-32">{uiText("累计", "Total to date")}</TableHead>}
        </TableRow></TableHeader>
        <TableBody>{rows.map(row => {
          const ancestors = structure.ancestors(row)
          if (!ancestors.every((parent, depth) => outline.open(parent, depth))) return null
          const style = REPORT_ROWS[row.role === 'total' ? 'total'
            : row.role === 'section' || row.role === 'subtotal' || row.role === 'check' ? 'subtotal' : 'detail']
          return <TableRow key={row.id} data-report-role={row.role} data-report-row={row.id} className={style.row}>
            <TableCell className={[STICKY_CELL, style.label].join(' ')}>
              <span className={`block ${REPORT_ITEM_WIDTH}`}
                style={{ paddingInlineStart: Math.min(ancestors.length, 4) * 0.75 + 'rem' }}>
                {outline.label(row.id, row.label, ancestors.length, structure.parents.has(row.id), false)}
              </span>
            </TableCell>
            {columns.map(column => {
              const capability = row.drilldowns?.[column.key]
              return <TableCell key={column.key}>
                <span className="inline-flex items-center justify-end gap-1">
                  <Amount value={column.source === 'unavailable' ? null : row.cells[column.key] ?? null} weight={style.weight} />
                  {capability?.enabled && <button type="button" disabled={!onDrill}
                    data-report-drill={JSON.stringify([id, row.id, column.key])}
                    className="inline-flex size-6 shrink-0 items-center justify-center rounded-input text-ink-3 hover:text-forest focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
                    aria-label={uiText(`查看项目构成，${column.month}的${row.label}`, `View breakdown for ${row.label}, ${column.month}`)} title={uiText("查看项目构成", "View breakdown")} onClick={event => onDrill?.(capability, event.currentTarget)}>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </button>}
                  {!capability?.enabled && linkedColumns.has(column.key) && <span aria-hidden="true" className="size-6 shrink-0"/>}
                </span>
              </TableCell>
            })}
            {range && <TableCell><Amount value={row.cumulative} weight={style.weight} /></TableCell>}
          </TableRow>
        })}</TableBody>
      </Table>
      {!rows.length && <p className="py-6 text-sm text-ink-3">{uiText('本期没有可列示项目', 'No report items for this period.')}</p>}
    </SectionBody>
  </Section>
}
