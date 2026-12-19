import type { ReplayTickResponse } from '../types/trip'
import type { DataTrust, PublicTripStatus } from '../types/risk'

export interface StatusStyle {
  label: string
  badgeClass: string
  dotClass: string
  borderClass: string
  glowClass: string
  description: string
}

export const STATUS_STYLES: Record<PublicTripStatus, StatusStyle> = {
  SAFE: {
    label: 'Safe',
    badgeClass: 'bg-emerald-500/15 text-emerald-800 border-emerald-500/40',
    dotClass: 'bg-emerald-400',
    borderClass: 'border-emerald-500/30',
    glowClass: 'shadow-emerald-500/10',
    description: 'Connection looks comfortable under current delays.',
  },
  WATCH: {
    label: 'Watch',
    badgeClass: 'bg-amber-500/15 text-amber-800 border-amber-500/40',
    dotClass: 'bg-amber-400',
    borderClass: 'border-amber-500/30',
    glowClass: 'shadow-amber-500/10',
    description: 'Buffer is tightening. Monitor incoming updates closely.',
  },
  AT_RISK: {
    label: 'At risk',
    badgeClass: 'bg-orange-500/20 text-orange-800 border-orange-500/50',
    dotClass: 'bg-orange-400',
    borderClass: 'border-orange-500/40',
    glowClass: 'shadow-orange-500/15',
    description: 'High chance of missing connection. Review fallback trains.',
  },
  STALE: {
    label: 'Stale',
    badgeClass: 'bg-yellow-500/15 text-yellow-800 border-yellow-500/40',
    dotClass: 'bg-yellow-400',
    borderClass: 'border-yellow-500/35',
    glowClass: 'shadow-yellow-500/10',
    description: 'Live train telemetry is outdated. Confidence is reduced.',
  },
  MISSED: {
    label: 'Missed',
    badgeClass: 'bg-rose-500/20 text-rose-800 border-rose-500/50',
    dotClass: 'bg-rose-500',
    borderClass: 'border-rose-500/45',
    glowClass: 'shadow-rose-500/15',
    description: 'Connection missed. Select a fallback service immediately.',
  },
  CANCELLED: {
    label: 'Cancelled',
    badgeClass: 'bg-red-500/20 text-red-800 border-red-500/50',
    dotClass: 'bg-red-500',
    borderClass: 'border-red-500/45',
    glowClass: 'shadow-red-500/15',
    description: 'Connecting or inbound leg confirmed cancelled.',
  },
  CONNECTED: {
    label: 'Connected',
    badgeClass: 'bg-teal-500/15 text-teal-800 border-teal-500/40',
    dotClass: 'bg-teal-400',
    borderClass: 'border-teal-500/30',
    glowClass: 'shadow-teal-500/10',
    description: 'Passenger successfully cleared the interchange.',
  },
}

export const TRUST_STYLES: Record<
  DataTrust,
  { label: string; badgeClass: string; isStale: boolean }
> = {
  FRESH: {
    label: 'FRESH',
    badgeClass: 'bg-emerald-500/15 text-emerald-800 border-emerald-500/30',
    isStale: false,
  },
  PRIOR: {
    label: 'PRIOR',
    badgeClass: 'bg-slate-500/20 text-slate-800 border-slate-500/30',
    isStale: false,
  },
  AGING: {
    label: 'AGING',
    badgeClass: 'bg-amber-500/15 text-amber-800 border-amber-500/30',
    isStale: false,
  },
  STALE: {
    label: 'Stale',
    badgeClass: 'bg-rose-500/20 text-rose-800 border-rose-500/40',
    isStale: true,
  },
}

export function replayStatus({ state, evaluation }: ReplayTickResponse): PublicTripStatus {
  if (state.status === 'CANCEL_REPORTED') return 'WATCH'
  if (state.status === 'LIKELY_MISS') return 'AT_RISK'
  if (state.status === 'SAFE' && evaluation.data_trust === 'STALE') return 'STALE'
  return state.status
}
