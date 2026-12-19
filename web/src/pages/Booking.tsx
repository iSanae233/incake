import { accountRootLabel } from '../lib/ledgerLanguage'
import { useI18n } from "../i18n"
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'

import { readContext, subscribeReads } from '../api/readCache'
import { useRead, useReadRefresh } from '../api/useRead'
import { ReadNotice } from '../components/ReadNotice'
import { queueApi } from '../api/queue'
import { accountsApi } from '../api/accounts'
import { policyApi } from '../api/policyAssets'
import { ApiError } from '../api/errors'
import { formatSourceAmount, money } from '../lib/presentation/amount'
import { Banner as Alert } from '../components/layout/Banner'
import { MEASURE_ATTR, ROOT_CN } from '../api/labels'
import type {
  AccountsTree, BalancesResp, BookAccount, BookingState,
  DurableItem, RegistryAccount, SaveResult, TreeNode, Vocab,
} from '../api/types'
import {
  AccountActionButtons, AccountActionDialogs, type Act, type ActiveAct,
} from '../components/AccountActions'
import { isManageableSubject } from '../lib/accountDirectory'
import { focusNavigationAnchor } from '../lib/scroll'
import {
  BalanceAmount, BalanceBasisNote, CcyBreakdown,
} from '../components/BalanceAmount'
import { Collapse, CollapseChevron } from '../components/Collapse'
import { NewCategoryDialog } from '../components/NewCategoryDialog'
import { CounterpartyLinkAction } from '../components/CounterpartyLinkAction'
import { BASE, navigate, useQueryParam } from '../router'
import {
  Section, SectionBody, SectionHead, SECTION_GAP,
} from '../components/layout/Section'
import { MONTH_RE, MonthInput, localMonth } from '../components/MonthInput'
import { DateInput } from '../components/DateInput'
import { Pager, usePaged } from '../components/Pager'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Input } from '../components/ui/input'
import { Field } from '../components/Field'
import { FilterSelect } from '../components/layout/FilterSelect'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '../components/ui/select'
import {
  Tabs, TabsContent, TabsList, TabsTrigger,
} from '../components/ui/tabs'
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow, TableText,
} from '../components/ui/table'
import { enterSubmits } from '../lib/form'

const BLANK = {
  account_product: '',
  account: '', currencies: '', cn_l1: '', cn_l2: '',
  date: '', note: '',
}

function fieldOf(e: ApiError): string | null {
  const b = e.body as { field?: string } | null
  return b && typeof b === 'object' ? (b.field ?? null) : null
}

export function BookingPage() {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <WorkspaceBooking key={ledger} />
}

function WorkspaceBooking() {
  const { t: uiText } = useI18n()
  const accountTarget = useQueryParam('account')
  const [st, setSt] = useState<BookingState | null>(null)
  const treeRead = useRead('/api/accounts/tree', accountsApi.accountsTree)

  const [month, setMonth] = useState('')

  const durables = useRead(month ? null : '/api/durables', policyApi.durables)
  const items = !durables.busy && !durables.failure ? durables.data?.items : undefined
  const balanceMonth = useRef(month); balanceMonth.current = month

  const [bal, setBal] = useState<BalancesResp | null>(null)
  const [balErr, setBalErr] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  type Tab = 'accounts' | 'opening' | 'policy'
  const requested = useQueryParam('tab')
  const from = useQueryParam('from')
  const originMonth = useQueryParam('month')
  const initial: Tab = !accountTarget && (requested === 'opening' || requested === 'policy') ? requested : 'accounts'
  const [tab, setTab] = useState<Tab>(initial)
  const [visited, setVisited] = useState(() => new Set<Tab>([initial]))
  const selectTab = (value: string) => {
    const next = value as Tab
    setTab(next)
    setVisited(previous => previous.has(next) ? previous : new Set([...previous, next]))
  }
  useEffect(() => {
    selectTab(initial)
  }, [initial, accountTarget])
  const reload = useCallback(() => (
    queueApi.booking().then(data => { setSt(data); setErr(null) }).catch((error: ApiError) => setErr(error.detail))
  ), [])
  useReadRefresh(() => {
    const requested = month
    return Promise.all([reload(),
      accountsApi.balances(requested || undefined).then(d => { if (balanceMonth.current === requested) { setBal(d); setBalErr(null) } })
        .catch((e: ApiError) => { if (balanceMonth.current === requested) setBalErr(e.detail) }),
    ])
  })
  useEffect(() => { reload() }, [reload])

  useEffect(() => {
    let alive = true
    setBal(null)
    setBalErr(null)

    accountsApi.balances(month || undefined)
      .then((d) => { if (alive) setBal(d) })
      .catch((e: ApiError) => { if (alive) setBalErr(e.detail) })
    return () => { alive = false }
  }, [month])

  if (err && !st) return <ReadNotice error={err} retry={reload} />
  if (!st) return <p className="m-0 py-5 text-sm text-ink-3">{uiText("读取中…", "Loading…")}</p>

  return (
    <div className={SECTION_GAP}>
      <h1 className="sr-only">{uiText("建账登记", "Opening balances")}</h1>

      {from === 'month' && originMonth && /^\d{4}-(0[1-9]|1[0-2])$/.test(originMonth) ?
        <Button variant="link" className="self-start" onClick={() => navigate(`${BASE}/month/${originMonth}?step=3`)}>{uiText("返回月末结账", "Back to month-end close")}</Button>
        : (from === 'setup' || from === 'policy') && <Button variant="link" className="self-start"
          onClick={() => navigate(BASE + '/' + from)}>{from === 'setup' ? uiText("返回账户", "Back to accounts") : uiText("返回会计政策", "Back to policies")}</Button>}
      {err && <ReadNotice error={err} retained retry={reload} />}

      <Tabs className="flex-col items-start" value={tab} onValueChange={selectTab}>
        <TabsList className="h-10 shrink-0">
          <TabsTrigger className="px-2 sm:px-4" value="accounts">{uiText("科目登记", "Accounts")}</TabsTrigger>
          <TabsTrigger className="px-2 sm:px-4" value="opening">{uiText("期初余额", "Opening balances")}</TabsTrigger>
          <TabsTrigger className="px-2 sm:px-4" value="policy">{uiText("准则确认", "Basis")}</TabsTrigger>
        </TabsList>
        <TabsContent value="accounts" keepMounted className="min-w-0 w-full pt-3">
          <div className={SECTION_GAP}>
            <AccountsTab st={st} tree={treeRead.data} items={items} accountTarget={accountTarget}
                         treeError={treeRead.failure ?? treeRead.error} retryTree={treeRead.retry}
                         durableNotice={!month && durables.failure ? (
                           <ReadNotice error={durables.failure} retry={durables.retry} />
                         ) : null}
                         bal={bal?.requested_month === (month || null) ? bal : null} balErr={balErr}
                         month={month} onMonth={setMonth}
                         onSaved={reload} />
          </div>
        </TabsContent>
        <TabsContent value="opening" keepMounted className="min-w-0 w-full pt-3">
          {visited.has('opening') && <OpeningTab st={st} onSaved={reload} />}
        </TabsContent>
        <TabsContent value="policy" keepMounted className="min-w-0 w-full pt-3">
          {visited.has('policy') && <PolicyTab st={st} onSaved={reload} />}
        </TabsContent>
      </Tabs>
    </div>
  )
}

