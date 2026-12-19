import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useI18n } from '../i18n'
import { ChannelLogo as DefaultLogo } from './ChannelLogo'
import { Button } from './ui/button'
export { NeutralMark } from './ChannelLogo'

type Icons = Record<string, string>
let icons: Icons = {}
let generation = 0
const listeners = new Set<() => void>()
function subscribe(callback: () => void) {
  listeners.add(callback)
  return () => { listeners.delete(callback) }
}
const snapshot = () => icons
const publish = (next: Icons) => {
  generation++
  icons = next
  for (const cb of listeners) cb()
}

export function useDeviceIcons() {
  const [available, setAvailable] = useState(false)
  useEffect(() => {
    let active = true
    const load = async () => {
      const bridge = window.pywebview?.api?.channel_icons
      if (!bridge) return
      setAvailable(true)
      const start = generation
      try {
        const next = await bridge('read')
        if (active && start === generation && next) publish(next)
      } catch {   }
    }
    void load()
    window.addEventListener('pywebviewready', load)
    return () => { active = false; window.removeEventListener('pywebviewready', load) }
  }, [])
  return available
}

export function ChannelLogo(props: { id: string; size?: number; label?: string }) {
  const pack = useSyncExternalStore(subscribe, snapshot, snapshot)
  const src = Object.hasOwn(pack, props.id) ? pack[props.id] : undefined
  const [broken, setBroken] = useState<string>()
  const size = props.size ?? 30
  if (!src?.startsWith('data:image/png;base64,') || src === broken) return <DefaultLogo {...props}/>
  return <img alt="" className="shrink-0 object-contain" width={size} height={size} src={src}
    onError={() => setBroken(src)} style={{borderRadius:size * 8 / 30}}/>
}

export function IconPreferences() {
  const { t } = useI18n()
  const input = useRef<HTMLInputElement>(null)
  const pack = useSyncExternalStore(subscribe, snapshot, snapshot)
  const count = Object.keys(pack).length
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function change(file: File | null) {
    setBusy(true)
    setError('')
    try {
      if (file && file.size > 2 * 1024 * 1024) throw new Error()
      const data: unknown = file ? JSON.parse(await file.text()) : null
      const result = await window.pywebview?.api?.channel_icons?.(file ? 'install' : 'remove', data)
      if (!result) throw new Error()
      publish(result)
    } catch {
      setError(file ? t('无法安装，请检查图标包。', 'Could not install. Check the icon pack.')
        : t('无法移除图标包。', 'Could not remove the icon pack.'))
    } finally { setBusy(false) }
  }
  return <div className="space-y-3">
    <input ref={input} hidden type="file" accept=".json,application/json" disabled={busy}
      onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ''; if (file) void change(file) }}/>
    <p className="m-0 text-sm text-ink-2" role="status">{count
      ? t(`本机已启用 ${count} 个渠道图标`, `${count} channel icons enabled on this device`)
      : t('使用内置图标', 'Using built-in icons')}</p>
    {error && <p className="m-0 text-sm text-neg" role="alert">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <Button type="button" disabled={busy} onClick={() => input.current?.click()}>
        {count ? t('更换图标包', 'Replace icon pack') : t('导入图标包', 'Import icon pack')}
      </Button>
      {!!count && <Button type="button" variant="outline" disabled={busy} onClick={() => void change(null)}>
        {t('恢复内置图标', 'Restore built-in icons')}
      </Button>}
    </div>
  </div>
}
