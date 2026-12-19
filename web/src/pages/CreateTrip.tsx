import React from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { CreateTripForm } from '../components/trips/CreateTripForm'

export const CreateTrip: React.FC = () => {
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-sky-300 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Dashboard
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-white">
            Create Connecting Journey
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Configure your two-leg rail itinerary and transfer profile for continuous fog risk monitoring.
          </p>
        </div>
      </div>

      <CreateTripForm />
    </div>
  )
}
