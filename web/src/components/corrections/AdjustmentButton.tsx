import { useI18n } from "../../i18n"
import { useRead } from '../../api/useRead'
import { corrections, correctionOptionsPath } from '../../api/corrections'
import { correctionHref } from '../../lib/correctionUi'
import { navigate } from '../../router'
import { Button } from '../ui/button'

export function AdjustmentButton() {
  const { t: uiText } = useI18n()
  const read = useRead(correctionOptionsPath(), () => corrections.options())
  const action = read.data?.operation_types.find(type => type.type === 'adjustment_create')
  if (!action?.enabled) return null
  return <Button type="button" variant="outline" size="sm" onClick={() => navigate(correctionHref() + '?compose=adjustment')}>{uiText("新增调整凭证", "New adjusting entry")}</Button>
}
