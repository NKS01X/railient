import React from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Clock,
  Footprints,
  Gauge,
  Radio,
  ShieldAlert,
  TrainFront,
  WifiOff,
} from 'lucide-react'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { TripRecord } from '../../types/trip'
import { STATUS_STYLES, TRUST_STYLES } from '../../utils/status'
import { formatIstTime, formatMinutes, minutesBetween } from '../../utils/time'
import { Card } from '../ui/Card'
import { StatusBadge } from '../ui/StatusBadge'

interface LiveTripCardProps {
  trip: TripRecord
}

export const LiveTripCard: React.FC<LiveTripCardProps> = ({ trip }) => {
  const risk = trip.last_risk_payload
  const statusStyle = STATUS_STYLES[trip.alert_state] ?? STATUS_STYLES.SAFE
  const trustStyle = risk ? TRUST_STYLES[risk.data_trust] : TRUST_STYLES.PRIOR

  if (!risk) {
    return (
      <Card className={`p-6 border ${statusStyle.borderClass}`}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h2 className="text-lg font-bold text-slate-900">
                {trip.leg1_src_code} → {trip.interchange_code} → {trip.leg2_dest_code}
              </h2>
              <StatusBadge status={trip.alert_state} />
            </div>
            <p className="mt-1 text-sm text-slate-600">
              Waiting for train updates. Scheduled arrival{' '}
              {formatIstTime(trip.sched_arr_1_epoch)} IST, departure{' '}
              {formatIstTime(trip.sched_dep_2_epoch)} IST.
            </p>
          </div>
        </div>
      </Card>
    )
  }

  const pMissPct = Math.round(risk.p_miss * 100)
  const pMissColor =
    pMissPct >= 60
      ? 'text-rose-800'
      : pMissPct >= 30
        ? 'text-orange-800'
        : pMissPct >= 15
          ? 'text-amber-800'
          : 'text-emerald-800'

  const pMissBarColor =
    pMissPct >= 60
      ? 'bg-gradient-to-r from-orange-500 to-rose-500'
      : pMissPct >= 30
        ? 'bg-gradient-to-r from-amber-400 to-orange-500'
        : 'bg-gradient-to-r from-emerald-400 to-teal-400'

  const remainingTransferMin = minutesBetween(risk.leg2.expected_time, risk.leg1.expected_time)
  const delayChartData =
    trip.delay_history && trip.delay_history.length > 0
      ? trip.delay_history
      : [
          {
            timeIst: formatIstTime(risk.evaluated_at),
            leg1Delay: risk.leg1.projected_delay_min,
            leg2Delay: risk.leg2.projected_delay_min,
          },
        ]

  return (
    <Card className={`overflow-hidden border ${statusStyle.borderClass}`}>
      {/* Header: Will I miss my connecting train? */}
      <div className="border-b border-slate-200 bg-white px-5 py-4 sm:px-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="text-xs font-semibold uppercase tracking-wider text-teal-800">
                Connection status
              </span>
            </div>
            <h2 className="mt-1 text-xl font-bold text-slate-900 flex flex-wrap items-center gap-2">
              <span>{trip.leg1_src_code}</span>
              <ArrowRight className="h-4 w-4 text-slate-600" />
              <span className="text-teal-800">{trip.interchange_code}</span>
              <ArrowRight className="h-4 w-4 text-slate-600" />
              <span>{trip.leg2_dest_code}</span>
            </h2>
            <p className="mt-1 text-sm text-slate-800">{risk.headline}</p>
          </div>

          <div className="flex flex-col items-start sm:items-end gap-1.5">
            <StatusBadge
              status={trip.alert_state}
              size="lg"
            />
          </div>
        </div>
      </div>

      <div className="p-5 sm:p-6 space-y-6">
        {/* Top Metrics Grid: P(miss), Time to spare, Transfer Breakdown, Data Freshness */}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {/* 1. P(miss) Gauge */}
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span className="flex items-center gap-1.5 font-medium">
                <Gauge className="h-4 w-4 text-teal-800" />
                Chance of missing train
              </span>
            </div>
            <div className={`mt-2 text-3xl font-extrabold tracking-tight ${pMissColor}`}>
              {pMissPct}%
            </div>
            <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full transition-all duration-500 ${pMissBarColor}`}
                style={{ width: `${Math.max(4, pMissPct)}%` }}
              />
            </div>
            <p className="mt-2 text-[11px] text-slate-600">
              {pMissPct < 20
                ? 'Likely to make connection'
                : pMissPct < 50
                  ? 'Connection margin narrowing'
                  : 'High probability of missing train'}
            </p>
          </div>

          {/* 2. Time to spare Visualization */}
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span className="flex items-center gap-1.5 font-medium">
                <Clock className="h-4 w-4 text-emerald-800" />
                Time to spare
              </span>
              <span className="text-[11px] text-slate-600">min</span>
            </div>

            <div className="mt-2.5 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Low estimate</span>
                <span
                  className={`font-mono font-bold ${
                    risk.slack_p10_min < 0 ? 'text-rose-800' : 'text-emerald-800'
                  }`}
                >
                  {formatMinutes(risk.slack_p10_min, true)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Expected</span>
                <span
                  className={`font-mono font-bold ${
                    risk.slack_expected_min < 0 ? 'text-rose-800' : 'text-teal-800'
                  }`}
                >
                  {formatMinutes(risk.slack_expected_min, true)}
                </span>
              </div>
              <div className="flex items-center justify-between border-t border-slate-200 pt-1.5">
                <span className="text-slate-600">Transfer time</span>
                <span className="font-mono font-semibold text-amber-800">
                  {formatMinutes(risk.tau_min)}
                </span>
              </div>
            </div>
          </div>

          {/* 3. Changing platforms Breakdown */}
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span className="flex items-center gap-1.5 font-medium">
                <Footprints className="h-4 w-4 text-amber-800" />
                Changing platforms
              </span>
              <span className="font-mono text-[11px] text-slate-800">
                PF {risk.transfer.from_platform ?? '?'} → PF {risk.transfer.to_platform ?? '?'}
              </span>
            </div>

            <div className="mt-2.5 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Station Walk</span>
                <span className="font-mono text-slate-800">{risk.transfer.walk_min}m</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Platform Change</span>
                <span className="font-mono text-slate-800">{risk.transfer.coach_min}m</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-600 capitalize">
                  Profile ({trip.transfer_pref})
                </span>
                <span className="font-mono text-slate-800">{risk.transfer.boarding_min}m</span>
              </div>
            </div>
          </div>

          {/* 4. Data Freshness */}
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span className="flex items-center gap-1.5 font-medium">
                {trustStyle.isStale ? (
                  <WifiOff className="h-4 w-4 text-rose-800" />
                ) : (
                  <Radio className="h-4 w-4 text-emerald-800" />
                )}
                Data Freshness
              </span>
              <span
                className={`rounded-md border px-2 py-0.5 text-[10px] font-bold ${trustStyle.badgeClass}`}
              >
                {trustStyle.label}
              </span>
            </div>

            <div className="mt-2.5 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Last Update</span>
                <span className="font-mono text-slate-800">
                  {formatIstTime(risk.evaluated_at)} IST
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Train last reported</span>
                <span
                  className={`font-mono font-semibold ${
                    trustStyle.isStale ? 'text-rose-800' : 'text-slate-800'
                  }`}
                >
                  {risk.leg1.age_min !== null ? `${Math.round(risk.leg1.age_min)}m ago` : '—'}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-600">Updates</span>
                <span className={trustStyle.isStale ? 'text-rose-800 font-semibold' : 'text-emerald-800'}>
                  {trustStyle.isStale ? 'Out of date' : 'Available'}
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Journey Timeline */}
        <div className="rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
              Journey
            </h3>
            <span className="text-xs text-slate-600">
              Time between trains{' '}
              <strong
                className={`font-mono ${
                  remainingTransferMin < risk.tau_min ? 'text-orange-800' : 'text-emerald-800'
                }`}
              >
                {remainingTransferMin}m
              </strong>
            </span>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-5 items-center">
            <div className="rounded-xl border border-slate-200 bg-white p-3">
              <div className="text-[10px] uppercase text-slate-600">Origin</div>
              <div className="font-mono text-base font-bold text-slate-900">{trip.leg1_src_code}</div>
              <div className="text-[11px] text-slate-600">{trip.leg1_start_date}</div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-3">
              <div className="flex items-center gap-1.5 text-[10px] uppercase text-teal-800">
                <TrainFront className="h-3.5 w-3.5" />
                Leg 1 · {trip.leg1_no}
              </div>
              <div className="mt-1 text-xs font-semibold text-slate-900">
                Delay: +{Math.round(risk.leg1.projected_delay_min)}m
              </div>
              <div className="text-[11px] text-slate-600">
                Sched {formatIstTime(trip.sched_arr_1_epoch)} → Exp{' '}
                <span className="text-amber-800 font-mono">
                  {formatIstTime(risk.leg1.expected_time)}
                </span>
              </div>
            </div>

            <div className="rounded-xl border border-teal-500/35 bg-teal-500/10 p-3 text-center">
              <div className="text-[10px] uppercase text-teal-800">Interchange</div>
              <div className="font-mono text-base font-bold text-slate-900">
                {trip.interchange_code}
              </div>
              <div className="text-[11px] text-teal-800">
                PF {risk.transfer.from_platform ?? '?'} → PF {risk.transfer.to_platform ?? '?'} (transfer{' '}
                {Math.round(risk.tau_min)}m)
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-3">
              <div className="flex items-center gap-1.5 text-[10px] uppercase text-amber-800">
                <TrainFront className="h-3.5 w-3.5" />
                Leg 2 · {trip.leg2_no}
              </div>
              <div className="mt-1 text-xs font-semibold text-slate-900">
                Delay: +{Math.round(risk.leg2.projected_delay_min)}m
              </div>
              <div className="text-[11px] text-slate-600">
                Sched {formatIstTime(trip.sched_dep_2_epoch)} → Exp{' '}
                <span className="text-teal-800 font-mono">
                  {formatIstTime(risk.leg2.expected_time)}
                </span>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-3">
              <div className="text-[10px] uppercase text-slate-600">Destination</div>
              <div className="font-mono text-base font-bold text-slate-900">{trip.leg2_dest_code}</div>
              <div className="text-[11px] text-slate-600">
                Sched {formatIstTime(trip.leg2_sched_arr_epoch)} IST
              </div>
            </div>
          </div>
        </div>

        {/* Delay History Chart + Risk Reasons */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-200 bg-white p-4 lg:col-span-3">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-600">
                <Activity className="h-4 w-4 text-teal-800" />
                Train Delay History (min)
              </h3>
            </div>
            <div className="h-52 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={delayChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#d6dfe2" />
                  <XAxis dataKey="timeIst" stroke="#64748b" fontSize={11} />
                  <YAxis stroke="#64748b" fontSize={11} unit="m" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0f172a',
                      borderColor: '#334155',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: '12px' }} />
                  <Line
                    type="monotone"
                    dataKey="leg1Delay"
                    name={`Leg 1 (${trip.leg1_no})`}
                    stroke="#08756c"
                    strokeWidth={2.5}
                    dot={{ r: 3 }}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="leg2Delay"
                    name={`Leg 2 (${trip.leg2_no})`}
                    stroke="#f59e0b"
                    strokeWidth={2.5}
                    dot={{ r: 3 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 lg:col-span-2">
            <h3 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-600">
              <ShieldAlert className="h-4 w-4 text-orange-800" />
              What affects your connection
            </h3>
            {risk.reasons.length === 0 ? (
              <p className="text-xs text-slate-600">
                No delays or platform changes reported.
              </p>
            ) : (
              <ul className="space-y-2.5">
                {risk.reasons.map((r, idx) => (
                  <li
                    key={`${r.code}-${idx}`}
                    className="flex items-start gap-2.5 rounded-lg border border-slate-200 bg-white p-2.5 text-xs text-slate-800"
                  >
                    <AlertTriangle className="h-4 w-4 text-amber-800 shrink-0 mt-0.5" />
                    <span>{r.text}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </Card>
  )
}
