import { useI18n } from '../../i18n'
import { CollapseChevron } from '../Collapse'
import { uploadGuide } from './uploadLanguage'
import type { EnrichmentRow, UploadChannelRow } from '../../api/types'

export function UploadDetailsButton({ open, files, toggle }: {
  open: boolean; files: boolean; toggle: () => void
}) {
  const { t } = useI18n()
  return <button type="button" aria-expanded={open} onClick={toggle}
    className="flex min-h-8 items-center gap-1 rounded-input px-1 text-min text-ink-2 cursor-pointer focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
    <CollapseChevron open={open} className="size-3.5" />
    {files ? t('资料详情', 'File details') : t('取单说明', 'Where to get the statement')}
  </button>
}

export function UploadGuide({ row }: { row: UploadChannelRow | EnrichmentRow }) {
  const { t } = useI18n()
  const hint = row.upload
  return <div className="min-w-0 flex-1 basis-56 space-y-1 text-min text-ink-3 [overflow-wrap:anywhere]">
    {row.source && <p className="m-0">{uploadGuide(row, t)}</p>}
    {hint?.hint && <p className="m-0">{t(hint.hint, hint.hint_en || hint.hint)}</p>}
  </div>
}
