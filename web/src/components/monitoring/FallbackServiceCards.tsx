import { Clock, TrainFront } from 'lucide-react'
import type { FallbackOption } from '../../types/trip'
import { formatIstDateTime, formatMinutes } from '../../utils/time'
import { Card } from '../ui/Card'

interface FallbackServiceCardsProps {
  fallbacks?: FallbackOption[]
  interchangeCode: string
  destCode: string
}

function transferMargin(minutes: number | null) {
  if (minutes === null || !Number.isFinite(minutes)) return '—'
  const total = Math.abs(Math.round(minutes))
  const hours = Math.floor(total / 60)
  const remainder = total % 60
  const duration = [hours && hours + 'h', (remainder || !hours) && remainder + 'm'].filter(Boolean)
  return duration.join(' ') + (minutes < 0 ? ' short' : ' to spare')
}

export function FallbackServiceCards({
  fallbacks = [],
  interchangeCode,
  destCode,
}: FallbackServiceCardsProps) {
  const topThree = fallbacks.filter(train => !train.is_plan).slice(0, 3)

  return (
    <Card className="p-5 sm:p-6">
      <h3 className="text-lg font-extrabold tracking-tight">Other trains from {interchangeCode} to {destCode}</h3>
      <p className="mt-1 mb-5 text-sm text-slate-600">
        All times in IST. Check availability before changing your booking.
      </p>
      {topThree.length === 0 ? (
        <p className="text-sm text-slate-600">
          No alternatives found. Check the station departure board.
        </p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-3">
          {topThree.map((alt) => {
            const isBest = !alt.cancelled && alt.feasible !== false && (alt.tier === 'BEST' || alt.rank === 1)
            return (
              <div
                key={alt.train_no + '-' + alt.sched_dep}
                className={`rounded-xl border p-4 ${
                  alt.cancelled
                    ? 'border-red-500/40 bg-red-500/10'
                    : isBest
                      ? 'border-emerald-500/40 bg-emerald-500/10'
                      : 'border-slate-200'
                }`}
              >
                <div className="flex flex-wrap items-center gap-2 text-xs font-bold">
                  <TrainFront size={16} />
                  <span>{alt.train_no}</span>
                  <span className="font-medium text-slate-600">{alt.type_label || alt.type_code}</span>
                  {isBest && <span className="ml-auto text-emerald-800">Recommended</span>}
                  {alt.cancelled && <span className="ml-auto text-red-800">Cancelled</span>}
                </div>
                <h4 className="mt-2 font-extrabold">{alt.train_name}</h4>
                <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <dt className="text-slate-600">Departs {interchangeCode}</dt>
                    <dd className="mt-1 text-sm font-bold tabular-nums">
                      {formatIstDateTime(alt.expected_dep ?? alt.sched_dep)}
                    </dd>
                  </div>
                  <div className="text-right">
                    <dt className="text-slate-600">Arrives {destCode}</dt>
                    <dd className="mt-1 text-sm font-bold tabular-nums">
                      {formatIstDateTime(alt.expected_arr_dest ?? alt.sched_arr_dest)}
                    </dd>
                  </div>
                </dl>
                {!alt.cancelled && (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3 text-xs">
                    <span className="text-slate-600">Delay {alt.live_delay_min == null ? 'unknown' : formatMinutes(alt.live_delay_min, true)}</span>
                    <span className={`flex items-center gap-1 font-bold ${(alt.slack_median_min ?? 0) < 0 ? 'text-rose-800' : ''}`}>
                      <Clock size={14} />
                      {transferMargin(alt.slack_median_min)}
                    </span>
                  </div>
                )}
                {alt.why && <p className="mt-3 text-xs text-slate-600">{alt.why}</p>}
              </div>
            )
          })}
        </div>
      )}
    </Card>
  )
}
