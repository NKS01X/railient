export function formatIstTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return '—'
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(epochSeconds * 1000))
}

export function formatIstDateTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return '—'
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(epochSeconds * 1000))
}

export function formatCurrentIstDateTime(nowMs: number = Date.now()): string {
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    weekday: 'short',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(new Date(nowMs))
}

export function formatMinutes(min: number | null | undefined, signed = false): string {
  if (min === null || min === undefined || !Number.isFinite(min)) return '—'
  const rounded = Math.round(min)
  if (signed && rounded > 0) return `+${rounded}m`
  return `${rounded}m`
}

export function minutesBetween(laterEpoch: number, earlierEpoch: number): number {
  return Math.round((laterEpoch - earlierEpoch) / 60)
}

export function formatMinutesFromMidnight(minOfDay: number | null): string {
  if (minOfDay === null || !Number.isFinite(minOfDay)) return '—'
  const normalized = ((minOfDay % 1440) + 1440) % 1440
  const hrs = Math.floor(normalized / 60)
  const mins = normalized % 60
  return `${String(hrs).padStart(2, '0')}:${String(mins).padStart(2, '0')}`
}
