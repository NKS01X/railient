import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowRight, ArrowRightLeft, CalendarDays, ChevronRight, Clock3, Footprints,
  MapPin, MinusCircle, TrainFront, Trash2, X,
} from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'
import { formatIstTime } from '../../utils/time'
import type { TripRecord } from '../../types/trip'
import { Dialog } from '../ui/Dialog'
import { StatusBadge } from '../ui/StatusBadge'
import { FallbackServiceCards } from './FallbackServiceCards'

function Outlook({ trip }: { trip: TripRecord }) {
  const risk = trip.last_risk_payload
  if (!risk) return <p className="outlook">Showing scheduled times until the first update.</p>

  const spare = Math.round(risk.slack_median_min)
  const messages: Partial<Record<TripRecord['alert_state'], string>> = {
    STALE: 'Train updates are out of date.',
    CONNECTED: 'Connection completed.',
    CANCELLED: 'Train cancelled. Check alternative trains.',
    MISSED: spare >= 0 ? 'Connection missed. Check alternative trains.' : undefined,
  }
  const message = messages[trip.alert_state]
  if (message) return <p className="outlook">{risk.terminal_reason || message}</p>

  const short = spare < 0
  const Icon = short ? MinusCircle : Clock3
  return (
    <div className="outlook">
      <strong><Icon /> {Math.abs(spare)} min {short ? 'short' : 'to spare'}</strong>
      <span>{trip.alert_state === 'MISSED' ? 'Check alternative trains' : `${Math.round(risk.p_miss * 100)}% chance of missing train`}</span>
    </div>
  )
}

const istDay = (epoch: number) => Math.floor((epoch + 19800) / 86400)

export function ConnectionTicket({ trip }: { trip: TripRecord }) {
  const { stations, deleteTrip } = useFogMode()
  const [dialog, setDialog] = useState<'alternatives' | 'remove' | null>(null)
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState(false)
  const station = (code: string) => stations.find((s) => s.station_code === code)?.name ?? code
  const city = (code: string) => station(code).replace(/ (Junction|Charbagh NR)$/, '')
  const interchange = station(trip.interchange_code)
  const risk = trip.last_risk_payload
  const date = new Date(trip.leg1_start_date + 'T12:00:00').toLocaleDateString('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric',
  })
  const arrival = risk?.leg1.expected_time ?? trip.sched_arr_1_epoch
  const departure = risk?.leg2.expected_time ?? trip.sched_dep_2_epoch
  const daysLater = istDay(departure) - istDay(arrival)

  const settle = useRef<number>()
  useEffect(() => () => window.clearTimeout(settle.current), [])

  // Measure the stationary wrapper, then level the ticket when the reader pauses.
  function tiltTicket({ currentTarget, clientX, clientY, pointerType }: PointerEvent<HTMLDivElement>) {
    if (pointerType !== 'mouse' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const { left, top, width, height } = currentTarget.getBoundingClientRect()
    const axis = (fraction: number) => Math.max(-1, Math.min(1, fraction * 2 - 1))
    currentTarget.style.setProperty('--tilt-x', String(axis((clientX - left) / width)))
    currentTarget.style.setProperty('--tilt-y', String(axis((clientY - top) / height)))
    currentTarget.dataset.tilting = ''
    window.clearTimeout(settle.current)
    settle.current = window.setTimeout(() => delete currentTarget.dataset.tilting, 1100)
  }

  async function remove() {
    setRemoving(true)
    setError(false)
    try {
      await deleteTrip(trip.id)
    } catch {
      setError(true)
      setRemoving(false)
    }
  }

  return (
    <>
      <div
        className="ticket-stage"
        onPointerMove={tiltTicket}
        onPointerLeave={(event) => { delete event.currentTarget.dataset.tilting }}
      >
        <article className={`ticket ${risk ? trip.alert_state : ''}`} aria-label={`Trip via ${interchange}`}>
          <header className="ticket-heading">
            <h3>
              {city(trip.leg1_src_code)} <ArrowRight aria-label="to" /> {city(trip.leg2_dest_code)}
            </h3>
            <div className="ticket-meta">
              <span><MapPin /> via {interchange}</span>
              <time dateTime={trip.leg1_start_date}><CalendarDays /> {date}</time>
            </div>
            {risk ? <StatusBadge status={trip.alert_state} /> : <span className="status">Awaiting update</span>}
          </header>

          <div className="perforation" aria-hidden="true" />
          <div className="times">
            <div>
              <p>Arrival</p>
              <strong>{formatIstTime(arrival)}</strong>
              <span><TrainFront /> {trip.leg1_no} <i /> PF {risk?.transfer.from_platform ?? '—'}</span>
            </div>
            <div className="transfer">
              <div className="track"><Footprints aria-hidden="true" /></div>
              {risk ? `${Math.round(risk.tau_min)} min transfer` : 'Transfer pending'}
            </div>
            <div>
              <p>Departure</p>
              <strong>{formatIstTime(departure)}{daysLater > 0 && <sup>+{daysLater}</sup>}</strong>
              <span><TrainFront /> {trip.leg2_no} <i /> PF {risk?.transfer.to_platform ?? '—'}</span>
            </div>
          </div>

          <Outlook trip={trip} />

          <footer className="ticket-actions">
            <button className="alternatives" aria-haspopup="dialog" onClick={() => setDialog('alternatives')}>
              <ArrowRightLeft /> Alternative trains
            </button>
            <Link to={'/trips/' + trip.id}>Trip details <ChevronRight /></Link>
            <button
              className="remove" aria-label="Remove trip" title="Remove trip" aria-haspopup="dialog"
              onClick={() => { setError(false); setDialog('remove') }}
            >
              <Trash2 />
            </button>
          </footer>
        </article>
      </div>

      {dialog === 'alternatives' && (
        <Dialog label="Alternative trains" className="alternative-dialog" onClose={() => setDialog(null)}>
          <button className="close" aria-label="Close alternative trains" onClick={() => setDialog(null)}><X /></button>
          <FallbackServiceCards
            fallbacks={risk?.fallbacks}
            interchangeCode={trip.interchange_code}
            destCode={trip.leg2_dest_code}
          />
        </Dialog>
      )}
      {dialog === 'remove' && (
        <Dialog label="Remove trip" className="remove-dialog" onClose={() => setDialog(null)}>
          <h2>Stop tracking this trip?</h2>
          <p>This removes the connection via {interchange} on {date} and stops its alerts.</p>
          {error && <p role="alert" className="error-message">Couldn’t remove the trip. Please try again.</p>}
          <div>
            <button className="secondary" onClick={() => setDialog(null)}>Cancel</button>
            <button className="primary" disabled={removing} onClick={() => void remove()}>
              {removing ? 'Removing…' : 'Remove trip'}
            </button>
          </div>
        </Dialog>
      )}
    </>
  )
}
