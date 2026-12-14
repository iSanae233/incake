import { cn } from "@/lib/utils"

function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
       
      className={cn("animate-pulse rounded-input bg-bg-neutral-solid", className)}
      {...props}
    />
  )
}

export { Skeleton }
