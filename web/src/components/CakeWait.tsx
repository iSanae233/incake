import mark from '../assets/incake-mark.svg'
import { useEffect, useState } from 'react'
import { useI18n, type Message } from '../i18n'

const lines = [
  ['收支要平衡，奶油也要抹平。', 'Balancing the books and the buttercream.'],
  ['分账和分蛋糕，都是一门手艺。', 'Splitting the bill is a piece of cake.'],
  ['多一层奶油，算复利。', 'Another layer of icing? That’s compound interest.'],
  ['千层蛋糕，层层有账。', 'Every layer has its own account.'],
] as const satisfies readonly Message[]

function CakeLine() {
  const { t } = useI18n()
  const [index, setIndex] = useState(() => Math.floor(Math.random() * lines.length))
  useEffect(() => {
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    let timer: number | undefined
    const sync = () => {
      window.clearInterval(timer)
      if (!motion.matches) timer = window.setInterval(() => setIndex(i => (i + 1) % lines.length), 6000)
    }
    sync()
    motion.addEventListener?.('change', sync)
    return () => { motion.removeEventListener?.('change', sync); window.clearInterval(timer) }
  }, [])
  const [zh, en] = lines[index]!
  return <span aria-hidden="true" className="text-sm text-ink-2">{t(zh, en)}</span>
}

export function CakeWait({ compact = false, label }: { compact?: boolean; label?: string }) {
  const { t } = useI18n()
  return <span data-cake-wait role="status" className={compact
    ? 'inline-flex items-center align-middle' : 'flex min-w-0 items-center gap-3 py-2'}>
    <span className="sr-only">{label ?? t('请稍候…', 'Please wait…')}</span>
    <span aria-hidden="true" className={compact ? 'cake-layers w-5' : 'cake-layers w-10'}>
      <img src={mark} alt="" />
      <img src={mark} alt="" />
    </span>
    {!compact && <CakeLine />}
  </span>
}
