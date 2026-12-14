 
export interface VoucherRef {
  month: string
  entry_id: string | null
  source: 'manual' | 'bill' | 'adjustment' | 'automatic' | 'other'
  content_revision: string
  archive: string | null
  locator: string
  stage?: 'posted' | 'extracted'
}
