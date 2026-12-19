import { accountsApi } from '../../api/accounts'
import { useRead } from '../../api/useRead'
import { useI18n } from '../../i18n'
import { Button } from '../ui/button'
import { AddAccount } from './AddAccount'

 
 
export function CsvAccount({name,onAdded}: {name:string;onAdded:()=>void}) {
  const {t} = useI18n()
  const setup = useRead('/api/setup?view=accounts', accountsApi.accountSetup)
  if (setup.error) return <Button type="button" size="sm" variant="outline" onClick={setup.retry}>
    {t('重新读取账户','Reload accounts')}</Button>
  const options = setup.data?.managed_accounts
  if (!setup.data || !options?.rev || !options.products.length || !options.currencies.length) return null
  return <AddAccount cat={[]} st={setup.data} csvName={name} onAdded={onAdded}/>
}
