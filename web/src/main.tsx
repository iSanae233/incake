import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

 
 
import './styles/theme.css'
import { WorkspaceGuard } from './components/WorkspaceGuard'
import { App } from './App'
import { AppearanceProvider } from './i18n'
import { Toaster } from './components/ui/toast'
import { TooltipProvider } from './components/ui/tooltip'

 
 
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AppearanceProvider>
    <Toaster>
      <TooltipProvider>
        <WorkspaceGuard><App /></WorkspaceGuard>
      </TooltipProvider>
    </Toaster>
    </AppearanceProvider>
  </StrictMode>,
)
