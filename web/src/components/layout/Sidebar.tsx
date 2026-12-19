import React from 'react'
import { NavLink } from 'react-router-dom'
import {
  Activity,
  BellRing,
  CloudFog,
  LayoutDashboard,
  PlaySquare,
  PlusCircle,
  Settings,
  TrainFront,
  X,
} from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'

interface SidebarProps {
  open: boolean
  onClose: () => void
  onOpenReplay: () => void
}

export const Sidebar: React.FC<SidebarProps> = ({ open, onClose, onOpenReplay }) => {
  const { alerts, selectedTrip, apiMode } = useFogMode()

  const navItems = [
    { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
    { to: '/trips/new', label: 'Create Trip', icon: PlusCircle },
    {
      to: selectedTrip ? `/trips/${selectedTrip.id}` : '/',
      label: 'Live Monitoring',
      icon: Activity,
    },
    { to: '/alerts', label: 'Alert History', icon: BellRing, badge: alerts.length },
    { to: '/settings', label: 'Settings', icon: Settings },
  ]

  const content = (
    <div className="flex h-full flex-col justify-between bg-[#080d1a] border-r border-slate-800/80 px-4 py-5">
      <div>
        <div className="flex items-center justify-between px-2 pb-6 border-b border-slate-800/70">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500/25 to-indigo-500/25 border border-sky-400/30 text-sky-300 shadow-lg shadow-sky-500/10">
              <CloudFog className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-base font-bold tracking-tight text-white">Fog Mode</span>
                <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-sky-300 border border-sky-500/30">
                  v2
                </span>
              </div>
              <p className="text-[11px] text-slate-400">Connection Risk Engine</p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white lg:hidden"
            aria-label="Close navigation"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav className="mt-6 space-y-1.5">
          {navItems.map((item) => {
            const Icon = item.icon
            return (
              <NavLink
                key={item.label}
                to={item.to}
                end={item.end}
                onClick={onClose}
                className={({ isActive }) =>
                  `flex items-center justify-between rounded-xl px-3.5 py-2.5 text-sm font-medium transition-all ${
                    isActive
                      ? 'bg-sky-500/15 text-sky-200 border border-sky-500/30 shadow-sm'
                      : 'text-slate-400 hover:bg-slate-800/60 hover:text-slate-100 border border-transparent'
                  }`
                }
              >
                <span className="flex items-center gap-3">
                  <Icon className="h-4 w-4" />
                  {item.label}
                </span>
                {typeof item.badge === 'number' && item.badge > 0 && (
                  <span className="rounded-full bg-orange-500/20 px-2 py-0.5 text-[11px] font-semibold text-orange-300 border border-orange-500/30">
                    {item.badge}
                  </span>
                )}
              </NavLink>
            )
          })}

          <button
            type="button"
            onClick={() => {
              onOpenReplay()
              onClose()
            }}
            className="flex w-full items-center justify-between rounded-xl px-3.5 py-2.5 text-sm font-medium text-indigo-300 hover:bg-indigo-500/15 border border-transparent hover:border-indigo-500/30 transition-all"
          >
            <span className="flex items-center gap-3">
              <PlaySquare className="h-4 w-4" />
              Replay Simulator
            </span>
            <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-indigo-300">
              Demo
            </span>
          </button>
        </nav>
      </div>

      <div className="rounded-xl border border-slate-800/80 bg-slate-900/60 p-3.5">
        <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
          <TrainFront className="h-4 w-4 text-sky-400" />
          <span>Corridor Telemetry</span>
        </div>
        <p className="mt-1 text-[11px] text-slate-400 leading-relaxed">
          NDLS – CNB – LKO – BSB winter fog corridor
        </p>
        <div className="mt-2.5 flex items-center justify-between text-[11px]">
          <span className="text-slate-500">Data Source</span>
          <span
            className={`rounded-md px-2 py-0.5 font-semibold uppercase ${
              apiMode === 'mock'
                ? 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                : 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
            }`}
          >
            {apiMode === 'mock' ? 'Mock Replay' : 'Live API'}
          </span>
        </div>
      </div>
    </div>
  )

  return (
    <>
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-64">
        {content}
      </aside>
      {open && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="fixed inset-0 bg-black/70 backdrop-blur-sm" onClick={onClose} />
          <div className="fixed inset-y-0 left-0 w-72">{content}</div>
        </div>
      )}
    </>
  )
}
