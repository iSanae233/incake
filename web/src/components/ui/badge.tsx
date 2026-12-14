/* vendor：shadcn/ui（Base UI 轨）的 Badge，已过 Wise 重主题。
 *
 * 变体名**故意与后端下发的徽章键同名**（ok / bad / mut）——月份状态徽章
 * 直接写 `variant={STATE_BADGE[state]}`，中间不需要任何映射表。少一张
 * 映射表就少一处「后端加了个状态、前端忘了加分支」的地方。
 * 见 api/labels.ts 的 STATE_BADGE。
 */

import { mergeProps } from "@base-ui/react/merge-props"
import { useRender } from "@base-ui/react/use-render"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const badgeVariants = cva(
  "group/badge inline-flex w-fit shrink-0 items-center justify-center gap-1 overflow-hidden rounded-pill border border-transparent px-2.5 py-0.5 text-min font-bold whitespace-nowrap [&>svg]:pointer-events-none [&>svg]:size-3!",
  {
    variants: {
      variant: {
        default: "bg-bright text-on-bright",
        ok: "bg-pos-bg text-pos",
        bad: "bg-neg-bg text-neg",
        warn: "bg-warn-bg text-warn",
        mut: "bg-bg-neutral text-ink-2",
        outline: "border-line text-ink-2",
      },
    },
    defaultVariants: {
      variant: "mut",
    },
  }
)

function Badge({
  className,
  variant = "mut",
  render,
  ...props
}: useRender.ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return useRender({
    defaultTagName: "span",
    props: mergeProps<"span">(
      {
        className: cn(badgeVariants({ variant }), className),
      },
      props
    ),
    render,
    state: {
      slot: "badge",
      variant,
    },
  })
}

export { Badge }
