import { identifyReasonCn } from '../../api/labels'
import type { EnrichmentRow, IdentifyReasonCode } from '../../api/types'
import type { Translate } from '../../i18n'

const identifyEnglish: Record<IdentifyReasonCode, string> = {
  ok: 'Readable',
  pdf_locked: 'Password required',
  xlsx_unparseable: 'Unreadable spreadsheet',
  unsupported: 'Unrecognized file',
  period_mismatch: 'Wrong month',
  parse_failed: 'Could not read file',
  ocr_unavailable: 'Text recognition unavailable',
}

export const uploadGuide = (row: { source: string; source_en?: string }, t: Translate) =>
  t(row.source, row.source_en || row.source)

export const uploadName = (row: EnrichmentRow, t: Translate) =>
  t(row.upload?.title || row.name, row.upload?.title_en || row.name_en || row.upload?.title || row.name)

export const uploadReadState = (reason: IdentifyReasonCode, t: Translate) => t(identifyReasonCn(reason), identifyEnglish[reason] ?? reason)
