import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { VoucherButton } from './corrections/VoucherDetails'
import type { JournalLine } from '../api/types'
import { useReadRefresh, useViewState } from '../api/useRead'
import { formatSourceAmount, isPostingQuantity } from '../lib/presentation/amount'
import { Amount } from './Amount'
import { EntryTags } from './EntryTags'
import { VoucherChip } from './VoucherChip'
import { ChoiceGroup } from './ChoiceGroup'
import { JournalText } from './JournalText'
import { FilterSelect } from './layout/FilterSelect'
import { STICKY_CELL, STICKY_HEAD } from './layout/StickyCell'
import { SectionBody } from './layout/Section'
import { Pager, CLIENT_PAGE_SIZES, PAGE_ALL } from './Pager'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from './ui/popover'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table'
import './journal.css'

type JournalMonth = { m: string; rows: JournalLine[] }
type JournalEntry = { month: string; row: JournalLine; key: string }
function journalAccountName(row: Pick<JournalLine, 'l1' | 'l2' | 'cat'>) {
  const names = [...new Set([row.l1, row.l2].filter(Boolean))]
  return names.length ? names.join(' ') : [row.cat, '中文名未提供'].filter(Boolean).join(' ')
}

function PostingVoucher({ row }: { row: JournalLine }) {
  return row.voucher_ref
    ? <VoucherButton reference={row.voucher_ref} label={<VoucherChip decorated={false}>{row.voucher}</VoucherChip>} className="px-1"/>
    : <VoucherChip>{row.voucher}</VoucherChip>
}

function PostingParty({ row }: { row: JournalLine }) {
  const { t: uiText } = useI18n()
  const payee = row.payee_full ?? row.payee
  const narration = row.narration_full ?? row.narration
  const separateNarration = narration !== payee ? narration : ''
  const text = [payee, separateNarration].filter(Boolean).join('\n')
  return <JournalText label={uiText("对方与摘要", "Counterparty and memo")} preview={text} copyText={text}
    unavailable={row.payee_full === undefined || row.narration_full === undefined}
    previewContent={<><span className="font-bold">{payee}</span>{payee && separateNarration && '\n'}{separateNarration}</>}/>
}

const POSTING_SIDES = [
  { key: 'dr', label: '借方金额' },
  { key: 'cr', label: '贷方金额' },
] as const
type PostingSide = typeof POSTING_SIDES[number]

function postingValue(row: JournalLine, side: PostingSide) {
  const raw = row[`${side.key}_raw`]
  const value = row[side.key]
  const unit = row.ccy
  return { raw, value, unit, quantity: isPostingQuantity(unit), available: raw === undefined ? value != null : raw !== null }
}

function PostingAmountDetails({ row, sides, children, pinned = false }: {
  row: JournalLine; sides: readonly PostingSide[]; children: ReactNode; pinned?: boolean
}) {
  const { t: uiText } = useI18n()
  const details = useRef<HTMLDivElement>(null)
  const [copyStatus, setCopyStatus] = useState('')
  const copy = async (side: PostingSide) => {
    const { raw, unit, quantity } = postingValue(row, side)
    const value = typeof raw === 'string' ? formatSourceAmount(raw, unit, quantity)
      : details.current?.querySelector(`[data-copy-value="${side.key}"]`)?.textContent
    if (!value) return
    try {
      await navigator.clipboard.writeText(value)
      setCopyStatus(uiText('已复制' + side.label, side.key === 'dr' ? 'Debit amount copied' : 'Credit amount copied'))
    } catch {
      setCopyStatus(uiText('无法自动复制，可选择上方金额', 'Could not copy. Select the amount above.'))
    }
  }
  return <Popover onOpenChange={open => { if (open) setCopyStatus('') }}>
    <PopoverTrigger className={pinned ? 'journal-pinned-amount' : 'journal-amount-trigger'}>
      {children}
    </PopoverTrigger>
    <PopoverContent align="start" className="w-[min(26rem,calc(100vw-2rem))]">
      <PopoverTitle>{uiText("分录金额", "Posting amount")}</PopoverTitle>
      <div ref={details} className="mt-3 space-y-3">
        {sides.filter(side => postingValue(row, side).available).map(side => {
          const { raw, value, unit, quantity } = postingValue(row, side)
          return <div key={side.key}>
            <div className="text-min text-ink-3">{uiText(side.label, side.key === 'dr' ? 'Debit amount' : 'Credit amount')}</div>
            <div className="journal-amount-detail mt-1 select-text">
              <span data-copy-value={side.key}><Amount value={value} raw={raw} unit={unit} quantity={quantity} align="none"/></span>{' '}
              <span data-journal-detail-unit className="text-min text-ink-3">{row.ccy}</span>
            </div>
            <Button size="sm" variant="outline" className="mt-2" onClick={() => { void copy(side) }}>{uiText('复制' + side.label, side.key === 'dr' ? 'Copy debit amount' : 'Copy credit amount')}</Button>
          </div>
        })}
        <span role="status" className="text-min text-ink-3">{copyStatus}</span>
      </div>
    </PopoverContent>
  </Popover>
}

