import { useI18n } from "../../i18n"
import { useRef, useState } from 'react'
import { corrections, versionCatalogPath } from '../../api/corrections'
import { useRead } from '../../api/useRead'
import { ApiError } from '../../api/errors'
import { BASE, navigate } from '../../router'
import { correctionHref } from '../../lib/correctionUi'
import { Banner } from '../layout/Banner'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogTitle, DialogHeader } from '../ui/dialog'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '../ui/table'
import { Section, SectionHead, SectionBody } from '../layout/Section'
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuItem } from '../ui/dropdown-menu'
import { CorrectionTimestamp } from './CorrectionTimestamp'
import { MonthInput } from '../MonthInput'
import { archiveVersionLabel } from '../../lib/archivePresentation'

export function VersionManager({ month: sourceMonth, onChanged, open: controlled, onOpenChange, hideTrigger = false }: { month: string; onChanged?: () => void; open?: boolean; onOpenChange?: (open: boolean) => void; hideTrigger?: boolean }) {
  const { t: uiText } = useI18n()
  const [localOpen, setLocalOpen] = useState(false), open = controlled ?? localOpen, setOpen = onOpenChange ?? setLocalOpen
  return <>{!hideTrigger && <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}>{uiText("管理版本", "Manage versions")}</Button>}
    <Dialog open={open} onOpenChange={setOpen}><DialogContent className="sm:max-w-[min(48rem,calc(100vw-2rem))]">
      <DialogHeader><DialogTitle>{uiText("报表版本", "Report version")}</DialogTitle></DialogHeader>
      {open && <Versions month={sourceMonth} onChanged={onChanged} onView={() => setOpen(false)}/>}
    </DialogContent></Dialog></>
}
function Versions({ month: initial, onChanged, onView }: { month: string; onChanged?: () => void; onView: () => void }) {
  const { t: uiText } = useI18n()
  const [month, setMonth] = useState(initial), [busy, setBusy] = useState(false), [error, setError] = useState('')
  const read = useRead(month ? versionCatalogPath(month) : null, () => corrections.versions(month))
  const attempts = useRef(new Map<string, string>())
  const command = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError('')
    try { await fn(); read.retry(); onChanged?.() } catch (e) { setError(e instanceof ApiError ? e.detail : uiText('版本操作未完成，请重试。', 'Could not update the version. Try again.')) }
    finally { setBusy(false) }
  }
  return <div className="max-h-[calc(100dvh-9rem)] min-w-0 space-y-4 overflow-auto scrollbar-thin">
    <MonthInput size="compact" value={month} onChange={setMonth}/>
    {error && <Banner tone="bad">{error}</Banner>}
    {read.error && <Banner tone="warn">{read.error}<Button variant="outline" size="sm" onClick={read.retry}>{uiText("重试读取", "Retry")}</Button></Banner>}
    {month && !read.data && !read.error && <p role="status">{uiText("正在读取版本…", "Loading versions…")}</p>}
    {read.data && <>
      <Table className="max-sm:block" density="reading" scrollLabel={uiText("报表版本列表", "Report versions")}><TableHeader className="max-sm:sr-only"><TableRow><TableHead className="text-left">{uiText("版本", "Version")}</TableHead><TableHead className="text-left">{uiText("发行时间", "Issued on")}</TableHead><TableHead className="text-left">{uiText("状态", "Status")}</TableHead><TableHead className="text-left">{uiText("操作", "Actions")}</TableHead></TableRow></TableHeader>
        <TableBody className="max-sm:grid max-sm:gap-5">{read.data.archives.map(archive => <TableRow className="bg-transparent max-sm:grid max-sm:grid-cols-[minmax(0,1fr)_auto] max-sm:items-center max-sm:gap-x-2 max-sm:[&>td]:px-0 max-sm:[&>td]:py-1" key={archive.month + ':' + archive.archive}>
          <TableCell className="text-left max-sm:first:pl-0 max-sm:whitespace-normal max-sm:font-bold">{archive.month} {archiveVersionLabel(archive.archive, uiText)}</TableCell><TableCell className="text-left max-sm:col-span-2 max-sm:row-start-2 max-sm:text-min max-sm:text-ink-3"><CorrectionTimestamp value={archive.created_at}/></TableCell>
          <TableCell className="text-left max-sm:col-start-2 max-sm:row-start-1"><div className="flex flex-wrap gap-1">{archive.current && <Badge variant="ok">{uiText("当前", "Current")}</Badge>}{archive.pinned && <Badge variant="mut">{uiText("指定保留", "Keep version")}</Badge>}{archive.reclaimed && <Badge variant="mut">{uiText("已回收", "Removed")}</Badge>}{archive.retention_reason === 'dependency_blocked' && <Badge variant="warn">{uiText("核对依据待处理", "Evidence needs review")}</Badge>}</div></TableCell>
          <TableCell className="text-left max-sm:col-span-2 max-sm:row-start-3 max-sm:last:pr-0"><div className="flex flex-wrap gap-2">
            {archive.allowed_actions.includes('view') && <Button variant="outline" size="sm" onClick={() => { onView(); navigate(BASE + '/statements?' + new URLSearchParams({ month: archive.month, asof: archive.archive })) }}>{uiText("查看", "View")}</Button>}
            <DropdownMenu><DropdownMenuTrigger render={<Button variant="outline" size="sm" disabled={busy || read.busy}/>}>{uiText("更多", "More")}</DropdownMenuTrigger><DropdownMenuContent className="w-60 max-w-[calc(100vw-2rem)]"><DropdownMenuGroup><DropdownMenuLabel>{archive.month} {archiveVersionLabel(archive.archive, uiText)}</DropdownMenuLabel>
            {archive.allowed_actions.includes('pin') && <DropdownMenuItem disabled={busy || read.busy} onClick={() => { void command(() => corrections.pin(archive.month, archive.archive, read.data!.revision, true)) }}>{uiText("指定保留", "Keep version")}</DropdownMenuItem>}
            {archive.allowed_actions.includes('unpin') && <DropdownMenuItem disabled={busy || read.busy} onClick={() => { void command(() => corrections.pin(archive.month, archive.archive, read.data!.revision, false)) }}>{uiText("取消指定", "Unpin")}</DropdownMenuItem>}
            {archive.allowed_actions.includes('view_history') && <DropdownMenuItem onClick={() => { onView(); navigate(correctionHref() + '?' + new URLSearchParams({ month: archive.month })) }}>{uiText("查看该月更正记录", "View corrections for this month")}</DropdownMenuItem>}
            </DropdownMenuGroup></DropdownMenuContent></DropdownMenu>
          </div></TableCell>
        </TableRow>)}</TableBody></Table>
      {!read.data.archives.length && <p className="text-sm text-ink-3">{uiText("本月没有可列示的报表版本。", "No versions available this month.")}</p>}
      {read.data.retention.warnings.map((warning, index) => <Banner key={index} tone="warn">{warning}</Banner>)}
      {read.data.retention.pending.length > 0 && <Section><SectionHead title={uiText("旧版回收待处理", "Older versions pending removal")}/><SectionBody>{read.data.retention.pending.map(pending => <div key={pending.month} className="space-y-2 py-2">
        <p className="m-0 text-sm"><span className="mr-2 font-bold">{pending.month}</span>{pending.detail}</p>{pending.can_retry && <Button variant="outline" size="sm" disabled={busy} onClick={() => {
          const intent = JSON.stringify([pending.month, read.data!.revision]); if (!attempts.current.has(intent)) attempts.current.set(intent, crypto.randomUUID())
          void command(() => corrections.retryRetention([pending.month], read.data!.revision, attempts.current.get(intent)!))
        }}>{uiText("重试回收", "Retry removal")}</Button>}
      </div>)}</SectionBody></Section>}

    </>}
  </div>
}
