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
