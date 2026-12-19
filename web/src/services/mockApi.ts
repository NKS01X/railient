import corridorTrainsData from '../data/corridor_trains.json'
import stationTiersData from '../data/station_tiers.json'
import type { AlertHistoryEntry } from '../types/alert'
import type { DataTrust, PublicTripStatus } from '../types/risk'
import type { CorridorTrain, StationMeta, TrainSearchResult } from '../types/train'
import type {
  CreateTripRequest,
  DelayHistoryPoint,
  FallbackOption,
  ReplayTickRequest,
  ReplayTickResponse,
  RiskPayload,
  TripRecord,
} from '../types/trip'
import { formatIstTime } from '../utils/time'

const CORRIDOR_TRAINS = corridorTrainsData.trains as CorridorTrain[]
const STATION_TIERS = stationTiersData.stations as StationMeta[]

interface MockReplayState {
  minute: number
  now: number
  leg1Delay: number
  leg2Delay: number
  droppedPings: number
  leg2Platform: string
  platformChanged: boolean
  fogSteps: number
}

const BASE_EPOCH = Math.floor(new Date('2026-12-19T05:00:00+05:30').getTime() / 1000)

function toEpoch(dateStr: string, minFromMidnight: number): number {
  const [y, m, d] = dateStr.split('-').map(Number)
  const utcMidnightIst = Date.UTC(y, m - 1, d, 0, 0, 0) - 5.5 * 3600 * 1000
  return Math.floor(utcMidnightIst / 1000) + minFromMidnight * 60
}

function getTrain(trainNo: string): CorridorTrain | undefined {
  return CORRIDOR_TRAINS.find((t) => t.train_no === trainNo)
}

function buildInitialHistory(baseEpoch: number, leg1Delay: number, leg2Delay: number): DelayHistoryPoint[] {
  return [
    {
      epoch: baseEpoch - 25 * 60,
      timeIst: formatIstTime(baseEpoch - 25 * 60),
      leg1Delay: Math.max(0, leg1Delay - 4),
      leg2Delay: Math.max(0, leg2Delay - 2),
    },
    {
      epoch: baseEpoch - 15 * 60,
      timeIst: formatIstTime(baseEpoch - 15 * 60),
      leg1Delay: Math.max(0, leg1Delay - 2),
      leg2Delay,
    },
    {
      epoch: baseEpoch - 5 * 60,
      timeIst: formatIstTime(baseEpoch - 5 * 60),
      leg1Delay,
      leg2Delay,
    },
  ]
}

