import * as React from "react"

import { cn } from "@/lib/utils"
import { TRANSACTION_FOCUS, useTransactionForm } from "./transactionFormContext"

 
function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  const transaction = useTransactionForm()
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "flex field-sizing-content min-h-16 w-full rounded-input border border-input bg-field px-2.5 py-2 text-body text-ink transition-colors outline-none placeholder:text-ink-3 disabled:cursor-not-allowed disabled:bg-bg-neutral aria-invalid:border-neg aria-invalid:ring-3 aria-invalid:ring-neg-bg md:text-sm",
        transaction ? "text-sm " + TRANSACTION_FOCUS : "focus-visible:border-forest focus-visible:ring-3 focus-visible:ring-bright",
        className
      )}
      {...props}
    />
  )
}

export { Textarea }
