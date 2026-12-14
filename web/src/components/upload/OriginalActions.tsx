import { useState } from 'react'
import type { UploadOriginal } from '../../api/types'
import { useI18n } from '../../i18n'
import { Button } from '../ui/button'
import { bytes, when } from './uploadModel'

function OriginalLabel({ month, file }: { month: string; file: UploadOriginal }) {
  const { locale } = useI18n()
  return <span className="flex min-w-0 flex-wrap gap-x-2 text-min text-ink [overflow-wrap:anywhere]">
    <time>{month}</time><bdi>{file.name}</bdi><span>{bytes(file.size, locale)}</span><time>{when(file.mtime, locale)}</time>
  </span>
}

export function RemoveOriginal({ month, file, disabled, onConfirm }: {
  month: string
  file: UploadOriginal
  disabled: boolean
  onConfirm: (original: UploadOriginal) => void
}) {
  const { t } = useI18n()
  const [armed, setArmed] = useState<UploadOriginal | null>(null)
  if (!armed || !armed.version || armed.version !== file.version || armed.name !== file.name) {
    return <Button type="button" size="sm" variant="danger" disabled={disabled || !file.version}
      onClick={() => setArmed(file)}>{t('删除', 'Remove')}</Button>
  }
  return <div role="group" className="flex min-w-0 flex-col gap-2 rounded-input bg-neg-bg px-3 py-2">
    <span className="text-sm text-neg">{t('删除这份原件？此操作无法撤销。', 'Remove this original? This cannot be undone.')}</span>
    <OriginalLabel month={month} file={armed} />
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" variant="outline" disabled={disabled}
        onClick={() => setArmed(null)}>{t('取消', 'Cancel')}</Button>
      <Button type="button" size="sm" variant="danger-solid" disabled={disabled}
        onClick={() => { setArmed(null); onConfirm(armed) }}>{t('确认删除', 'Confirm removal')}</Button>
    </div>
  </div>
}

export type Replacement = { file: File; original: UploadOriginal | null }

export function ConfirmReplacement({ month, pending, current, busy, onCancel, onConfirm }: {
  month: string
  pending: Replacement
  current: UploadOriginal | null
  busy: boolean
  onCancel: () => void
  onConfirm: (file: File, original: UploadOriginal) => void
}) {
  const { t } = useI18n()
  const { original, file } = pending
  const matches = original !== null && current !== null && !!original.version
    && original.version === current.version && original.name === current.name
  return <div className="flex max-w-md flex-col gap-2 rounded-input bg-warn-bg px-3.5 py-2.5">
    {matches ? <>
      <span className="text-sm text-warn [overflow-wrap:anywhere]">
        {t(`用「${file.name}」覆盖以下原件？`, `Overwrite this original with “${file.name}”?`)}
      </span>
      <OriginalLabel month={month} file={original} />
    </> : <span role="alert" className="text-sm text-warn">
      {t('无法确认原件版本，请刷新页面核对后重新选择文件。', 'Refresh to check the current original, then choose the file again.')}
    </span>}
    <span className="flex flex-wrap gap-2">
      <Button type="button" size="sm" disabled={busy || !matches}
        onClick={() => { if (matches) onConfirm(file, original) }}>{t('确认替换', 'Confirm replacement')}</Button>
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onCancel}>{t('取消', 'Cancel')}</Button>
    </span>
  </div>
}
