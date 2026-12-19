export type PublicTripStatus =
  | 'SAFE'
  | 'WATCH'
  | 'AT_RISK'
  | 'STALE'
  | 'MISSED'
  | 'CANCELLED'
  | 'CONNECTED'

export type DomainTripStatus =
  | 'SAFE'
  | 'AT_RISK'
  | 'LIKELY_MISS'
  | 'CANCEL_REPORTED'
  | 'CANCELLED'
  | 'MISSED'
  | 'CONNECTED'

export type DataTrust = 'PRIOR' | 'FRESH' | 'AGING' | 'STALE'

export type CancelState = 'NONE' | 'REPORTED' | 'CONFIRMED'

export type TransferPref = 'solo' | 'luggage' | 'family'

export type ReplayActionType =
  | 'reset'
  | 'advance'
  | 'drop_pings'
  | 'change_platform'
  | 'delay_leg2'
  | 'cancel_leg2'
