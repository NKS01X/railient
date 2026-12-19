import type { DataTrust, DomainTripStatus, PublicTripStatus } from './risk'

export type AlertKind =
  | 'RISK_ESCALATION'
  | 'RISK_RECOVERY'
  | 'STALE_DATA'
  | 'MISSED'
  | 'CANCEL_REPORTED'
  | 'CANCELLED'
  | 'CANCEL_RETRACTED'

export type Urgency = 'LOW' | 'NORMAL' | 'URGENT'

export interface ReasonItem {
  code: string
  text: string
  weight: number
}

export interface AlertHistoryEntry {
  state: PublicTripStatus
  previous_state?: PublicTripStatus
  epoch: number
  seq: number
  kind?: AlertKind
  reason?: string
  title?: string
  message?: string
  train_info?: string
  fallback_recommendation?: string
  delivery_status?: 'DELIVERED' | 'PENDING' | 'HELD' | 'SIMULATED'
}

export interface DomainAlert {
  trip_id: string
  alert_seq: number
  kind: AlertKind
  status: DomainTripStatus
  urgency: Urgency
  created_at: number
  p_miss: number
  title: string
  message: string
  data_trust: DataTrust
  reasons: ReasonItem[]
  needs_fallbacks: boolean
}
