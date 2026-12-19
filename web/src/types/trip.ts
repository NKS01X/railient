import type { DomainAlert, ReasonItem, AlertHistoryEntry } from './alert'
import type {
  CancelState,
  DataTrust,
  DomainTripStatus,
  PublicTripStatus,
  ReplayActionType,
  TransferPref,
} from './risk'

export interface LegEstimate {
  train_no: string
  role: 'leg1' | 'leg2'
  trust: DataTrust
  age_min: number | null
  n_points: number
  reported_delay_min: number | null
  projected_delay_min: number
  sigma_min: number
  p10_delay_min: number
  p90_delay_min: number
  trend_min_per_min: number
  expected_time: number
  confirmed: boolean
  platform: string | null
}

export interface TransferEstimate {
  median_min: number
  p90_min: number
  walk_min: number
  coach_min: number
  boarding_min: number
  mobility_factor: number
  crowd_factor: number
  platform_known: boolean
  from_platform: string | null
  to_platform: string | null
  log_sd: number
  layout_source: string
  route: string
  notes: string[]
}

export interface FallbackOption {
  train_no: string
  train_name: string
  type_label: string
  sched_dep: number
  sched_arr_dest: number
  type_code: string
  live_delay_min: number | null
  platform: string | null
  cancelled: boolean
  is_plan: boolean
  p_miss: number | null
  p_catch: number | null
  expected_dep: number | null
  expected_arr_dest: number | null
  expected_arr_with_backup: number | null
  wait_min: number | null
  night_wait_min: number | null
  boarding: string
  live_status: string
  live_trust: string | null
  next_if_missed: string | null
  feasible: boolean | null
  tier: 'YOUR_PLAN' | 'BEST' | 'BACKUP' | 'LONG_WAIT' | 'LONG_SHOT' | string
  dest_code: string
  why: string
  rank: number | null
  score: number | null
  slack_median_min: number | null
  note: string
}

export interface RiskEvaluation {
  trip_id: string
  evaluated_at: number
  p_miss: number
  p_miss_se: number
  slack_expected_min: number
  slack_median_min: number
  slack_p10_min: number
  slack_p90_min: number
  scheduled_buffer_min: number
  leg1: LegEstimate
  leg2: LegEstimate
  transfer: TransferEstimate
  data_trust: DataTrust
  terminal: string | null
  terminal_reason: string | null
  leg1_cancel: CancelState
  leg2_cancel: CancelState
  cancel_reason: string | null
  reasons: ReasonItem[]
  n_samples: number
  model_status: string
  timeline: Record<string, number>
  prediction: Record<string, unknown>
  p_miss_label: string
}

export interface RiskPayload extends RiskEvaluation {
  state: PublicTripStatus
  domain_status: DomainTripStatus
  headline: string
  closed: boolean
  ask_outcome: boolean
  eta_1_epoch: number
  tau_min: number
  alert: DomainAlert | null
  model_load_status: string
  consecutive_risk_ticks: number
  consecutive_safe_ticks: number
  fallbacks?: FallbackOption[]
}

export interface DelayHistoryPoint {
  timeIst: string
  epoch: number
  leg1Delay: number | null
  leg2Delay: number | null
}

export interface TripRecord {
  id: string
  leg1_no: string
  leg2_no: string
  leg1_name?: string
  leg2_name?: string
  leg1_src_code: string
  interchange_code: string
  leg2_dest_code: string
  leg1_start_date: string
  leg2_start_date: string
  sched_arr_1_epoch: number
  sched_dep_2_epoch: number
  leg2_sched_arr_epoch: number | null
  transfer_pref: TransferPref
  notification_target?: string
  active_flag?: boolean
  alert_state: PublicTripStatus
  alert_seq: number
  last_eval_at?: number
  last_risk_payload: RiskPayload | null
  alert_history: AlertHistoryEntry[]
  delay_history?: DelayHistoryPoint[]
}

export interface CreateTripRequest {
  date: string
  leg1: {
    train_no: string
    src_code: string
    dst_code: string
  }
  leg2: {
    train_no: string
    src_code: string
    dst_code: string
    date?: string
  }
  transfer_pref: TransferPref
  notification_target?: string
}

export interface ReplayTickRequest {
  action: ReplayActionType
  scenario?: string
  steps?: number
  n?: number
  platform?: string
  minutes?: number
  role?: 'leg1' | 'leg2'
  trip_id?: string
}

export interface ReplayTickResponse {
  scenario: string
  minute: number
  now: number
  evaluation: RiskEvaluation
  state: {
    trip_id: string
    status: DomainTripStatus
    alert_seq: number
    last_alerted_status: DomainTripStatus
    last_alert_at: number | null
    alerts_sent: number
    closed: boolean
  }
  alert: DomainAlert | null
  transitioned: boolean
  previous_status: DomainTripStatus | null
  held_alert_reason: string | null
  ask_outcome: boolean
  plan: FallbackOption | null
  alternatives: FallbackOption[]
  headline: string
}

export interface ReplayEventLogItem {
  id: string
  minute: number
  timestampIst: string
  actionLabel: string
  previousState: PublicTripStatus
  newState: PublicTripStatus
  headline: string
}
