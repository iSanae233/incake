/** 勾选框（shadcn Base UI 模板适配 token，M1）。
 *
 * 全站此前没有这个组件——需要打勾的地方（ExportDialog 挑要导出的表、
 * Policy 的复核勾选……）都各写各的裸 `<input type="checkbox">`，键盘/读屏
 * 行为、聚焦环、勾选色全靠浏览器默认样式撑着，跟按钮/输入框那一整套
 * token 化视觉不是一个系统。
 *
 * 勾选色走 `bg-bright`——与 Button 的 default 变体（`bg-bright text-on-bright`）
 * 同一对「亮绿底 + 深绿字」：亮绿本就是这站「选中态」的代表色（主按钮底、
 * 键盘聚焦圈），勾选框选中不是又挑一个新色相。
 */

import { Checkbox as CheckboxPrimitive } from "@base-ui/react/checkbox"
import { CheckIcon } from "lucide-react"

import { cn } from "@/lib/utils"

function Checkbox({
  className,
  ...props
}: CheckboxPrimitive.Root.Props) {
  return (
    <CheckboxPrimitive.Root
      data-slot="checkbox"
      className={cn(
        "peer flex size-4 shrink-0 items-center justify-center rounded-[4px] border border-input bg-field outline-none transition-colors",
        "hover:border-forest",
        "data-checked:border-bright data-checked:bg-bright data-checked:text-on-bright",
        "data-indeterminate:border-bright data-indeterminate:bg-bright data-indeterminate:text-on-bright",
        "focus-visible:ring-3 focus-visible:ring-bright",
        "data-disabled:pointer-events-none data-disabled:opacity-disabled",
        "aria-invalid:border-neg",
        className
      )}
      {...props}
    >
      <CheckboxPrimitive.Indicator
        data-slot="checkbox-indicator"
        className="flex items-center justify-center text-current transition-none"
      >
        <CheckIcon className="size-3" strokeWidth={3} />
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  )
}

export { Checkbox }
