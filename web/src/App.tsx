import React from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AuthGate } from './components/AuthGate'
import { AppLayout } from './components/layout/AppLayout'
import { FogModeProvider } from './context/FogModeContext'
import { AlertsPage } from './pages/AlertsPage'
import { CreateTrip } from './pages/CreateTrip'
import { Dashboard } from './pages/Dashboard'
import { SettingsPage } from './pages/SettingsPage'
const TripDetails = React.lazy(async () => ({ default: (await import('./pages/TripDetails')).TripDetails }))

export const App: React.FC = () => {
  return (
    <AuthGate>
      <FogModeProvider>
        <BrowserRouter>
          <AppLayout>
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/trips/new" element={<CreateTrip />} />
              <Route path="/trips/:id" element={<React.Suspense fallback={<p>Loading trip…</p>}><TripDetails /></React.Suspense>} />
              <Route path="/alerts" element={<AlertsPage />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </AppLayout>
        </BrowserRouter>
      </FogModeProvider>
    </AuthGate>
  )
}

export default App
