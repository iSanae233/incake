import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { appearanceBridge } from './lib/desktop'

export type Locale = 'zh-CN' | 'en'
export type Theme = 'light' | 'dark' | 'system'
export type Appearance = { locale: Locale; theme: Theme }
export type Message = readonly [zh: string, en: string]
export type Translate = (zh: string, en: string) => string

export const common = {
  settings: ['设置', 'Settings'],
  loading: ['读取中…', 'Loading…'],
  search: ['搜索', 'Search'],
  cancel: ['取消', 'Cancel'],
  close: ['关闭', 'Close'],
  retry: ['重试', 'Retry'],
  refresh: ['刷新', 'Refresh'],
  save: ['保存', 'Save'],
  done: ['完成', 'Done'],
  previous: ['上一步', 'Back'],
  next: ['下一步', 'Next'],
  date: ['日期', 'Date'],
  amount: ['金额', 'Amount'],
  currency: ['币种', 'Currency'],
  account: ['科目', 'Account'],
  note: ['备注', 'Note'],
  memo: ['摘要', 'Memo'],
  status: ['状态', 'Status'],
  name: ['名称', 'Name'],
  source: ['来源', 'Source'],
  period: ['期间', 'Period'],
  all: ['全部', 'All'],
  confirm: ['确认', 'Confirm'],
  current: ['当前', 'Current'],
} as const satisfies Record<string, Message>

const defaults: Appearance = { locale: 'zh-CN', theme: 'light' }
const storageKey = 'ledger.appearance'
type SaveState = 'idle' | 'saving' | 'retrying' | 'failed'
const initialContext = { ...defaults, t: ((zh: string) => zh) as Translate,
  setLocale: (_locale: Locale) => {}, setTheme: (_theme: Theme) => {}, saveFailed: false, saveRetrying: false, retrySave: () => {} }
const AppearanceContext = createContext(initialContext)
export const useI18n = () => useContext(AppearanceContext)

function isAppearance(value: unknown): value is Appearance {
  return Boolean(value && typeof value === 'object' && 'locale' in value && 'theme' in value
    && (value.locale === 'zh-CN' || value.locale === 'en') && (value.theme === 'light' || value.theme === 'dark' || value.theme === 'system'))
}

function browserAppearance() {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
    return isAppearance(value) ? value : defaults
  } catch { return defaults }
}

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [appearance, setAppearance] = useState(browserAppearance)
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const latestSave = useRef(saveState)
  const current = useRef(appearance)
  const saveVersion = useRef(0)
  const queue = useRef(Promise.resolve())

  useLayoutEffect(() => { document.documentElement.lang = appearance.locale }, [appearance.locale])

  useLayoutEffect(() => {
    const root = document.documentElement
    const scheme = appearance.theme === 'system' ? window.matchMedia('(prefers-color-scheme: dark)') : null
    const applyTheme = () => {
      root.dataset.themeChanging = ''
      root.dataset.theme = scheme ? (scheme.matches ? 'dark' : 'light') : appearance.theme

      root.getBoundingClientRect()
      delete root.dataset.themeChanging
    }
    applyTheme()
    scheme?.addEventListener('change', applyTheme)
    return () => scheme?.removeEventListener('change', applyTheme)
  }, [appearance.theme])

  const persist = useCallback((next: Appearance, retry = false) => {
    const version = ++saveVersion.current
    const updateState = (state: SaveState) => {
      if (version !== saveVersion.current) return
      latestSave.current = state
      setSaveState(state)
    }
    updateState(retry ? 'retrying' : 'saving')
    const bridge = appearanceBridge()
    if (!bridge) {
      try { localStorage.setItem(storageKey, JSON.stringify(next)); updateState('idle') }
      catch { updateState('failed') }
      return
    }

    queue.current = queue.current.then(async () => {
      try {
        const saved = await bridge(next)
        updateState(isAppearance(saved) && saved.locale === next.locale && saved.theme === next.theme ? 'idle' : 'failed')
      } catch { updateState('failed') }
    })
  }, [])

  useEffect(() => {
    let active = true
    const readDevice = async () => {
      const bridge = appearanceBridge()
      if (!active || !bridge) return
      if (saveVersion.current) { persist(current.current); return }
      try {
        const saved = await bridge()
        if (!active || saveVersion.current || !isAppearance(saved)) return
        current.current = saved
        setAppearance(saved)
      } catch {   }
    }
    if (appearanceBridge()) void readDevice()
    else window.addEventListener('pywebviewready', readDevice, { once: true })
    return () => { active = false; window.removeEventListener('pywebviewready', readDevice) }
  }, [persist])

  const value = useMemo(() => {
    const update = (change: Partial<Appearance>) => {
      const next = { ...current.current, ...change }
      if (next.locale === current.current.locale && next.theme === current.current.theme) return
      current.current = next
      setAppearance(next)
      persist(next)
    }
    return { ...appearance, saveFailed: saveState === 'failed', saveRetrying: saveState === 'retrying',
      retrySave: () => { if (latestSave.current === 'failed') persist(current.current, true) },
      t: (zh: string, en: string) => appearance.locale === 'en' ? en : zh,
      setLocale: (locale: Locale) => update({ locale }), setTheme: (theme: Theme) => update({ theme }) }
  }, [appearance, saveState, persist])

  return <AppearanceContext.Provider value={value}>{children}</AppearanceContext.Provider>
}
