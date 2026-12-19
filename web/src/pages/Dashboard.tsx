import React, { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, Plus, RefreshCw } from 'lucide-react'
import { AlertHistoryPanel } from '../components/alerts/AlertHistoryPanel'
import { ActiveTripsList } from '../components/dashboard/ActiveTripsList'
import { OverviewCards } from '../components/dashboard/OverviewCards'
import { FallbackServiceCards } from '../components/monitoring/FallbackServiceCards'
import { LiveTripCard } from '../components/monitoring/LiveTripCard'
import { useFogMode } from '../context/FogModeContext'

export const Dashboard: React.FC = () => {
  const { trips, selectedTrip, loading, error, refreshTrips } = useFogMode()
  const [focusedId, setFocusedId] = useState<string | undefined>(undefined)

  const activeTrip =
    trips.find((t) => t.id === focusedId) ?? selectedTrip ?? trips[0] ?? null

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">
            Will I miss my connecting train?
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Real-time winter fog delay propagation, transfer slack, and fallback recovery.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={() => void refreshTrips()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-800 transition-colors"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <Link
            to="/trips/new"
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 transition-colors"
          >
            <Plus className="h-4 w-4" />
            Create Trip
          </Link>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertCircle className="h-5 w-5 text-rose-400 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <OverviewCards />

      <ActiveTripsList
        selectedId={activeTrip?.id}
        onSelectTrip={(id) => setFocusedId(id)}
      />

      {activeTrip && (
        <>
          <LiveTripCard trip={activeTrip} />
          <FallbackServiceCards
            fallbacks={activeTrip.last_risk_payload?.fallbacks}
            interchangeCode={activeTrip.interchange_code}
            destCode={activeTrip.leg2_dest_code}
          />
        </>
      )}

      <AlertHistoryPanel limit={5} />
    </div>
  )
}
