import type { ReplayTickResponse } from '../types/trip'
import type { DataTrust, PublicTripStatus } from '../types/risk'

export interface StatusStyle {
  label: string
  textClass: string
  borderClass: string
}

export const STATUS_STYLES: Record<PublicTripStatus, StatusStyle> = {
  SAFE: {
    label: 'Safe',
    textClass: 'text-emerald-800',
    borderClass: 'border-emerald-500/30',
  },
  WATCH: {
    label: 'Watch',
    textClass: 'text-amber-800',
    borderClass: 'border-amber-500/30',
  },
  AT_RISK: {
    label: 'At risk',
    textClass: 'text-orange-800',
    borderClass: 'border-orange-500/40',
  },
  STALE: {
    label: 'Stale',
    textClass: 'text-yellow-800',
    borderClass: 'border-yellow-500/35',
  },
  MISSED: {
    label: 'Missed',
    textClass: 'text-rose-800',
    borderClass: 'border-rose-500/45',
  },
  CANCELLED: {
    label: 'Cancelled',
    textClass: 'text-red-800',
    borderClass: 'border-red-500/45',
  },
  CONNECTED: {
    label: 'Connected',
    textClass: 'text-teal-800',
    borderClass: 'border-teal-500/30',
  },
}

export const TRUST_STYLES: Record<
  DataTrust,
  { label: string; textClass: string; isStale: boolean }
> = {
  FRESH: {
    label: 'Fresh',
    textClass: 'text-emerald-800',
    isStale: false,
  },
  PRIOR: {
    label: 'No recent data',
    textClass: 'text-slate-800',
    isStale: false,
  },
  AGING: {
    label: 'Aging',
    textClass: 'text-amber-800',
    isStale: false,
  },
  STALE: {
    label: 'Stale',
    textClass: 'text-rose-800',
    isStale: true,
  },
}

export function replayStatus({ state, evaluation }: ReplayTickResponse): PublicTripStatus {
  if (state.status === 'CANCEL_REPORTED') return 'WATCH'
  if (state.status === 'LIKELY_MISS') return 'AT_RISK'
  if (state.status === 'SAFE' && evaluation.data_trust === 'STALE') return 'STALE'
  return state.status
}
