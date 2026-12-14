import { useI18n } from "../i18n"
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { goCorrection } from '../lib/correctionUi'
import { publicErrorMessage } from '../api/errors'
import { ArchiveReclaimed, reclaimedArchive } from './corrections/ArchiveReclaimed'
 
export function ReadNotice({ error, retained = false, retry }: { error: unknown; retained?: boolean; retry?: () => void }) {
  const { t: uiText } = useI18n()
  if (!error) return null
  if (reclaimedArchive(error)) return <ArchiveReclaimed error={error}/>
  const detail = typeof error === 'string' ? error : publicErrorMessage(error, '暂时无法读取，请重试。')
  const body = typeof error === 'object' ? (error as { body?: { code?: string; currencies?: string[]; accounts?: string[] } }).body : undefined
  return <Banner tone="bad" className="[overflow-wrap:anywhere]">{retained && uiText("更新失败，以下为上次成功读取的数据。", "Update failed. Showing the last available data.")}{detail}
    {Boolean(body?.currencies?.length) && <span className="block">{uiText("币种：", "Currency: ")}{body!.currencies!.join('、')}</span>}
    {Boolean(body?.accounts?.length) && <details className="mt-1 text-min">
      <summary className="cursor-pointer">{uiText("查看涉及的科目", "View affected accounts")}</summary>
      <span className="break-all">{body!.accounts!.join('、')}</span>
    </details>}
    {retry && <Button size="sm" variant="outline" className="ml-2 text-ink-2" onClick={retry}>{uiText("重试", "Retry")}</Button>}
    {body?.code === 'correction_recovery_required' && <Button size="sm" variant="outline" className="ml-2" onClick={() => goCorrection()}>{uiText("前往更正记录", "Go to corrections")}</Button>}
  </Banner>
}
