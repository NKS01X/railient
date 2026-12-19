import corridor from '../data/corridor_trains.json'
import type { TrainSearchResult } from '../types/train'

export const corridorTrains: TrainSearchResult[] = corridor.trains
const schedules = new Map(corridorTrains.map(t => [t.train_no, t.stops]))

export function servesLeg(train: TrainSearchResult, from: string, to: string): boolean {
  if (!from || !to || from === to || train.train_type?.toUpperCase() === 'PEXP') return false
  // NTES prefix searches only include the endpoints. Use the corridor timetable
  // for intermediate stops, without treating an unknown stop as a match.
  const stops = train.stops ?? schedules.get(train.train_no)
  if (!stops) return train.src_code === from && train.dst_code === to
  const starts = stops.filter(s => s.station_code === from && s.dep_min != null)
  const ends = stops.filter(s => s.station_code === to && s.arr_min != null)
  return starts.length === 1 && ends.length === 1 && starts[0].seq < ends[0].seq
}

export function trainOptions(results: TrainSearchResult[], from: string, to: string, other: string) {
  const choices = new Map([...corridorTrains, ...results].map(t => [t.train_no, t]))
  return [...choices.values()]
    .filter(t => t.train_no !== other && servesLeg(t, from, to))
    .map(t => ({ value: t.train_no, label: `${t.train_no} — ${t.name}`, sublabel: t.train_type }))
}
