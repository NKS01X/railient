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
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Settings</h1>
        <p className="mt-1 text-sm text-slate-600">
          Choose your data source and how often to check for updates.
        </p>
      </div>

      <Card className="p-6 space-y-5">
        <div className="flex items-start gap-3">
          <Server className="h-5 w-5 text-teal-800 mt-0.5" />
          <div className="flex-1">
            <h2 className="text-base font-semibold text-slate-900">Trip data</h2>
            <p className="text-xs text-slate-600 mt-0.5">
              Demo trips reset when you reload the page.
            </p>

            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <button
                type="button"
                onClick={() => switchApiMode('mock')}
                className={`rounded-xl border p-4 text-left transition-all ${
                  apiMode === 'mock'
                    ? 'border-teal-500/60 bg-teal-500/15 text-slate-900'
                    : 'border-slate-200 bg-white text-slate-600 hover:border-slate-200'
                }`}
              >
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <Database className="h-4 w-4 text-amber-800" />
                  Demo mode
                </div>
                <p className="mt-1 text-xs text-slate-600">
                  Try sample trips and simulate train delays.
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
                    ? 'border-emerald-500/60 bg-emerald-500/15 text-slate-900'
                    : 'border-slate-200 bg-white text-slate-600 hover:border-slate-200'
                }`}
              >
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <Radio className="h-4 w-4 text-emerald-800" />
                  Connected mode
                </div>
                <p className="mt-1 text-xs text-slate-600">
                  {hasLiveUrl
                    ? 'Load trips from the configured server.'
                    : 'No server configured.'}
                </p>
              </button>
            </div>
          </div>
        </div>

        {apiMode === 'live' && hasLiveUrl && (
          <form className="space-y-2 border-t border-slate-200 pt-4" onSubmit={(event) => {
            event.preventDefault()
            connectBackend(token)
            setToken('')
          }}>
            <label htmlFor="api-token" className="block text-sm font-medium text-slate-900">API access token</label>
            <input
              id="api-token"
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900"
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              required
            />
            <button type="submit" className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white">
              Connect
            </button>
            {loading && <p role="status" className="text-xs text-slate-800">Connecting…</p>}
            {error && <p role="alert" className="text-xs text-rose-800">{error}</p>}
          </form>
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
