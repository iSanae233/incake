 
import { useI18n } from '../i18n'
import { Button } from '../components/ui/button'
import { BASE, navigate } from '../router'
import { invalidateReads } from '../api/readCache'
import { DEMO_SESSION_KEY } from '../lib/demoSession'

export const isAuthed = () => window.localStorage.getItem(DEMO_SESSION_KEY) === '1'

export function LoginPage() {
  const { t } = useI18n()
  const enter = () => {
    window.localStorage.setItem(DEMO_SESSION_KEY, '1')
    invalidateReads(true)
    navigate(BASE, { replace: true })
  }
  return <div className="flex min-h-[78vh] items-center justify-center">
    <div className="w-full max-w-sm">
      <h1 className="m-0 mb-4 text-body font-bold text-ink">{t('公开演示', 'Public demo')}</h1>
      <p className="m-0 mb-4 text-sm text-ink-2">{t('仅限示例数据', 'Sample data only')}</p>
      <Button className="w-full" size="lg" onClick={enter}>{t('进入演示账本', 'Open demo ledger')}</Button>
    </div>
  </div>
}
