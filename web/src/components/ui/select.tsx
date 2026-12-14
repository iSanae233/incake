import * as React from "react"
import { Select as SelectPrimitive } from "@base-ui/react/select"

import { cn } from "@/lib/utils"
import { TRANSACTION_FOCUS, useTransactionForm } from "./transactionFormContext"
import { ChevronDownIcon, CheckIcon, ChevronUpIcon } from "lucide-react"

type SelectSize = 'default' | 'compact'
const SelectSizeContext = React.createContext<SelectSize>('default')
const SelectWrapContext = React.createContext(false)
function Select<Value, Multiple extends boolean | undefined = false>({ size, wrapLabels, ...props }: SelectPrimitive.Root.Props<Value, Multiple> & { size?: SelectSize; wrapLabels?: boolean }) {
  const transaction = useTransactionForm()
  return <SelectSizeContext.Provider value={size ?? (transaction ? 'compact' : 'default')}><SelectWrapContext.Provider value={wrapLabels ?? transaction}><SelectPrimitive.Root {...props}/></SelectWrapContext.Provider></SelectSizeContext.Provider>
}

function SelectGroup({ className, ...props }: SelectPrimitive.Group.Props) {
  return (
    <SelectPrimitive.Group
      data-slot="select-group"
      className={cn("scroll-my-1 p-1", className)}
      {...props}
    />
  )
}

function SelectValue({ className, ...props }: SelectPrimitive.Value.Props) {
  return (
    <SelectPrimitive.Value
      data-slot="select-value"
      className={cn("flex min-w-0 flex-1 truncate text-left", className)}
      {...props}
    />
  )
}

 
function SelectTrigger({
  className,
  size,
  children,
  ...props
}: SelectPrimitive.Trigger.Props & {
   
  size?: "default" | "sm" | "compact"
}) {
  const transaction = useTransactionForm()
  const inherited = React.useContext(SelectSizeContext)
  const resolved = size === 'sm' ? 'compact' : size ?? inherited
  return (
    <SelectPrimitive.Trigger
      data-slot="select-trigger"
      data-size={resolved}
      className={cn(
        "flex h-10 w-fit items-center justify-between gap-1.5 rounded-input border border-input bg-field py-2 pr-2 pl-2.5 text-body text-ink whitespace-nowrap transition-colors outline-none select-none enabled:hover:bg-field-hover enabled:aria-expanded:bg-field-expanded enabled:active:bg-field-pressed disabled:cursor-not-allowed disabled:bg-bg-neutral aria-invalid:border-neg aria-invalid:ring-3 aria-invalid:ring-neg-bg data-placeholder:text-ink-3 data-[size=compact]:h-8 data-[size=compact]:text-sm *:data-[slot=select-value]:line-clamp-1 *:data-[slot=select-value]:flex *:data-[slot=select-value]:items-center *:data-[slot=select-value]:gap-1.5 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        transaction ? TRANSACTION_FOCUS : "focus-visible:border-forest focus-visible:ring-3 focus-visible:ring-bright",
        className
      )}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon
        render={
          <ChevronDownIcon className="pointer-events-none size-4 text-muted-foreground" />
        }
      />
    </SelectPrimitive.Trigger>
  )
}

/* animate-none */










function SelectContent({
  className,
  children,
  side = "bottom",
  sideOffset = 4,
  align = "center",
  alignOffset = 0,
  alignItemWithTrigger = false,
  ...props
}: SelectPrimitive.Popup.Props &
  Pick<
    SelectPrimitive.Positioner.Props,
    "align" | "alignOffset" | "side" | "sideOffset" | "alignItemWithTrigger"
  >) {
  const size = React.useContext(SelectSizeContext)
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Positioner
        side={side}
        sideOffset={sideOffset}
        align={align}
        alignOffset={alignOffset}
        alignItemWithTrigger={alignItemWithTrigger}
        className="isolate z-overlay"
      >
        <SelectPrimitive.Popup
          data-slot="select-content"
          data-size={size}
          data-align-trigger={alignItemWithTrigger}
          className={cn("relative isolate z-overlay max-h-(--available-height) w-(--anchor-width) min-w-36 origin-(--transform-origin) overflow-x-hidden overflow-y-auto scrollbar-thin rounded-pop bg-popover text-popover-foreground data-[size=compact]:text-sm shadow-pop ring-1 ring-popover-border duration-base ease-soft data-[align-trigger=true]:animate-none data-[side=bottom]:slide-in-from-top-2 data-[side=inline-end]:slide-in-from-left-2 data-[side=inline-start]:slide-in-from-right-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", className )}
          {...props}
        >
          <SelectScrollUpButton />
          <SelectPrimitive.List>{children}</SelectPrimitive.List>
          <SelectScrollDownButton />
        </SelectPrimitive.Popup>
      </SelectPrimitive.Positioner>
    </SelectPrimitive.Portal>
  )
}

function SelectLabel({
  className,
  ...props
}: SelectPrimitive.GroupLabel.Props) {
  return (
    <SelectPrimitive.GroupLabel
      data-slot="select-label"
      className={cn("px-1.5 py-1 text-min text-muted-foreground", className)}
      {...props}
    />
  )
}

function SelectItem({
  className,
  children,
  ...props
}: SelectPrimitive.Item.Props) {
  const wrap = React.useContext(SelectWrapContext)
  const size = React.useContext(SelectSizeContext)
  return (
    <SelectPrimitive.Item
      data-slot="select-item"
      data-size={size}
      className={cn(
        "relative flex min-h-10 w-full cursor-default items-center gap-1.5 rounded-input py-1 pr-8 pl-1.5 text-body data-[size=compact]:min-h-8 data-[size=compact]:text-sm outline-hidden select-none data-highlighted:bg-accent data-highlighted:text-accent-foreground data-selected:bg-option-selected data-selected:data-highlighted:bg-option-selected-highlighted data-disabled:pointer-events-none data-disabled:opacity-disabled [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 *:[span]:last:flex *:[span]:last:items-center *:[span]:last:gap-2",
        className
      )}
      {...props}
    >
      <SelectPrimitive.ItemText className={cn("flex flex-1 gap-2", wrap ? "min-w-0 whitespace-normal [overflow-wrap:anywhere]" : "shrink-0 whitespace-nowrap")}>
        {children}
      </SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator
        render={
          <span className="pointer-events-none absolute right-2 flex size-4 items-center justify-center" />
        }
      >
        <CheckIcon className="pointer-events-none text-option-indicator" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  )
}


function SelectScrollUpButton({
  className,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.ScrollUpArrow>) {
  return (
    


    <SelectPrimitive.ScrollUpArrow
      aria-hidden="true"
      data-slot="select-scroll-up-button"
      className={cn(
        "top-0 z-raised flex w-full cursor-default items-center justify-center bg-popover py-1 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    >
      <ChevronUpIcon
      />
    </SelectPrimitive.ScrollUpArrow>
  )
}

function SelectScrollDownButton({
  className,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.ScrollDownArrow>) {
  return (
     
    <SelectPrimitive.ScrollDownArrow
      aria-hidden="true"
      data-slot="select-scroll-down-button"
      className={cn(
        "bottom-0 z-raised flex w-full cursor-default items-center justify-center bg-popover py-1 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    >
      <ChevronDownIcon
      />
    </SelectPrimitive.ScrollDownArrow>
  )
}

export {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
}
