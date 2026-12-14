import { useI18n } from "../../i18n"
import type { CorrectionNotice } from '../../api/contracts/correctionNotice'
import { appHref, correctionHref } from '../../lib/correctionUi'
import { navigate } from '../../router'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'

export function CorrectionNotices({ notices }: { notices?: CorrectionNotice[] }) {
  const { t: uiText } = useI18n()
  if (!notices?.length) return null
  return <div className="space-y-2">{notices.map((notice, index) => {
    const href = appHref(notice.href) ?? correctionHref(notice.correction_id)
    return <Banner key={notice.correction_id ?? notice.candidate_id ?? index} tone="warn">
      <span>{notice.detail}</span><Button variant="outline" size="sm" className="ml-2" onClick={() => navigate(href)}>{uiText("继续处理更正", "Continue correction")}</Button>
    </Banner>
  })}</div>
}
