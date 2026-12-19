import { afterEach, expect, it, vi } from 'vitest'
import type { InternalAxiosRequestConfig } from 'axios'

const { adapter } = vi.hoisted(() => ({
  adapter: vi.fn(async (config: InternalAxiosRequestConfig) => ({
    config, data: { trips: [] }, status: 200, statusText: 'OK', headers: {},
  })),
}))

vi.mock('axios', async (importOriginal) => {
  const real = await importOriginal<typeof import('axios')>()
  return {
    ...real,
    default: { ...real.default, create: (config: object) => real.default.create({ ...config, adapter }) },
  }
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  vi.resetModules()
})

async function liveClient(url: string) {
  vi.stubEnv('VITE_API_BASE_URL', url)
  vi.stubEnv('VITE_USE_MOCK', 'false')
  vi.stubGlobal('window', { location: { origin: 'https://web.example.test' } })
  return import('../api')
}

it('requires a token before fetching trips and sends it only to protected requests', async () => {
  const { apiClient, setAccessToken } = await liveClient('https://api.example.test')
  await expect(apiClient.listTrips()).rejects.toMatchObject({ status: 401 })
  expect(adapter).not.toHaveBeenCalled()

  setAccessToken('test-access-token')
  await apiClient.getHealth()
  await expect(apiClient.listTrips()).resolves.toEqual([])
  expect(adapter.mock.calls[0][0].headers.has('Authorization')).toBe(false)
  expect(adapter.mock.calls[1][0].headers.get('Authorization')).toBe('Bearer test-access-token')

  setAccessToken('')
  await expect(apiClient.listTrips()).rejects.toMatchObject({ status: 401 })
})

it('never sends a token to an insecure remote URL', async () => {
  const { apiClient, setAccessToken } = await liveClient('http://api.example.test')
  setAccessToken('test-access-token')
  await expect(apiClient.listTrips()).rejects.toThrow('HTTPS')
  expect(adapter).not.toHaveBeenCalled()
})

it('rejects an expired token and does not fall back to mock trips without an API URL', async () => {
  const { apiClient, setAccessToken } = await liveClient('https://api.example.test')
  setAccessToken('expired', Math.floor(Date.now() / 1000) - 1)
  await expect(apiClient.listTrips()).rejects.toMatchObject({ status: 401 })
  vi.resetModules()
  const missing = await liveClient('')
  expect(missing.apiClient.isMockMode()).toBe(false)
  await expect(missing.apiClient.listTrips()).rejects.toThrow('not configured')
  expect(adapter).not.toHaveBeenCalled()
})
