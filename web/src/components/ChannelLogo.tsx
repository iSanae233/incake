 
import {
  ArrowLeftRight, Banknote, ChartNoAxesCombined, Coins, CreditCard, Landmark,
  MessageCircle, Smartphone, Wallet, type LucideIcon,
} from 'lucide-react'

const channels = new Map<string, [LucideIcon, string]>([
  ['wechat', [MessageCircle, 'wechat']],
  ['wechat_hk', [Smartphone, 'wechat']],
  ['wechathk_shots', [Smartphone, 'wechat']],
  ['alipay_cn', [Wallet, 'alipay']],
  ['alipayhk', [Wallet, 'alipayhk']],
  ['hsbc', [Landmark, 'hsbc']],
  ['wise', [ArrowLeftRight, 'wise-fg']],
  ['boc', [Landmark, 'boc']],
  ['za', [Landmark, 'za']],
  ['za_invest', [ChartNoAxesCombined, 'za']],
  ['ibkr', [ChartNoAxesCombined, 'ibkr']],
  ['kraken', [Coins, 'kraken']],
  ['credit_card', [CreditCard, 'bank']],
])

function SymbolMark({ icon: Icon, tone, size }: { icon: LucideIcon; tone: string; size: number }) {
   
   
  const color = tone === 'wise-fg' ? 'var(--color-forest)'
    : `color-mix(in srgb, var(--color-logo-${tone}) 68%, var(--color-ink))`
  return (
    <svg width={size} height={size} viewBox="0 0 30 30" aria-hidden="true"
         style={{ flexShrink: 0, color }}>
      <rect width="30" height="30" rx="8" fill="currentColor" opacity="0.12" />
      <Icon x={6} y={6} size={18} strokeWidth={2.25} />
    </svg>
  )
}

export function ChannelLogo({ id, size = 30 }: { id: string; size?: number; label?: string }) {
  const [icon, tone] = channels.get(id) ?? [Landmark, 'bank']
  return <SymbolMark icon={icon} tone={tone} size={size} />
}

export function NeutralMark({ size = 30 }: { text: string; size?: number }) {
  return <SymbolMark icon={Banknote} tone="bank" size={size} />
}
