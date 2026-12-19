import { describe, expect, it } from 'vitest'
import { servesLeg, trainOptions } from './trainRoutes'

const live = { train_no: '22436', name: 'Vande Bharat', train_type: 'VNDB', src_code: 'NDLS', dst_code: 'BSB' }
const numbers = (from: string, to: string, other = '') =>
  trainOptions([live], from, to, other).map(t => t.value)

describe('route-aware train selection', () => {
  it('rejects the two incompatible Lucknow legs', () => {
    expect(numbers('NDLS', 'LKO')).not.toContain('22436')
    expect(numbers('LKO', 'BSB')).not.toContain('12180')
  })

  it('includes intermediate stops and excludes the other leg’s train', () => {
    expect(numbers('NDLS', 'CNB').filter(n => n === '22436')).toHaveLength(1)
    expect(numbers('CNB', 'LKO')).toContain('12180')
    expect(numbers('CNB', 'BSB', '22436')).not.toContain('22436')
  })

  it('rejects reversed stops, identical stations and parcel trains', () => {
    expect(servesLeg(live, 'BSB', 'CNB')).toBe(false)
    expect(servesLeg(live, 'CNB', 'CNB')).toBe(false)
    expect(servesLeg({ ...live, train_type: 'PEXP' }, 'NDLS', 'CNB')).toBe(false)
  })

  it('requires matching endpoints for unknown trains without stops', () => {
    const unknown = { ...live, train_no: '99999' }
    expect(servesLeg(unknown, 'NDLS', 'BSB')).toBe(true)
    expect(servesLeg(unknown, 'NDLS', 'CNB')).toBe(false)
  })

  it('prefers returned stops and requires one timed departure and arrival', () => {
    const start = { station_code: 'NDLS', seq: 1, day_offset: 0, dep_min: 0, arr_min: null }
    const end = { ...start, station_code: 'CNB', seq: 2, arr_min: 30, dep_min: null }
    expect(servesLeg({ ...live, stops: [start, end] }, 'NDLS', 'CNB')).toBe(true)
    expect(servesLeg({ ...live, stops: [start, start, end] }, 'NDLS', 'CNB')).toBe(false)
    expect(servesLeg({ ...live, stops: [start, { ...end, arr_min: null }] }, 'NDLS', 'CNB')).toBe(false)
  })
})
