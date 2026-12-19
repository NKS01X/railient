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
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-teal-800 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            My trips
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900">
            Add trip
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Choose both trains and tell us how much time you need to change platforms.
          </p>
        </div>
      </div>

      <CreateTripForm />
    </div>
  )
}
