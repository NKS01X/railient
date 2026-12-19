import React, { useState } from 'react'
import { Card } from '../components/ui/Card'
import { useFogMode } from '../context/FogModeContext'
import { signOut } from '../services/auth'

export const SettingsPage: React.FC = () => {
  const { apiMode, livePolling, setLivePolling, dataMode } = useFogMode()
  const [signingOut, setSigningOut] = useState(false)

  return (
    <div className="space-y-6 max-w-3xl">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Settings</h1>
        <p className="mt-1 text-sm text-slate-600">
          Choose your data source and how often to check for updates.
        </p>
      </div>

      <Card className="p-6 space-y-5">
        {apiMode === 'live' && (
          <button
            type="button"
            className="rounded-md border border-slate-200 px-4 py-2 text-sm font-semibold"
            disabled={signingOut}
            onClick={() => {
              setSigningOut(true)
              void signOut().catch(() => setSigningOut(false))
            }}
          >
            Sign out
          </button>
        )}

        <div className="border-t border-slate-200 pt-4 flex items-center justify-between">
          <div>
            <div className="text-sm font-medium text-slate-900">Automatic updates</div>
            <div className="text-xs text-slate-600">
              Automatically refresh trip evaluations every 15 seconds.
            </div>
          </div>
          <button
            type="button"
            onClick={() => setLivePolling(!livePolling)}
            className={`rounded-xl px-4 py-2 text-xs font-semibold transition-colors ${
              livePolling
                ? 'bg-emerald-500/20 text-emerald-800 border border-emerald-500/40'
                : 'bg-slate-100 text-slate-800 border border-slate-200'
            }`}
          >
            {livePolling ? 'Enabled' : 'Paused'}
          </button>
        </div>

        <div className="border-t border-slate-200 pt-4 text-xs text-slate-600 flex justify-between">
          <span>Data source</span>
          <span className="font-mono font-semibold text-slate-800">{dataMode}</span>
        </div>
      </Card>
    </div>
  )
}
