import { type ClassValue, clsx } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"











const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
       
      "font-size": [{
        text: [
          "hero", "stat", "pool", "brand", "body",
          "table", "notes", "sm", "min", "tag", "tiny",
        ],
      }],
       
      "font-weight": [{ font: ["num", "num-hero"] }],
      "rounded": [{ rounded: ["card", "input", "pill"] }],
      "shadow": [{ shadow: ["card", "pop"] }],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
