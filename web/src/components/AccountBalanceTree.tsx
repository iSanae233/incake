import { accountRootLabel } from '../lib/ledgerLanguage'
import { useI18n } from "../i18n"
import { useMemo } from 'react'
import type { AccountBalancesView, BalanceNode, ReportDrilldown } from '../api/reportTypes'
import { useViewState } from '../api/useRead'
import { ReportCompleteness } from './ReportCompleteness'
import { ArrowUpRight, ChevronDown } from 'lucide-react'
import { Amount } from './Amount'
import { CollapseChevron } from './Collapse'
import { Banner } from './layout/Banner'
import { FilterSelect } from './layout/FilterSelect'
import { REPORT_ROWS } from './layout/reportRows'
import { STICKY_CELL, STICKY_HEAD, TableIdentity } from './layout/StickyCell'
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem } from './ui/dropdown-menu'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table'

interface AccountBalanceTreeProps {
  data: AccountBalancesView
  scope?: ReportDrilldown | null
  onJournal: (accounts: string[], currency?: string) => void
  onRetry?: () => void
  unit: 'cny' | 'native'
}

export function AccountBalanceTree({ data, scope, onJournal, onRetry, unit }: AccountBalanceTreeProps) {
  const { t: uiText } = useI18n()
  const viewKey = 'balance-tree:' + JSON.stringify([data.start, data.end, data.source, data.archive, scope ?? null])
  const [q, setQ] = useViewState(viewKey + ':q', '')
  const [currency, setCurrency] = useViewState(viewKey + ':currency', '')
  const missingDisplay = data.rows.some(row => !row.display)
  const { byId, hidden, units } = useMemo(() => {
    const byId = new Map(data.rows.map(row => [row.id, row]))
    const childMap = new Map<string, BalanceNode[]>()
    const hidden = new Set<string>()
    // Only leaves carry a currency code. Infer labels from the unfiltered tree, never amounts.
    const units = new Map<string, Set<string>>()
    for (const row of data.rows) {
      if (row.parent_id) {
        const children = childMap.get(row.parent_id) ?? []
        children.push(row)
        childMap.set(row.parent_id, children)
      }
      if (!row.currency) continue
      let node: BalanceNode | undefined = row
      while (node) {
        const codes = units.get(node.id) ?? new Set<string>()
        if (codes.has(row.currency)) break
        codes.add(row.currency)
        units.set(node.id, codes)
        node = node.parent_id === null ? undefined : byId.get(node.parent_id)
      }
    }
    for(const parent of data.rows) {
      const children=childMap.get(parent.id)??[],child=children[0]
      if((parent.kind==='l2'||parent.kind==='attr')&&children.length===1&&child?.kind==='currency'
        &&child.currency&&parent.native&&child.native&&parent.display&&child.display
        &&((parent.account&&parent.account===child.account)||(parent.accounts.length===1&&parent.accounts[0]===child.account))
        &&JSON.stringify(parent.display)===JSON.stringify(child.display)) {
        hidden.add(child.id)
      }
    }
    return {byId,hidden,units}
  },[data.rows])
  const unsupportedScope = Boolean(scope?.group && !scope.accounts?.length && !scope.root)
  const context = JSON.stringify([
    data.start, data.end, data.as_of, data.source, data.archive, scope ?? null, q, currency,
  ])
  const [outline, setOutline] = useViewState<{
    context: string; mode: 'default' | 'all' | 'none'; nodes: Record<string, boolean>
  }>(viewKey + ':outline', { context: '', mode: 'default', nodes: {} })
  const mode = outline.context === context ? outline.mode : 'default'
  const nodes = outline.context === context ? outline.nodes : {}
  const filtering = Boolean(q.trim() || currency || scope)

  const { children, included, partial } = useMemo(() => {
    const included = new Set<string>()
    const accounts = scope?.accounts ? new Set(scope.accounts) : null
    const query = q.trim().toLocaleLowerCase()
    for (const row of data.rows) {
      if (unsupportedScope) continue

      const inScope = accounts?.size
        ? Boolean((row.account !== null && accounts.has(row.account)) || row.accounts.some(a => accounts.has(a)))
        : scope?.root ? row.root === scope.root : accounts === null
      if (!inScope || (currency && row.currency !== currency)) continue
      let current: BalanceNode | undefined = row
      const path = new Map<string, BalanceNode>()
      while (current && !path.has(current.id)) {
        path.set(current.id, current)
        current = current.parent_id === null ? undefined : byId.get(current.parent_id)
      }
      const labels = [...path.values()].map(node => node.label)
      const text = [...labels, row.account, row.currency, ...row.accounts].filter(Boolean).join(' ').toLocaleLowerCase()
      if (query && !text.includes(query)) continue
      for (const id of path.keys()) included.add(id)
    }
    const children = new Set(data.rows.flatMap(row =>
      included.has(row.id) && !hidden.has(row.id) && row.parent_id !== null ? [row.parent_id] : []))
    const partial = data.rows.some(row => row.parent_id && included.has(row.parent_id) && !included.has(row.id))
    return { children, included, partial }
  }, [data.rows, scope, q, currency, unsupportedScope, byId, hidden])

  const isOpen = (row: BalanceNode) => nodes[row.id] ?? (
    mode === 'all' || (mode === 'default' && (filtering || row.kind === 'category'
      || (unit === 'native' && (units.get(row.id)?.size ?? 0) > 1)))
  )
  const visible = data.rows.filter(row => {
    if (!included.has(row.id) || hidden.has(row.id)) return false
    let parent = row.parent_id === null ? undefined : byId.get(row.parent_id)
    const seen = new Set([row.id])
    while (parent && !seen.has(parent.id)) {
      seen.add(parent.id)
      if (!isOpen(parent)) return false
      parent = parent.parent_id === null ? undefined : byId.get(parent.parent_id)
    }
    return true
  })
  const showAdjustment = data.rows.some(row => included.has(row.id) && Boolean(row.display?.cny.bridge))
  const unitColumn = unit === 'native' ? 'text-left @max-[74rem]:hidden' : 'text-left @max-[30rem]:hidden'
  const setMode = (next: 'all' | 'none') => setOutline({ context, mode: next, nodes: {} })

  const columns = ['opening_debit','opening_credit','debit','credit','closing_debit','closing_credit'] as const
  return <section className="space-y-3 min-w-0">
    <h2 className={scope ? "m-0 text-body font-bold" : "sr-only"}>{scope ? uiText("关联科目", "Linked account") : uiText("科目余额表", "Trial balance")}</h2>
    {unsupportedScope && <Banner tone="bad">{uiText("缺少关联科目，请重新选择。", "Select a linked account again.")}</Banner>}
    {missingDisplay && <Banner tone="bad">{uiText("余额不完整。", "Incomplete balances.")}
      {onRetry&&<Button size="sm" variant="outline" className="text-ink-2" onClick={onRetry}>{uiText("刷新", "Refresh")}</Button>}
    </Banner>}
    <ReportCompleteness value={data.completeness} onRetry={onRetry} />
    <div role="search" aria-label={uiText("科目余额筛选", "Filter account balances")} className="flex flex-wrap items-center gap-2">
      <Input size="compact" type="search" aria-label={uiText("搜索科目", "Search accounts")} placeholder={uiText("搜索科目", "Search accounts")}
        value={q} onChange={event=>setQ(event.target.value)} className="w-full sm:w-64" />
      <FilterSelect value={currency} onChange={setCurrency} label={uiText("按原币筛选", "Filter by original currency")} placeholder={uiText("全部币种", "All currencies")}
        items={data.currency_options.map(value=>({value,label:value}))} />
      <DropdownMenu size="compact"><DropdownMenuTrigger render={<Button variant="outline" size="compact" className="text-ink-2"/>}>
        {uiText("展开层级", "Display level")}<ChevronDown className="size-3.5" aria-hidden="true"/>
      </DropdownMenuTrigger><DropdownMenuContent align="end">
        <DropdownMenuItem onClick={()=>setMode('all')}>{uiText("全部展开", "Expand all")}</DropdownMenuItem>
        <DropdownMenuItem onClick={()=>setMode('none')}>{uiText("全部收起", "Collapse all")}</DropdownMenuItem>
      </DropdownMenuContent></DropdownMenu>
      {(q||currency)&&<Button type="button" size="sm" variant="outline" className="text-ink-2" onClick={()=>{setQ('');setCurrency('')}}>{uiText("清除筛选", "Clear filters")}</Button>}
    </div>
    {partial && <p className="m-0 text-min text-ink-3">{uiText("上级科目合计仍包含未显示的明细。", "Parent totals include hidden rows.")}</p>}
    <Table density="reading" scrollLabel={uiText("科目余额表", "Trial balance")}
      className="max-sm:[&_td]:px-2 max-sm:[&_th]:px-2 @max-[30rem]:[&_td:first-child]:py-0.5">
      <TableHeader>
        <TableRow>
          <TableHead rowSpan={2} className={STICKY_HEAD}><TableIdentity width="narrow">{uiText("科目", "Account")}</TableIdentity></TableHead>
          <TableHead rowSpan={2} className={unitColumn}>
            {uiText("原币", "Original currency")}
          </TableHead>
          <TableHead colSpan={2} className="h-8 text-center">{uiText("期初余额", "Opening balance")}</TableHead>
          <TableHead colSpan={2} className="h-8 text-center">{uiText("本期发生", "Period activity")}</TableHead>
          <TableHead colSpan={2} className="h-8 text-center">{uiText("期末余额", "Closing balance")}</TableHead>
          {showAdjustment&&<TableHead rowSpan={2}>{uiText(`折算调整（${data.currency}）`, `Translation adjustment (${data.currency})`)}</TableHead>}
          <TableHead rowSpan={2}>{uiText("明细", "Details")}</TableHead>
        </TableRow>
        <TableRow>{columns.map((key,index)=><TableHead key={key} className="h-8 min-w-20 sm:min-w-24">{index%2===0?uiText("借方", "Debit"):uiText("贷方", "Credit")}</TableHead>)}</TableRow>
      </TableHeader>
      <TableBody>{visible.map(row=>{
        const role=row.kind==='category'?'total':row.kind==='l1'?'subtotal':'detail'
        const appearance=REPORT_ROWS[role],expandable=children.has(row.id)
        const accounts=row.accounts.length?[...new Set(row.accounts)]:row.account?[row.account]:[]
        const codes = units.get(row.id)
        const currency = codes?.size === 1 ? codes.values().next().value : undefined
        const mixed = (codes?.size ?? 0) > 1
        const unitLabel = mixed && unit === 'native' ? uiText('多币种', 'Multiple') : currency
        const money = unit === 'cny' ? row.display?.cny : currency ? row.display?.native : null
        const displayLabel = row.kind === 'category' ? accountRootLabel(row.root, row.label, uiText) : row.label
        return <TableRow key={row.id} data-balance-id={row.id} data-balance-kind={row.kind} data-report-role={role} className={appearance.row}>
          <TableCell className={[STICKY_CELL,appearance.label].join(' ')}>
            <TableIdentity width="narrow"><span className={'flex min-w-0 items-center gap-x-1' + (unit === 'native' ? ' flex-wrap' : ' @max-[30rem]:flex-wrap')} style={{paddingInlineStart:Math.min(Math.max(row.depth,0),4)*8}}>
              {expandable?<button type="button" aria-expanded={isOpen(row)} aria-label={isOpen(row) ? uiText('收起' + row.label, 'Collapse ' + displayLabel) : uiText('展开' + row.label, 'Expand ' + displayLabel)}
                title={displayLabel} className="inline-flex min-w-0 items-center gap-1 whitespace-normal rounded-input text-left focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
                onClick={()=>setOutline({context,mode,nodes:{...nodes,[row.id]:!isOpen(row)}})}>
                <CollapseChevron open={isOpen(row)} className="size-3.5 shrink-0"/><span className="min-w-0 [overflow-wrap:anywhere]">{displayLabel}</span>
              </button>:<span className="min-w-0 pl-4 [overflow-wrap:anywhere]" title={displayLabel}>{displayLabel}</span>}
              {unitLabel && unitLabel !== displayLabel && (unit==='native' || unitLabel!==data.currency) && <span className={'text-min font-normal text-ink-3 ' + (unit==='native'?'@[74rem]:hidden':'@[30rem]:hidden')}>{unit==='native'?unitLabel:uiText('原币 '+unitLabel,'Original '+unitLabel)}</span>}
              {row.closed&&<span className="shrink-0 text-tiny font-normal text-ink-3">{uiText("已关闭", "Closed")}</span>}
              {!row.complete&&<span className="shrink-0 text-tiny text-warn">{uiText("资料不足", "Insufficient data")}</span>}
            </span></TableIdentity>
          </TableCell>
          <TableCell className={unitColumn}>{unitLabel === displayLabel ? null : unitLabel ?? '—'}</TableCell>
          {columns.map(key=><TableCell key={key}><Amount value={money?.[key]??null} unit={unit==='native'?currency:data.currency} weight={appearance.weight}/></TableCell>)}
          {showAdjustment&&<TableCell><Amount value={row.display?.cny.bridge??null} weight={appearance.weight}/></TableCell>}
          <TableCell>{accounts.length?<button type="button" aria-label={uiText('查看'+row.label+'序时账', `View journal for ${displayLabel}`)} title={uiText("查看序时账", "View journal")}
            className="inline-flex size-6 items-center justify-center rounded-input text-ink-3 hover:text-forest focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
            onClick={()=>onJournal(accounts,row.kind==='currency'?currency:undefined)}><ArrowUpRight className="size-3.5" aria-hidden="true"/></button>:'—'}</TableCell>
        </TableRow>
      })}
      {!visible.length&&<TableRow><TableCell colSpan={9+(showAdjustment?1:0)} className="py-4 text-center text-ink-3">{uiText("没有匹配的科目", "No matching accounts")}</TableCell></TableRow>}
      </TableBody>
    </Table>
  </section>
}
