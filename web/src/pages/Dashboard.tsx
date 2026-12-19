import { Link } from 'react-router-dom'
import {
  ArrowRight,
  CalendarDays,
  ChevronDown,
  Footprints,
  Plus,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Scenery } from '../components/Scenery'
import { FallbackServiceCards } from '../components/monitoring/FallbackServiceCards'
import { StatusBadge } from '../components/ui/StatusBadge'
import { useFogMode } from '../context/FogModeContext'
import { formatIstTime } from '../utils/time'
import type { TripRecord } from '../types/trip'

function Trip({ trip }: { trip: TripRecord }) {
  const { stations, deleteTrip } = useFogMode()
  const station = (code: string) => stations.find((s) => s.station_code === code)?.name ?? code
  const city = (code: string) => station(code).replace(/ (Junction|Charbagh NR)$/, '')
  const r = trip.last_risk_payload
  const spare = Math.round(r?.slack_median_min ?? 0)
  const date = new Date(trip.leg1_start_date + 'T12:00:00').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
  const closed = ['CONNECTED', 'CANCELLED', 'STALE'].includes(trip.alert_state)
  const arrival = r?.leg1.expected_time ?? trip.sched_arr_1_epoch
  const departure = r?.leg2.expected_time ?? trip.sched_dep_2_epoch
  const day = (t: number) => Math.floor((t + 19800) / 86400)
  return (
    <article className="ticket">
      <div className="ticketTop">
        <h3>
          {city(trip.leg1_src_code)} <ArrowRight /> {city(trip.leg2_dest_code)}
        </h3>
        <span className="date">
          <CalendarDays />
          {date}
        </span>
        {r ? <StatusBadge status={trip.alert_state} /> : 'Awaiting update'}
        <button
          aria-label="Remove trip"
          title="Remove trip"
          onClick={() => {
            if (window.confirm(`Stop tracking this trip via ${station(trip.interchange_code)}?`))
              void deleteTrip(trip.id)
          }}
        >
          <Trash2 />
        </button>
      </div>
      <div className="journey">
        <section>
          <p>Change at</p>
          <strong>{station(trip.interchange_code)}</strong>
          <p>
            Train {trip.leg1_no} → {trip.leg2_no}
          </p>
        </section>
        <section className="times">
          <div>
            <p>Arrival</p>
            <strong>{formatIstTime(arrival)}</strong>
            <p>Platform {r?.transfer.from_platform ?? '—'}</p>
          </div>
          <div className="walk">
            <Footprints />
            {r ? Math.round(r.tau_min) + ' min' : '—'} transfer
          </div>
          <div>
            <p>Departure</p>
            <strong>
              {formatIstTime(departure)}
              {day(departure) > day(arrival) && <sup> +{day(departure) - day(arrival)}</sup>}
            </strong>
            <p>Platform {r?.transfer.to_platform ?? '—'}</p>
          </div>
        </section>
        <section className={'outlook ' + trip.alert_state}>
          {r && !closed && (trip.alert_state !== 'MISSED' || spare < 0) ? (
            <>
              <p>After transfer</p>
              <strong>
                {Math.abs(spare)} min {spare < 0 ? 'short' : 'to spare'}
              </strong>
              <p>
                {trip.alert_state === 'MISSED'
                  ? 'Check alternative trains'
                  : `${Math.round(r.p_miss * 100)}% chance of missing train`}
              </p>
            </>
          ) : (
            <p>
              {r?.terminal_reason ||
                (r ? 'Check trip details for updates.' : 'Showing scheduled times.')}
            </p>
          )}
        </section>
      </div>
      <div className="ticketBottom">
        <Link to={'/trips/' + trip.id}>
          Trip details <ArrowRight />
        </Link>
        <details>
          <summary>
            Alternative trains <ChevronDown />
          </summary>
          <FallbackServiceCards
            fallbacks={r?.fallbacks}
            interchangeCode={trip.interchange_code}
            destCode={trip.leg2_dest_code}
          />
        </details>
      </div>
    </article>
  )
}

export function Dashboard() {
  const { trips, loading, error, refreshTrips } = useFogMode()
  return (
    <>
      <div className="hero">
        <Scenery />
        <h1>My trips</h1>
        <p>Check your train connections and find later departures.</p>
        <Link to="/trips/new">
          <Plus />
          Add trip
        </Link>
      </div>
      <div className="toolbar">
        <h2>
          Connections <span>{trips.length}</span>
        </h2>
        <small>All times in IST</small>
        <button disabled={loading} onClick={() => void refreshTrips()}>
          <RefreshCw className={loading ? 'animate-spin' : ''} />
          Refresh
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {trips.map((trip) => (
        <Trip key={trip.id} trip={trip} />
      ))}
      {!trips.length && !error && (
        <p role="status">
          {loading ? 'Loading trips…' : 'Add your first trip to track a connection.'}
        </p>
      )}
    </>
  )
}
