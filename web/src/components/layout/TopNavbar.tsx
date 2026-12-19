import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Bell, Clock, Menu, PlaySquare, Radio, User } from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { formatCurrentIstDateTime } from '../../utils/time'

interface TopNavbarProps {
  onOpenMenu: () => void
  onOpenReplay: () => void
}

export const TopNavbar: React.FC<TopNavbarProps> = ({ onOpenMenu, onOpenReplay }) => {
  const { livePolling, setLivePolling, alerts, dataMode } = useFogMode()
  const [istNow, setIstNow] = useState(() => formatCurrentIstDateTime())

  useEffect(() => {
    const id = window.setInterval(() => {
      setIstNow(formatCurrentIstDateTime())
    }, 1000)
    return () => window.clearInterval(id)
  }, [])

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-slate-800/80 bg-[#070b14]/85 px-4 backdrop-blur-md sm:px-6">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenMenu}
          className="rounded-lg border border-slate-800 bg-slate-900/70 p-2 text-slate-300 hover:text-white lg:hidden"
          aria-label="Open menu"
        >
          <Menu className="h-5 w-5" />
        </button>

        <div className="flex items-center gap-2 rounded-xl border border-slate-800/80 bg-slate-900/60 px-3 py-1.5 text-xs text-slate-300">
          <Clock className="h-3.5 w-3.5 text-sky-400" />
          <span className="font-mono font-medium">{istNow}</span>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-slate-400">
            IST
          </span>
        </div>
      </div>

      <div className="flex items-center gap-2.5 sm:gap-3">
        <button
          type="button"
          onClick={() => setLivePolling(!livePolling)}
          className={`flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-medium transition-all ${
            livePolling
              ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
              : 'border-slate-700 bg-slate-900 text-slate-400'
          }`}
          title="Toggle live polling"
        >
          <span className="relative flex h-2 w-2">
            {livePolling && (
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
            )}
            <span
              className={`relative inline-flex h-2 w-2 rounded-full ${
                livePolling ? 'bg-emerald-400' : 'bg-slate-500'
              }`}
            />
          </span>
          <Radio className="h-3.5 w-3.5 hidden sm:inline" />
          <span className="hidden sm:inline">
            {livePolling ? 'Live Monitoring' : 'Polling Paused'}
          </span>
        </button>

        {dataMode === 'replay' && (
          <button
            type="button"
            onClick={onOpenReplay}
            className="flex items-center gap-1.5 rounded-xl border border-indigo-500/35 bg-indigo-500/15 px-3 py-1.5 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/25 transition-colors"
          >
            <PlaySquare className="h-3.5 w-3.5" />
            <span className="hidden md:inline">Replay Controls</span>
          </button>
        )}

        <Link
          to="/alerts"
          className="relative rounded-xl border border-slate-800 bg-slate-900/70 p-2 text-slate-300 hover:border-slate-700 hover:text-white transition-colors"
          aria-label="Alert history"
        >
          <Bell className="h-4 w-4" />
          {alerts.length > 0 && (
            <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-orange-500 px-1 text-[10px] font-bold text-white">
              {alerts.length}
            </span>
          )}
        </Link>

        <div className="hidden sm:flex items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/70 px-2.5 py-1.5">
          <div className="flex h-6 w-6 items-center justify-center rounded-full bg-sky-500/20 text-sky-300">
            <User className="h-3.5 w-3.5" />
          </div>
          <span className="text-xs font-medium text-slate-200">Winter Hacks</span>
        </div>
      </div>
    </header>
  )
}
