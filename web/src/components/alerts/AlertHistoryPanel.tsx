import React from 'react'
import { ArrowRight, BellRing, CheckCircle2, TrainFront } from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { formatIstDateTime } from '../../utils/time'
import { Card } from '../ui/Card'
import { StatusBadge } from '../ui/StatusBadge'

interface AlertHistoryPanelProps {
  tripIdFilter?: string
  limit?: number
}

export const AlertHistoryPanel: React.FC<AlertHistoryPanelProps> = ({
  tripIdFilter,
  limit,
}) => {
  const { alerts } = useFogMode()

  const filtered = tripIdFilter
    ? alerts.filter((a) => a.tripId === tripIdFilter)
    : alerts
  const visible = limit ? filtered.slice(0, limit) : filtered

  return (
    <Card className="overflow-hidden">
      <div className="flex items-center justify-between border-b border-slate-800/80 px-5 py-4">
        <div className="flex items-center gap-2.5">
          <BellRing className="h-4 w-4 text-orange-400" />
          <div>
            <h3 className="text-base font-semibold text-white">Alert History</h3>
            <p className="text-xs text-slate-400">
              Deduplicated state transitions and fallback advisories
            </p>
          </div>
        </div>
        <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs font-semibold text-slate-300">
          {filtered.length} total
        </span>
      </div>

      {visible.length === 0 ? (
        <div className="p-8 text-center">
          <CheckCircle2 className="mx-auto h-8 w-8 text-emerald-500/70" />
          <p className="mt-2 text-sm font-medium text-slate-300">No alerts triggered</p>
          <p className="mt-1 text-xs text-slate-500">
            All monitored connections are operating without escalation notices.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-slate-800/70">
          {visible.map((alert) => (
            <div key={alert.uid} className="p-4 sm:px-5 hover:bg-slate-800/30 transition-colors">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {alert.previous_state && (
                    <>
                      <StatusBadge status={alert.previous_state} size="sm" />
                      <ArrowRight className="h-3.5 w-3.5 text-slate-500" />
                    </>
                  )}
                  <StatusBadge status={alert.state} size="sm" />
                  <span className="font-mono text-xs text-slate-400">{alert.routeLabel}</span>
                </div>

                <div className="flex items-center gap-2 text-[11px] text-slate-400">
                  <span className="font-mono">{formatIstDateTime(alert.epoch)} IST</span>
                  {alert.delivery_status && (
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-300">
                      {alert.delivery_status}
                    </span>
                  )}
                </div>
              </div>

              <p className="mt-2 text-xs text-slate-200">
                {alert.reason || alert.message || alert.title || `Transitioned to ${alert.state}`}
              </p>

              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-400">
                {alert.train_info && (
                  <span className="flex items-center gap-1">
                    <TrainFront className="h-3.5 w-3.5 text-sky-400" />
                    {alert.train_info}
                  </span>
                )}
                {alert.fallback_recommendation && (
                  <span className="text-emerald-300">
                    Fallback: <strong>{alert.fallback_recommendation}</strong>
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}