function PostingValue({ row, side, review = false }: {
  row: JournalLine; side: PostingSide; review?: boolean
}) {
  const { t } = useI18n()
  const { raw, value, unit, quantity, available } = postingValue(row, side)
  const empty = !available && POSTING_SIDES.some(other => postingValue(row, other).available)
  const amount = <span data-journal-amount-value><Amount value={value} raw={raw} unit={unit} quantity={quantity}/></span>
  return <TableCell role="cell" data-journal-number={side.key} data-journal-empty={empty || undefined}
    data-journal-direction={side.key === 'dr' ? t('借方', 'Debit') : t('贷方', 'Credit')}>
    {available ? <PostingAmountDetails row={row} sides={[side]}>
      {amount}
      {review && <span data-journal-inline-unit>{row.ccy}</span>}
    </PostingAmountDetails> : amount}
  </TableCell>
}

const textCell = 'text-left whitespace-normal [overflow-wrap:anywhere]'

function JournalTable({ rows, voucherMap, complete }: {
  rows: JournalEntry[]; complete: boolean; voucherMap: Map<string, string>
}) {
  const { t: uiText } = useI18n()
  if (!complete) return <Table density="reading" scrollLabel={uiText("序时账", "Journal")} containerClassName="[overflow-anchor:none]" className="journal-review [&_tbody_td]:align-top" role="table" data-journal-view="review">
    <TableHeader role="rowgroup"><TableRow role="row">
      <TableHead role="columnheader" scope="col" className="text-left">{uiText("日期", "Date")}</TableHead>
      <TableHead role="columnheader" scope="col" className={STICKY_HEAD}>{uiText("凭证号", "Entry no.")}</TableHead>
      <TableHead role="columnheader" scope="col" className="text-left">{uiText("对方 / 摘要", "Counterparty / memo")}</TableHead>
      <TableHead role="columnheader" scope="col" className="text-left">{uiText("科目", "Account")}</TableHead>
      <TableHead role="columnheader" scope="col">{uiText("借方", "Debit")}</TableHead>
      <TableHead role="columnheader" scope="col">{uiText("贷方", "Credit")}</TableHead>
      <TableHead role="columnheader" scope="col" className="text-left">{uiText("单位", "Unit")}</TableHead>
    </TableRow></TableHeader>
    <TableBody role="rowgroup">{rows.map(({ row, month, key }) => {
      const account = journalAccountName(row)
      return <TableRow key={key} role="row" data-journal-month={month} data-journal-key={key}>
        <TableCell role="cell" className="text-left text-ink-3 tnum">{row.date}</TableCell>
        <TableCell role="cell" className={STICKY_CELL} data-journal-field="voucher"><PostingVoucher row={row}/></TableCell>
        <TableCell role="cell" className={textCell} data-journal-field="party"><PostingParty row={row}/></TableCell>
        <TableCell role="cell" className={textCell + ' text-ink-2'} data-journal-field="account" data-journal-account>
          <JournalText label={uiText("科目", "Account")} preview={account} copyText={account}/>
        </TableCell>
        {POSTING_SIDES.map(side => <PostingValue key={side.key} row={row} side={side} review/>)}
        <TableCell role="cell" className="text-left" data-journal-number="ccy"><span>{row.ccy}</span></TableCell>
      </TableRow>
    })}</TableBody>
  </Table>
  return <Table density="reading" scrollLabel={uiText("完整序时账字段", "All journal fields")} containerClassName="[overflow-anchor:none]" className="journal-complete [&_tbody_td]:align-top" data-journal-view="complete">
    <TableHeader>
      <TableRow>
        <TableHead className={STICKY_HEAD}>{uiText("凭证号", "Entry no.")}</TableHead>
        <TableHead className="text-left">{uiText("日期", "Date")}</TableHead>
        <TableHead className="text-left">{uiText("渠道", "Channel")}</TableHead>
        <TableHead className="text-left">{uiText("对方", "Counterparty")}</TableHead>
        <TableHead className="text-left">{uiText("摘要", "Memo")}</TableHead>
        <TableHead className="text-left">{uiText("类别", "Category")}</TableHead>
        <TableHead className="text-left">{uiText("一级科目", "Account group")}</TableHead>
        <TableHead className="text-left">{uiText("二级科目", "Subaccount")}</TableHead>
        <TableHead className="text-left">{uiText("完整科目路径", "Full account path")}</TableHead>
        <TableHead>{uiText("借方", "Debit")}</TableHead>
        <TableHead>{uiText("贷方", "Credit")}</TableHead>
        <TableHead className="text-left">{uiText("单位", "Unit")}</TableHead>
        <TableHead className="text-left">{uiText("标签", "Tags")}</TableHead>
      </TableRow>
    </TableHeader>
    <TableBody>{rows.map(({ row, month, key }) => {
      const payee = row.payee_full ?? row.payee
      const narration = row.narration_full ?? row.narration
      return <TableRow key={key} data-journal-month={month} data-journal-key={key}>
        <TableCell className={STICKY_CELL} data-journal-field="voucher">
          <div className="w-[min(8rem,28cqw)] min-w-20 whitespace-normal [overflow-wrap:anywhere]">
            <PostingVoucher row={row}/>
            {row.entry_id && <div className="mt-1 text-min text-ink-3">
              <JournalText label={uiText("条目 ID", "Entry ID")} preview={row.entry_id} copyText={row.entry_id}/>
            </div>}
            {POSTING_SIDES.some(side => postingValue(row, side).available) &&
              <PostingAmountDetails row={row} sides={POSTING_SIDES} pinned>{uiText("查看金额", "View amount")}</PostingAmountDetails>}
          </div>
        </TableCell>
        <TableCell className="text-left tnum">{row.date}</TableCell>
        <TableCell className={textCell}><div className="w-32">
          <JournalText label={uiText("渠道", "Channel")} preview={row.channel} copyText={row.channel}/>
        </div></TableCell>
        <TableCell className={textCell}><div className="w-40">
          <JournalText label={uiText("对方", "Counterparty")} preview={payee} copyText={payee} unavailable={row.payee_full === undefined}/>
        </div></TableCell>
        <TableCell className={textCell}><div className="w-56">
          <JournalText label={uiText("摘要", "Memo")} preview={narration} copyText={narration} unavailable={row.narration_full === undefined}/>
        </div></TableCell>
        <TableCell className="text-left">{row.cat}</TableCell>
        <TableCell className={textCell}><div className="w-40">
          <JournalText label={uiText("一级科目", "Account group")} preview={row.l1} copyText={row.l1}/>
        </div></TableCell>
        <TableCell className={textCell}><div className="w-40">
          <JournalText label={uiText("二级科目", "Subaccount")} preview={row.l2} copyText={row.l2}/>
        </div></TableCell>
        <TableCell className={textCell}><div className="w-64">
          <JournalText label={uiText("科目路径", "Account path")} preview={row.acct} copyText={row.acct}/>
        </div></TableCell>
        {POSTING_SIDES.map(side => <PostingValue key={side.key} row={row} side={side}/>)}
        <TableCell className="text-left" data-journal-number="ccy">{row.ccy}</TableCell>
        <TableCell className="text-left">
          <EntryTags tags={row.tags} counterpartVoucher={row.reversal_pair ? voucherMap.get(month + ':' + row.reversal_pair) ?? null : null}/>
        </TableCell>
      </TableRow>
    })}</TableBody>
  </Table>
}

