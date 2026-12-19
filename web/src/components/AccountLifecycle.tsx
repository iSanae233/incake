import { ChevronDown, Info, Pencil, CirclePause, CirclePlay, Trash2 } from 'lucide-react'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from './ui/dropdown-menu'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from './ui/dialog'
import { useI18n } from "../i18n"
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import {
  ACCOUNT_ACTION_CN, ACCOUNT_STATUS_BADGE, ACCOUNT_STATUS_CN,
} from '../api/labels'
import type {
  AccountActionCap, AccountDirectoryGroup, AccountGroupDisplay, N26StatementBinding,
  BalancesResp, RegistryAccount, TreeNode,
} from '../api/types'
import {
  Acct, AccountActionDialogs, ACT_OF, KV,
  type Act, type ActiveAct,
} from './AccountActions'
import { isDirectoryProduct } from '../lib/accountDirectory'
import { focusNavigationAnchor } from '../lib/scroll'
import { StatementSourceBinding } from './setup/StatementSourceBinding'
import { BalanceAmount, CcyBreakdown } from './BalanceAmount'
import { DisclosureRow } from './Collapse'
import { ChannelLogo, NeutralMark } from './ChannelIcon'
import { Section, SectionBody } from './layout/Section'
import { Pager, usePaged } from './Pager'
import { Badge } from './ui/badge'
import { Button } from './ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

type Group = AccountDirectoryGroup
type RowContent = (account: RegistryAccount) => ReactNode

function groupOf(account: RegistryAccount): Group | null {
  if (!isDirectoryProduct(account) || account.directory?.kind !== 'product') return null
  return account.status === 'closed' ? 'inactive' : account.directory.group
}

