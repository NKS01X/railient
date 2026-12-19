import React from 'react'
import { AlertTriangle, BellRing, CheckCircle2, Train } from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { Card } from '../ui/Card'

export const OverviewCards: React.FC = () => {
  const { trips, alerts } = useFogMode()

  const activeCount = trips.length
  const safeCount = trips.filter(
    (t) => t.alert_state === 'SAFE' || t.alert_state === 'CONNECTED'
  ).length
  const atRiskCount = trips.filter((t) =>
    ['WATCH', 'AT_RISK', 'MISSED', 'CANCELLED', 'STALE'].includes(t.alert_state)
  ).length
  const alertCount = alerts.length

  const items = [
    {
      label: 'Active Trips',
      value: activeCount,
      sub: 'Monitored connecting journeys',
      icon: Train,
      accent: 'text-sky-400 bg-sky-500/15 border-sky-500/30',
    },
    {
      label: 'Safe Connections',
      value: safeCount,
      sub: 'Comfortable transfer slack',
      icon: CheckCircle2,
      accent: 'text-emerald-400 bg-emerald-500/15 border-emerald-500/30',
    },
    {
      label: 'At-Risk Connections',
      value: atRiskCount,
      sub: 'Watch, at-risk, stale, or missed',
      icon: AlertTriangle,
      accent: 'text-orange-400 bg-orange-500/15 border-orange-500/30',
    },
    {
      label: 'Alerts Triggered',
      value: alertCount,
      sub: 'Deduplicated state transitions',
      icon: BellRing,
      accent: 'text-rose-400 bg-rose-500/15 border-rose-500/30',
    },
  ]

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {items.map((item) => {
        const Icon = item.icon
        return (
          <Card key={item.label} className="p-5 transition-transform hover:-translate-y-0.5">
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                  {item.label}
                </p>
                <p className="mt-2 text-3xl font-bold tracking-tight text-white">{item.value}</p>
                <p className="mt-1 text-xs text-slate-400">{item.sub}</p>
              </div>
              <div className={`rounded-xl border p-2.5 ${item.accent}`}>
                <Icon className="h-5 w-5" />
              </div>
            </div>
          </Card>
        )
      })}
    </div>
  )
}
