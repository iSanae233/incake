import { useI18n } from "../../i18n"
import { useEffect, useState } from 'react'
import { ArrowUp } from 'lucide-react'

import { scrollToTop } from '../../lib/scroll'

export function BackToTop() {
  const { t: uiText } = useI18n()
  const [show, setShow] = useState(false)

  useEffect(() => {
    const on = () => setShow(window.scrollY > window.innerHeight)
    on()

    window.addEventListener('scroll', on, { passive: true })
    window.addEventListener('resize', on)
    return () => {
      window.removeEventListener('scroll', on)
      window.removeEventListener('resize', on)
    }
  }, [])

  return (
    <button type="button" aria-label={uiText("回到顶部", "Back to top")} title={uiText("回到顶部", "Back to top")}
            tabIndex={show ? 0 : -1}
            aria-hidden={show ? undefined : true}
            onClick={() => {
              document.getElementById('app-main')?.focus({ preventScroll: true })
              scrollToTop()
            }}
            className={`fixed right-1.5 bottom-[calc(1.5rem+var(--month-nav-bottom,0px))] z-chrome inline-flex size-6 items-center sm:right-6 sm:size-10
                        justify-center rounded-pill border border-line bg-bg text-forest
                        shadow-pop transition-opacity duration-slow
                        hover:bg-bg-neutral focus-visible:ring-3 focus-visible:ring-bright
                        focus-visible:outline-none ${
              show ? 'opacity-100' : 'pointer-events-none opacity-0'}`}>
      <ArrowUp className="size-3.5 sm:size-4" aria-hidden="true" />
    </button>
  )
}
