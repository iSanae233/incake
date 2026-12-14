/* vendor：shadcn/ui（Base UI 轨）的 Button，已过 Wise 重主题。
 *
 * 与上游的差异，逐条都是设计裁定，不是口味：
 *   全胶囊       按钮与 chip 一律 rounded-pill，没有「圆一点」这个中间态
 *   主按钮       亮绿底 + 森绿字，hover/active 换的是**另一个绿**而不是
 *                加透明度——半透明绿叠在浅色填充上会变色
 *   次按钮       中性填充或边框、墨色文字，用于普通次要动作
 *   ghost        保留给图标等有明确语义的触发器，不作为普通文字动作默认
 *   danger       中性边框 + 红字，hover 浮出红浅底。
 *                入口按钮（「删一笔」「删除」）一律用它——一屏里可能同时
 *                出现好几个，每个都顶一块红底的话，红就不再是警告了
 *                （产品面裁定：删除键太红）
 *   danger-solid 实底红。仅用于危险操作的最终确认区（既有弹窗或内联确认）。
 *                不为样式统一新增弹窗；原权限、键入门槛及请求保持不变
 *   字重         只有 700（坑 16：500/600 会让中文伪加粗出毛边）
 *
 * ── 按下态 ─────────────────────────────────────────────────────
 * 每个变体都补了 `active:`，一律走 token 派生（theme.css 的
 * `control-pressed` / `neg-active` / `neg-bg-active`），不是又挑一个
 * 新色相：按下去只是「比 hover 再深一档」，颜色本身没变。
 *
 * ── loading ────────────────────────────────────────────────────
 * `loading` 是新增 prop，不是变体：任何变体按下去正在等接口时都用得上。
 *
 *   宽度不跳   文案原样渲染（只是 `opacity-0` 藏起来，仍占着自己的位置），
 *              spinner 绝对定位叠在上面——按钮的盒子大小只由「文案」决定，
 *              跟 loading 与否无关，切换前后 `getBoundingClientRect` 应该
 *              分毫不差。
 *   文案不变   过去 25 处「Ｘ ? 'Ｘ中…' : 'Ｘ'」的写法会在文案变长/变短时
 *              带着按钮宽度一起跳，现在文案只有一份、永远不换字——
 *              「在等」这件事完全交给 spinner 说。
 *   aria-busy  读屏应该知道这颗按钮正忙着；disabled 顺带防连点。 */

import { Loader2Icon } from "lucide-react"

import { Button as ButtonPrimitive } from "@base-ui/react/button"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const buttonVariants = cva(
  "group/button relative inline-flex shrink-0 items-center justify-center rounded-pill border border-transparent bg-clip-padding text-sm font-bold whitespace-nowrap transition-colors outline-none select-none focus-visible:ring-3 focus-visible:ring-bright disabled:pointer-events-none disabled:opacity-disabled [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default:
          "bg-bright text-on-bright hover:bg-bright-hover active:bg-bright-active",
        secondary:
          "border-secondary-border bg-secondary text-ink-2 hover:bg-secondary-hover aria-expanded:bg-secondary-expanded active:bg-secondary-pressed aria-pressed:not-aria-expanded:not-hover:not-active:bg-secondary-selected",
        outline:
          "border-input bg-control text-ink-2 hover:bg-control-hover aria-expanded:bg-control-expanded active:bg-control-pressed",
        ghost:
          "text-ghost-foreground hover:bg-control-hover aria-expanded:bg-control-expanded active:bg-control-pressed",
        danger:
          "border-input text-neg hover:bg-neg-bg aria-expanded:bg-neg-bg active:bg-neg-bg-active focus-visible:ring-neg",
        "danger-solid":
          "bg-danger-fill text-on-danger hover:bg-neg-hover active:bg-neg-active focus-visible:ring-neg",
        link: "text-forest underline-offset-4 hover:underline active:text-forest-hover",
      },
      size: {
        default: "h-9 gap-1.5 px-4",
         
         
         
        compact: "h-8 gap-1.5 px-3.5",
        sm: "h-7 gap-1 px-3 text-min [&_svg:not([class*='size-'])]:size-3.5",
        lg: "h-11 gap-2 px-6 text-body",
        icon: "size-9",
        "icon-sm": "size-7 [&_svg:not([class*='size-'])]:size-3.5",
        "icon-xs": "size-6 [&_svg:not([class*='size-'])]:size-3",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)



const LOADING_GAP: Record<string, string> = {
  default: "gap-1.5",
  compact: "gap-1.5",
  sm: "gap-1",
  lg: "gap-2",
  icon: "gap-0",
  "icon-sm": "gap-0",
  "icon-xs": "gap-0",
}

function Button({
  className,
  variant = "default",
  size = "default",
  loading = false,
  disabled,
  children,
  ...props
}: ButtonPrimitive.Props &
  VariantProps<typeof buttonVariants> & { loading?: boolean }) {
  return (
    <ButtonPrimitive
      data-slot="button"
      aria-busy={loading || undefined}
      disabled={disabled || loading}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    >
      {loading && (
        <Loader2Icon
          aria-hidden="true"
          className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 animate-spin"
        />
      )}
      <span
        className={cn(
          "inline-flex items-center",
          LOADING_GAP[size ?? "default"],
          loading && "opacity-0"
        )}
      >
        {children}
      </span>
    </ButtonPrimitive>
  )
}

export { Button }
