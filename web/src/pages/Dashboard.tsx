import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Clock3, LayoutGrid, List, Plus } from 'lucide-react'
import { Scenery } from '../components/layout/Scenery'
import { ConnectionTicket } from '../components/monitoring/ConnectionTicket'
import { RefreshButton } from '../components/ui/RefreshButton'
import { useFogMode } from '../context/FogModeContext'
import '../styles/dashboard.css'

export function Dashboard() {
  const { trips, loading, error, refreshTrips } = useFogMode()
  const [view, setView] = useState<'grid' | 'list'>(() =>
    window.sessionStorage.getItem('railient-view') === 'list' ? 'list' : 'grid'
  )

  function switchView(next: 'grid' | 'list') {
    setView(next)
    window.sessionStorage.setItem('railient-view', next)
  }

  return (
    <>
      <section className="panorama" aria-labelledby="trips-title">
        <Scenery />
        <div className="poster-copy">
          <h1 id="trips-title">My trips</h1>
          <p>Track connections and find backup trains.</p>
          <Link className="primary" to="/trips/new">
            <Plus />
            Add trip
          </Link>
        </div>
      </section>
      <div className="toolbar">
        <h2>Connections <span>{trips.length}</span></h2>
        <small><Clock3 /> All times in IST</small>
        <RefreshButton onRefresh={refreshTrips} />
        <div className="view-switch" role="group" aria-label="Ticket layout">
          <button aria-label="Grid view" title="Grid view" aria-pressed={view === 'grid'} onClick={() => switchView('grid')}>
            <LayoutGrid />
          </button>
          <button aria-label="List view" title="List view" aria-pressed={view === 'list'} onClick={() => switchView('list')}>
            <List />
          </button>
        </div>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      <div className={`connections view-${view}`}>
        {trips.map((trip) => <ConnectionTicket key={trip.id} trip={trip} />)}
      </div>
      {!trips.length && !error && (
        <div className="empty" role="status">
          {loading ? 'Loading trips…' : (
            <>
              <img src="/railient.png" width="112" alt="" />
              <h3>No connections yet</h3>
              <p>Add a trip to see how much time you’ll have to change trains.</p>
              <Link to="/trips/new" className="primary"><Plus /> Add trip</Link>
            </>
          )}
        </div>
      )}
    </>
  )
}
