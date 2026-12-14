import * as React from "react"
import { Input as InputPrimitive } from "@base-ui/react/input"

import { cn } from "@/lib/utils"
import { TRANSACTION_FOCUS, useTransactionForm } from "./transactionFormContext"







function Input({ className, type, size, ...props }:
  Omit<React.ComponentProps<"input">, "size"> & {
    size?: "default" | "compact"
  }) {
  const transaction = useTransactionForm()
  const resolved = size ?? (transaction ? "compact" : "default")
  return (
    <InputPrimitive
      type={type}
      data-slot="input"
      data-size={resolved}
      className={cn(
        "h-10 w-full min-w-0 rounded-input border border-input bg-field px-3 py-1 text-body text-ink transition-colors outline-none file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-sm file:font-bold file:text-ink placeholder:text-ink-3 disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-bg-neutral aria-invalid:border-neg aria-invalid:ring-3 aria-invalid:ring-neg-bg data-[size=compact]:h-8 data-[size=compact]:text-sm",
        transaction ? TRANSACTION_FOCUS : "focus-visible:border-forest focus-visible:ring-3 focus-visible:ring-bright",
        className
      )}
      {...props}
    />
  )
}

export { Input }
