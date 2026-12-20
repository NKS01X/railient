import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { apiClient, type ApiMode } from '../services/api'
import type { AlertHistoryEntry } from '../types/alert'
import type { StationMeta } from '../types/train'
import type {
  CreateTripRequest,
  ReplayEventLogItem,
  ReplayTickRequest,
  ReplayTickResponse,
  TripRecord,
} from '../types/trip'
import { replayStatus } from '../utils/status'
import { formatIstTime } from '../utils/time'

export interface DeduplicatedAlert extends AlertHistoryEntry {
  uid: string
  tripId: string
  routeLabel: string
}

interface FogModeContextValue {
  trips: TripRecord[]
  selectedTrip: TripRecord | null
  stations: StationMeta[]
  loading: boolean
  error: string | null
  apiMode: ApiMode
  dataMode: string
  livePolling: boolean
  setLivePolling: (v: boolean) => void
  refreshTrips: () => Promise<void>
  refreshTrip: (id: string) => Promise<void>
  createTrip: (req: CreateTripRequest) => Promise<TripRecord>
  deleteTrip: (id: string) => Promise<void>
  runReplayAction: (req: ReplayTickRequest) => Promise<void>
  replayLoading: boolean
  replayError: string | null
  replayTimeline: ReplayEventLogItem[]
  replayResult: ReplayTickResponse | null
  alerts: DeduplicatedAlert[]
}

const FogModeContext = createContext<FogModeContextValue | null>(null)

export const FogModeProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [trips, setTrips] = useState<TripRecord[]>([])
  const [selectedTripId, setSelectedTripId] = useState<string | null>(null)
  const [stations, setStations] = useState<StationMeta[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const apiMode: ApiMode = apiClient.isMockMode() ? 'mock' : 'live'
  const [dataMode, setDataMode] = useState<string>(
    (import.meta.env.VITE_DATA_MODE as string | undefined) || 'replay'
  )
  const [livePolling, setLivePolling] = useState(true)
  const [replayLoading, setReplayLoading] = useState(false)
  const [replayError, setReplayError] = useState<string | null>(null)
  const [replayTimeline, setReplayTimeline] = useState<ReplayEventLogItem[]>([])

  const [replayResult, setReplayResult] = useState<ReplayTickResponse | null>(null)

  const refreshTrips = useCallback(async () => {
    try {
      setError(null)
      const health = await apiClient.getHealth()
      setDataMode(health.data_mode)
      const [list, stationList] = await Promise.all([apiClient.listTrips(), apiClient.getStations()])
      setTrips(list)
      setStations(stationList)
      setSelectedTripId((prev) => list.some((trip) => trip.id === prev) ? prev : list[0]?.id ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load trips')
    } finally {
      setLoading(false)
    }
  }, [])

  const refreshTrip = useCallback(async (id: string) => {
    try {
      setError(null)
      const updated = await apiClient.getTrip(id)
      setTrips((prev) => {
        const idx = prev.findIndex((t) => t.id === id)
        if (idx === -1) return [updated, ...prev]
        const next = [...prev]
        next[idx] = updated
        return next
      })
      setSelectedTripId(id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load trip details')
    }
  }, [])

  useEffect(() => {
    void refreshTrips()
  }, [refreshTrips])

  useEffect(() => {
    if (!livePolling) return
    const timer = window.setInterval(() => {
      void refreshTrips()
    }, 15000)
    return () => window.clearInterval(timer)
  }, [livePolling, refreshTrips])

  const createTrip = useCallback(async (req: CreateTripRequest) => {
    const created = await apiClient.createTrip(req)
    setTrips((prev) => [created, ...prev.filter((t) => t.id !== created.id)])
    setSelectedTripId(created.id)
    return created
  }, [])

  const deleteTrip = useCallback(async (id: string) => {
    await apiClient.deleteTrip(id)
    setTrips((prev) => prev.filter((t) => t.id !== id))
    setSelectedTripId((prev) => (prev === id ? null : prev))
  }, [])

  const runReplayAction = useCallback(
    async (req: ReplayTickRequest) => {
      setReplayLoading(true)
      setReplayError(null)
      try {
        const targetId = req.trip_id ?? selectedTripId ?? trips[0]?.id
        const prevTrip = trips.find((t) => t.id === targetId)
        const mock = apiClient.isMockMode()
        const prevState = mock
          ? prevTrip?.alert_state ?? 'SAFE'
          : replayResult ? replayStatus(replayResult) : 'SAFE'

        const res = await apiClient.demoTick(mock ? { ...req, trip_id: targetId } : req)
        if (mock) await refreshTrips()
        setReplayResult(res)

        if (req.action === 'reset') {
          setReplayTimeline([])
        } else {
          const actionLabels: Record<string, string> = {
            advance: `Advance +${(req.steps ?? 3) * 5}m Fog`,
            drop_pings: `Drop Next ${req.n ?? 3} Pings`,
            change_platform: `Change to Platform ${req.platform ?? '9'}`,
            delay_leg2: `Delay Leg 2 +${req.minutes ?? 40}m`,
            cancel_leg2: 'Cancel Leg 2',
          }
          setReplayTimeline((prev) => [
            {
              id: `${res.now}-${res.minute}-${prev.length}`,
              minute: res.minute,
              timestampIst: formatIstTime(res.now),
              actionLabel: actionLabels[req.action] ?? req.action,
              previousState: prevState,
              newState: replayStatus(res),
              headline: res.headline,
            },
            ...prev,
          ])
        }
      } catch (err) {
        setReplayError(err instanceof Error ? err.message : 'Replay tick failed')
      } finally {
        setReplayLoading(false)
      }
    },
    [refreshTrips, replayResult, selectedTripId, trips]
  )

  const selectedTrip = useMemo(
    () => trips.find((t) => t.id === selectedTripId) ?? trips[0] ?? null,
    [trips, selectedTripId]
  )

  // Deduplicate alert history across all trips by `${tripId}#${seq}#${epoch}`
  const alerts = useMemo<DeduplicatedAlert[]>(() => {
    const seen = new Set<string>()
    const all: DeduplicatedAlert[] = []
    for (const trip of trips) {
      const routeLabel = `${trip.leg1_src_code} → ${trip.interchange_code} → ${trip.leg2_dest_code}`
      for (const item of trip.alert_history ?? []) {
        const uid = `${trip.id}#${item.seq}#${item.state}`
        if (seen.has(uid)) continue
        seen.add(uid)
        all.push({
          ...item,
          uid,
          tripId: trip.id,
          routeLabel,
        })
      }
    }
    return all.sort((a, b) => b.epoch - a.epoch || b.seq - a.seq)
  }, [trips])

  return (
    <FogModeContext.Provider
      value={{
        trips,
        selectedTrip,
        stations,
        loading,
        error,
        apiMode,
        dataMode,
        livePolling,
        setLivePolling,
        refreshTrips,
        refreshTrip,
        createTrip,
        deleteTrip,
        runReplayAction,
        replayLoading,
        replayError,
        replayTimeline,
        replayResult,
        alerts,
      }}
    >
      {children}
    </FogModeContext.Provider>
  )
}

export function useFogMode(): FogModeContextValue {
  const ctx = useContext(FogModeContext)
  if (!ctx) {
    throw new Error('useFogMode must be used within FogModeProvider')
  }
  return ctx
}