function buildFallbacks(trip: TripRecord, now: number): FallbackOption[] {
  const interchange = trip.interchange_code
  const dest = trip.leg2_dest_code
  const eta1 = trip.last_risk_payload?.eta_1_epoch ?? trip.sched_arr_1_epoch

  const candidates = CORRIDOR_TRAINS.filter((t) => {
    if (t.train_no === trip.leg1_no || t.train_no === trip.leg2_no) return false
    if (t.train_type === 'PEXP') return false
    const srcStop = t.stops.find((s) => s.station_code === interchange && s.dep_min !== null)
    const dstStop = t.stops.find((s) => s.station_code === dest && s.arr_min !== null)
    return Boolean(srcStop && dstStop && srcStop.seq < dstStop.seq)
  })

  const built: FallbackOption[] = candidates.slice(0, 3).map((t, idx) => {
    const srcStop = t.stops.find((s) => s.station_code === interchange)!
    const dstStop = t.stops.find((s) => s.station_code === dest)!
    let depEpoch = toEpoch(trip.leg2_start_date, srcStop.dep_min!)
    let arrEpoch = toEpoch(trip.leg2_start_date, dstStop.arr_min!)
    if (depEpoch < trip.sched_dep_2_epoch - 3600) {
      depEpoch += 86400
      arrEpoch += 86400
    }
    const delay = idx === 0 ? 5 : idx === 1 ? 18 : 0
    const cancelled = idx === 2 && trip.alert_state === 'CANCELLED'
    const expDep = depEpoch + delay * 60
    const expArr = arrEpoch + delay * 60
    const slackMin = Math.round((expDep - eta1) / 60 - (trip.last_risk_payload?.tau_min ?? 22))
    const feasible = !cancelled && slackMin >= 5
    const pCatch = cancelled ? 0 : feasible ? Math.min(0.96, Math.max(0.45, 0.72 + slackMin / 120)) : 0.15

    return {
      train_no: t.train_no,
      train_name: t.name,
      type_label: t.train_type,
      type_code: t.train_type,
      sched_dep: depEpoch,
      sched_arr_dest: arrEpoch,
      live_delay_min: delay,
      platform: srcStop.platform_hint ?? String(idx + 2),
      cancelled,
      is_plan: false,
      p_miss: Number((1 - pCatch).toFixed(2)),
      p_catch: Number(pCatch.toFixed(2)),
      expected_dep: expDep,
      expected_arr_dest: expArr,
      expected_arr_with_backup: expArr,
      wait_min: Math.max(0, Math.round((expDep - eta1) / 60)),
      night_wait_min: 0,
      boarding: idx === 0 ? 'RESERVED_ONLY' : 'UNRESERVED_LIKELY',
      live_status: cancelled
        ? 'Cancelled in winter fog exceptions'
        : delay > 0
          ? `Running ${delay} min late (updated 2 min ago)`
          : 'On time',
      live_trust: 'FRESH',
      next_if_missed: null,
      feasible,
      tier: idx === 0 ? 'BEST' : idx === 1 ? 'BACKUP' : 'LONG_WAIT',
      dest_code: dest,
      why:
        idx === 0
          ? 'Fastest recovery with high catch probability and minimal wait'
          : idx === 1
            ? 'Reliable secondary option if fog deepens'
            : 'Later corridor service with extra cushion',
      rank: idx + 1,
      score: Math.round((expArr - now) / 60),
      slack_median_min: slackMin,
      note: cancelled ? 'Cancelled today' : '',
    }
  })

  return built
}

