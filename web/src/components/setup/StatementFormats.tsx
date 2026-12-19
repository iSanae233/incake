import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { CircleStop, FileSearch, FileUp, RefreshCw, Search } from 'lucide-react'
import { ApiError } from '../../api/errors'
import { manualTemplate } from '../../api/manualCsv'
import { peekRead, readContext, subscribeReads } from '../../api/readCache'
import { useRead } from '../../api/useRead'
import { available, directoryPath, formatKey, installed, statementFormats,
  type FormatDirectory, type FormatTarget, type StatementFormat } from '../../api/statementFormats'
import { useI18n } from '../../i18n'
import { appHref } from '../../lib/correctionUi'
import { BASE, navigate } from '../../router'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from '../ui/dialog'
import { TrialFormats, type CsvAccountComponent } from './TrialFormats'
import { FormatTrial, StopFormat, exportLabel, formatLabel, productLabel, targetLabel } from './FormatTrial'

type Props = {
  createAccount?: CsvAccountComponent
  mode: 'manage' | 'account' | 'picker'
  hidden?: boolean
  label?: string
  product?: StatementFormat['product'] | ''
  accountId?: string
  query?: string
  currency?: string
  disabled?: boolean
  onSelect?: (format: StatementFormat) => void
  onChanged?: (linked: boolean) => void
  initial?: 'pending' | 'stop' | 'check' | 'update' | 'csv'
  returnMonth?: string
}
type Stage = 'browse' | 'trials' | 'detail' | 'remove' | 'stop'
type Tab = 'all' | 'installed' | 'updates'
type Done = { month: string; href: string | null; stop: boolean }

const normalize = (value: string) => value.normalize('NFKC').toLowerCase().replace(/\s/g, '')
const updateOffered = (row: StatementFormat) => row.installed_revision != null && row.installed_revision < row.revision
export const newerForAccount = (row: StatementFormat, target?: FormatTarget) =>
  target?.binding?.format_id === row.format_id && row.revision > target.binding.mapping_revision
export function localVersion(row: StatementFormat): StatementFormat {
  if (!updateOffered(row) || !row.installed_mapping_sha256) return row
  const prior = row.installed_format
  if (prior && prior.format_id === row.format_id && prior.revision === row.installed_revision
      && prior.mapping_sha256 === row.installed_mapping_sha256) return { ...row, ...prior }
  return { ...row, revision: row.installed_revision!, mapping_sha256: row.installed_mapping_sha256,
    withdrawn: Boolean(row.installed_withdrawn), compatible: true, changes: '', guide: '' }
}
const pendingFormat = (directory: FormatDirectory, account?: FormatTarget) =>
  directory.formats.map(localVersion).find(row => available(row) && installed(row)
    && row.provider === account?.pending_format?.provider && row.revision === account.pending_format.revision
    && row.mapping_sha256 === account.pending_format.mapping_sha256)

export function StatementFormats(props: Props) {
  const scope = useSyncExternalStore(subscribeReads, readContext)
  return <FormatDialog key={JSON.stringify([scope, props.accountId, props.product, props.currency])} {...props} scope={scope}/>
}

function FormatDialog(props: Props & { scope: number }) {
  const { t } = useI18n()
  const Icon = props.initial ? { check: RefreshCw, pending: FileSearch, update: FileUp, stop: CircleStop, csv: FileUp }[props.initial] : Search
  const [open, setOpen] = useState(false)
  const [working, setWorking] = useState(false)
  const changed = useRef(false)
  const linked = useRef(false)
  const close = () => {
    setOpen(false)
    if (changed.current && readContext() === props.scope) props.onChanged?.(linked.current)
    linked.current = false
    changed.current = false
  }
  return <Dialog open={open} onOpenChange={(value,event) => {
    if (working && !value) { event.cancel(); return }
    if (value) setOpen(true)
    else close()
  }}>
    {!props.hidden && <DialogTrigger render={<Button type="button" variant={props.mode === 'picker' ? 'link' : 'outline'}
      size="sm" disabled={props.disabled} className={props.mode === 'picker'
        ? 'h-auto max-w-full px-0 py-1 text-table whitespace-normal'
        : 'h-auto min-h-7 max-w-full py-1 whitespace-normal'}/>}>
      {props.mode === 'account' && <Icon aria-hidden="true"/>}
      <span className="min-w-0 wrap-anywhere">{props.label || (props.mode === 'manage' ? t('账单格式', 'Statement formats') : t('查找账单格式', 'Find a statement format'))}</span>
    </DialogTrigger>}
    {open && <DialogContent scrollable aria-describedby={undefined} showCloseButton={!working} className="grid-cols-[minmax(0,1fr)] sm:max-w-xl lg:max-w-3xl">
      <FormatPanel {...props} working={working} setWorking={setWorking}
        changed={binding => { changed.current = true; linked.current ||= !!binding }} close={close}/>
    </DialogContent>}
  </Dialog>
}

