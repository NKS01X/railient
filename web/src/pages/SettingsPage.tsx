import { Database, LogOut, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Card } from '../components/ui/Card'
import { useFogMode } from '../context/FogModeContext'
import { signOut } from '../services/auth'

export function SettingsPage() {
  const { apiMode, livePolling, setLivePolling, dataMode } = useFogMode()
  const [signingOut, setSigningOut] = useState(false)
  const [error, setError] = useState(false)

  return (
    <div className="max-w-3xl space-y-6">
      <h1>Settings</h1>
      <Card className="divide-y divide-slate-200 px-5 sm:px-7">
        <div className="flex items-center gap-4 py-6">
          <RefreshCw className="hidden size-5 text-teal-800 sm:block" />
          <div className="mr-auto">
            <h2 className="font-bold">Automatic updates</h2>
            <p className="mt-1 text-sm text-slate-600">Refresh your trips every 15 seconds.</p>
          </div>
          <button
            type="button"
            role="switch"
            aria-label="Automatic updates"
            aria-checked={livePolling}
            onClick={() => setLivePolling(!livePolling)}
            className="rounded-full bg-slate-500 p-1 transition-colors aria-checked:bg-emerald-700"
          >
            <span className={`block size-5 rounded-full bg-[#fff] mr-5 transition-transform ${livePolling ? 'translate-x-5' : ''}`} />
          </button>
        </div>
        <div className="flex items-center gap-4 py-6">
          <Database className="hidden size-5 text-teal-800 sm:block" />
          <div>
            <h2 className="font-bold">Data source</h2>
            <p className="mt-1 text-sm text-slate-600">
              {apiMode === 'mock' ? 'Sample trips in demo mode' : dataMode === 'replay' ? 'Replay' : dataMode.toUpperCase()}
            </p>
          </div>
        </div>
      </Card>
      {apiMode === 'live' && (
        <>
          {error && <p className="error-message" role="alert">Couldn’t sign out. Please try again.</p>}
          <button
            type="button"
            className="secondary"
            disabled={signingOut}
            onClick={() => {
              setSigningOut(true)
              void signOut().catch(() => { setError(true); setSigningOut(false) })
            }}
          >
            <LogOut size={16} />
            {signingOut ? 'Signing out…' : 'Sign out'}
          </button>
        </>
      )}
    </div>
  )
}
