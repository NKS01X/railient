import React from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Plus, Trash2, TrainFront } from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { formatIstTime } from '../../utils/time'
import { Card } from '../ui/Card'
import { StatusBadge } from '../ui/StatusBadge'

interface ActiveTripsListProps {
  selectedId?: string
  onSelectTrip?: (id: string) => void
}

export const ActiveTripsList: React.FC<ActiveTripsListProps> = ({
  selectedId,
  onSelectTrip,
}) => {
  const { trips, deleteTrip } = useFogMode()

  if (trips.length === 0) {
    return (
      <Card className="p-8 text-center">
        <TrainFront className="mx-auto h-10 w-10 text-slate-500" />
        <h3 className="mt-3 text-base font-semibold text-white">No active trips monitored</h3>
        <p className="mt-1 text-sm text-slate-400">
          Create a two-leg journey to start real-time fog connection monitoring.
        </p>
        <Link
          to="/trips/new"
          className="mt-4 inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 transition-colors"
        >
          <Plus className="h-4 w-4" />
          Create Trip
        </Link>
      </Card>
    )
  }

  return (
    <Card className="overflow-hidden">
      <div className="flex items-center justify-between border-b border-slate-800/80 px-5 py-4">
        <div>
          <h2 className="text-base font-semibold text-white">Active Journeys</h2>
          <p className="text-xs text-slate-400">
            Select a trip to inspect live connection risk and fallback options
          </p>
        </div>
        <Link
          to="/trips/new"
          className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500/15 border border-sky-500/30 px-3 py-1.5 text-xs font-semibold text-sky-300 hover:bg-sky-500/25 transition-colors"
        >
          <Plus className="h-3.5 w-3.5" />
          New Trip
        </Link>
      </div>

      <div className="divide-y divide-slate-800/70">
        {trips.map((trip) => {
          const isSelected = trip.id === selectedId
          return (
            <div
              key={trip.id}
              onClick={() => onSelectTrip?.(trip.id)}
              className={`group flex flex-col gap-3 px-5 py-4 transition-colors sm:flex-row sm:items-center sm:justify-between ${
                onSelectTrip ? 'cursor-pointer' : ''
              } ${
                isSelected
                  ? 'bg-sky-500/10 border-l-2 border-l-sky-400'
                  : 'hover:bg-slate-800/40'
              }`}
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm font-bold text-white">
                    {trip.leg1_src_code} → {trip.interchange_code} → {trip.leg2_dest_code}
                  </span>
                  <span className="rounded-md bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-300">
                    Interchange: {trip.interchange_code}
                  </span>
                  <StatusBadge
                    status={trip.alert_state}
                    size="sm"
                    pulse={trip.alert_state === 'AT_RISK' || trip.alert_state === 'MISSED'}
                  />
                </div>

                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
                  <span>
                    <strong className="text-slate-200">Leg 1:</strong> {trip.leg1_no}{' '}
                    {trip.leg1_name ? `(${trip.leg1_name})` : ''}
                  </span>
                  <span>
                    <strong className="text-slate-200">Leg 2:</strong> {trip.leg2_no}{' '}
                    {trip.leg2_name ? `(${trip.leg2_name})` : ''}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400">
                  <span>
                    Sched Arr:{' '}
                    <span className="font-mono text-slate-200">
                      {formatIstTime(trip.sched_arr_1_epoch)} IST
                    </span>
                  </span>
                  <span>
                    Sched Dep:{' '}
                    <span className="font-mono text-slate-200">
                      {formatIstTime(trip.sched_dep_2_epoch)} IST
                    </span>
                  </span>
                </div>
              </div>

              <div className="flex items-center gap-2 self-end sm:self-center">
                <Link
                  to={`/trips/${trip.id}`}
                  onClick={(e) => e.stopPropagation()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-sky-500/40 hover:text-sky-200 transition-colors"
                >
                  Inspect
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    void deleteTrip(trip.id)
                  }}
                  className="rounded-xl border border-slate-800 bg-slate-900/80 p-1.5 text-slate-500 hover:border-rose-500/40 hover:text-rose-400 transition-colors"
                  aria-label={`Delete trip ${trip.id}`}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
          )
        })}
      </div>
    </Card>
  )
}
