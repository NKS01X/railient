import { useEffect, useState, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { Bell, Settings, CirclePlay, Tickets } from 'lucide-react'
import { ReplayDrawer } from '../replay/ReplayDrawer'
import { useFogMode } from '../../context/FogModeContext'
import { ThemeButton } from './ThemeButton'
import { Brand } from './Brand'

export function AppLayout({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const { dataMode, apiMode, alerts } = useFogMode()
  const demo = apiMode === 'mock' || dataMode.toLowerCase() === 'replay'
  const { pathname } = useLocation()

  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])

  return (
    <>
      <header className="mast">
        <div className="wrap">
          <Link to="/" aria-label="Railient home"><Brand /></Link>
          <nav aria-label="Main">
            <NavLink to="/" className={pathname.startsWith('/trips/') ? 'current' : ''}>
              <Tickets />
              My trips
            </NavLink>
            <NavLink to="/alerts">
              <Bell />
              Alerts
              {alerts.length > 0 && <span className="alert-count">{alerts.length}</span>}
            </NavLink>
            <NavLink to="/settings">
              <Settings />
              Settings
            </NavLink>
          </nav>
          <div className="mast-actions">
            <ThemeButton />
            {demo && (
              <button className="demo" onClick={() => setOpen(true)} aria-haspopup="dialog">
                <CirclePlay />
                Demo mode
              </button>
            )}
          </div>
        </div>
      </header>
      <main className="wrap">{children}</main>
      <ReplayDrawer open={open} onClose={() => setOpen(false)} />
    </>
  )
}
