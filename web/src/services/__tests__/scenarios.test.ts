import { beforeEach, describe, expect, it } from 'vitest'
import { mockApi } from '../mockApi'

describe('Fog Mode End-to-End QA Scenarios', () => {
  const tripId = 'trp_demo_ndls_cnb_bsb'

  beforeEach(async () => {
    await mockApi.demoTick({ action: 'reset', trip_id: tripId })
  })

  it('Scenario 1: Normal trip starts SAFE with no unnecessary alerts', async () => {
    const trip = await mockApi.getTrip(tripId)
    expect(trip.alert_state).toBe('SAFE')
    expect(trip.alert_history).toHaveLength(0)
    expect(trip.last_risk_payload?.data_trust).toBe('FRESH')
  })

  it('Scenario 2: Increasing fog delays escalate SAFE -> WATCH -> AT_RISK', async () => {
    await mockApi.demoTick({ action: 'advance', steps: 3, trip_id: tripId }) // +12m delay (total 20m)
    const afterStep1 = await mockApi.getTrip(tripId)
    expect(afterStep1.alert_state).toBe('WATCH')

    await mockApi.demoTick({ action: 'advance', steps: 3, trip_id: tripId }) // +12m delay (total 32m)
    const afterStep2 = await mockApi.getTrip(tripId)
    expect(afterStep2.alert_state).toBe('AT_RISK')
  })

  it('Scenario 3: Dropping 3 consecutive pings transitions data trust and status to STALE', async () => {
    const res = await mockApi.demoTick({
      action: 'drop_pings',
      n: 3,
      role: 'leg1',
      trip_id: tripId,
    })
    expect(res.evaluation.data_trust).toBe('STALE')
    const trip = await mockApi.getTrip(tripId)
    expect(trip.alert_state).toBe('STALE')
    expect(trip.alert_history.some((a) => a.kind === 'STALE_DATA')).toBe(true)
  })

  it('Scenario 4: Changing to distant platform increases transfer buffer tau_min', async () => {
    const before = await mockApi.getTrip(tripId)
    const tauBefore = before.last_risk_payload!.tau_min

    await mockApi.demoTick({
      action: 'change_platform',
      platform: '9',
      role: 'leg2',
      trip_id: tripId,
    })

    const after = await mockApi.getTrip(tripId)
    expect(after.last_risk_payload!.transfer.to_platform).toBe('9')
    expect(after.last_risk_payload!.tau_min).toBeGreaterThan(tauBefore)
  })

  it('Scenario 5: Delaying Leg 2 by +40m recovers an AT_RISK connection to SAFE', async () => {
    await mockApi.demoTick({ action: 'advance', steps: 3, trip_id: tripId })
    await mockApi.demoTick({ action: 'advance', steps: 3, trip_id: tripId })
    const atRisk = await mockApi.getTrip(tripId)
    expect(atRisk.alert_state).toBe('AT_RISK')

    await mockApi.demoTick({ action: 'delay_leg2', minutes: 40, trip_id: tripId })
    const recovered = await mockApi.getTrip(tripId)
    expect(recovered.alert_state).toBe('SAFE')
    expect(recovered.alert_history.some((a) => a.kind === 'RISK_RECOVERY')).toBe(true)
  })

  it('Scenario 6: Severe delay results in MISSED with top fallback recommendations', async () => {
    await mockApi.demoTick({ action: 'advance', steps: 10, trip_id: tripId })
    const missed = await mockApi.getTrip(tripId)
    expect(missed.alert_state).toBe('MISSED')
    expect(missed.last_risk_payload?.fallbacks?.length).toBeGreaterThan(0)
  })

  it('Validates trip creation constraints (interchange match and distinct trains)', async () => {
    await expect(
      mockApi.createTrip({
        date: '2026-12-19',
        leg1: { train_no: '12004', src_code: 'NDLS', dst_code: 'CNB' },
        leg2: { train_no: '13238', src_code: 'LKO', dst_code: 'BSB' },
        transfer_pref: 'solo',
      })
    ).rejects.toThrow(/match/i)
  })
})