export function Journal({ months, contextKey, initialAccounts = [], initialUnit = '', id = 'stmt-journal', actions }: {
  months: JournalMonth[]; contextKey: string; initialAccounts?: string[]; initialUnit?: string; id?: string; actions?: ReactNode
}) {
  const { t: uiText } = useI18n()
  const [presentation, setPresentation] = useViewState<'review' | 'complete'>('journal.presentation', 'review')
  const reader = useRef<HTMLDivElement>(null)
  const readingPoint = useRef<{ context: string; basis: JournalMonth[]; view: string; key: string; offset: number; left: number; windowOffset: number | null } | null>(null)
  const captureReading = () => {
    const viewport = reader.current?.querySelector<HTMLElement>('[data-slot=table-container]')
    const header = viewport?.querySelector('thead')?.getBoundingClientRect()
    const visibleTop = Math.max(viewport?.getBoundingClientRect().top ?? 0, header && header.height > 1 ? header.bottom : 0)
    const first = [...(viewport?.querySelectorAll<HTMLElement>('[data-journal-key]') ?? [])]
      .find(row => row.getBoundingClientRect().bottom > visibleTop + 1)
    if (viewport && first) {
      const rect = viewport.getBoundingClientRect()
      readingPoint.current = { context: contextKey, basis: months, view: presentation, key: first.dataset.journalKey!, offset: first.getBoundingClientRect().top - rect.top,
        left: viewport.scrollLeft, windowOffset: rect.top < innerHeight && rect.bottom > 72 ? rect.top : null }
    }
  }
  useReadRefresh(captureReading, true)
  useEffect(() => {

    const cancel = () => { readingPoint.current = null }
    const key = (event: KeyboardEvent) => { if (['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(event.key)) cancel() }
    window.addEventListener('wheel', cancel, { passive: true })
    window.addEventListener('touchstart', cancel, { passive: true })
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('wheel', cancel); window.removeEventListener('touchstart', cancel); window.removeEventListener('keydown', key) }
  }, [])
  const changePresentation = (next: 'review' | 'complete') => {
    captureReading()
    setPresentation(next)
  }
  const entries = useMemo(() => {
    const occurrences = new Map<string, number>()
    return months.flatMap(month => month.rows.map(row => {
      const base = month.m + ':' + (row.entry_id ?? row.voucher) + ':' + row.line
      const occurrence = occurrences.get(base) ?? 0; occurrences.set(base, occurrence + 1)
      return { month: month.m, row, key: base + ':' + occurrence }
    }))
  }, [months])
  const voucherMap = useMemo(() => new Map(entries.filter(e => e.row.entry_id)
    .map(e => [e.month + ':' + e.row.entry_id, e.row.voucher])), [entries])
  const accountNames = new Map(entries.map(e => [e.row.acct, journalAccountName(e.row)]))
  const kinds = [...new Set(entries.map(e => e.row.cat).filter(Boolean))]
  const units = useMemo(() => [...new Set(entries.map(e => e.row.ccy).filter(Boolean))].sort(), [entries])
  // A cost balance may represent shares. Their posting unit is not the cost currency.
  const narrow = initialUnit && !entries.some(({row}) => initialAccounts.includes(row.acct)
    && row.ccy !== initialUnit && isPostingQuantity(row.ccy))
  const [filters, setFilters] = useViewState('journal:' + contextKey + ':' + JSON.stringify([initialAccounts,initialUnit]), {
    q: '', accounts: initialAccounts, unit: narrow ? initialUnit : '', kind: '', order: 'asc', page: 1, size: 20,
  })
  const unitOptions = filters.unit && !units.includes(filters.unit) ? [filters.unit, ...units] : units
  const query = filters.q.trim().toLocaleLowerCase()
  const filtered = entries.filter(({ row }) =>
    (!filters.accounts.length || filters.accounts.includes(row.acct)) && (!filters.kind || row.cat === filters.kind)
    && (!filters.unit || row.ccy === filters.unit)
    && (!query || [row.ccy,row.voucher,row.entry_id,row.date,row.payee_full ?? row.payee,row.narration_full ?? row.narration,row.acct,row.l1,row.l2,row.channel]
      .join(' ').toLocaleLowerCase().includes(query)))
    .sort((a,b) => {
      const direction = filters.order === 'asc' ? 1 : -1
      const voucherOrder = a.row.date.localeCompare(b.row.date) || a.month.localeCompare(b.month)
        || a.row.voucher.localeCompare(b.row.voucher)

      return direction * voucherOrder || a.row.line - b.row.line
    })
  const all = filters.size === PAGE_ALL
  const pages = all ? 1 : Math.max(1, Math.ceil(filtered.length / filters.size))
  const page = Math.min(filters.page, pages)
  const rows = all ? filtered : filtered.slice((page - 1) * filters.size, page * filters.size)
  useLayoutEffect(() => {
    const point = readingPoint.current
    if (!point) return
    if (point.context !== contextKey) { readingPoint.current = null; return }
    if (point.basis === months && point.view === presentation) return
    const index = filtered.findIndex(entry => entry.key === point.key)
    const target = all || index < 0 ? page : Math.floor(index / filters.size) + 1
    if (target !== page) { setFilters(old => ({ ...old, page: target })); return }
    const viewport = reader.current?.querySelector<HTMLElement>('[data-slot=table-container]')
    const row = reader.current?.querySelector<HTMLElement>('[data-journal-key="' + CSS.escape(point.key) + '"]')
    if (viewport && row) {
      viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top - point.offset
      viewport.scrollLeft = point.left
      if (point.windowOffset !== null) window.scrollBy({ top: viewport.getBoundingClientRect().top - point.windowOffset, behavior: 'instant' })
    }
    readingPoint.current = null
  }, [months, presentation, page, contextKey])
  const change = (value: Partial<typeof filters>) => { readingPoint.current = null; setFilters(old => ({ ...old, ...value, page: 1 })) }
  return <section id={id} tabIndex={-1} aria-label={uiText("序时账", "Journal")} className="min-w-0 focus:outline-none">
    <h2 className="sr-only">{uiText("序时账", "Journal")}</h2>
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-min text-ink-3">{filtered.length ? uiText(`${filtered.length} 条序时分录`, `${filtered.length} journal ${filtered.length === 1 ? "line" : "lines"}`) : uiText("序时账", "Journal")}</span>
      <div className="ml-auto flex flex-wrap items-center gap-2">
        {actions}
        <ChoiceGroup label={uiText("序时账视图", "Journal view")} value={presentation}
          options={[{value:'review',label:uiText('核对视图', 'Review')},{value:'complete',label:uiText('完整字段', 'All columns')}]}
          onChange={value => changePresentation(value as 'review' | 'complete')} />
      </div>
    </div>
    <SectionBody>
      <div className="mb-3 flex flex-wrap items-center gap-2" role="search" aria-label={uiText("序时账筛选", "Filter journal")}>
        <Input type="search" aria-label={uiText("搜索序时账", "Search journal")} placeholder={uiText("凭证号、对方、摘要或单位", "Entry no., payee, memo or unit")} size="compact"
          value={filters.q} onChange={event => change({q:event.target.value})} className="w-full sm:w-64" />
        <FilterSelect value={filters.accounts.length === 1 ? filters.accounts[0]! : ''}
          className="min-w-24 max-w-full flex-1 sm:max-w-44" label={uiText("科目", "Account")} wrapLabels
          selectedLabel={filters.accounts.length === 1 ? accountNames.get(filters.accounts[0]!) ?? uiText('关联科目', 'Linked account') : undefined}
          placeholder={filters.accounts.length > 1 ? uiText('关联科目 ' + filters.accounts.length + ' 个', `${filters.accounts.length} linked accounts`) : uiText("科目", "Account")}
          items={[...accountNames].map(([value,name]) => ({value,label:name === value ? name : name + ' ' + value}))}
          onChange={account => change({accounts:account?[account]:[]})} />
        {filters.accounts.length > 0 && <Button variant="outline" className="text-ink-2" size="sm" onClick={() => change({accounts:[]})}>{uiText("清除科目筛选", "Clear account filter")}</Button>}
        <FilterSelect value={filters.kind} className="min-w-20 max-w-full flex-1 sm:max-w-36" label={uiText("科目类型", "Account type")} placeholder={uiText("类型", "Type")}
          items={kinds.map(value=>({value,label:value}))} onChange={kind=>change({kind})} />
        {unitOptions.length > 1 && <FilterSelect value={filters.unit} className="w-fit min-w-24 max-w-full"
          label={uiText("分录单位", "Posting unit")} placeholder={uiText("全部单位", "All units")}
          items={unitOptions.map(value => ({ value, label: value }))} onChange={unit => change({ unit })} />}
        <FilterSelect value={filters.order} className="w-fit min-w-24 max-w-full sm:w-36" placeholder={uiText("日期顺序", "Date order")}
          items={[{value:'asc',label:uiText('日期从早到晚', 'Oldest first')},{value:'desc',label:uiText('日期从晚到早', 'Newest first')}]}
          onChange={order=>change({order:order||'asc'})} />
      </div>
      <div ref={reader}><JournalTable rows={rows} voucherMap={voucherMap} complete={presentation === 'complete'} /></div>
      {!filtered.length && <p className="py-4 text-sm text-ink-3">{entries.length ? uiText("没有符合筛选的分录", "No matching entries") : uiText("本期暂无分录", "No entries for this period")}</p>}
      <Pager page={page} pages={pages} total={filtered.length} size={filters.size} sizes={CLIENT_PAGE_SIZES}
        unit="journalLine" showTotal={false} onPage={next=>{readingPoint.current=null;setFilters(old=>({...old,page:next}))}} onSize={size=>change({size})} topId={id} className="mt-3" />
    </SectionBody>
  </section>
}