function FormatPanel({ mode, createAccount, product, accountId, onSelect, scope, disabled, initial, returnMonth,
  working, setWorking, changed, close, query = '' }: Props & {
    scope: number; working: boolean; setWorking: (busy: boolean) => void; changed: (binding?: boolean) => void; close: () => void
}) {
  const { t, locale } = useI18n()
  const { data, error, busy: reading, retry } = useRead(directoryPath, statementFormats.read)
  const [tab, setTab] = useState<Tab>('all')
  const [search, setSearch] = useState(query)
  const [region, setRegion] = useState('')
  const [kind, setKind] = useState(product ?? '')
  const [stage, setStage] = useState<Stage>(initial === 'stop' ? 'stop' : initial === 'csv' ? 'trials' : 'browse')
  const [key, setKey] = useState('')
  const [selected, setSelected] = useState(accountId ?? '')
  const [feedback, setFeedback] = useState('')
  const [failure, setFailure] = useState('')
  const [done, setDone] = useState<Done | null>(null)
  const sending = useRef(false)
  const alive = useRef(true)
  const first = useRef(true)
  const bundle = useRef<HTMLInputElement>(null)
  const current = () => alive.current && scope === readContext()
  useLayoutEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  const target = data?.accounts.find(a => a.account_id === selected)
  const fixed = mode === 'account'
  const latest = data?.formats.find(f => formatKey(f) === key || formatKey(localVersion(f)) === key)
  const row = latest && (formatKey(latest) === key ? latest : localVersion(latest))
  const previous = latest && localVersion(latest)
  const run = (task: () => Promise<void>) => {
    if (sending.current || !current() || disabled) return
    sending.current = true
    setWorking(true)
    setFailure('')
    setFeedback('')
    void task().catch(reason => {
      if (current()) setFailure(reason instanceof ApiError && reason.status > 0 && reason.status < 500
        ? t(reason.detail, 'Check the selected account, format and month.')
        : t('结果待核实，请刷新。', 'Refresh to verify the result.'))
    }).finally(() => {
      sending.current = false
      if (current()) setWorking(false)
    })
  }
  const locked = disabled || working || reading
  const refresh = () => run(async () => {
    try {
      await statementFormats.change('refresh')
      changed()
    } catch {
      if (current()) setFailure(t('暂时无法检查更新', 'Could not check for updates'))
    }
  })
  useEffect(() => {
    if (!initial || !first.current || !data || reading || disabled || error || peekRead(directoryPath).loading) return
    first.current = false
    if (initial === 'check') return refresh()
    if (initial === 'stop' || initial === 'csv') return
    const suggested = initial === 'pending' ? pendingFormat(data, target)
      : data.formats.find(f => newerForAccount(f, target) && available(f))
    if (suggested) {
      setKey(formatKey(suggested))
      setStage('detail')
    } else setFeedback(t('原格式不可用，请重选。', 'Format unavailable. Choose another.'))
  }, [data, reading, disabled, error])
  const browse = () => {
    setKey('')
    setSelected(accountId ?? '')
    setStage('browse')
    setFailure('')
    setFeedback('')
  }
  if (stage === 'trials') return <TrialFormats initial={search} back={initial === 'csv' ? close : browse}
    disabled={!!disabled || working || reading} accounts={mode === 'picker' || error ? [] : data?.accounts ?? []}
    accountId={accountId} month={returnMonth} setWorking={setWorking}
    onAdded={mode === 'manage' && !error ? () => { changed(); retry() } : undefined}
    picker={mode === 'picker'} createAccount={createAccount}
    onSaved={month => {
      if (!current()) return
      changed(true)
      close()
      if (!returnMonth) navigate(BASE + '/month/' + month + '?step=1')
    }}/>
  const trials = <Button type="button" size="sm" variant="outline" disabled={locked}
    onClick={() => setStage('trials')}>{t('社区 CSV 格式', 'Community CSV formats')}</Button>
  const title = done ? t('账单格式', 'Statement formats') : stage === 'stop'
    ? t('停用自动导入', 'Stop automatic import') : stage === 'remove'
      ? t('移除本机格式', 'Remove local format') : stage === 'detail'
        ? t('账单格式详情', 'Statement format details') : t('账单格式', 'Statement formats')
  const completed = (month: string, href: string | null, stop = false) => {
    if (!current()) return
    changed(true)
    setDone({ month, href: appHref(href), stop })
    retry()
  }
  const back = <Button type="button" size="sm" variant="link" className="px-0" disabled={working}
    onClick={stage === 'stop' ? close : stage === 'remove' ? () => setStage('detail') : browse}>
    {stage === 'stop' || stage === 'remove' ? t('取消', 'Cancel') : t('返回', 'Back')}
  </Button>
  const missing = <p role="alert" className="m-0 text-sm text-warn">
    {t('账户或格式已变更，请重选。', 'Account or format changed. Choose again.')}
  </p>
  const mutate = (f: StatementFormat, action: 'install' | 'remove') => run(async () => {
    await statementFormats.change(action, f)
    if (!current()) return
    changed()
    if (action === 'remove') browse()
    setFeedback(action === 'install' ? t('已安装', 'Installed') : t('已从本机移除', 'Removed from this device'))
  })
  const finish = (href: string) => { close(); navigate(href) }
  const status = data?.status
  const unavailable = status === 'unconfigured'
    ? t('暂时无法获取目录', 'Catalog unavailable')
    : status === 'expired' ? t('目录已过期', 'Catalog expired')
    : status && ['offline', 'unavailable'].includes(status)
      ? t('暂时无法检查更新', 'Could not check for updates') : ''
  const manual = <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
    <Button type="button" size="sm" variant="outline" disabled={working} onClick={close}>{t('继续手动记录', 'Continue manually')}</Button>
    <Button type="button" size="sm" variant="link" className="px-0" disabled={working} onClick={() => run(async () => {
      const state = await manualTemplate(locale === 'en' ? 'en' : 'zh')
      if (state === 'error' || state === 'exists') setFailure(t('标准表未保存，请更换文件名。', 'Template not saved. Choose a different file name.'))
    })}>{t('下载标准表', 'Download template')}</Button>
    <a className="text-sm text-forest hover:underline" target="_blank" rel="noreferrer noopener"
      href="https://github.com/leslieeeth/incake-connectors/blob/main/GUIDE.md">{t('贡献指南', 'Contribute a format')}</a>
  </div>
  const offlineImport = mode === 'manage' && <>
    <input ref={bundle} hidden type="file" disabled={locked} onChange={event => {
      const file = event.target.files?.[0]
      event.target.value = ''
      if (file) run(async () => {
        await statementFormats.importDirectory(file)
        if (!current()) return
        changed()
        setTab('all')
        setRegion('')
        setKind('')
        setSearch('')
        setFeedback(t('已导入离线目录', 'Offline directory imported'))
      })
    }}/>
    <Button type="button" variant="link" size="sm" className="px-0" disabled={locked}
      onClick={() => bundle.current?.click()}>{t('导入离线目录', 'Import offline directory')}</Button>
  </>
  const formats = data?.formats ?? []
  const regions = [...new Set(formats.map(f => f.region).filter(Boolean))].sort()
  const fixedProduct = product || (fixed && target?.product) || ''
  const matches = (tab === 'installed' ? formats.map(localVersion) : formats).filter(f => {
    if (tab === 'installed' && f.installed_revision == null) return false
    if (tab === 'updates' && !updateOffered(f) && !data?.accounts.some(a => newerForAccount(f, a))) return false
    if ((fixedProduct || kind) && (fixedProduct || kind) !== f.product || region && f.region !== region) return false
    return search.trim().split(/[,，\s]+/u).map(normalize).every(q =>
      [f.name, f.name_en, ...f.aliases, f.region, f.export_name, f.export_name_en, productLabel(f.product, t), 'CSV']
        .some(s => s && normalize(s).includes(q)))
  }).sort((a, b) => Number(available(b)) - Number(available(a)) || Number(installed(b)) - Number(installed(a)))
  const emptyLabel = unavailable || error ? '' : status === 'empty' && tab !== 'installed'
    ? t('尚未下载目录', 'Catalog not downloaded') : tab === 'updates' ? t('暂无更新', 'No updates available')
    : tab === 'installed' ? t('尚未安装账单格式', 'No formats installed')
      : t('无匹配格式', 'No matching formats')
  const candidates = (data?.accounts ?? []).filter(a => a.product === row?.product)
  const countLabels = (label: (a: FormatTarget) => string) => {
    const counts = new Map<string, number>()
    for (const target of candidates) {
      const key = label(target)
      counts.set(key, (counts.get(key) ?? 0) + 1)
    }
    return counts
  }
  const names = countLabels(a => targetLabel(a, t))
  const labelFor = (a: FormatTarget) => {
    const name = targetLabel(a, t)
    return names.get(name) === 1 ? name : [name, a.start_month].join(' ')
  }
  const labels = countLabels(labelFor)
  const accountOptions = candidates.filter(a => labels.get(labelFor(a)) === 1)
  return <>
    <DialogHeader className="min-w-0 flex-row items-center justify-between gap-4 pr-10">
      <DialogTitle className="min-w-0 wrap-anywhere">{title}</DialogTitle>
      {!done && stage === 'detail' && back}
    </DialogHeader>
    {working && <p className="m-0 text-sm text-ink-3" role="status">{t('处理中…', 'Working…')}</p>}
    {failure && <p role="alert" className="m-0 wrap-anywhere text-sm text-neg">{failure}</p>}
    {feedback && <p role="status" className="m-0 wrap-anywhere text-sm text-ink-2">{feedback}</p>}
    {error && !done && <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-neg">
      {t('无法读取账单格式', 'Could not load statement formats')}
      <Button type="button" size="sm" variant="outline" disabled={working || reading} onClick={() => retry()}>{t('重新读取', 'Reload')}</Button>
    </div>}
    {done ? <div className="grid gap-4">
      <p className="m-0 wrap-anywhere text-body" role="status">
        {done.stop ? t('从 ' + done.month + ' 起手动记录', 'Manual entry from ' + done.month)
          : t('从 ' + done.month + ' 起使用此格式', 'Using this format from ' + done.month)}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" onClick={close}>{t('完成', 'Done')}</Button>
        {returnMonth && <Button type="button" onClick={() => finish(BASE + '/month/' + encodeURIComponent(returnMonth) + '?step=1')}>
          {t('返回月结', 'Return to month')}</Button>}
        {!done.stop && !returnMonth && done.href && <Button type="button" onClick={() => finish(done.href!)}>
          {t('去导入账单', 'Import statements')}</Button>}
      </div>
    </div> : !data ? (error ? <>{trials}{manual}{offlineImport}</> : <p role="status" className="m-0">{t('正在读取…', 'Loading…')}</p>)
      : stage === 'stop' ? <>
        {target?.binding && !target.binding.stop_month
          ? <StopFormat key={target.binding.revision} account={target} disabled={Boolean(locked || error)} run={run}
              done={month => completed(month, null, true)} cancel={close}/> : missing}
      </> : stage === 'browse' ? <>
        <div className="flex flex-wrap items-center gap-2">
          {([['all', t('全部', 'All')], ['installed', t('已安装', 'Installed')], ['updates', t('可更新', 'Updates')]] as const)
            .map(([value, label]) => <Button key={value} type="button" size="sm"
              aria-pressed={tab === value} variant={tab === value ? 'secondary' : 'link'} onClick={() => setTab(value)}>{label}</Button>)}
          <Button type="button" size="sm" className="ml-auto px-0" variant="link" disabled={locked}
            onClick={refresh}>{t('检查更新', 'Check for updates')}</Button>
        </div>
        <div className="flex flex-wrap gap-2">
          <Input type="search" className="min-w-0 flex-1 basis-56" autoComplete="off" value={search}
            aria-label={t('搜索银行或机构', 'Search banks or institutions')} placeholder={t('搜索银行或机构', 'Search banks or institutions')}
            onChange={e => setSearch(e.target.value)}/>
          {!!regions.length && <FilterSelect size="default" label={t('地区', 'Region')} placeholder={t('全部地区', 'All regions')}
            className="w-auto max-w-full" value={region} items={regions.map(value => ({value, label:value}))} onChange={setRegion}/>}
          {!fixedProduct && <FilterSelect size="default" label={t('产品', 'Product')} placeholder={t('全部产品', 'All products')}
            className="w-auto max-w-full" value={kind} onChange={value => setKind(value === 'deposit' || value === 'credit_card' ? value : '')}
            items={(['deposit', 'credit_card'] as const).map(value => ({ value, label:productLabel(value,t) }))}/>}
        </div>
        <div>{trials}</div>
        {unavailable && !failure && <p role="status" className="m-0 text-sm text-warn">{unavailable}</p>}
        {matches.length ? <ul className="m-0 grid min-w-0 list-none gap-2 p-0">
          {matches.map(f => <li key={formatKey(f)} className="min-w-0">
            <button type="button" data-format-choice={f.format_id}
              className="flex w-full min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-input py-2 text-left text-table hover:bg-bg-neutral focus-visible:outline-2 focus-visible:outline-forest"
              disabled={locked} onClick={() => { setKey(formatKey(f)); setStage('detail'); setFeedback(''); setFailure('') }}>
              <span className="grid min-w-0 flex-1 basis-44 gap-1 wrap-anywhere">
                <span className="font-bold text-ink">{t(f.name, f.name_en)}</span>
                <span className="flex flex-wrap gap-x-3 text-ink-2">
                  <span>{exportLabel(f,t)}</span>
                  {!fixedProduct && <span>{productLabel(f.product,t)}</span>}
                  <span>{f.region}</span>
                </span>
              </span>
              <span className="text-ink-2">{f.installed_withdrawn && !f.withdrawn ? t('已安装版本已撤回', 'Installed version withdrawn') : f.withdrawn ? t('已撤回', 'Withdrawn')
                : !f.compatible ? t('需更新应用', 'App update required')
                  : updateOffered(f) || newerForAccount(f, fixed ? target : undefined) ? t('可更新', 'Update available')
                    : installed(f) ? t('已安装', 'Installed') : t('可安装', 'Available to install')}</span>
            </button>
          </li>)}
        </ul> : <>
          {emptyLabel && <p role="status" className="m-0">{emptyLabel}</p>}
          {manual}
        </>}
        {offlineImport && <div>{offlineImport}</div>}
      </> : <>
        {!row ? missing : stage === 'remove' ? <>
          <p className="m-0 wrap-anywhere text-body">{formatLabel(row,t)}</p>
          <div className="flex flex-wrap items-center gap-4">{back}<Button type="button" variant="danger" disabled={locked || !!error || !row.can_remove}
            onClick={() => mutate(row, 'remove')}>{t('确认移除', 'Confirm removal')}</Button></div>
        </> : <>
          {previous && latest && previous !== latest && <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" variant={row === latest ? 'link' : 'secondary'} aria-pressed={row !== latest}
              disabled={locked} onClick={() => { setKey(formatKey(previous)); setFeedback('') }}>{t('已安装版本', 'Installed version')}</Button>
            <Button type="button" size="sm" variant={row === latest ? 'secondary' : 'link'} aria-pressed={row === latest}
              disabled={locked} onClick={() => { setKey(formatKey(latest)); setFeedback('') }}>{t('最新版本', 'Latest version')}</Button>
          </div>}
          <dl className="m-0 grid min-w-0 grid-cols-[min(32%,7rem)_minmax(0,1fr)] items-baseline gap-x-3 gap-y-3 text-table" data-format-detail>
            <dt className="text-ink-3">{t('机构', 'Institution')}</dt>
            <dd className="m-0 min-w-0 wrap-anywhere font-bold">{t(row.name, row.name_en)}</dd>
            <dt className="text-ink-3">{t('格式', 'Format')}</dt>
            <dd className="m-0 min-w-0 wrap-anywhere">{exportLabel(row, t)}</dd>
            {fixed && target && <>
              <dt className="text-ink-3">{t('账户', 'Account')}</dt>
              <dd className="m-0 flex min-w-0 flex-wrap gap-x-3 wrap-anywhere">
                <span>{target.name}</span>
                {(target.binding || target.currencies.length === 1) && <span>{target.binding?.currency ?? target.currencies[0]}</span>}
              </dd>
            </>}
          </dl>
          {!available(row) && <p role="status" className="m-0 text-sm text-warn">
            {row.withdrawn ? t('此格式已撤回', 'This format was withdrawn') : t('先更新应用', 'Update the app first')}
          </p>}
          {!fixed && <div className="flex flex-wrap items-center gap-x-4 gap-y-2 empty:hidden">
            {available(row) && !installed(row) && <Button type="button" size="sm" variant="outline"
              disabled={locked || !!error} onClick={() => mutate(row, 'install')}>
              {updateOffered(row) ? t('下载新版', 'Download update') : t('仅安装格式', 'Install only')}
            </Button>}
            {row.installed_revision != null && row.can_remove && <Button type="button" size="sm" variant="link" disabled={locked || !!error}
              onClick={() => { setFeedback(''); setStage('remove') }}>{t('移除本机格式', 'Remove from this device')}</Button>}
          </div>}
          {available(row) && (mode === 'picker' ? <>
            {installed(row) && onSelect && <div className="flex"><Button type="button" disabled={locked || !!error}
              onClick={() => { onSelect(row); close() }}>{t('使用此格式', 'Use this format')}</Button></div>}
          </> : <>
            {!fixed && candidates.length > accountOptions.length && <p className="m-0 text-sm text-ink-2">
              {t('同名账户请从详情页关联。', 'Link identical names from account details.')}
            </p>}
            {!fixed && accountOptions.length > 0 && <Field label={t('关联到已有账户', 'Link to an existing account')}>
              <FilterSelect className="w-full" size="default" wrapLabels value={selected} disabled={locked || !!error}
                items={accountOptions.map(a => ({value:a.account_id, label:labelFor(a)}))} onChange={setSelected}
                label={t('目标账户', 'Target account')} placeholder={t('选择已有账户', 'Choose an account')}/>
            </Field>}
            {fixed && !target ? missing : !fixed && !candidates.length
              ? <p className="m-0 text-sm text-ink-2">{t('没有可关联的同类型账户。', 'No account of this type is available.')}</p>
              : target && (fixed || accountOptions.includes(target)) && <>
                {!target.can_link || target.product !== row.product
                  ? <p className="m-0 text-sm text-warn">{t(target.reason || '当前账户不支持此格式。', 'This account cannot use this format.')}</p>
                  : target.binding && target.binding.provider !== row.provider
                    ? <p className="m-0 text-sm text-ink-2">{t('先在账户详情停用原格式。', 'Stop the old format in account details first.')}</p>
                  : target.binding && target.binding.mapping_revision >= row.revision
                    ? <p className="m-0 text-sm text-ink-2">{target.binding.mapping_revision === row.revision
                      ? t('此账户已使用该版本。', 'This account already uses this version.')
                      : t('此账户已使用更新版本。', 'This account already uses a newer version.')}</p>
                  : <FormatTrial key={JSON.stringify([target.account_id, target.binding?.revision, target.start_month, target.currencies, key])}
                      account={target} format={row} disabled={Boolean(locked || error)} run={run}
                      done={completed} reload={() => retry()}/>}
              </>}
          </>)}
        </>}
      </>}
  </>
}
