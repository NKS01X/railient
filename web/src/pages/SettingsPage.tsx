import React, { useState } from 'react'
import { Database, Radio, Server } from 'lucide-react'
import { Card } from '../components/ui/Card'
import { useFogMode } from '../context/FogModeContext'
import { apiClient } from '../services/api'

export const SettingsPage: React.FC = () => {
  const { apiMode, switchApiMode, connectBackend, livePolling, setLivePolling, dataMode, loading, error } = useFogMode()
  const [token, setToken] = useState('')
  const hasLiveUrl = apiClient.hasLiveBaseUrl()

  return (
    <div className="space-y-6 max-w-3xl">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-white">Settings</h1>
        <p className="mt-1 text-sm text-slate-400">
          Configure frontend data source mode and live monitoring behavior.
        </p>
      </div>

      <Card className="p-6 space-y-5">
        <div className="flex items-start gap-3">
          <Server className="h-5 w-5 text-sky-400 mt-0.5" />
          <div className="flex-1">
            <h2 className="text-base font-semibold text-white">API Mode</h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Switch between deterministic Mock Mode for standalone demos and Live Mode connected to{' '}
              <code>VITE_API_BASE_URL</code>.
            </p>

            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <button
                type="button"
                onClick={() => switchApiMode('mock')}
                className={`rounded-xl border p-4 text-left transition-all ${
                  apiMode === 'mock'
                    ? 'border-sky-500/60 bg-sky-500/15 text-white'
                    : 'border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <Database className="h-4 w-4 text-amber-400" />
                  Mock Mode
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  Deterministic corridor timetable &amp; replay simulator without backend dependency.
                </p>
              </button>

              <button
                type="button"
                disabled={!hasLiveUrl}
                onClick={() => {
                  if (apiMode !== 'live') switchApiMode('live')
                }}
                className={`rounded-xl border p-4 text-left transition-all disabled:opacity-50 disabled:cursor-not-allowed ${
                  apiMode === 'live' && hasLiveUrl
                    ? 'border-emerald-500/60 bg-emerald-500/15 text-white'
                    : 'border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <Radio className="h-4 w-4 text-emerald-400" />
                  Live Backend Mode
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  {hasLiveUrl
                    ? 'Connects directly to configured VITE_API_BASE_URL.'
                    : 'Set VITE_API_BASE_URL in .env to enable Live Mode.'}
                </p>
              </button>
            </div>
          </div>
        </div>

        {apiMode === 'live' && hasLiveUrl && (
          <form className="space-y-2 border-t border-slate-800 pt-4" onSubmit={(event) => {
            event.preventDefault()
            connectBackend(token)
            setToken('')
          }}>
            <label htmlFor="api-token" className="block text-sm font-medium text-white">API access token</label>
            <input
              id="api-token"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              required
            />
            <button type="submit" className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950">
              Connect
            </button>
            {loading && <p role="status" className="text-xs text-slate-300">Connecting…</p>}
            {error && <p role="alert" className="text-xs text-rose-200">{error}</p>}
          </form>
        )}

        <div className="border-t border-slate-800 pt-4 flex items-center justify-between">
          <div>
            <div className="text-sm font-medium text-white">Auto-Refresh Polling</div>
            <div className="text-xs text-slate-400">
              Automatically refresh trip evaluations every 15 seconds.
            </div>
          </div>
          <button
            type="button"
            onClick={() => setLivePolling(!livePolling)}
            className={`rounded-xl px-4 py-2 text-xs font-semibold transition-colors ${
              livePolling
                ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                : 'bg-slate-800 text-slate-300 border border-slate-700'
            }`}
          >
            {livePolling ? 'Enabled' : 'Paused'}
          </button>
        </div>

        <div className="border-t border-slate-800 pt-4 text-xs text-slate-400 flex justify-between">
          <span>Active DATA_MODE</span>
          <span className="font-mono font-semibold text-slate-200">{dataMode}</span>
        </div>
      </Card>
    </div>
  )
}
