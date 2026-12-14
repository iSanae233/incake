"use client"

import { Popover as PopoverPrimitive } from "@base-ui/react/popover"

import { cn } from "@/lib/utils"

/** 气泡浮层。shadcn 的 Base UI 模板件，按本仓库 token 适配（圆角、投影、
 *  层级、进出场三档全部改用令牌，不留 vendor 原件的裸值）。
 *
 *  与下拉菜单（dropdown-menu）的分工：菜单里摆的是**一串可选的动作**，键盘
 *  上下键在项间走；气泡里摆的是**任意内容**——一段说明、一张月历、一组
 *  按钮，键盘按 Tab 在里面走。要摆的东西不是「一列选项」就用这件。
 *
 *  触发器支持 `openOnHover`：悬停展开、点击切换，两条通道并存（触屏没有
 *  悬停，点击那条就是它唯一的路）。 */
function Popover({ ...props }: PopoverPrimitive.Root.Props) {
  return <PopoverPrimitive.Root data-slot="popover" {...props} />
}

function PopoverTrigger({ ...props }: PopoverPrimitive.Trigger.Props) {
  return <PopoverPrimitive.Trigger data-slot="popover-trigger" {...props} />
}














function PopoverContent({
  className,
  children,
  side = "bottom",
  sideOffset = 6,
  align = "center",
  alignOffset = 0,
  positionerClassName,
  ...props
}: PopoverPrimitive.Popup.Props &
  Pick<
    PopoverPrimitive.Positioner.Props,
    "align" | "alignOffset" | "side" | "sideOffset"
  > & { positionerClassName?: string }) {
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Positioner
        align={align}
        alignOffset={alignOffset}
        side={side}
        sideOffset={sideOffset}
        className={cn("isolate outline-none", positionerClassName ?? "z-overlay")}
      >
        <PopoverPrimitive.Popup
          data-slot="popover-content"
          className={cn(
            "max-h-(--available-height) w-auto max-w-(--available-width) origin-(--transform-origin) overflow-y-auto rounded-pop bg-popover p-4 text-left text-sm text-ink-2 shadow-pop ring-1 ring-popover-border duration-base ease-soft outline-none data-[side=bottom]:slide-in-from-top-2 data-[side=inline-end]:slide-in-from-left-2 data-[side=inline-start]:slide-in-from-right-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95",
            className
          )}
          {...props}
        >
          {children}
        </PopoverPrimitive.Popup>
      </PopoverPrimitive.Positioner>
    </PopoverPrimitive.Portal>
  )
}

function PopoverTitle({ className, ...props }: PopoverPrimitive.Title.Props) {
  return (
    <PopoverPrimitive.Title
      data-slot="popover-title"
      className={cn("text-body font-bold text-ink", className)}
      {...props}
    />
  )
}


export {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
}
