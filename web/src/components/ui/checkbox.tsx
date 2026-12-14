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
