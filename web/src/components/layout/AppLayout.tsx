import React, { useState } from 'react'
import { Sidebar } from './Sidebar'
import { TopNavbar } from './TopNavbar'
import { ReplayDrawer } from '../replay/ReplayDrawer'

export const AppLayout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [replayOpen, setReplayOpen] = useState(false)

  return (
    <div className="min-h-screen text-slate-100">
      <Sidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onOpenReplay={() => setReplayOpen(true)}
      />

      <div className="lg:pl-64 flex min-h-screen flex-col">
        <TopNavbar
          onOpenMenu={() => setSidebarOpen(true)}
          onOpenReplay={() => setReplayOpen(true)}
        />
        <main className="flex-1 px-4 py-6 sm:px-6 lg:px-8 max-w-7xl w-full mx-auto">
          {children}
        </main>
      </div>

      <ReplayDrawer open={replayOpen} onClose={() => setReplayOpen(false)} />
    </div>
  )
}
