 
export interface ReviewWriteIssue {
  kind: 'dirty' | 'saving' | 'readback' | 'conflict' | 'loading'
  message: string
  target?: string
}
export interface ReviewWriteGuard {
  read: () => ReviewWriteIssue | null
  focus: () => void
  discard: () => void
}
