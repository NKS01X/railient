import React, { useEffect } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, RefreshCw } from 'lucide-react'
import { AlertHistoryPanel } from '../components/alerts/AlertHistoryPanel'
import { FallbackServiceCards } from '../components/monitoring/FallbackServiceCards'
import { LiveTripCard } from '../components/monitoring/LiveTripCard'
import { Card } from '../components/ui/Card'
import { useFogMode } from '../context/FogModeContext'

export const TripDetails: React.FC = () => {
  const { id } = useParams<{ id: string }>()
  const { trips, refreshTrip, loading } = useFogMode()

  const trip = trips.find((t) => t.id === id)

  useEffect(() => {
    if (id) {
      void refreshTrip(id)
    }
  }, [id, refreshTrip])

  if (!trip) {
    return (
      <Card className="p-8 text-center">
        <h2 className="text-lg font-semibold text-white">Trip not found</h2>
        <p className="mt-1 text-sm text-slate-400">
          {loading ? 'Loading trip telemetry...' : 'This trip may have been deleted or does not exist.'}
        </p>
        <Link
          to="/"
          className="mt-4 inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950"
        >
          <ArrowLeft className="h-4 w-4" />
          Return to Dashboard
        </Link>
      </Card>
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-sky-300 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Dashboard
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-white">
            Trip Monitoring · {trip.leg1_no} → {trip.leg2_no}
          </h1>
        </div>

        <button
          type="button"
          onClick={() => id && void refreshTrip(id)}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-800 transition-colors"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh Telemetry
        </button>
      </div>

      <LiveTripCard trip={trip} />

      <FallbackServiceCards
        fallbacks={trip.last_risk_payload?.fallbacks}
        interchangeCode={trip.interchange_code}
        destCode={trip.leg2_dest_code}
      />

      <AlertHistoryPanel tripIdFilter={trip.id} />
    </div>
  )
}
