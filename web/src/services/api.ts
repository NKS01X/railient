import axios, { AxiosError } from 'axios'
import type { StationMeta, TrainSearchResult } from '../types/train'
import type {
  CreateTripRequest,
  ReplayTickRequest,
  ReplayTickResponse,
  TripRecord,
} from '../types/trip'
import { mockApi } from './mockApi'

export type ApiMode = 'mock' | 'live'

const BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) || ''
const DEFAULT_MODE: ApiMode =
  import.meta.env.VITE_USE_MOCK === 'false' && BASE_URL ? 'live' : 'mock'

let accessToken = ''

export function setAccessToken(token: string): void {
  accessToken = token.trim()
}

const MODE_STORAGE_KEY = 'fog_mode_api_mode'

export function getStoredApiMode(): ApiMode {
  const saved = localStorage.getItem(MODE_STORAGE_KEY)
  if (saved === 'live' || saved === 'mock') return saved
  return DEFAULT_MODE
}

export function setStoredApiMode(mode: ApiMode): void {
  localStorage.setItem(MODE_STORAGE_KEY, mode)
}

export class ApiError extends Error {
  status?: number
  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const http = axios.create({
  baseURL: BASE_URL || undefined,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json',
  },
})

http.interceptors.request.use((config) => {
  if (config.url === '/health') return config
  if (!accessToken) throw new ApiError('Enter your API access token in Settings.', 401)

  const endpoint = new URL(http.getUri(config), window.location.origin)
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(endpoint.hostname)
  if (endpoint.protocol !== 'https:' && !(endpoint.protocol === 'http:' && local)) {
    throw new ApiError('The API must use HTTPS to receive an access token.')
  }
  config.headers.set('Authorization', `Bearer ${accessToken}`)
  return config
})

function normalizeAxiosError(err: unknown): ApiError {
  if (err instanceof ApiError) return err
  if (err instanceof AxiosError) {
    if (err.response?.status === 401 || err.response?.status === 403) {
      return new ApiError('Access denied. Check your API access token in Settings.', err.response.status)
    }
    const serverMsg =
      typeof err.response?.data === 'object' && err.response?.data !== null
        ? (err.response.data as { error?: string }).error
        : undefined
    return new ApiError(
      serverMsg || err.message || 'Network request failed',
      err.response?.status
    )
  }
  if (err instanceof Error) return new ApiError(err.message)
  return new ApiError('Unexpected error')
}

export const apiClient = {
  isMockMode(): boolean {
    return getStoredApiMode() === 'mock' || !BASE_URL
  },

  hasLiveBaseUrl(): boolean {
    return Boolean(BASE_URL)
  },

  async getHealth(): Promise<{ status: string; data_mode: string; scope: string }> {
    if (this.isMockMode()) return mockApi.getHealth()
    try {
      const { data } = await http.get('/health')
      return data
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async searchTrains(q: string): Promise<{ results: TrainSearchResult[]; cache_status: string }> {
    if (this.isMockMode()) return mockApi.searchTrains(q)
    try {
      const { data } = await http.get('/meta/trains', { params: { q } })
      return data
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async getStations(): Promise<StationMeta[]> {
    return mockApi.getStations() // Station metadata is bundled with the web app.
  },

  async listTrips(): Promise<TripRecord[]> {
    if (this.isMockMode()) return mockApi.listTrips()
    try {
      const { data } = await http.get<{ trips: TripRecord[] }>('/trips')
      return data.trips ?? []
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async getTrip(id: string): Promise<TripRecord> {
    if (this.isMockMode()) return mockApi.getTrip(id)
    try {
      const { data } = await http.get<TripRecord>(`/trips/${id}`)
      return data
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async createTrip(payload: CreateTripRequest): Promise<TripRecord> {
    if (this.isMockMode()) return mockApi.createTrip(payload)
    try {
      const { data } = await http.post<TripRecord>('/trips', payload)
      return data
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async deleteTrip(id: string): Promise<void> {
    if (this.isMockMode()) return mockApi.deleteTrip(id)
    try {
      await http.delete(`/trips/${id}`)
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },

  async demoTick(payload: ReplayTickRequest): Promise<ReplayTickResponse> {
    if (this.isMockMode()) return mockApi.demoTick(payload)
    try {
      const { data } = await http.post<ReplayTickResponse>('/demo/tick', payload)
      return data
    } catch (err) {
      throw normalizeAxiosError(err)
    }
  },
}
