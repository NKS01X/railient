import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertCircle,
  ArrowRight,
  Bell,
  Briefcase,
  Calendar,
  CheckCircle2,
  Loader2,
  MapPin,
  Train,
  User,
  Users,
} from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { apiClient } from '../../services/api'
import type { TransferPref } from '../../types/risk'
import type { TrainSearchResult } from '../../types/train'
import { Card } from '../ui/Card'
import { SearchableSelect, type SelectOption } from '../ui/SearchableSelect'

export const CreateTripForm: React.FC = () => {
  const navigate = useNavigate()
  const { stations, createTrip, apiMode } = useFogMode()
  const mock = apiMode === 'mock'
  const trainQueryVersion = useRef(0)

  const [trains, setTrains] = useState<TrainSearchResult[]>([])
  const [date, setDate] = useState(() =>
    mock ? '2026-12-19' : new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format()
  )

  const [leg1Src, setLeg1Src] = useState('NDLS')
  const [leg1Dst, setLeg1Dst] = useState('CNB')
  const [leg1Train, setLeg1Train] = useState(mock ? '12004' : '')

  const [leg2Src, setLeg2Src] = useState('CNB')
  const [leg2Dst, setLeg2Dst] = useState('BSB')
  const [leg2Train, setLeg2Train] = useState(mock ? '13238' : '')

  const [transferPref, setTransferPref] = useState<TransferPref>('luggage')
  const [notificationTarget, setNotificationTarget] = useState('passenger@example.com')

  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    if (!mock) return
    let active = true
    apiClient
      .searchTrains('')
      .then((res) => {
        if (active) setTrains(res.results)
      })
      .catch(() => {
        // Ignore initial search error; user can search again
      })
    return () => {
      active = false
    }
  }, [mock])

  const handleTrainQuery = (q: string) => {
    const version = ++trainQueryVersion.current
    if (q.trim().length < 3 && !mock) return
    apiClient.searchTrains(q).then(({ results }) => {
      if (version !== trainQueryVersion.current) return
      setTrains((previous) => {
        const selected = previous.filter((train) =>
          [leg1Train, leg2Train].includes(train.train_no) &&
          !results.some((result) => result.train_no === train.train_no)
        )
        return [...selected, ...results]
      })
    }).catch(() => {
      // Preserve the train selections when search is unavailable.
    })
  }

  const stationOptions: SelectOption[] = useMemo(
    () =>
      stations.map((s) => ({
        value: s.station_code,
        label: `${s.station_code} — ${s.name}`,
        sublabel: `Tier ${s.tier} (${s.typical_transfer_min}m transfer)`,
      })),
    [stations]
  )

  const trainOptions: SelectOption[] = useMemo(
    () =>
      trains.map((t) => ({
        value: t.train_no,
        label: `${t.train_no} — ${t.name}`,
        sublabel: t.train_type,
      })),
    [trains]
  )

  const interchangeStation = useMemo(
    () => stations.find((s) => s.station_code === leg1Dst),
    [stations, leg1Dst]
  )

  const validate = (): boolean => {
    const errs: Record<string, string> = {}
    if (!date) errs.date = 'Journey date is required'
    if (!leg1Src) errs.leg1Src = 'Source station is required'
    if (!leg1Dst) errs.leg1Dst = 'Destination station is required'
    if (!leg1Train) errs.leg1Train = 'Leg 1 train is required'
    if (!leg2Src) errs.leg2Src = 'Source station is required'
    if (!leg2Dst) errs.leg2Dst = 'Destination station is required'
    if (!leg2Train) errs.leg2Train = 'Leg 2 train is required'
    if (mock && !notificationTarget.trim()) errs.notificationTarget = 'Notification target is required'

    if (leg1Src && leg1Dst && leg1Src === leg1Dst) {
      errs.leg1Dst = 'Leg 1 destination cannot equal source'
    }
    if (leg2Src && leg2Dst && leg2Src === leg2Dst) {
      errs.leg2Dst = 'Leg 2 destination cannot equal source'
    }
    if (leg1Dst && leg2Src && leg1Dst !== leg2Src) {
      errs.leg2Src = `Must match Leg 1 destination (${leg1Dst})`
    }
    if (leg1Train && leg2Train && leg1Train === leg2Train) {
      errs.leg2Train = 'Leg 1 and Leg 2 cannot be the same train'
    }

    setFieldErrors(errs)
    return Object.keys(errs).length === 0
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitError(null)
    if (!validate()) return

    setSubmitting(true)
    try {
      const created = await createTrip({
        date,
        leg1: {
          train_no: leg1Train,
          src_code: leg1Src,
          dst_code: leg1Dst,
        },
        leg2: {
          train_no: leg2Train,
          src_code: leg2Src,
          dst_code: leg2Dst,
        },
        transfer_pref: transferPref,
        ...(mock ? { notification_target: notificationTarget.trim() } : {}),
      })
      navigate(`/trips/${created.id}`)
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Failed to create trip')
    } finally {
      setSubmitting(false)
    }
  }

  const prefOptions: { value: TransferPref; label: string; desc: string; icon: React.ElementType }[] = [
    { value: 'solo', label: 'Solo', desc: 'Fastest walking pace', icon: User },
    { value: 'luggage', label: 'Luggage', desc: '7 extra minutes for bags', icon: Briefcase },
    { value: 'family', label: 'Family', desc: '12 extra minutes for step-free access', icon: Users },
  ]

  return (
    <form onSubmit={handleSubmit} className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <div className="space-y-6 lg:col-span-2">
        {submitError && (
          <div className="flex items-start gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-800">
            <AlertCircle className="h-5 w-5 text-rose-800 shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold">Could not create trip</p>
              <p className="text-xs text-rose-800 mt-0.5">{submitError}</p>
            </div>
          </div>
        )}

        <Card className="p-5 sm:p-6">
          <div className="flex items-center gap-2.5 border-b border-slate-200 pb-4">
            <Calendar className="h-5 w-5 text-teal-800" />
            <div>
              <h2 className="text-base font-semibold text-slate-900">1. Travel details</h2>
              <p className="text-xs text-slate-600">First boarding date in IST (Asia/Kolkata)</p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-800">
                Journey Date
              </label>
              <input
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-sm text-slate-900 focus:border-teal-500 focus:outline-none"
              />
              {fieldErrors.date && (
                <p className="mt-1 text-xs text-rose-800">{fieldErrors.date}</p>
              )}
            </div>

            {mock && (
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-800">
                  Send alerts to
                </label>
                <div className="relative">
                  <Bell className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-600" />
                  <input
                    type="text"
                    value={notificationTarget}
                    onChange={(e) => setNotificationTarget(e.target.value)}
                    placeholder="Email or +91 phone"
                    className="w-full rounded-xl border border-slate-200 bg-white pl-9 pr-3.5 py-2.5 text-sm text-slate-900 placeholder-slate-500 focus:border-teal-500 focus:outline-none"
                  />
                </div>
                {fieldErrors.notificationTarget && (
                  <p className="mt-1 text-xs text-rose-800">{fieldErrors.notificationTarget}</p>
                )}
              </div>
            )}
          </div>

          <div className="mt-5">
            <label className="mb-2 block text-xs font-medium text-slate-800">
              Travel arrangements
            </label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {prefOptions.map((opt) => {
                const Icon = opt.icon
                const active = transferPref === opt.value
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setTransferPref(opt.value)}
                    className={`flex items-center gap-3 rounded-xl border p-3 text-left transition-all ${
                      active
                        ? 'border-teal-500/60 bg-teal-500/15 text-slate-900'
                        : 'border-slate-200 bg-white text-slate-600 hover:border-slate-200 hover:text-slate-800'
                    }`}
                  >
                    <Icon className={`h-5 w-5 ${active ? 'text-teal-800' : 'text-slate-600'}`} />
                    <div>
                      <div className="text-sm font-semibold">{opt.label}</div>
                      <div className="text-[11px] text-slate-600">{opt.desc}</div>
                    </div>
                  </button>
                )
              })}
            </div>
          </div>
        </Card>

        <Card className="relative p-5 focus-within:z-10 sm:p-6">
          <div className="flex items-center gap-2.5 border-b border-slate-200 pb-4">
            <Train className="h-5 w-5 text-emerald-800" />
            <div>
              <h2 className="text-base font-semibold text-slate-900">2. First train</h2>
              <p className="text-xs text-slate-600">Select origin, interchange, and first train</p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <SearchableSelect
              label="Source Station"
              placeholder="Select origin"
              options={stationOptions}
              value={leg1Src}
              onChange={setLeg1Src}
              error={fieldErrors.leg1Src}
            />
            <SearchableSelect
              label="Change at"
              placeholder="Select interchange"
              options={stationOptions}
              value={leg1Dst}
              onChange={(val) => {
                setLeg1Dst(val)
                setLeg2Src(val)
              }}
              error={fieldErrors.leg1Dst}
            />
          </div>
          <div className="mt-4">
            <SearchableSelect
              label="First train"
              placeholder="Search by train number or name"
              options={trainOptions}
              value={leg1Train}
              onChange={setLeg1Train}
              onQueryChange={handleTrainQuery}
              error={fieldErrors.leg1Train}
            />
          </div>
        </Card>

        <Card className="relative p-5 focus-within:z-10 sm:p-6">
          <div className="flex items-center gap-2.5 border-b border-slate-200 pb-4">
            <Train className="h-5 w-5 text-amber-800" />
            <div>
              <h2 className="text-base font-semibold text-slate-900">3. Connecting train</h2>
              <p className="text-xs text-slate-600">
                Change trains at ({leg1Dst || '—'})
              </p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <SearchableSelect
              label="Change at"
              placeholder="Select interchange"
              options={stationOptions}
              value={leg2Src}
              onChange={setLeg2Src}
              error={fieldErrors.leg2Src}
            />
            <SearchableSelect
              label="Final Destination"
              placeholder="Select destination"
              options={stationOptions}
              value={leg2Dst}
              onChange={setLeg2Dst}
              error={fieldErrors.leg2Dst}
            />
          </div>
          <div className="mt-4">
            <SearchableSelect
              label="Connecting train"
              placeholder="Search by train number or name"
              options={trainOptions}
              value={leg2Train}
              onChange={setLeg2Train}
              onQueryChange={handleTrainQuery}
              error={fieldErrors.leg2Train}
            />
          </div>
        </Card>
      </div>

      {/* Journey Summary Column */}
      <div className="space-y-6">
        <Card className="sticky top-24 p-5 sm:p-6">
          <h2 className="text-base font-semibold text-slate-900">Journey Summary</h2>
          <p className="text-xs text-slate-600 mt-0.5">Review connection before monitoring</p>

          <div className="mt-5 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-[11px] uppercase tracking-wider text-slate-600">Route</div>
              <div className="mt-1 flex items-center gap-2 font-mono text-base font-bold text-slate-900">
                <span>{leg1Src || '—'}</span>
                <ArrowRight className="h-4 w-4 text-teal-800" />
                <span className="text-teal-800">{leg1Dst || '—'}</span>
                <ArrowRight className="h-4 w-4 text-teal-800" />
                <span>{leg2Dst || '—'}</span>
              </div>
            </div>

            {interchangeStation && (
              <div className="rounded-xl border border-teal-500/30 bg-teal-500/10 p-3.5">
                <div className="flex items-center gap-2 text-xs font-semibold text-teal-800">
                  <MapPin className="h-4 w-4 text-teal-800" />
                  Interchange: {interchangeStation.name} ({interchangeStation.station_code})
                </div>
                <p className="mt-1 text-[11px] text-teal-800/80">
                  Typical transfer{' '}
                  {interchangeStation.typical_transfer_min}m
                </p>
              </div>
            )}

            <div className="space-y-2 text-xs">
              <div className="flex justify-between text-slate-600">
                <span>Date</span>
                <span className="font-medium text-slate-800">{date || '—'}</span>
              </div>
              <div className="flex justify-between text-slate-600">
                <span>First train</span>
                <span className="font-mono font-medium text-slate-800">{leg1Train || '—'}</span>
              </div>
              <div className="flex justify-between text-slate-600">
                <span>Connecting train</span>
                <span className="font-mono font-medium text-slate-800">{leg2Train || '—'}</span>
              </div>
              <div className="flex justify-between text-slate-600">
                <span>Transfer Profile</span>
                <span className="capitalize font-medium text-slate-800">{transferPref}</span>
              </div>
              {mock && (
                <div className="flex justify-between text-slate-600">
                  <span>Alerts To</span>
                  <span className="font-medium text-slate-800 truncate max-w-[160px]">
                    {notificationTarget || '—'}
                  </span>
                </div>
              )}
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-teal-700 px-4 py-3 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-60 transition-colors"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Creating Trip...
                </>
              ) : (
                <>
                  <CheckCircle2 className="h-4 w-4" />
                  Track connection
                </>
              )}
            </button>
          </div>
        </Card>
      </div>
    </form>
  )
}
