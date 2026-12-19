import React, { useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import { Bell, Settings, TrainFront, PlayCircle, Route } from 'lucide-react'
import { ReplayDrawer } from '../replay/ReplayDrawer'
import { useFogMode } from '../../context/FogModeContext'
import { apiClient } from '../../services/api'

export const AppLayout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [open, setOpen] = useState(false)
  const { dataMode } = useFogMode()
  const demo = apiClient.isMockMode() || dataMode.toLowerCase() === 'replay'
  return (
    <>
      <header className="mast">
        <div className="wrap">
          <Link className="brand" to="/">
            <TrainFront size={33} strokeWidth={2.3} />
            Fog Mode
          </Link>
          <nav>
            <NavLink to="/">
              <Route />
              My trips
            </NavLink>
            <NavLink to="/alerts">
              <Bell />
              Alerts
            </NavLink>
            <NavLink to="/settings">
              <Settings />
              Settings
            </NavLink>
          </nav>
          {demo && (
            <button className="demo" onClick={() => setOpen(true)}>
              <PlayCircle />
              Demo mode
            </button>
          )}
        </div>
      </header>
      <main className="wrap">{children}</main>
      <ReplayDrawer open={open} onClose={() => setOpen(false)} />
    </>
  )
}