function evaluateMockTrip(
  trip: TripRecord,
  rState: MockReplayState
): {
  payload: RiskPayload
  nextStatus: PublicTripStatus
} {
  const station = STATION_TIERS.find((s) => s.station_code === trip.interchange_code)
  const baseWalk = station ? station.min_transfer_min : 12
  const platformChangeMin = rState.platformChanged ? 14 : 4
  const prefBufferMin =
    trip.transfer_pref === 'family' ? 12 : trip.transfer_pref === 'luggage' ? 7 : 3
  const tauMin = baseWalk + platformChangeMin + prefBufferMin

  const eta1 = trip.sched_arr_1_epoch + rState.leg1Delay * 60
  const etd2 = trip.sched_dep_2_epoch + rState.leg2Delay * 60
  const rawBufferMin = (etd2 - eta1) / 60
  const slackExpected = rawBufferMin - tauMin
  const uncertainty = rState.droppedPings >= 3 ? 18 : 9 + rState.fogSteps * 2
  const slackLow = slackExpected - uncertainty
  const slackHigh = slackExpected + uncertainty * 0.7

  let pMiss = 0.04
  if (slackExpected <= -5) pMiss = 0.96
  else if (slackExpected <= 0) pMiss = 0.84
  else if (slackLow <= 0) pMiss = 0.56
  else if (slackLow <= 10) pMiss = 0.28
  else pMiss = Math.max(0.03, 0.16 - slackLow * 0.005)

  pMiss = Number(Math.min(0.99, Math.max(0.02, pMiss)).toFixed(2))

  const trust: DataTrust =
    rState.droppedPings >= 3 ? 'STALE' : rState.droppedPings > 0 ? 'AGING' : 'FRESH'

  let nextStatus: PublicTripStatus = 'SAFE'
  if (slackExpected <= -5) {
    nextStatus = 'MISSED'
  } else if (trust === 'STALE') {
    nextStatus = 'STALE'
  } else if (pMiss >= 0.5) {
    nextStatus = 'AT_RISK'
  } else if (pMiss >= 0.25) {
    nextStatus = 'WATCH'
  }

  const reasons = []
  if (rState.leg1Delay > 0) {
    reasons.push({
      code: 'LEG1_DELAY',
      text: `Train ${trip.leg1_no} is running ${rState.leg1Delay}m late due to winter fog.`,
      weight: 0.8,
    })
  }
  if (rState.platformChanged) {
    reasons.push({
      code: 'PLATFORM_CHANGE',
      text: `Leg 2 moved to distant Platform ${rState.leg2Platform} (+${platformChangeMin}m FOB walk).`,
      weight: 0.7,
    })
  }
  if (trust === 'STALE') {
    reasons.push({
      code: 'STALE_PINGS',
      text: `${rState.droppedPings} consecutive telemetry pings dropped; delay uncertainty widened.`,
      weight: 0.9,
    })
  }
  if (rState.leg2Delay > 0) {
    reasons.push({
      code: 'LEG2_DELAY',
      text: `Connecting train ${trip.leg2_no} delayed by +${rState.leg2Delay}m, extending transfer window.`,
      weight: 0.6,
    })
  }

  const ageMin = rState.droppedPings > 0 ? rState.droppedPings * 6 + 4 : 2
  const payload: RiskPayload = {
    trip_id: trip.id,
    evaluated_at: rState.now,
    p_miss: pMiss,
    p_miss_se: 0.015,
    slack_expected_min: Number(slackExpected.toFixed(1)),
    slack_median_min: Number(slackExpected.toFixed(1)),
    slack_p10_min: Number(slackLow.toFixed(1)),
    slack_p90_min: Number(slackHigh.toFixed(1)),
    scheduled_buffer_min: Number(((trip.sched_dep_2_epoch - trip.sched_arr_1_epoch) / 60).toFixed(1)),
    leg1: {
      train_no: trip.leg1_no,
      role: 'leg1',
      trust,
      age_min: ageMin,
      n_points: 5,
      reported_delay_min: rState.leg1Delay,
      projected_delay_min: rState.leg1Delay,
      sigma_min: uncertainty,
      p10_delay_min: Math.max(0, rState.leg1Delay - 4),
      p90_delay_min: rState.leg1Delay + uncertainty,
      trend_min_per_min: rState.fogSteps > 0 ? 0.35 : 0.05,
      expected_time: eta1,
      confirmed: false,
      platform: '1',
    },
    leg2: {
      train_no: trip.leg2_no,
      role: 'leg2',
      trust: 'FRESH',
      age_min: 2,
      n_points: 4,
      reported_delay_min: rState.leg2Delay,
      projected_delay_min: rState.leg2Delay,
      sigma_min: 5,
      p10_delay_min: Math.max(0, rState.leg2Delay - 2),
      p90_delay_min: rState.leg2Delay + 6,
      trend_min_per_min: 0,
      expected_time: etd2,
      confirmed: false,
      platform: rState.leg2Platform,
    },
    transfer: {
      median_min: tauMin,
      p90_min: tauMin + 8,
      walk_min: baseWalk,
      coach_min: platformChangeMin,
      boarding_min: prefBufferMin,
      mobility_factor: trip.transfer_pref === 'family' ? 1.35 : trip.transfer_pref === 'luggage' ? 1.2 : 1.0,
      crowd_factor: 1.1,
      platform_known: true,
      from_platform: '1',
      to_platform: rState.leg2Platform,
      log_sd: 0.25,
      layout_source: 'profile',
      route: trip.transfer_pref === 'family' ? 'step_free' : 'standard',
      notes: rState.platformChanged ? [`Reassigned to distant Platform ${rState.leg2Platform}`] : [],
    },
    data_trust: trust,
    terminal: nextStatus === 'MISSED' ? 'MISSED' : null,
    terminal_reason: nextStatus === 'MISSED' ? 'Projected arrival after connecting departure.' : null,
    leg1_cancel: 'NONE',
    leg2_cancel: 'NONE',
    cancel_reason: null,
    reasons,
    n_samples: 2000,
    model_status: 'CALIBRATED_REPLAY',
    timeline: {
      sched_arr_1: trip.sched_arr_1_epoch,
      exp_arr_1: eta1,
      sched_dep_2: trip.sched_dep_2_epoch,
      exp_dep_2: etd2,
    },
    prediction: { predictor: 'fog_math_v2', mode: 'replay' },
    p_miss_label: 'Estimated chance of missing connection',
    state: nextStatus,
    domain_status: nextStatus === 'WATCH' ? 'CANCEL_REPORTED' : nextStatus === 'AT_RISK' ? 'AT_RISK' : nextStatus === 'MISSED' ? 'MISSED' : 'SAFE',
    headline:
      nextStatus === 'SAFE'
        ? `Comfortable ${Math.round(slackExpected)}m buffer at ${trip.interchange_code} (${trust} telemetry).`
        : nextStatus === 'STALE'
          ? `Telemetry stale (${rState.droppedPings} pings dropped) — confidence degraded.`
          : nextStatus === 'WATCH'
            ? `Buffer tightening (${Math.round(slackExpected)}m expected slack). Watch for fog escalation.`
            : nextStatus === 'AT_RISK'
              ? `Connection threatened (${Math.round(pMiss * 100)}% miss risk). Review top 3 fallbacks.`
              : `Connection missed by ${Math.abs(Math.round(slackExpected))}m. Switch to recommended fallback.`,
    closed: nextStatus === 'MISSED',
    ask_outcome: nextStatus === 'MISSED',
    eta_1_epoch: eta1,
    tau_min: tauMin,
    alert: null,
    model_load_status: 'ok',
    consecutive_risk_ticks: nextStatus === 'AT_RISK' ? 2 : 0,
    consecutive_safe_ticks: nextStatus === 'SAFE' ? 3 : 0,
    fallbacks: [],
  }

  payload.fallbacks = buildFallbacks({ ...trip, alert_state: nextStatus, last_risk_payload: payload }, rState.now)
  return { payload, nextStatus }
}

