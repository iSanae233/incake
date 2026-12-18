import mark from '../assets/incake-mark.svg'
import { useI18n } from '../i18n'

export function CakeWait({ compact = false, label }: { compact?: boolean; label?: string }) {
  const { t } = useI18n()
  return <span data-cake-wait role="status" className={compact
    ? 'inline-flex items-center align-middle' : 'flex min-w-0 items-center gap-3 py-2'}>
    <span className="sr-only">{label ?? t('请稍候…', 'Please wait…')}</span>
    <span aria-hidden="true" className={compact ? 'cake-layers w-5' : 'cake-layers w-10'}>
      <img src={mark} alt="" />
      <img src={mark} alt="" />
    </span>
  </span>
}
