

import { useState } from 'react'
import { Menu, RefreshCw } from 'lucide-react'
import { refreshReadData } from '../../api/readCache'
import { Button } from '../ui/button'
import { SettingsMenu } from './SettingsMenu'
import { useI18n } from '../../i18n'
import { BRAND } from '../../router'
import mark from '../../assets/incake-mark.svg'

export function Brand() {
  return <span className="incake-brand">
    <img src={mark} alt="" />{BRAND}
  </span>
}

const SWITCH = 'inline-flex size-7 items-center justify-center rounded-pill transition-colors focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none'

export function TopBar({ onMenu }: { onMenu?: () => void }) {
  const { t } = useI18n()
  return <header data-app-topbar className="sticky top-0 z-chrome bg-bg">
    <div className="mx-auto flex h-14 w-full max-w-(--container-page) items-center gap-3 px-page">
      {onMenu&&<button type="button" onClick={onMenu} aria-label={t('打开导航', 'Open navigation')}
        className={SWITCH+' text-ink-2 hover:bg-bg-neutral lg:hidden'}><Menu className="size-4"/></button>}
      <Brand/>
      <span className="ml-auto flex shrink-0 items-center gap-2"><RefreshDataButton/><SettingsMenu/></span>
    </div>
  </header>
}

function RefreshDataButton() {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  return <Button type="button" variant="outline" size="compact" loading={busy}
    onPointerDown={event => { if (event.button === 0) event.preventDefault() }}
    onClick={() => {
      const focused = document.activeElement as HTMLElement | null
      setBusy(true)
      void refreshReadData().finally(() => {
        setBusy(false)
         
         
        window.setTimeout(() => {
          if (focused?.isConnected && document.activeElement === document.body
            && !focused.closest('[inert]') && !focused.matches(':disabled')) focused.focus({ preventScroll: true })
        }, 0)
      })
    }}>
    <RefreshCw className="hidden size-4 sm:block" aria-hidden="true"/>{t('刷新数据', 'Refresh data')}
  </Button>
}
