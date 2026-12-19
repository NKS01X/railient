import React from 'react'
import { AlertOctagon, Award, Clock, TrainFront } from 'lucide-react'
import type { FallbackOption } from '../../types/trip'
import { formatIstDateTime, formatMinutes } from '../../utils/time'
import { Card } from '../ui/Card'

interface FallbackServiceCardsProps {
  fallbacks?: FallbackOption[]
  interchangeCode: string
  destCode: string
}

export const FallbackServiceCards: React.FC<FallbackServiceCardsProps> = ({
  fallbacks = [],
  interchangeCode,
  destCode,
}) => {
  const topThree = fallbacks.filter(train => !train.is_plan).slice(0, 3)

  return (
    <Card className="p-5 sm:p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-slate-900">
            Other trains ({interchangeCode} → {destCode})
          </h3>
          <p className="text-xs text-slate-600">
            Check availability before changing your booking.
          </p>
        </div>
      </div>

      {topThree.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-white p-8 text-center">
          <TrainFront className="mx-auto h-8 w-8 text-slate-600" />
          <p className="mt-2 text-sm font-medium text-slate-800">
            No alternative connecting services found
          </p>
          <p className="mt-1 text-xs text-slate-600">
            Check the station departure board for more options.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {topThree.map((alt) => {
            const isBest = alt.feasible !== false && (alt.tier === "BEST" || alt.rank === 1)
            return (
              <div
                key={alt.train_no + '-' + alt.sched_dep}
                className={`relative flex flex-col justify-between rounded-xl border p-4 transition-all ${
                  alt.cancelled
                    ? 'border-red-500/40 bg-red-950/15'
                    : isBest
                      ? 'border-emerald-500/50 bg-emerald-500/10 '
                      : 'border-slate-200 bg-white hover:border-slate-200'
                }`}
              >
                <div>
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-bold text-slate-900">
                          {alt.train_no}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-800">
                          {alt.type_label || alt.type_code}
                        </span>
                      </div>
                      <h4 className="mt-1 text-sm font-semibold text-slate-800">
                        {alt.train_name}
                      </h4>
                    </div>

                    {isBest && !alt.cancelled && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-bold uppercase text-emerald-800">
                        <Award className="h-3 w-3" />
                        Recommended
                      </span>
                    )}
                  </div>

                  {alt.cancelled && (
                    <div className="mt-3 flex items-center gap-2 rounded-lg border border-red-500/40 bg-red-500/15 px-2.5 py-1.5 text-xs font-medium text-red-800">
                      <AlertOctagon className="h-4 w-4 shrink-0" />
                      <span>Cancelled — do not board</span>
                    </div>
                  )}

                  <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
                    <div className="rounded-lg bg-white p-2">
                      <div className="text-[10px] text-slate-600">Departs {interchangeCode}</div>
                      <div className="font-mono font-semibold text-slate-900">
                        {formatIstDateTime(alt.expected_dep ?? alt.sched_dep)} IST
                      </div>
                    </div>
                    <div className="rounded-lg bg-white p-2">
                      <div className="text-[10px] text-slate-600">Arrives {destCode}</div>
                      <div className="font-mono font-semibold text-slate-900">
                        {formatIstDateTime(alt.expected_arr_dest ?? alt.sched_arr_dest)} IST
                      </div>
                    </div>
                  </div>
                </div>

                <div className="mt-4 space-y-2 border-t border-slate-200 pt-3 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-600">Current Delay</span>
                    <span
                      className={`font-mono font-medium ${
                        (alt.live_delay_min ?? 0) > 0 ? 'text-amber-800' : 'text-emerald-800'
                      }`}
                    >
                      {alt.live_delay_min !== null ? formatMinutes(alt.live_delay_min, true) : 'Unknown'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1 text-slate-600">
                      <Clock className="h-3.5 w-3.5" />
                      Time to spare
                    </span>
                    <span className="font-mono font-semibold text-teal-800">
                      {alt.slack_median_min !== null ? formatMinutes(alt.slack_median_min, true) : '—'}
                    </span>
                  </div>
                  {alt.why && <p className="text-[11px] text-slate-600 pt-1">{alt.why}</p>}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </Card>
  )
}
