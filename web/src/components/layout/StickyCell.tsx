























 
export const STICKY_CELL =
  'sticky left-0 z-raised bg-bg text-left'

 
export const STICKY_HEAD = 'sticky left-0 z-sticky bg-bg text-left'

 
export function TableIdentity({ children, secondary, singleLine = false, width = 'label' }: {
  children: React.ReactNode
  secondary?: React.ReactNode
  singleLine?: boolean
  width?: 'label' | 'code' | 'narrow'
}) {
  const size = width === 'code' ? 'w-32' : width === 'narrow' ? 'w-[min(14rem,32cqw)] min-w-32' : singleLine ? 'w-[min(24rem,36cqw)] min-w-36' : 'w-[min(11rem,28cqw)]'
  return <span className={'block ' + size + (singleLine ? ' whitespace-nowrap' : ' whitespace-normal [overflow-wrap:anywhere]')}>
    <span className={singleLine ? 'flex min-w-0 items-center [&>*]:max-w-full' : 'block [&>*]:max-w-full [&>*]:whitespace-normal [&>*]:[overflow-wrap:anywhere]'}>{children}</span>
    {secondary && <span className="mt-0.5 block text-tiny font-normal text-ink-3">{secondary}</span>}
  </span>
}
