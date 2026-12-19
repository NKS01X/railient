import React from 'react'
import {
  AlertCircle,
  ArrowRight,
  Clock,
  CloudFog,
  Loader2,
  MapPin,
  PlaySquare,
  RotateCcw,
  Timer,
  WifiOff,
  X,
} from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { replayStatus } from '../../utils/status'
import { formatMinutes } from '../../utils/time'
import { StatusBadge } from '../ui/StatusBadge'

interface ReplayDrawerProps {
  open: boolean
  onClose: () => void
}

export const ReplayDrawer: React.FC<ReplayDrawerProps> = ({ open, onClose }) => {
  const {
    selectedTrip,
    apiMode,
    replayResult,
    dataMode,
    runReplayAction,
    replayLoading,
    replayError,
    replayTimeline,
  } = useFogMode()

  if (!open) return null

  const backendReplay = apiMode === 'live'
  const needsTrip = !backendReplay && !selectedTrip
  const isReplayEnabled = dataMode === 'replay'

  const controls = [
    {
      label: 'Advance +15m Fog',
      desc: 'Simulate 15 min of winter fog delay progression',
      icon: CloudFog,
      color: 'border-sky-500/35 bg-sky-500/10 hover:bg-sky-500/20 text-sky-200',
      onClick: () => runReplayAction({ action: 'advance', steps: 3, scenario: 'demo_story' }),
    },
    {
      label: 'Drop Next 3 Pings',
      desc: 'Simulate NTES telemetry blackout (STALE trust)',
      icon: WifiOff,
      color: 'border-yellow-500/35 bg-yellow-500/10 hover:bg-yellow-500/20 text-yellow-200',
      onClick: () =>
        runReplayAction({ action: 'drop_pings', n: 3, role: 'leg1', scenario: 'demo_story' }),
    },
    {
      label: 'Change to Distant Platform',
      desc: 'Move Leg 2 to Platform 9 (+14m walk buffer)',
      icon: MapPin,
      color: 'border-amber-500/35 bg-amber-500/10 hover:bg-amber-500/20 text-amber-200',
      onClick: () =>
        runReplayAction({
          action: 'change_platform',
          platform: '9',
          role: 'leg2',
          scenario: 'demo_story',
        }),
    },
    {
      label: 'Delay Leg 2 +40m',
      desc: 'Connecting train runs late, extending transfer window',
      icon: Timer,
      color: 'border-emerald-500/35 bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-200',
      onClick: () =>
        runReplayAction({ action: 'delay_leg2', minutes: 40, scenario: 'demo_story' }),
    },
  ]

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-black/65 backdrop-blur-sm" onClick={onClose} />

      <aside className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-[#080e1c] shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">
              <PlaySquare className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white">Replay Simulator</h2>
              <p className="text-[11px] text-slate-400">
                DATA_MODE={dataMode} · Deterministic Demo Controls
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            aria-label="Close replay drawer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {!isReplayEnabled && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-xs text-amber-200">
              Replay controls are disabled when <code>DATA_MODE</code> is not{' '}
              <code>replay</code>.
            </div>
          )}

          {!backendReplay && selectedTrip && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-400">Active Target Trip</span>
                <StatusBadge status={selectedTrip.alert_state} size="sm" />
              </div>
              <div className="mt-1 font-mono text-sm font-bold text-white">
                {selectedTrip.leg1_src_code} → {selectedTrip.interchange_code} →{' '}
                {selectedTrip.leg2_dest_code}
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {selectedTrip.leg1_no} → {selectedTrip.leg2_no}
              </div>
            </div>
          )}

          {backendReplay && replayResult && (
            <section aria-label="Replay risk" className="space-y-2 rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">Scenario risk</h3>
                <StatusBadge status={replayStatus(replayResult)} size="sm" />
              </div>
              <p className="text-xs text-slate-300">{replayResult.headline}</p>
              <dl className="grid grid-cols-2 gap-2 text-xs text-slate-300">
                <div>
                  <dt>Miss probability</dt>
                  <dd className="font-semibold text-white">{Math.round(replayResult.evaluation.p_miss * 100)}%</dd>
                </div>
                <div>
                  <dt>Transfer slack</dt>
                  <dd className="font-semibold text-white">{formatMinutes(replayResult.evaluation.slack_expected_min, true)}</dd>
                </div>
              </dl>
            </section>
          )}

          {replayError && (
            <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
              <span>{replayError}</span>
            </div>
          )}

          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Scenario Actions
              </span>
              {replayLoading && (
                <span className="inline-flex items-center gap-1.5 text-xs text-sky-300">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Evaluating...
                </span>
              )}
            </div>

            {controls.map((ctrl) => {
              const Icon = ctrl.icon
              return (
                <button
                  key={ctrl.label}
                  type="button"
                  disabled={!isReplayEnabled || replayLoading || needsTrip}
                  onClick={() => void ctrl.onClick()}
                  className={`flex w-full items-start gap-3 rounded-xl border p-3.5 text-left transition-all disabled:opacity-50 disabled:cursor-not-allowed ${ctrl.color}`}
                >
                  <Icon className="h-5 w-5 shrink-0 mt-0.5" />
                  <div>
                    <div className="text-sm font-semibold">{ctrl.label}</div>
                    <div className="text-[11px] opacity-80">{ctrl.desc}</div>
                  </div>
                </button>
              )
            })}

            <button
              type="button"
              disabled={!isReplayEnabled || replayLoading || needsTrip}
              onClick={() => void runReplayAction({ action: 'reset', scenario: 'demo_story' })}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2.5 text-xs font-semibold text-slate-300 hover:bg-slate-800 hover:text-white disabled:opacity-50 transition-colors"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset Replay Scenario
            </button>
          </div>

          <div className="border-t border-slate-800 pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-3">
              Replay Event Timeline
            </h3>
            {replayTimeline.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 p-5 text-center text-xs text-slate-500">
                Trigger an action above to record state transitions in real time.
              </div>
            ) : (
              <div className="space-y-2.5">
                {replayTimeline.map((item) => (
                  <div
                    key={item.id}
                    className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      <span className="font-semibold text-slate-200">{item.actionLabel}</span>
                      <span className="flex items-center gap-1 font-mono">
                        <Clock className="h-3 w-3" />
                        {item.timestampIst} IST (t+{item.minute}m)
                      </span>
                    </div>
                    <div className="mt-2 flex items-center gap-2">
                      <StatusBadge status={item.previousState} size="sm" />
                      <ArrowRight className="h-3.5 w-3.5 text-slate-500" />
                      <StatusBadge status={item.newState} size="sm" />
                    </div>
                    <p className="mt-1.5 text-[11px] text-slate-400">{item.headline}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  )
}
