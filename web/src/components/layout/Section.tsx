















import type { ReactNode } from 'react'




export const SECTION_GAP = 'flex flex-col gap-10'

 
const BODY = 'mt-3'










export const busyFade = (busy: boolean) =>
  `transition-opacity duration-quick ${busy ? 'opacity-60' : 'opacity-100'}`

export function Section({ id, className = '', children }: {
  


  id?: string
  className?: string
  children: ReactNode
}) {
  return (
    <section id={id} className={className}>
      {children}
    </section>
  )
}








export function SectionHead({ title, meta, note, more, children }: {
  title: string
   
  meta?: ReactNode
   
  note?: ReactNode
   
  more?: { label: string; href: string; onClick?: () => void }
   
  children?: ReactNode
}) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1.5">
      <h2 className="m-0 text-body font-bold text-ink">{title}</h2>
      {meta && <span className="text-min text-ink-3">{meta}</span>}
      <span className="ml-auto flex flex-wrap items-center gap-2">
        {children}
        {more && (
          <a href={more.href}
             className="text-sm text-forest no-underline hover:underline focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none"
             onClick={more.onClick
               ? (event) => {
                   if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                   event.preventDefault()
                   more.onClick!()
                 }
               : undefined}>
            {more.label}
          </a>
        )}
      </span>
      {note && (
        <p className="mt-0.5 mb-0 w-full text-sm text-ink-3">{note}</p>
      )}
    </div>
  )
}



export function SectionBody({ className = '', children }: {
  className?: string; children: ReactNode
}) {
  return <div className={`${BODY} ${className}`}>{children}</div>
}
