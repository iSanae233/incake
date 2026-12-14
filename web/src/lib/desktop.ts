




















type DeviceAppearanceBridge = (value?: { locale: 'zh-CN' | 'en'; theme: 'light' | 'dark' }) => Promise<unknown>

type PickSaveResult =
  | { ok: true; path: string }
  | { ok: false; reason: 'cancelled' | 'unavailable' | 'error'; detail?: string }

interface PywebviewBridge {
  api?: {
    appearance_preferences?: DeviceAppearanceBridge
    save_manual_template?: (lang: 'zh' | 'en') => Promise<'saved' | 'cancelled' | 'exists' | 'unavailable' | 'error'>
    pick_save_path?: (suggested?: string, directory?: string)
      => Promise<PickSaveResult> | PickSaveResult
  }
}

export const appearanceBridge = () => window.pywebview?.api?.appearance_preferences

declare global {
  interface Window { pywebview?: PywebviewBridge }
}




export async function pickSavePath(suggested: string): Promise<PickSaveResult> {
  const fn = window.pywebview?.api?.pick_save_path
  if (typeof fn !== 'function') return { ok: false, reason: 'unavailable' }
  try {
    const r = await fn(suggested)
     
    if (r && typeof r === 'object' && 'ok' in r) return r
  } catch {   }
  return { ok: false, reason: 'error' }
}