function createSeedTrips(): { trips: TripRecord[]; replayStates: Record<string, MockReplayState> } {
  const date1 = '2026-12-19'
  const trip1: TripRecord = {
    id: 'trp_demo_ndls_cnb_bsb',
    leg1_no: '12004',
    leg1_name: 'Lucknow Swarn Shatabdi Express',
    leg2_no: '13238',
    leg2_name: 'Kota Patna Express',
    leg1_src_code: 'NDLS',
    interchange_code: 'CNB',
    leg2_dest_code: 'BSB',
    leg1_start_date: date1,
    leg2_start_date: date1,
    sched_arr_1_epoch: toEpoch(date1, 683), // 11:23 IST
    sched_dep_2_epoch: toEpoch(date1, 745), // 12:25 IST (62m buffer)
    leg2_sched_arr_epoch: toEpoch(date1, 1080),
    transfer_pref: 'luggage',
    notification_target: 'passenger@fogmode.in',
    active_flag: true,
    alert_state: 'SAFE',
    alert_seq: 0,
    last_eval_at: BASE_EPOCH,
    last_risk_payload: null,
    alert_history: [],
    delay_history: buildInitialHistory(BASE_EPOCH, 8, 0),
  }

  const state1: MockReplayState = {
    minute: 0,
    now: BASE_EPOCH,
    leg1Delay: 8,
    leg2Delay: 0,
    droppedPings: 0,
    leg2Platform: '2',
    platformChanged: false,
    fogSteps: 0,
  }
  const eval1 = evaluateMockTrip(trip1, state1)
  trip1.last_risk_payload = eval1.payload
  trip1.alert_state = eval1.nextStatus

  const trip2: TripRecord = {
    id: 'trp_demo_ndls_lko_bsb',
    leg1_no: '12420',
    leg1_name: 'Gomti Express',
    leg2_no: '14204',
    leg2_name: 'Varanasi Intercity Express',
    leg1_src_code: 'NDLS',
    interchange_code: 'LKO',
    leg2_dest_code: 'BSB',
    leg1_start_date: date1,
    leg2_start_date: date1,
    sched_arr_1_epoch: toEpoch(date1, 795), // 13:15 IST
    sched_dep_2_epoch: toEpoch(date1, 845), // 14:05 IST (50m buffer)
    leg2_sched_arr_epoch: toEpoch(date1, 1140),
    transfer_pref: 'family',
    notification_target: '+91-98100-12345',
    active_flag: true,
    alert_state: 'AT_RISK',
    alert_seq: 2,
    last_eval_at: BASE_EPOCH,
    last_risk_payload: null,
    alert_history: [
      {
        state: 'WATCH',
        previous_state: 'SAFE',
        epoch: BASE_EPOCH - 1200,
        seq: 1,
        kind: 'RISK_ESCALATION',
        reason: 'Dense fog near Kanpur–Lucknow corridor increased Leg 1 delay to +24m.',
        title: 'Buffer tightening at LKO',
        train_info: '12420 Gomti Express (+24m) → 14204 Varanasi Intercity',
        delivery_status: 'DELIVERED',
      },
      {
        state: 'AT_RISK',
        previous_state: 'WATCH',
        epoch: BASE_EPOCH - 300,
        seq: 2,
        kind: 'RISK_ESCALATION',
        reason: 'Leg 1 delay reached +34m with family transfer buffer (34m required).',
        title: 'High miss risk at LKO',
        train_info: '12420 Gomti Express (+34m) → 14204 Varanasi Intercity',
        fallback_recommendation: '22436 Varanasi Vande Bharat Express',
        delivery_status: 'DELIVERED',
      },
    ],
    delay_history: buildInitialHistory(BASE_EPOCH, 34, 4),
  }

  const state2: MockReplayState = {
    minute: 15,
    now: BASE_EPOCH,
    leg1Delay: 34,
    leg2Delay: 4,
    droppedPings: 0,
    leg2Platform: '5',
    platformChanged: false,
    fogSteps: 2,
  }
  const eval2 = evaluateMockTrip(trip2, state2)
  trip2.last_risk_payload = eval2.payload
  trip2.alert_state = eval2.nextStatus

  return {
    trips: [trip1, trip2],
    replayStates: {
      [trip1.id]: state1,
      [trip2.id]: state2,
    },
  }
}

