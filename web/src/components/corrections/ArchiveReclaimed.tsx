import { useI18n } from "../../i18n"
import { archiveVersionLabel } from '../../lib/archivePresentation'
import { ApiError } from '../../api/errors'
import { BASE, navigate } from '../../router'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'

export function reclaimedArchive(error: unknown) {
  const body = error instanceof ApiError ? error.body as { code?: string; month?: string; archive?: string; reclaimed_at?: string } | null : null
  return body?.code === 'archive_reclaimed' ? body : null
}
export function ArchiveReclaimed({ error }: { error: unknown }) {
  const { t: uiText } = useI18n()
  const value = reclaimedArchive(error)
  if (!value) return null
  return <Banner tone="warn"><p className="m-0">{uiText("此版本已回收。", "This version is no longer available.")}{value.month} {archiveVersionLabel(value.archive, uiText)}</p>
    {value.month && <Button variant="outline" size="sm" className="mt-2"
      onClick={() => navigate(`${BASE}/statements?${new URLSearchParams({ month: value.month! })}`)}>
      {uiText("查看本月可用报表", "View available reports")}
    </Button>}
  </Banner>
}
