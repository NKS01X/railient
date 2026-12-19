import React from 'react'
import { AlertHistoryPanel } from '../components/alerts/AlertHistoryPanel'

export const AlertsPage: React.FC = () => {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-white">Alert History</h1>
        <p className="mt-1 text-sm text-slate-400">
          Complete chronological log of connection risk escalations, stale telemetry notices, and recoveries.
        </p>
      </div>
      <AlertHistoryPanel />
    </div>
  )
}