const seed = createSeedTrips()
let mockTrips: TripRecord[] = seed.trips
let mockReplayStates: Record<string, MockReplayState> = seed.replayStates

export const mockApi = {
  async getHealth(): Promise<{ status: string; data_mode: string; scope: string }> {
    return { status: 'ok', data_mode: 'replay', scope: 'mock-frontend' }
  },

  async searchTrains(q: string): Promise<{ results: TrainSearchResult[]; cache_status: string }> {
    const query = q.trim().toUpperCase()
    const filtered = CORRIDOR_TRAINS.filter(
      (t) =>
        !query ||
        t.train_no.includes(query) ||
        t.name.toUpperCase().includes(query) ||
        t.stops.some((s) => s.station_code.includes(query))
    )
    return {
      results: filtered.map((t) => ({
        train_no: t.train_no,
        name: t.name,
        train_type: t.train_type,
        src_code: t.stops[0]?.station_code,
        dst_code: t.stops[t.stops.length - 1]?.station_code,
        runs_on: t.runs_on,
        stops: t.stops,
      })),
      cache_status: 'MOCK_SEED',
    }
  },

  async getStations(): Promise<StationMeta[]> {
    return STATION_TIERS
  },

  async listTrips(): Promise<TripRecord[]> {
    return mockTrips.map((t) => ({ ...t }))
  },

  async getTrip(id: string): Promise<TripRecord> {
    const found = mockTrips.find((t) => t.id === id)
    if (!found) {
      throw new Error(`Trip ${id} not found`)
    }
    return { ...found }
  },

  async createTrip(req: CreateTripRequest): Promise<TripRecord> {
    if (req.leg1.train_no === req.leg2.train_no) {
      throw new Error('Leg 1 and Leg 2 cannot be the same train')
    }
    if (req.leg1.dst_code !== req.leg2.src_code) {
      throw new Error('Leg 1 destination must match Leg 2 source station')
    }
    const t1 = getTrain(req.leg1.train_no)
    const t2 = getTrain(req.leg2.train_no)
    if (!t1) throw new Error(`Train ${req.leg1.train_no} not found in timetable`)
    if (!t2) throw new Error(`Train ${req.leg2.train_no} not found in timetable`)

    const s1Start = t1.stops.find((s) => s.station_code === req.leg1.src_code && s.dep_min !== null)
    const s1End = t1.stops.find((s) => s.station_code === req.leg1.dst_code && s.arr_min !== null)
    if (!s1Start || !s1End || s1Start.seq >= s1End.seq) {
      throw new Error(`Invalid stop order for train ${t1.train_no}`)
    }

    const s2Start = t2.stops.find((s) => s.station_code === req.leg2.src_code && s.dep_min !== null)
    const s2End = t2.stops.find((s) => s.station_code === req.leg2.dst_code && s.arr_min !== null)
    if (!s2Start || !s2End || s2Start.seq >= s2End.seq) {
      throw new Error(`Invalid stop order for train ${t2.train_no}`)
    }

    const arr1Epoch = toEpoch(req.date, s1End.arr_min!)
    let dep2Date = req.leg2.date || req.date
    let dep2Epoch = toEpoch(dep2Date, s2Start.dep_min!)
    if (!req.leg2.date && dep2Epoch <= arr1Epoch) {
      const next = new Date(req.date)
      next.setDate(next.getDate() + 1)
      dep2Date = next.toISOString().slice(0, 10)
      dep2Epoch = toEpoch(dep2Date, s2Start.dep_min!)
    }

    if (dep2Epoch <= arr1Epoch || dep2Epoch - arr1Epoch > 86400) {
      throw new Error('Connecting train must depart after Leg 1 arrival and within 24 hours')
    }

    const arr2Epoch = toEpoch(dep2Date, s2End.arr_min!)
    const id = `trp_${Date.now().toString(36)}`
    const newTrip: TripRecord = {
      id,
      leg1_no: t1.train_no,
      leg1_name: t1.name,
      leg2_no: t2.train_no,
      leg2_name: t2.name,
      leg1_src_code: req.leg1.src_code,
      interchange_code: req.leg1.dst_code,
      leg2_dest_code: req.leg2.dst_code,
      leg1_start_date: req.date,
      leg2_start_date: dep2Date,
      sched_arr_1_epoch: arr1Epoch,
      sched_dep_2_epoch: dep2Epoch,
      leg2_sched_arr_epoch: arr2Epoch,
      transfer_pref: req.transfer_pref,
      notification_target: req.notification_target,
      active_flag: true,
      alert_state: 'SAFE',
      alert_seq: 0,
      last_eval_at: BASE_EPOCH,
      last_risk_payload: null,
      alert_history: [],
      delay_history: buildInitialHistory(BASE_EPOCH, 5, 0),
    }

    const rState: MockReplayState = {
      minute: 0,
      now: BASE_EPOCH,
      leg1Delay: 5,
      leg2Delay: 0,
      droppedPings: 0,
      leg2Platform: s2Start.platform_hint ?? '2',
      platformChanged: false,
      fogSteps: 0,
    }
    const evaluated = evaluateMockTrip(newTrip, rState)
    newTrip.last_risk_payload = evaluated.payload
    newTrip.alert_state = evaluated.nextStatus

    mockTrips = [newTrip, ...mockTrips]
    mockReplayStates[id] = rState
    return { ...newTrip }
  },

  async deleteTrip(id: string): Promise<void> {
    mockTrips = mockTrips.filter((t) => t.id !== id)
    delete mockReplayStates[id]
  },

  async demoTick(req: ReplayTickRequest): Promise<ReplayTickResponse> {
    const tripId = req.trip_id || mockTrips[0]?.id
    const tripIdx = mockTrips.findIndex((t) => t.id === tripId)
    if (tripIdx === -1) throw new Error('No active trip available for replay')

    const trip = mockTrips[tripIdx]
    const prevState = trip.alert_state
    const rState: MockReplayState = {
      ...(mockReplayStates[trip.id] ?? {
        minute: 0,
        now: BASE_EPOCH,
        leg1Delay: 8,
        leg2Delay: 0,
        droppedPings: 0,
        leg2Platform: '2',
        platformChanged: false,
        fogSteps: 0,
      }),
    }

    if (req.action === 'reset') {
      rState.minute = 0
      rState.now = BASE_EPOCH
      rState.leg1Delay = 8
      rState.leg2Delay = 0
      rState.droppedPings = 0
      rState.leg2Platform = '2'
      rState.platformChanged = false
      rState.fogSteps = 0
      trip.alert_history = []
      trip.alert_seq = 0
      trip.delay_history = buildInitialHistory(BASE_EPOCH, 8, 0)
    } else if (req.action === 'advance') {
      const steps = req.steps ?? 3
      rState.minute += steps * 5
      rState.now += steps * 5 * 60
      rState.fogSteps += 1
      rState.leg1Delay += steps * 4
      rState.droppedPings = 0
    } else if (req.action === 'drop_pings') {
      const n = req.n ?? 3
      rState.minute += 5
      rState.now += 5 * 60
      rState.droppedPings += n
    } else if (req.action === 'change_platform') {
      rState.minute += 5
      rState.now += 5 * 60
      rState.platformChanged = true
      rState.leg2Platform = req.platform ?? '9'
    } else if (req.action === 'delay_leg2') {
      const mins = req.minutes ?? 40
      rState.minute += 5
      rState.now += 5 * 60
      rState.leg2Delay += mins
    } else if (req.action === 'cancel_leg2') {
      rState.minute += 5
      rState.now += 5 * 60
    }

    const { payload, nextStatus } = evaluateMockTrip(trip, rState)
    const transitioned = prevState !== nextStatus

    let alertObj = null
    if (req.action !== 'reset' && transitioned) {
      const nextSeq = trip.alert_seq + 1
      trip.alert_seq = nextSeq
      const kind =
        nextStatus === 'STALE'
          ? 'STALE_DATA'
          : nextStatus === 'SAFE'
            ? 'RISK_RECOVERY'
            : nextStatus === 'MISSED'
              ? 'MISSED'
              : 'RISK_ESCALATION'

      const entry: AlertHistoryEntry = {
        state: nextStatus,
        previous_state: prevState,
        epoch: rState.now,
        seq: nextSeq,
        kind,
        reason: payload.headline,
        title: `${prevState} → ${nextStatus} at ${trip.interchange_code}`,
        train_info: `${trip.leg1_no} (+${rState.leg1Delay}m) → ${trip.leg2_no} (+${rState.leg2Delay}m)`,
        fallback_recommendation: payload.fallbacks?.[0]
          ? `${payload.fallbacks[0].train_no} ${payload.fallbacks[0].train_name}`
          : undefined,
        delivery_status: 'SIMULATED',
      }
      trip.alert_history = [...trip.alert_history, entry].slice(-50)

      alertObj = {
        trip_id: trip.id,
        alert_seq: nextSeq,
        kind,
        status: payload.domain_status,
        urgency: nextStatus === 'AT_RISK' || nextStatus === 'MISSED' ? 'URGENT' : 'NORMAL',
        created_at: rState.now,
        p_miss: payload.p_miss,
        title: entry.title!,
        message: payload.headline,
        data_trust: payload.data_trust,
        reasons: payload.reasons,
        needs_fallbacks: nextStatus === 'AT_RISK' || nextStatus === 'MISSED',
      } as const
    }

    if (req.action !== 'reset') {
      const nextPoint: DelayHistoryPoint = {
        epoch: rState.now,
        timeIst: formatIstTime(rState.now),
        leg1Delay: rState.droppedPings >= 3 ? null : rState.leg1Delay,
        leg2Delay: rState.leg2Delay,
      }
      trip.delay_history = [...(trip.delay_history ?? []), nextPoint].slice(-12)
    }

    trip.alert_state = nextStatus
    trip.last_eval_at = rState.now
    trip.last_risk_payload = payload

    mockTrips[tripIdx] = { ...trip }
    mockReplayStates[trip.id] = rState

    return {
      scenario: req.scenario ?? 'demo_story',
      minute: rState.minute,
      now: rState.now,
      evaluation: payload,
      state: {
        trip_id: trip.id,
        status: payload.domain_status,
        alert_seq: trip.alert_seq,
        last_alerted_status: payload.domain_status,
        last_alert_at: rState.now,
        alerts_sent: trip.alert_history.length,
        closed: payload.closed,
      },
      alert: alertObj,
      transitioned,
      previous_status: null,
      held_alert_reason: null,
      ask_outcome: payload.ask_outcome,
      plan: null,
      alternatives: payload.fallbacks ?? [],
      headline: payload.headline,
    }
  },
}
