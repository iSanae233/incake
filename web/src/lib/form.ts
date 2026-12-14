

































import { useEffect, useRef } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'

import { scrollElementIntoView, scrollToTop } from './scroll'

export function enterSubmits(run: () => void, blocked = false) {
  return {
    onSubmit: (e: FormEvent<HTMLFormElement>) => {
       
      if (e.target !== e.currentTarget) return
       
      e.preventDefault()
      if (blocked) return
      run()
    },
    onKeyDown: (e: KeyboardEvent<HTMLFormElement>) => {
      if (e.key !== 'Enter') return
      const native = e.nativeEvent
      if (native.isComposing || native.keyCode === 229) e.preventDefault()
    },
  }
}












const FORM_ERROR_ATTR = 'data-form-error'

 
export const formErrorAttrs: Record<string, true> = { [FORM_ERROR_ATTR]: true }








export function useScrollToFirstError<T extends HTMLElement = HTMLDivElement>(
  trigger: unknown,
) {
  const ref = useRef<T>(null)
  useEffect(() => {
    if (!trigger) return
    const el = ref.current
    if (!el) return
    const hit = el.querySelector(`[${FORM_ERROR_ATTR}]`)
    if (hit) scrollElementIntoView(hit, { block: 'center' })
    else scrollToTop(el)
  }, [trigger])
  return ref
}