export function AccountLifecycle({
  accounts, groups = [], tree, bal = null, action, empty, onChanged, onInspect, balanceNotice,
  bindingReadBlocked, targetId, sourceActions, formatManagement, accountMeta,
}: {
  accounts: RegistryAccount[]
  groups?: AccountGroupDisplay[]
  tree?: TreeNode[]
  bal?: BalancesResp | null
  action?: ReactNode
  empty?: ReactNode
  onChanged: () => void
  onInspect?: () => void
  balanceNotice?: ReactNode
  binding?: N26StatementBinding | null
  bindingReadBlocked?: boolean
  formatManagement?: ReactNode
  targetId?: string | null
  sourceActions?: RowContent
  accountMeta?: RowContent
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(() => new Set(targetId ? [targetId] : []))
  const toggle = (ids: string[], expand: boolean) => {
    setOpen(previous => {
      const next = new Set(previous)
      for (const id of ids) {
        if (expand) next.add(id)
        else next.delete(id)
      }
      return next
    })
    if (expand) onInspect?.()
  }
  const [filter, setFilter] = useState<Group>('all')
  const [focusTarget, setFocusTarget] = useState(targetId ?? null)
  const [act, setAct] = useState<ActiveAct | null>(null)
  const byGroup = useMemo(() => {
    const directory = new Map<Group, RegistryAccount[]>()
    for (const account of accounts) {
      const group = groupOf(account)
      if (!group) continue
      const rows = directory.get(group) ?? []
      rows.push(account)
      directory.set(group, rows)
    }
    return directory
  }, [accounts])
  const members = useMemo(() => {
    const byOwner = new Map<string, RegistryAccount[]>()
    for (const member of accounts) {
      if (member.status === 'deleted' || member.directory?.kind !== 'member') continue
      const owner = member.directory.owner_id
      const records = byOwner.get(owner) ?? []
      records.push(member)
      byOwner.set(owner, records)
    }
    return byOwner
  }, [accounts])

  const rows = [...byGroup.values()].flat()
  const live = rows.filter(row => row.status === 'active' && !row.deleting).length
  const closed = rows.filter(row => row.status === 'closed' && !row.deleting).length
  const deleting = rows.filter(row => row.deleting).length
  const incomplete = accounts.some(row => !row.directory)
  const labels = new Map(groups.map(item => [item.id, uiText(item.name, item.name_en || item.name)]))
  for (const group of byGroup.keys()) {
    if (!labels.has(group)) labels.set(group, group === 'inactive'
      ? uiText('已停用账户', 'Inactive accounts') : uiText('其他账户', 'Other accounts'))
  }
  const shownGroups = [...labels.keys()].filter(group => byGroup.has(group))
  const selected = shownGroups.includes(filter) ? filter : 'all'
  const visible = rows.filter(row => selected === 'all' || groupOf(row) === selected)
  const expanded = visible.some(row => open.has(row.id))
  const filterItems = [
    { value: 'all', label: uiText('全部账户', 'All accounts') },
    ...shownGroups.map(value => ({ value, label: labels.get(value)! })),
  ]
  const activeAccount = act ? accounts.find(row => row.id === act.id && isDirectoryProduct(row)) : undefined
  const arrived = useRef<string | null>(null)
  useEffect(() => {
    if (!targetId) { arrived.current = null; setFocusTarget(null); return }
    if (arrived.current === targetId) return
    arrived.current = targetId
    setFilter('all')
    setOpen(previous => new Set(previous).add(targetId))
    setFocusTarget(targetId)
    onInspect?.()
  }, [targetId, onInspect])

  return (
    <Section id="acct-list">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h1 className="m-0 text-stat font-bold">{uiText("账户", "Accounts")}</h1>
        {visible.length > 1 && <Button type="button" size="sm" variant="link" onClick={() => toggle(visible.map(row => row.id), !expanded)}>
          {expanded ? uiText('全部收起', 'Collapse all') : uiText('全部展开', 'Expand all')}
        </Button>}
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {action}
        {rows.length > 0 && <p className="m-0 flex flex-wrap gap-x-3 text-min text-ink-3" data-account-directory-count>
          <span>{live} {uiText("个在用", "active")}</span>
          {closed > 0 && <span>{closed} {uiText("个已停用", "inactive")}</span>}
          {deleting > 0 && <span>{deleting} {uiText("个待完成删除", "pending deletion")}</span>}
        </p>}
        {shownGroups.length > 1 && <Select size="compact" value={selected} items={filterItems} onValueChange={value => {
          if (value !== null) setFilter(value)
        }}>
          <SelectTrigger aria-label={uiText("筛选账户类型", "Filter by account type")}><SelectValue /></SelectTrigger>
          <SelectContent>{filterItems.map(item => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
        </Select>}
        {formatManagement && <div className="ml-auto">{formatManagement}</div>}
      </div>

      <SectionBody>
        {incomplete && <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-ink-2">
          {uiText("账户分类读取不完整。", "Account categories are incomplete.")}
          <Button type="button" size="sm" variant="outline" onClick={onChanged}>{uiText("重新读取", "Reload")}</Button>
        </div>}
        {!rows.length && !incomplete && <p className="m-0 text-sm text-ink-3">{empty ?? uiText("还没有账户。", "No accounts yet.")}</p>}
        {targetId && !rows.some(row => row.id === targetId) && !incomplete && (
          <p role="status" className="m-0 text-sm text-ink-2">{uiText("该账户已不可查看。", "Account no longer available.")}</p>
        )}
        {shownGroups.filter(group => selected === 'all' || selected === group).map(group => (
          <AccountGroup key={group} group={group} label={labels.get(group)!} rows={byGroup.get(group) ?? []} members={members}
            tree={tree} bal={bal} balanceNotice={balanceNotice} open={open} targetId={focusTarget} onFocusTarget={() => setFocusTarget(null)}
            toggle={toggle} accountMeta={accountMeta}
            onAct={(id, what) => setAct({ id, what })}
            sourceActions={sourceActions}
            statementSource={account => {
              const managed = Boolean(formatManagement && account.status === 'active' && !account.deleting &&
                account.source.kind === 'manual' && (account.type === 'bank' || account.type === 'credit'))
              return managed || account.statement_sources?.length
                ? <StatementSourceBinding key={account.id} accountId={account.id} providers={account.statement_sources ?? []}
                    formats={managed} disabled={Boolean(bindingReadBlocked)} onChanged={onChanged} />
                : null
            }} />
        ))}
      </SectionBody>

      <AccountActionDialogs a={activeAccount} act={act} onClose={() => setAct(null)}
        onDone={() => { setAct(null); onChanged() }} />
    </Section>
  )
}

function AccountGroup({ group, label, rows, members, tree, bal, balanceNotice, open, targetId, onFocusTarget, toggle, onAct, statementSource, sourceActions, accountMeta }: {
  group: Group
  label: string
  rows: RegistryAccount[]
  members: Map<string, RegistryAccount[]>
  statementSource: (account: RegistryAccount) => ReactNode
  sourceActions?: RowContent
  accountMeta?: RowContent
  tree?: TreeNode[]
  bal: BalancesResp | null
  balanceNotice?: ReactNode
  open: Set<string>
  targetId?: string | null
  onFocusTarget: () => void
  toggle: (ids: string[], expand: boolean) => void
  onAct: (id: string, what: Act) => void
}) {
  const { t: uiText } = useI18n()
  const { rows: pageRows, pager } = usePaged(rows)
  const targetIndex = targetId ? rows.findIndex(row => row.id === targetId) : -1
  const target = useRef<HTMLButtonElement>(null)
  const arrived = useRef<string | null>(null)
  useEffect(() => {
    if (targetIndex < 0 || !targetId) { arrived.current = null; return }
    if (arrived.current === targetId) return
    if (target.current) {
      arrived.current = targetId
       
      const panel = document.getElementById(target.current.getAttribute('aria-controls') ?? '')
      if (!panel?.contains(document.activeElement)) focusNavigationAnchor(target.current)
      onFocusTarget()
    } else if (pager.size > 0) {
      pager.onPage(Math.floor(targetIndex / pager.size) + 1)
    }
  }, [targetIndex, targetId, onFocusTarget, pager.page, pager.size, pager.onPage])

  return (
    <section id={`account-group-${group}`} data-account-directory-group={group} className="mt-7 first:mt-0">
      <div className="flex flex-wrap items-baseline gap-x-3 pb-1.5">
        <h2 className="m-0 text-sm font-bold">{label}</h2>
        <span className="text-min text-ink-3 tnum">{uiText(`${rows.length} 个`, `${rows.length} ${rows.length === 1 ? "account" : "accounts"}`)}</span>
      </div>
      {pageRows.map(account => (
        <Row key={account.id} a={account} members={members.get(account.id) ?? []} tree={tree} bal={bal}
          balanceNotice={balanceNotice} open={open.has(account.id)} meta={accountMeta?.(account)}
          duplicate={rows.some(other => other.id !== account.id && other.name === account.name)}
          targetRef={account.id === targetId ? target : undefined}
          statementSource={statementSource(account)} sourceActions={sourceActions?.(account)}
          onToggle={() => toggle([account.id], !open.has(account.id))}
          onAct={what => onAct(account.id, what)} />
      ))}
      <Pager {...pager} showTotal={false} unit="account" className="mt-3 pt-1" topId={`account-group-${group}`} />
    </section>
  )
}

function rowActions(a: RegistryAccount): AccountActionCap[] {
  const toggle: AccountActionCap = a.capabilities.can_reopen ? 'can_reopen' : 'can_close'
  return ['can_rename', toggle, 'can_delete']
}

function Row({ a, members, tree, bal, balanceNotice, open, targetRef, onToggle, onAct, statementSource, sourceActions, meta, duplicate }: {
  a: RegistryAccount
  members: RegistryAccount[]
  tree?: TreeNode[]
  bal: BalancesResp | null
  balanceNotice?: ReactNode
  statementSource: ReactNode
  sourceActions?: ReactNode
  open: boolean
  meta?: ReactNode
  duplicate: boolean
  targetRef?: React.Ref<HTMLButtonElement>
  onToggle: () => void
  onAct: (what: Act) => void
}) {
  const { t: uiText } = useI18n()
  const linked = useMemo(() => {
    const records = [a, ...members]
    const nodes = detailNodes(tree, new Set(records.map(record => record.id)))
    const accounts = new Set<string>()
    const visit = (items: TreeNode[]) => items.forEach(node => {
      if (node.account) accounts.add(node.account)
      visit(node.children)
    })
    visit(nodes)
    const flat = [...new Set(records.flatMap(record => record.beancount_accounts))].filter(account => !accounts.has(account))
    return { nodes, flat }
  }, [a, members, tree])
  const node = linked.nodes[0]
  const balance = linked.nodes.length === 1 && node?.account && !node.structural && !node.children.length && !linked.flat.length ? node : null
  const currency = a.directory?.kind === 'product' ? a.directory.currency : undefined
  const channel = a.source.channel
  const caption = a.deleting ? <Badge variant="warn">{uiText("待完成删除", "Pending deletion")}</Badge>
    : meta || (a.measurement === 'snapshot' && uiText("月末登记净值", "Record month-end value"))
  const sub = duplicate || caption || (currency && !(balance && bal)) || a.account_product === 'credit_card'
  return <DisclosureRow className="group/account" title={<>{a.name}
      {!open && <span className="ml-2 hidden text-sm font-normal text-warn group-has-[[data-account-dirty]]/account:inline">
        {uiText('未保存', 'Unsaved changes')}
      </span>}
    </>} open={open} triggerRef={targetRef} keepMounted
    triggerProps={{'data-account-row': a.id}} onOpenChange={onToggle}
    icon={channel ? <ChannelLogo id={channel} label={a.name} size={38} /> : <NeutralMark text={a.name} size={38}/>}
    meta={sub && <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {duplicate && <span>{a.id}</span>}
      {a.account_product === 'credit_card' && <span>{uiText('信用卡', 'Credit card')}</span>}
      {currency && !(balance && bal) && <span>{currency}</span>}
      {caption && <span className={meta ? 'group-has-[[data-wallet-funding][data-account-dirty]]/account:hidden' : undefined}>{caption}</span>}
    </span>}
    trailing={balance?.account && bal && <span title={uiText('账面余额', 'Book balance')}>
      <BalanceAmount account={balance.account} root={balance.root} bal={bal} emptyCurrency={currency ?? undefined}/>
    </span>}>
    <Detail a={a} nodes={linked.nodes} flat={linked.flat} balance={balance} bal={bal} balanceNotice={balanceNotice}
      onAct={onAct} statementSource={statementSource} sourceActions={sourceActions}/>
  </DisclosureRow>
}

function detailNodes(tree: TreeNode[] | undefined, accountIds: Set<string>): TreeNode[] {
  const out: TreeNode[] = []
  const walk = (nodes: TreeNode[]) => {
    for (const node of nodes) {
      if (node.kind === 'l2' && node.account_id && accountIds.has(node.account_id)) out.push(node)
      else walk(node.children)
    }
  }
  walk(tree ?? [])
  return out
}

function Branch({ n, bal }: { n: TreeNode; bal: BalancesResp | null }) {
  const { t: uiText } = useI18n()
  const acct = n.structural === true ? undefined : n.account
  return (
    <li>
      <div className="flex flex-wrap items-baseline gap-x-2 py-0.5">
        <span className="text-min text-ink">{n.label}</span>
        {n.account && <Acct name={n.account} />}
        {n.structural && (
          <span className="text-tiny text-ink-3">{uiText("空父科目，不承载余额", "Parent account with no balance")}</span>
        )}
        {n.closed && <Badge variant="mut">{uiText("已停用", "Inactive")}</Badge>}
        {acct && (
          <span className="ml-auto">
            <BalanceAmount account={acct} root={n.root} bal={bal} />
          </span>
        )}
      </div>
      {acct && <CcyBreakdown account={acct} root={n.root} bal={bal} />}
      {n.children.length > 0 && (
        <ul className="m-0 ml-2 list-none py-0.5 pl-3">
          {n.children.map((c) => (
            <Branch key={`${c.kind}:${c.account ?? c.item_id ?? c.label}`}
                    n={c} bal={bal} />
          ))}
        </ul>
      )}
    </li>
  )
}

function Detail({ a, nodes, flat, balance, bal, balanceNotice, onAct, statementSource, sourceActions }: {
  a: RegistryAccount; nodes: TreeNode[]; flat: string[]; balance: TreeNode | null; bal: BalancesResp | null
  balanceNotice?: React.ReactNode
  statementSource: ReactNode
  sourceActions?: ReactNode
  onAct: (what: Act) => void
}) {
  const { t: uiText } = useI18n()
  const [info, setInfo] = useState(false)
  const actionName = (cap: AccountActionCap) => uiText(ACCOUNT_ACTION_CN[cap], {
    can_rename: 'Rename', can_close: 'Deactivate', can_reopen: 'Reactivate', can_delete: 'Delete',
  }[cap])
  return (
    <div className="mb-4 min-w-0 space-y-3 px-2 py-2 sm:pl-14 [overflow-wrap:anywhere]">
      {(a.source.tail || a.status !== 'active') && <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-min text-ink-3">
        {a.source.tail && <span>{uiText("尾号", "Ending in")} {a.source.tail}</span>}
        {a.status !== 'active' && <Badge variant={ACCOUNT_STATUS_BADGE[a.status]}>{uiText(ACCOUNT_STATUS_CN[a.status] ?? a.status, a.status === 'closed' ? 'Inactive' : 'Deleted')}</Badge>}
      </div>}
      {balanceNotice}
      {balance?.account && <CcyBreakdown account={balance.account} root={balance.root} bal={bal}/>}
      {sourceActions}
      <div className="flex min-w-0 flex-wrap items-center gap-2" data-account-business-actions>
        {statementSource}
        {a.deleting ? (
          <Button size="sm" variant="danger" onClick={() => onAct('delete')}>
            <Trash2 aria-hidden="true"/>{uiText("继续删除", "Continue deleting")}
          </Button>
        ) : <DropdownMenu size="compact">
          <DropdownMenuTrigger render={<Button type="button" size="sm" variant="outline"/>}>
            {uiText('更多', 'More')}<ChevronDown aria-hidden="true"/>
          </DropdownMenuTrigger>
          <DropdownMenuContent className="w-48 max-w-(--available-width)">
            <DropdownMenuItem onClick={() => setInfo(true)}>
              <Info aria-hidden="true"/>{uiText('账户详情', 'Account details')}
            </DropdownMenuItem>
            {rowActions(a).map(cap => {
              const Icon = {can_rename:Pencil, can_close:CirclePause, can_reopen:CirclePlay, can_delete:Trash2}[cap]
              return <DropdownMenuItem key={cap} disabled={!a.capabilities[cap]} title={a.capability_reasons?.[cap] || undefined}
                aria-description={a.capability_reasons?.[cap] || undefined}
                variant={cap === 'can_delete' ? 'destructive' : 'default'} onClick={() => onAct(ACT_OF[cap])}>
                <Icon aria-hidden="true"/>{actionName(cap)}
              </DropdownMenuItem>
            })}
          </DropdownMenuContent>
        </DropdownMenu>}
      </div>
      {!balance && !!nodes.length && <ul className="m-0 list-none p-0">
        {nodes.map(n => <Branch key={n.account ?? `${n.account_id}:${n.root}:${n.label}`} n={n} bal={bal}/>)}
      </ul>}
      {!!flat.length && <div className="flex flex-wrap gap-1">
        {flat.map(n => <Acct key={n} name={n}/>)}
      </div>}
      <Dialog open={info} onOpenChange={setInfo}>
        <DialogContent scrollable aria-describedby={undefined}>
          <DialogHeader><DialogTitle>{a.name}</DialogTitle></DialogHeader>
          <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-3">
            <KV k={uiText('账户编号', 'Account ID')}><span className="tnum wrap-anywhere">{a.id}</span></KV>
            {a.currency && <KV k={uiText('默认币种', 'Default currency')}>{a.currency}</KV>}
            {a.source.tail && <KV k={uiText('尾号', 'Ending in')}>{a.source.tail}</KV>}
            {bal && <KV k={uiText('余额日期', 'Balance date')}><span className="tnum">{bal.as_of}</span></KV>}
            {balance?.account && bal && <KV k={uiText('账面余额', 'Book balance')}>
              <BalanceAmount account={balance.account} root={balance.root} bal={bal} emptyCurrency={a.currency || undefined}/>
            </KV>}
          </dl>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Button size="sm" variant="danger" onClick={() => { setInfo(false); onAct('erase') }}>{uiText("彻底抹除…", "Permanently delete…")}</Button>
            <span className="text-min text-ink-3">{uiText("移除历史分录与报表归档。", "Remove past entries and report archives.")}</span>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
