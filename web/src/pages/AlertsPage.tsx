import React from 'react'
import { AlertHistoryPanel } from '../components/alerts/AlertHistoryPanel'

export const AlertsPage: React.FC = () => {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Alert History</h1>
      </div>
      <AlertHistoryPanel />
    </div>
  )
}
