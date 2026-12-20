import React from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, TrainFront } from 'lucide-react'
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
      {visible.length === 0 ? (
        <p className="px-5 py-4 text-sm text-slate-600">No alerts yet.</p>
      ) : (
        <div className="divide-y divide-slate-200">
          {visible.map((alert) => (
            <div key={alert.uid} className="p-5 sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {alert.previous_state && (
                    <>
                      <StatusBadge status={alert.previous_state} size="sm" />
                      <ArrowRight className="h-3.5 w-3.5 text-slate-600" />
                    </>
                  )}
                  <StatusBadge status={alert.state} size="sm" />
                  {tripIdFilter ? (
                    <span className="text-sm font-bold">{alert.routeLabel}</span>
                  ) : (
                    <Link className="text-sm font-bold hover:text-teal-800 hover:underline" to={'/trips/' + alert.tripId}>
                      {alert.routeLabel}
                    </Link>
                  )}
                </div>

                <div className="flex items-center gap-2 text-xs text-slate-600">
                  <span className="font-semibold">{formatIstDateTime(alert.epoch)} IST</span>
                  {alert.delivery_status && (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-800">
                      {alert.delivery_status}
                    </span>
                  )}
                </div>
              </div>

              <p className="mt-3 text-sm font-semibold text-slate-800">
                {alert.reason || alert.message || alert.title || `Transitioned to ${alert.state}`}
              </p>

              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                {alert.train_info && (
                  <span className="flex items-center gap-1">
                    <TrainFront className="h-3.5 w-3.5 text-teal-800" />
                    {alert.train_info}
                  </span>
                )}
                {alert.fallback_recommendation && (
                  <span className="text-emerald-800">
                    Alternative train <strong>{alert.fallback_recommendation}</strong>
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
