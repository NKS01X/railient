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
        <h1 className="text-lg font-semibold text-slate-900">
          {loading ? 'Loading trip…' : 'Trip not found'}
        </h1>
        <Link
          to="/"
          className="mt-4 inline-flex items-center gap-2 rounded-xl bg-teal-700 px-4 py-2 text-xs font-semibold text-white"
        >
          <ArrowLeft className="h-4 w-4" />
          My trips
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
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-teal-800 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            My trips
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900">
            Trip details · {trip.leg1_no} → {trip.leg2_no}
          </h1>
        </div>

        <button
          type="button"
          onClick={() => id && void refreshTrip(id)}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100 transition-colors"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </button>
      </div>

      <LiveTripCard trip={trip} />

      <FallbackServiceCards
        fallbacks={trip.last_risk_payload?.fallbacks}
        interchangeCode={trip.interchange_code}
        destCode={trip.leg2_dest_code}
      />

      <section aria-labelledby="trip-alerts">
        <h2 id="trip-alerts" className="mb-3 text-base font-semibold text-slate-900">Alert history</h2>
        <AlertHistoryPanel tripIdFilter={trip.id} />
      </section>
    </div>
  )
}
