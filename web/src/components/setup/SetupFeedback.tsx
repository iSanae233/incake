import {Banner} from '../layout/Banner'
import {formErrorAttrs} from '../../lib/form'
export function SetupAlert({ tone, children }: {
  tone: 'warn' | 'bad' | 'mut'; children: React.ReactNode
}) {
  return (
    <Banner tone={tone} {...(tone === 'bad' ? formErrorAttrs : {})}
         className={tone === 'bad' ? 'animate-in fade-in-0 duration-quick' : ''}>
      {children}
    </Banner>
  )
}