function Result({ r }: { r: SaveResult }) {
  const { t: uiText } = useI18n()
  if (r.mode === 'written') {
    return (
      <Alert tone="ok">
        {uiText("已保存到", "Saved to")} <code>{r.path}</code>{' '}
        {r.status === 'created' ? uiText(`新增 ${r.count} 条`, `${r.count} added`) : uiText(`已替换整组记录，共 ${r.count} 条`, `Replaced the full set of ${r.count} entries`)}
      </Alert>
    )
  }
  return (
    <div className="flex flex-col gap-2.5">
      <Alert tone="warn">
        {uiText("将以下内容粘贴到", "Paste the text below into")} <code>{r.path}</code>{uiText("，以后可自动保存。", " to enable automatic updates.")}
      </Alert>
      <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded-input
                       border border-line bg-bg-neutral p-3.5 font-mono text-min leading-relaxed text-ink-2">
        {r.snippet}
      </pre>
      <div>
        <Button size="sm" variant="outline"
                onClick={() => navigator.clipboard?.writeText(r.snippet ?? '')}>
          {uiText("复制内容", "Copy text")}
        </Button>
      </div>
    </div>
  )
}

function AccountsTab({
  st, tree, treeError, retryTree, items, durableNotice, accountTarget, bal, balErr, month, onMonth, onSaved,
}: {
  st: BookingState
  tree: AccountsTree | null
  treeError: unknown
  retryTree: () => void
  items?: DurableItem[]
  durableNotice: React.ReactNode
  accountTarget: string | null
  bal: BalancesResp | null
  balErr: string | null
  month: string
  onMonth: (m: string) => void
  onSaved: () => void
}) {
  const { t: uiText } = useI18n()
  const initial = { ...BLANK, currencies: st.functional_currency ?? '' }
  const card = st.account_products?.find(option => option.id === 'credit_card' && option.currencies.length)
  const requestedProduct = useQueryParam('product')
  const cardForm = () => card ? { ...BLANK, account_product: card.id, cn_l1: card.cn_l1, account: card.root + ':' } : initial
  const [form, setForm] = useState(() => requestedProduct === 'credit_card' ? cardForm() : initial)
  const isCard = form.account_product === 'credit_card'
  const units = form.currencies.split(/[,，\s]+/).filter(Boolean)
  const formRef = useRef<HTMLFormElement>(null)
  const [pending, setPending] = useState<typeof BLANK[]>([])
  const [res, setRes] = useState<SaveResult | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [errField, setErrField] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [vocab, setVocab] = useState<Vocab | null>(null)
  const [canCreateCounter, setCanCreateCounter] = useState(false)
  const [vocabError, setVocabError] = useState<string | null>(null)
  const [vocabRequest, setVocabRequest] = useState(0)
  const [category, setCategory] = useState<{ side: 'exp' | 'inc' | 'counter' | null; l1?: string } | null>(null)
  const categoryTrigger = useRef<HTMLElement | null>(null)
  useEffect(() => {
    let current = true
    setVocabError(null)
    accountsApi.accounts().then(value => {
      if (current) {
        setVocab(value.vocab)
        setCanCreateCounter(value.can_create_counter_account === true)
        setVocabError(null)
      }
    }).catch((error: ApiError) => {
      if (current) {
        setCanCreateCounter(false)
        setVocabError(error.detail)
      }
    })
    return () => { current = false }
  }, [vocabRequest])

  const [open, setOpen] = useState(Boolean(card && requestedProduct === 'credit_card') || requestedProduct === 'deposit')
  useEffect(() => {
    if (requestedProduct === 'credit_card' || requestedProduct === 'deposit')
      focusNavigationAnchor(formRef.current?.querySelector('input') ?? null)
  }, [requestedProduct])

  const set = (k: keyof typeof BLANK, v: string) =>
    setForm((f) => ({ ...f, [k]: v }))

  const toDecl = (f: typeof BLANK) => ({
    ...(f.account_product && { account_product: f.account_product }),
    account: f.account.trim(),
    currencies: f.currencies.split(/[,，\s]+/).filter(Boolean),
    cn_l1: f.cn_l1.trim(), cn_l2: f.cn_l2.trim(),
    date: f.date.trim() || (st.accounts.some(row => row.account === f.account.trim() && row.technical_open && row.date === null) ? null : ''), note: f.note.trim(),
  })

  const save = (rows: typeof BLANK[]) => {
    setBusy(true)
    setErr(null)
    setErrField(null)
    queueApi.saveAccounts(rows.map(toDecl))
      .then((r) => { setRes(r); if (r.mode === 'written') { setPending([]); setForm(initial); onSaved() } })
      .catch((e: ApiError) => { setErr(e.detail); setErrField(fieldOf(e)) })
      .finally(() => setBusy(false))
  }

  const allowedSides = (['exp', 'inc'] as const).filter(side => Boolean(vocab?.[side].length))

  const register = (cn_l1: string, node?: TreeNode) => {
    if (!vocab || !allowedSides.length || node && (!node.side || !vocab[node.side].includes(cn_l1))) return
    categoryTrigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setCategory({ side: node?.side ?? (allowedSides.length === 1 ? allowedSides[0]! : null), l1: cn_l1 })
  }

  const technicalDate = st.accounts.some(row => row.account === form.account.trim() && row.technical_open && row.date === null)
  const ready = form.account && form.cn_l1 && (form.date || technicalDate) && form.currencies &&
    (!isCard || (card && form.cn_l2.trim() && form.account.startsWith(card.root + ':') &&
      form.account.trim().length > card.root.length + 1 && units.every(code => card.currencies.includes(code))))

  const current = localMonth()
  const monthLabel = uiText("余额月份", "Balance month")
  const monthFilter = <label className="flex flex-wrap items-center gap-x-2 gap-y-1">
    <span className="text-min text-ink-3">{monthLabel}</span>
    <MonthInput value={month || current} label={monthLabel} max={current} size="compact"
      onChange={value => onMonth(value === current ? '' : value)}/>
  </label>

  return (
    <>
      {vocabError && <Alert tone="bad">{vocabError} <Button size="sm" variant="outline" onClick={() => setVocabRequest(value => value + 1)}>{uiText("重新读取", "Reload")}</Button></Alert>}
      <AccountTree st={st} tree={tree} treeError={treeError} retryTree={retryTree} items={items} accountTarget={accountTarget}
                   historical={Boolean(month)} durableNotice={durableNotice}
                   bal={bal} balErr={balErr} vocab={vocab}
                   monthFilter={monthFilter} basisNote={null}
                   onCreateCounter={canCreateCounter ? trigger => {
                     categoryTrigger.current = trigger
                     setCategory({ side: 'counter' })
                   } : undefined}
                   onRegister={register} onChanged={onSaved} />
      {category && <>
        {!vocab && !vocabError && <p role="status" className="text-min text-ink-3">{uiText("读取类别…", "Loading categories…")}</p>}
        {vocab && <NewCategoryDialog open side={category.side} initialL1={category.l1} vocab={vocab}
          allowedSides={category.side ? undefined : allowedSides} returnFocus={categoryTrigger}
          onOpenChange={value => { if (!value) setCategory(null) }} onCreated={onSaved} />}
      </>}

      <Section id="booking-new">
        {requestedProduct === 'credit_card' && !card &&
          <Alert tone="warn">{uiText('此账本无法登记信用卡。', 'Credit card setup unavailable for this ledger.')}</Alert>}
        <div>
          <SectionHead title={uiText("高级登记", "Advanced setup")}>
            <Button size="sm" variant="outline" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
              {open ? uiText("收起", "Collapse") : uiText("手工登记科目", "Add account manually")}
            </Button>
          </SectionHead>
        </div>

        {!open && !pending.length && !res ? null : (
          <SectionBody className="flex flex-col gap-3">
            {!st.writable.accounts && <p className="m-0 text-min text-ink-3">{uiText("保存后需手动粘贴。", "Paste the text manually after saving.")}</p>}
            {err && !['account','currencies','cn_l1','date'].includes(errField ?? '') && <Alert tone="bad">{err}</Alert>}

            <form ref={formRef} {...enterSubmits(() => save([form]), !ready || busy)}
                  className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {card && <Field label={uiText("账户用途", "Account purpose")}>
                <Select value={isCard ? card.id : 'ordinary'} disabled={busy}
                  items={[{value:'ordinary', label:uiText('普通科目', 'Standard account')}, {value:card.id, label:uiText('信用卡', 'Credit card')}]}
                  onValueChange={product => {
                    if (!product || isCard === (product === card.id)) return
                    setErr(null); setErrField(null)
                    setForm(old => ({ ...old, ...(product === card.id
                      ? { account_product: card.id, account: old.account || card.root + ':', cn_l1: card.cn_l1,
                          currencies: old.currencies === initial.currencies ? '' :
                            [...new Set(units.filter(code => card.currencies.includes(code)))].join(', ') }
                      : { account_product: '', cn_l1: '', account: old.account === card.root + ':' ? '' : old.account }) }))
                  }}>
                  <SelectTrigger className="w-full" aria-label={uiText("账户用途", "Account purpose")}><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ordinary">{uiText('普通科目', 'Standard account')}</SelectItem>
                    <SelectItem value={card.id}>{uiText('信用卡', 'Credit card')}</SelectItem>
                  </SelectContent>
                </Select>
              </Field>}
              <Field label={uiText("科目路径", "Account path")} error={errField === 'account' ? err ?? undefined : undefined}
                hint={isCard && card && !form.account.startsWith(card.root + ':')
                  ? uiText(`请以 ${card.root}: 开头`, `Start with ${card.root}:`) : undefined}>
                <Input placeholder={isCard && card ? card.root + ':Card' : 'Assets:Bank:Account'} value={form.account}
                     className="w-full"
                     onChange={(e) => set('account', e.target.value)} />
              </Field>
              {isCard && card ? <div className="min-w-0 space-y-1">
                <Field label={uiText("结算币种", "Settlement currencies")} error={errField === 'currencies' ? err ?? undefined : undefined}>
                  <FilterSelect className="w-full" size="default" label={uiText("添加结算币种", "Add settlement currency")}
                    placeholder={uiText("添加币种", "Add currency")} value="" disabled={busy || units.length === card.currencies.length}
                    items={card.currencies.filter(code => !units.includes(code)).map(code => ({ value: code, label: code }))}
                    onChange={code => { if (code) set('currencies', [...units, code].join(', ')) }} />
                </Field>
                <div className="flex flex-wrap gap-1">{units.map(code => <Button key={code} type="button" variant="secondary" size="sm"
                  disabled={busy} aria-label={uiText('移除 ' + code, 'Remove ' + code)}
                  onClick={() => set('currencies', units.filter(unit => unit !== code).join(', '))}>{code} ×</Button>)}</div>
              </div> : <Field label={uiText("币种", "Currency")} error={errField === 'currencies' ? err ?? undefined : undefined}>
                <Input placeholder={uiText("币种代码", "Currency code")} value={form.currencies}
                     className="w-full"
                     onChange={(e) => set('currencies', e.target.value)} />
              </Field>}
              <Field label={uiText("一级科目", "Account group")} error={errField === 'cn_l1' ? err ?? undefined : undefined}>
                <Input placeholder={uiText("一级科目 银行存款", "Account group, e.g. Bank deposits")} value={form.cn_l1}
                     className="w-full" readOnly={isCard}
                     onChange={(e) => set('cn_l1', e.target.value)} />
              </Field>
              <Field label={isCard ? uiText("信用卡名称", "Credit card name") : uiText("二级科目", "Subaccount")}>
                <Input value={form.cn_l2}
                     className="w-full"
                     onChange={(e) => set('cn_l2', e.target.value)} />
              </Field>
              <Field label={uiText("实际启用日", "Actual start date")} error={errField === 'date' ? err ?? undefined : undefined}>
                <DateInput label={uiText("实际启用日", "Actual start date")} value={form.date} clearable onChange={value => set('date', value)} />
              </Field>
              <Field label={uiText("备注（选填）", "Note (optional)")}>
                <Input value={form.note} className="w-full"
                     onChange={(e) => set('note', e.target.value)} />
              </Field>
              <details className="sm:col-span-2 lg:col-span-3">
                <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("科目命名规则", "Account naming rules")}</summary>
                <p className="mt-2 mb-0 text-min text-ink-3">{uiText("首段用 Assets、Liabilities、Equity、Income 或 Expenses。各段首字母大写。", "Start with Assets, Liabilities, Equity, Income or Expenses. Capitalize each segment.")}</p>
              </details>
              <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-3">
                <Button type="submit" loading={busy} disabled={!ready}>{uiText("保存科目", "Save account")}</Button>
                <Button type="button" size="sm" variant="outline" disabled={!ready || busy}
                  onClick={() => { setPending(p => [...p, form]); setForm(initial) }}>{uiText("加入批量登记", "Add to batch")}</Button>
              </div>
            </form>

            {pending.length > 0 && (
              <>
                <Table density="reading" scrollLabel={uiText("待登记科目预览", "Preview accounts")}>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="text-left">{uiText("科目", "Account")}</TableHead>
                      <TableHead className="text-left">{uiText("币种", "Currency")}</TableHead>
                      <TableHead className="text-left">{uiText("中文层级", "Chinese account hierarchy")}</TableHead>
                      <TableHead className="text-left">{uiText("开户日", "Opening date")}</TableHead>
                      <TableHead>{uiText("操作", "Actions")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pending.map((p, i) => (
                      <TableRow key={`${p.account}-${i}`}>
                        <TableCell className="text-left"><TableText><code>{p.account}</code></TableText></TableCell>
                        <TableCell className="text-left">{p.currencies}</TableCell>
                        <TableCell className="text-left">
                          <TableText>{p.account_product === 'credit_card' && <span className="mr-2 text-ink-2">{uiText('信用卡', 'Credit card')}</span>}{p.cn_l1}{p.cn_l2 ? ` / ${p.cn_l2}` : ''}</TableText>
                        </TableCell>
                        <TableCell className="text-left tnum">{p.date}</TableCell>
                        <TableCell className="text-left">
                          <Button size="sm" variant="danger"
                                  onClick={() => setPending((x) => x.filter((_, j) => j !== i))}>
                            {uiText("移除", "Remove")}
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <div>
                  <Button loading={busy} onClick={() => save(pending)}>
                    {uiText("保存", "Save")} {pending.length} {uiText("个科目", "accounts")}
                  </Button>
                </div>
              </>
            )}

            {res && <Result r={res} />}
          </SectionBody>
        )}
      </Section>

      <DeletedList deleted={st.deleted} />
    </>
  )
}

interface TreeCtx {

  rows: Map<string, BookAccount>

  items: Map<string, DurableItem>

  bal: BalancesResp | null
  subjects: Map<string, RegistryAccount>
  focusPath: TreeNode[]
  anchor: React.RefObject<HTMLElement | null>
  vocab: Vocab | null
  onRegister: (cn_l1: string, node?: TreeNode) => void
  onAct: (id: string, what: Act) => void
}

function Caret({ open }: { open: boolean }) {
  return <CollapseChevron open={open} className="size-4 text-ink-3" />
}

function itemAmount(n: TreeNode, item: DurableItem | undefined) {
  if (!item) return null
  if (n.label === MEASURE_ATTR.original) return `${money(item.cost)} ${item.ccy}`
  if (n.label === MEASURE_ATTR.accumDep) return `${money(item.accum)} ${item.ccy}`
  return null
}

const COL = {
  ccy: 'hidden text-right text-min text-ink-3 @min-[60rem]/tree:block @min-[60rem]/tree:w-10',
  date: 'text-right text-min text-ink-3 tnum empty:hidden @min-[60rem]/tree:w-24 @min-[60rem]/tree:empty:block',
  amount: 'ml-auto flex min-w-0 max-w-full flex-col items-end empty:hidden @min-[60rem]/tree:ml-0 @min-[60rem]/tree:w-36 @min-[60rem]/tree:empty:flex',
  badge: 'flex justify-end empty:hidden @min-[60rem]/tree:w-16 @min-[60rem]/tree:empty:flex',
  act: 'ml-auto flex min-w-0 flex-wrap items-center justify-end gap-0.5 empty:hidden @min-[60rem]/tree:ml-0 @min-[60rem]/tree:w-52 @min-[60rem]/tree:empty:flex',
} as const

const TRAIL = 'pr-1 @min-[60rem]/tree:pr-75'

function hasAmount(n: TreeNode): n is TreeNode & { account: string } {
  return Boolean(n.account) && n.structural !== true
}

function Node({ n, l1, itemId, ctx }: {
  n: TreeNode

  l1: string

  itemId?: string | null
  ctx: TreeCtx
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(() => ctx.focusPath.includes(n))
  const focused = ctx.focusPath.at(-1) === n
  const kids = n.children
  const row = n.account ? ctx.rows.get(n.account) : undefined
  const ledgerItemId = n.item_id ?? (n.source === 'durables' ? null : itemId)
  const itemBranch = ledgerItemId !== undefined
  const mine = ledgerItemId ? ctx.items.get(ledgerItemId) : undefined

  const own = n.account_id ? ctx.subjects.get(n.account_id) : undefined
  const counterparty = own?.directory?.kind === 'counterparty'
  const actions = own && <AccountActionButtons a={own} onAct={what => ctx.onAct(own.id, what)} />

  const structural = n.structural === true

  const fromLedger = itemBranch && hasAmount(n) ? itemAmount(n, mine) : null

  const head = (
    <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1 text-left @min-[60rem]/tree:flex-nowrap">
      {kids.length > 0 ? <Caret open={open} /> : <span className="size-4 shrink-0" />}
      <span className="flex min-w-0 grow basis-[calc(100%_-_1.75rem)] flex-col gap-y-1 sm:flex-row sm:items-center sm:gap-x-3 @min-[60rem]/tree:basis-0">
        <span className="min-w-0 flex-1">
          <span className={`block wrap-anywhere ${
            n.kind === 'l1' ? 'text-sm font-bold text-ink' : 'text-sm text-ink'}`}>
            {own?.name ?? n.label}
          </span>
          {n.account && (
            <span className="block wrap-anywhere text-tiny text-ink-3">
              <code>{n.account}</code>
            </span>
          )}
        </span>
        {n.kind === 'l1' && (
          <span data-tree-counts className="flex max-w-44 shrink-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 text-min text-ink-3 tnum sm:max-w-none">
            <span className="whitespace-nowrap">{kids[0]?.kind === 'l3' ? uiText(`${kids.length} 件`, `${kids.length} ${kids.length === 1 ? "item" : "items"}`) : uiText(`${kids.length} 个二级科目`, `${kids.length} ${kids.length === 1 ? "subaccount" : "subaccounts"}`)}</span>
          </span>
        )}
      </span>
      {mine && n.kind === 'l3' && (
        <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 text-min text-ink-3 tnum">
          <span>{uiText("购置", "Purchase")} {mine.date}</span>
          <span>{uiText("原值", "Original cost")} {money(mine.cost)} {mine.ccy}</span>
          <span>{uiText("净值", "Net book value")} {money(mine.net)} {mine.ccy}</span>
        </span>
      )}
      {structural && (
        <span className="text-tiny text-ink-3">{uiText("上级科目", "Parent account")}</span>
      )}
      <span className={COL.ccy}>
        {!itemBranch && !structural && row && row.currencies.length === 1 ? row.currencies[0] : ''}
      </span>

      <span className={COL.date} title={row?.technical_open && row.date === null ? uiText("未提供实际启用日", "Actual start date unavailable") : undefined}>{row && !itemBranch ? row.date ?? '—' : ''}</span>

      <span className={COL.amount}>
        {hasAmount(n) && (itemBranch
          ? <span className="text-right text-min font-num text-ink tnum">{fromLedger ?? '—'}</span>
          : <BalanceAmount account={n.account} root={n.root} bal={ctx.bal} />)}
      </span>
      <span className={COL.badge}>
        {n.closed && <Badge variant="mut">{uiText("已停用", "Inactive")}</Badge>}
      </span>

      <span className={COL.act}>
        {counterparty ? <span className="hidden items-center gap-0.5 sm:flex">{actions}</span> : actions}
      </span>
    </span>
  )

  return (
    <li data-booking-target-branch={focused || undefined}>
      {kids.length > 0 ? (
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
                ref={focused ? element => { ctx.anchor.current = element } : undefined}
                data-tree-row data-booking-target={focused || undefined}
                className="flex min-h-11 w-full items-center rounded-input px-1 py-1 transition-colors hover:bg-bg-neutral">
          {head}
        </button>
      ) : (
        <div data-tree-row data-booking-target={focused || undefined}
             ref={focused ? element => { ctx.anchor.current = element } : undefined} tabIndex={focused ? -1 : undefined}
             className="flex min-h-11 items-center rounded-input px-1 py-1 focus-visible:ring-3 focus-visible:ring-bright">
          {head}
        </div>
      )}

      {counterparty && <div className="sticky left-0 ml-8 flex w-fit flex-wrap gap-1 pb-2 sm:hidden">
        {actions}
      </div>}

      {hasAmount(n) && !itemBranch && (
        <span className={`block ${TRAIL}`}>
          <CcyBreakdown account={n.account} root={n.root} bal={ctx.bal} />
        </span>
      )}

      {kids.length > 0 && (
        <Collapse open={open}>
          <ul className="m-0 ml-2 list-none py-0.5 pl-3">
            {kids.map((c) => (
              <Node key={`${c.kind}:${c.account ?? c.item_id ?? c.label}`}
                    n={c} l1={l1} itemId={ledgerItemId} ctx={ctx} />
            ))}
            {n.kind === 'l1' && n.side && ctx.vocab?.[n.side].includes(l1) && (
              <li className="pt-2">
                <Button size="sm" variant="secondary" className="h-auto max-w-full py-1.5 text-left whitespace-normal wrap-anywhere"
                        onClick={() => ctx.onRegister(l1, n)}>
                  {uiText("在「", "Create a category under “")}{l1}{uiText("」下新建类别", "”")}
                </Button>
              </li>
            )}
          </ul>
        </Collapse>
      )}
    </li>
  )
}

function findAccountPath(nodes: TreeNode[], accountId: string, physicalAccounts: Set<string>): TreeNode[] {
  for (const node of nodes) {
    if (node.account_id === accountId || (node.account && physicalAccounts.has(node.account))) return [node]
    const found = findAccountPath(node.children, accountId, physicalAccounts)
    if (found.length > 0) return [node, ...found]
  }
  return []
}

function AccountTree({
  st, tree, treeError, retryTree, items, historical, durableNotice, accountTarget, bal, balErr, vocab, monthFilter, basisNote, onCreateCounter, onRegister, onChanged,
}: {
  st: BookingState
  tree: AccountsTree | null
  treeError: unknown
  retryTree: () => void
  items?: DurableItem[]
  historical: boolean
  durableNotice: React.ReactNode
  accountTarget: string | null
  bal: BalancesResp | null
  balErr: string | null
  vocab: Vocab | null
  monthFilter: React.ReactNode

  basisNote?: string | null
  onCreateCounter?: (trigger: HTMLButtonElement) => void
  onRegister: (cn_l1: string, node?: TreeNode) => void

  onChanged: () => void
}) {
  const { t: uiText } = useI18n()
  const nodes = tree?.tree ?? []
  const levels = tree?.levels ?? {}
  const [act, setAct] = useState<ActiveAct | null>(null)

  const accounts = st.registry ?? []
  const subjects = useMemo(
    () => new Map(accounts.filter(isManageableSubject).map(account => [account.id, account])),
    [accounts])
  const focusPath = useMemo(() => {
    if (!accountTarget) return []
    const subjects = new Set(st.accounts.filter(row => row.account_id === accountTarget).map(row => row.account))
    return findAccountPath(tree?.tree ?? [], accountTarget, subjects)
  }, [tree, st.accounts, accountTarget])
  const anchor = useRef<HTMLElement>(null)
  const arrived = useRef<string | null>(null)
  useEffect(() => {
    if (!accountTarget) { arrived.current = null; return }
    if (arrived.current === accountTarget || !anchor.current) return
    arrived.current = accountTarget
    focusNavigationAnchor(anchor.current)
  }, [accountTarget, focusPath])
  const ctx = useMemo<TreeCtx>(() => ({
    rows: new Map(st.accounts.map((a) => [a.account, a])),
    items: new Map((items ?? []).map((i) => [i.id, i])),
    bal, subjects, focusPath, anchor, vocab, onRegister,
    onAct: (id, what) => setAct({ id, what }),
  }), [st.accounts, items, bal, subjects, focusPath, vocab, onRegister])

  const cur = act ? subjects.get(act.id) : undefined

  return (
    <Section id="booking-tree">
      <h2 className="sr-only">{uiText("科目清单", "Chart of accounts")}</h2>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {monthFilter}
        {tree && (basisNote || nodes.length > 0) && <span className="flex flex-wrap gap-x-3 text-min text-ink-3">
          {basisNote && <span>{basisNote}</span>}
          {nodes.length > 0 && <span>{Object.keys(levels).length} {uiText("个科目", "accounts")}</span>}
        </span>}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" disabled={!vocab || !vocab.exp.length && !vocab.inc.length} onClick={() => onRegister('')}>
            {uiText("新建类别", "New category")}
          </Button>
          {onCreateCounter && <Button size="sm" variant="outline" onClick={event => onCreateCounter(event.currentTarget)}>
            {uiText("新建往来对象", "New counterparty")}
          </Button>}
          {onCreateCounter && !historical && <CounterpartyLinkAction onChanged={onChanged} />}
          <Button size="sm" variant="outline" onClick={() => navigate(BASE + '/setup')}>{uiText("添加账户", "Add account")}</Button>
        </div>
      </div>

      <SectionBody>
        {Boolean(treeError) && <ReadNotice error={treeError} retained={Boolean(tree)} retry={retryTree} />}
        {accountTarget && tree && !focusPath.length && <p role="status" className="m-0 text-sm text-ink-2">{uiText("该科目已无法定位。", "Account not found.")}</p>}
        {!nodes.length ? (
          !treeError && <p className="m-0 py-8 text-center text-sm text-ink-3">
            {tree ? uiText("暂无科目。", "No accounts yet.") : uiText("正在加载科目…", "Loading accounts…")}
          </p>
        ) : (
          <div className="@container/tree min-w-0">
          <ul className="m-0 min-w-0 list-none p-0">
            {nodes.map((n, i) => (
              <li key={`${n.root}:${n.label}`}>

                {n.root !== nodes[i - 1]?.root && (
                  <div className={`pb-2 text-min font-bold text-ink-2 ${i === 0 ? '' : 'mt-7'}`}>
                    {accountRootLabel(n.root, ROOT_CN[n.root] ?? n.root_cn, uiText)}
                  </div>
                )}
                <ul className="m-0 list-none p-0">
                  <Node key={accountTarget ?? 'browse'} n={n} l1={n.label} ctx={ctx} />
                </ul>
              </li>
            ))}
          </ul>
          </div>
        )}

        {durableNotice}
        {balErr ? (
          <p className="mt-4 mb-0 text-tiny leading-notes text-warn">
            {uiText("余额读取失败", "Could not load balances")} {balErr}
          </p>
        ) : (
          <>
            <BalanceBasisNote bal={bal} className="mt-4" />
            {bal && historical && (
              <p className="mt-1 mb-0 text-tiny leading-notes text-ink-3">
                {uiText("本月无单项资产金额。", "Individual values unavailable for this month.")}
              </p>
            )}
          </>
        )}
      </SectionBody>

      <AccountActionDialogs a={cur} act={act} onClose={() => setAct(null)}
                            onDone={() => { setAct(null); onChanged() }} />
    </Section>
  )
}

function DeletedList({ deleted }: { deleted: BookingState['deleted'] }) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  const paged = usePaged(deleted)
  if (!deleted.length) return null

  return (
    <Section id="booking-deleted">
      <SectionHead title={uiText("已删除账户", "Deleted accounts")}>
        <Button size="sm" variant="secondary" onClick={() => setOpen((o) => !o)}>
          {open ? uiText("收起", "Collapse") : uiText(`展开（${deleted.length}）`, `Show (${deleted.length})`)}
        </Button>
      </SectionHead>
      <Collapse open={open}>
        <SectionBody>
          <Table density="reading" scrollLabel={uiText("已删除账户记录", "Deleted account history")}>
            <TableHeader>
              <TableRow>
                <TableHead className="text-left">{uiText("科目", "Account")}</TableHead>
                <TableHead className="text-left">{uiText("账户名", "Account name")}</TableHead>
                <TableHead className="text-left">{uiText("删除生效日", "Deletion date")}</TableHead>
                <TableHead className="text-left">{uiText("操作日", "Action date")}</TableHead>
                <TableHead>{uiText("历史笔数", "Previous transactions")}</TableHead>
                <TableHead className="text-left">{uiText("涉及月份", "Months affected")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {paged.rows.map((d) => (
                <TableRow key={d.account}>
                  <TableCell className="text-left"><TableText><code>{d.account}</code></TableText></TableCell>
                  <TableCell className="text-left"><TableText width="short">{d.display_name}</TableText></TableCell>
                  <TableCell className="text-left tnum">{d.date}</TableCell>
                  <TableCell className="text-left tnum">{d.deleted_at}</TableCell>
                  <TableCell className="font-num tnum">{d.entries}</TableCell>
                  <TableCell className="text-left text-min text-ink-3">
                    <TableText>{d.months.join('、') || '—'}</TableText>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Pager {...paged.pager} unit="account" className="pt-3" topId="booking-deleted" />
        </SectionBody>
      </Collapse>
    </Section>
  )
}

const BLANK_ROW = {
  account: '', pad_date: '', balance_date: '', amount: '', currency: '', note: '',
}

const OPENING_COLUMNS = 'xl:grid-cols-[minmax(11rem,1.6fr)_minmax(7rem,1fr)_minmax(4.5rem,0.55fr)_minmax(8rem,1fr)_minmax(8rem,1fr)_minmax(7rem,1.1fr)]'

function OpeningTab({ st, onSaved }: { st: BookingState; onSaved: () => void }) {
  const { t: uiText } = useI18n()
  const [rows, setRows] = useState([{ ...BLANK_ROW }])
  const [revision, setRevision] = useState<string>()
  const [res, setRes] = useState<SaveResult | null>(null)
  const [copyStatus, setCopyStatus] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [invalid, setInvalid] = useState<{row: number; field: string | null}>()
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLUListElement>(null)
  const saved = st.opening_rows ?? []
  const manual = !st.writable.opening
  const stale = revision !== undefined && revision !== st.opening_revision
  const matches = (a: typeof BLANK_ROW, b: typeof BLANK_ROW) =>
    a.account === b.account && a.currency.trim() === b.currency && a.balance_date === b.balance_date
  const filled = (r: typeof BLANK_ROW) => Object.values(r).some(value => value.trim())
  const changes = rows.flatMap((row, i) => filled(row) ? [{row, i}] : [])
  const invalidAt = (i: number, field: string) => invalid?.row === i && invalid.field === field

  useEffect(() => {
    if (invalid) form.current?.children[invalid.row]?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
  }, [invalid])

  const edit = (next: typeof rows) => {
    if (busy) return
    setRows(next)
    setRevision(next.some(filled) ? revision ?? st.opening_revision : undefined)
    setRes(null)
    setErr(null)
    setInvalid(undefined)
    setCopyStatus('')
  }
  const upd = (i: number, k: keyof typeof BLANK_ROW, v: string) => {
    const units = st.accounts.find(a => a.account === v)?.currencies
    edit(rows.map((r, j) => j !== i ? r : k === 'account'
      ? {...r, account: v, currency: units?.length === 1 ? units[0]! : ''}
      : {...r, [k]: v}))
  }

  const save = async () => {
    if (!changes.length || !revision || stale || busy) return
    const submitted = changes.map(({row}) => row)
    const success = (result: SaveResult) => {
      setRes(result)
      if (result.mode === 'written') {
        setRows([{ ...BLANK_ROW }])
        setRevision(undefined)
        onSaved()
      }
    }
    setBusy(true)
    setErr(null)
    setRes(null)
    setInvalid(undefined)
    setCopyStatus('')
    try {
      const result = await queueApi.saveOpening(submitted, revision)
      if (result?.mode !== (manual ? 'snippet' : 'written') || result.count !== submitted.length ||
          result.path !== 'opening.bean' || (manual && !result.snippet)) throw new Error()
      success(result)
    } catch (e) {
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
        const index = (e.body as {row?: number} | null)?.row
        const row = index === undefined ? undefined : changes[index]?.i
        if (row !== undefined) setInvalid({row, field: fieldOf(e)})
        const field = fieldOf(e)
        if (field === 'opening_revision') onSaved()
        const messages: Record<string, string> = {
          opening_revision: 'Opening balances or accounts changed. Review the latest version.',
          account: 'Select a registered account.',
          amount: 'Enter a valid amount.',
          currency: 'Enter the currency code.',
          pad_date: 'Check the adjustment date for this account.',
          balance_date: 'Use a date after the adjustment date. Each account and currency can have only one balance per date.',
          note: 'Enter a single line of text without block markers.',
        }
        setErr(uiText(e.detail, messages[field ?? ''] ?? 'Check the opening balances and try again.'))
      } else if (!manual) {
        const current = await queueApi.booking().catch(() => null)
        const recorded = submitted.every(row => current?.opening_rows?.some(existing =>
          matches(row, existing) && row.amount.trim() === existing.amount &&
          row.pad_date === existing.pad_date && row.note.trim() === existing.note))
        if (recorded) success({mode: 'written', count: submitted.length, path: 'opening.bean'})
        else {
          onSaved()
          setErr(uiText('未核实保存结果，请核对已有记录。', 'Save unverified. Check the saved balances.'))
        }
      } else setErr(uiText('未生成文本，请重试。', 'Could not generate the text. Try again.'))
    } finally { setBusy(false) }
  }

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopyStatus(uiText('已复制', 'Copied'))
    } catch { setCopyStatus(uiText('请选中文本手动复制。', 'Select the text and copy it manually.')) }
  }

  return (
    <Section id="booking-opening">
      <div className="flex flex-col gap-3">
        {st.opening_blocked && <Alert tone="bad">{uiText('无法识别期初余额自动区块，请检查 opening.bean。', 'Check the automatic opening balance block in opening.bean.')}</Alert>}
        {saved.length > 0 && <details open={stale || undefined}>
          <summary className="cursor-pointer text-sm">{uiText(`已有 ${saved.length} 项期初余额`, `${saved.length} saved opening balances`)}</summary>
          <ul className="m-0 grid list-none gap-2 p-0 pt-2 text-sm">
            {saved.map((item, index) => <li key={index} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="wrap-anywhere">{item.account}</span>
              <strong>{formatSourceAmount(item.amount, item.currency)} {item.currency}</strong>
              <span>{item.balance_date}</span>
              {item.note && <span className="wrap-anywhere">{item.note}</span>}
              <Button size="sm" variant="link" disabled={busy || rows.some(r => matches(r, item))}
                onClick={() => edit([...rows.filter(filled), {...item}])}>{uiText('编辑', 'Edit')}</Button>
            </li>)}
          </ul>
        </details>}
        {stale && <div className="flex flex-wrap items-center gap-2 text-sm">
          {uiText('期初余额或科目已变化，草稿仍保留。', 'Opening balances or accounts changed. Your draft is preserved.')}
          <Button size="sm" variant="secondary" disabled={busy || st.opening_blocked}
            onClick={() => { setRevision(st.opening_revision); setRes(null); setErr(null) }}>{uiText('已核对最新记录', 'Reviewed latest records')}</Button>
        </div>}
        {err && !stale && <Alert tone="bad">{invalid && uiText(`第 ${invalid.row + 1} 行　`, `Row ${invalid.row + 1}　`)}{err}</Alert>}
        <div className={`hidden gap-3 text-min text-ink-3 xl:grid ${OPENING_COLUMNS}`} aria-hidden="true">
          <span>{uiText("科目", "Account")}</span><span>{uiText("金额", "Amount")}</span><span>{uiText("币种", "Currency")}</span><span>{uiText("补差日期", "Balance adjustment date")}</span><span>{uiText("核对日期", "Reconciliation date")}</span><span>{uiText("备注", "Note")}</span>
        </div>
        <ul inert={busy} ref={form} className="m-0 grid list-none gap-5 p-0 xl:gap-3">
          {rows.map((r, i) => {
            const prior = saved.find(item => matches(r, item))
            return <li key={i} className={`grid min-w-0 grid-cols-2 items-start gap-3 ${OPENING_COLUMNS}`}
                aria-label={uiText(`第 ${i + 1} 项期初余额`, `Opening balance ${i + 1}`)}>
              <label className="col-span-full flex min-w-0 flex-col gap-1.5 xl:col-span-1">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("科目", "Account")}</span>
                <Select size="compact" wrapLabels value={r.account || null}
                        onValueChange={v => upd(i, 'account', typeof v === 'string' ? v : '')}>
                  <SelectTrigger aria-invalid={invalidAt(i, 'account') || undefined} className="w-full" aria-label={uiText("期初余额科目", "Opening balance account")}><SelectValue placeholder={uiText("选科目", "Select account")} /></SelectTrigger>
                  <SelectContent>
                    {st.accounts.filter(a => !a.closed).map(a => (
                      <SelectItem key={a.account} value={a.account}>{a.account}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              <label className="flex min-w-0 flex-col gap-1.5">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("金额", "Amount")}</span>
                <Input aria-label={uiText("期初余额金额", "Opening amount")} inputMode="decimal" value={r.amount} size="compact"
                       aria-invalid={invalidAt(i, 'amount') || undefined} onChange={e => upd(i, 'amount', e.target.value)} />
              </label>
              <label className="flex min-w-0 flex-col gap-1.5">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("币种", "Currency")}</span>
                <Input aria-label={uiText("期初余额币种", "Opening currency")} placeholder={st.accounts.find(a => a.account === r.account)?.currencies.join(' / ') || st.functional_currency} value={r.currency} size="compact"
                       aria-invalid={invalidAt(i, 'currency') || undefined} onChange={e => upd(i, 'currency', e.target.value)} />
              </label>
              <label className="flex min-w-0 flex-col gap-1.5">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("补差日期", "Balance adjustment date")}</span>
                <DateInput label={uiText("补差日期", "Balance adjustment date")} value={r.pad_date} size="compact"
                       invalid={invalidAt(i, 'pad_date')} onChange={value => upd(i, 'pad_date', value)} />
              </label>
              <label className="flex min-w-0 flex-col gap-1.5">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("核对日期", "Reconciliation date")}</span>
                <DateInput label={uiText("核对日期", "Reconciliation date")} value={r.balance_date} size="compact"
                       invalid={invalidAt(i, 'balance_date')} onChange={value => upd(i, 'balance_date', value)} />
              </label>
              <label className="col-span-full flex min-w-0 flex-col gap-1.5 xl:col-span-1">
                <span className="text-min text-ink-3 xl:sr-only">{uiText("备注（选填）", "Note (optional)")}</span>
                <Input aria-invalid={invalidAt(i, 'note') || undefined} aria-label={uiText("期初余额依据", "Opening balance evidence")} value={r.note} size="compact" onChange={e => upd(i, 'note', e.target.value)} />
              </label>
              {(filled(r) || rows.length > 1) && <div className="col-span-full flex flex-wrap items-center gap-2 text-min">
                {!manual && filled(r) && <span>{prior
                  ? uiText('更新，原金额 ', 'Update, previous amount ') + formatSourceAmount(prior.amount, prior.currency) + ' ' + prior.currency
                  : uiText('新增', 'New')}</span>}
                <Button size="sm" variant="link" disabled={busy}
                  onClick={() => edit(rows.length > 1 ? rows.filter((_, j) => j !== i) : [{ ...BLANK_ROW }])}>
                  {uiText('移除草稿', 'Remove draft')}
                </Button>
              </div>}
            </li>
          })}
        </ul>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary"
                  disabled={busy} onClick={() => edit([...rows, { ...BLANK_ROW }])}>
            {uiText("加一行", "Add row")}
          </Button>
          {!st.opening_blocked && <Button disabled={!changes.length || !revision || stale} loading={busy} onClick={save}>
            {manual ? uiText("生成可复制文本", "Generate copyable text") : uiText("保存期初余额", "Save opening balances")}
          </Button>}
        </div>
        {res?.mode === 'written' && <Alert tone="ok">{uiText(`已保存 ${res.count} 项期初余额`, `Saved ${res.count} opening balance entries`)}</Alert>}
        {manual && !stale && res?.mode === 'snippet' && res.snippet && <>
          <p className="m-0 text-sm">{uiText('请核对后手动粘贴到 opening.bean。', 'Review the text and paste it into opening.bean manually.')}</p>
          <pre className="m-0 max-h-96 overflow-auto whitespace-pre-wrap break-all text-min">{res.snippet}</pre>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" onClick={() => void copy(res.snippet!)}>{uiText('复制内容', 'Copy text')}</Button>
            <span role="status" className="text-sm">{copyStatus}</span>
          </div>
        </>}
      </div>
    </Section>
  )
}

function PolicyTab({ st, onSaved }: { st: BookingState; onSaved: () => void }) {
  const { t: uiText } = useI18n()
  const [month, setMonth] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [errField, setErrField] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const g = st.genesis

  const freeze = () => {
    setBusy(true)
    setErr(null)
    setErrField(null)
    queueApi.freezeGenesis(month)
      .then(() => { setErr(null); onSaved() })
      .catch((e: ApiError) => { setErr(e.detail); setErrField(fieldOf(e)) })
      .finally(() => setBusy(false))
  }

  return (
    <Section id="booking-genesis">
      <div className="flex flex-col gap-3">
        {err && (
          <Alert tone={errField === 'policy' ? 'warn' : 'bad'}>
            {errField === 'policy' ? uiText("会计政策有误：", "Accounting policies failed validation: ") : ''}{err}
          </Alert>
        )}

        {g.frozen ? (
          <>
            <dl className="m-0 grid w-fit grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-2 text-sm">
              <dt className="text-ink-3">{uiText("起始月份", "First month")}</dt>
              <dd className="m-0 tnum">{g.month ?? '—'}</dd>
              <dt className="text-ink-3">{uiText("建账口径", "Initial policy")}</dt>
              <dd className="m-0">{uiText("已确定", "Confirmed")}{g.drifted && <span className="ml-2 text-min text-warn">{uiText("当前政策有调整", "Current policy changed")}</span>}</dd>
            </dl>
            {g.drift_locked.length > 0 && <Alert tone="warn">
              <span className="mr-2 font-bold">{uiText("请核对建账政策", "Review accounting basis")}</span>{g.drift_locked.map(d => d.key).join('、')}
            </Alert>}
            <a href="/app/policy" className="w-fit rounded-input text-sm text-forest underline underline-offset-4 focus-visible:ring-3 focus-visible:ring-bright">{uiText("查看会计政策", "View accounting policies")}</a>
            {g.sha256 && <details>
              <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("建账政策版本", "Opening policy version")}</summary>
              <p className="mt-2 mb-0 flex flex-wrap gap-x-3 text-min text-ink-3"><span>{uiText("政策版本", "Policy version")}</span><code>{g.sha256.slice(0, 16)}…</code></p>
            </details>}
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-end gap-2">
              <Field label={uiText("起始月份", "First month")}>
                <MonthInput value={month} placeholder={uiText("选择月份", "Select month")} onChange={setMonth} />
              </Field>
              <Button disabled={g.policy_missing || !MONTH_RE.test(month)}
                      loading={busy} onClick={freeze}>
                {uiText("确认建账政策", "Confirm accounting basis")}
              </Button>
            </div>
            {g.policy_missing ? <a href="/app/policy" className="w-fit text-sm text-forest underline underline-offset-4">{uiText("先设置会计政策", "Set accounting policies first")}</a>
              : <p className="m-0 text-min text-ink-3">{uiText("确认后锁定建账政策", "Confirmation locks the opening policies")}</p>}
          </>
        )}
      </div>
    </Section>
  )
}
