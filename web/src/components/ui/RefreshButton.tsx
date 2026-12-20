import { useEffect, useState } from 'react'
import { Check, RefreshCw } from 'lucide-react'
import { useFogMode } from '../../context/FogModeContext'

export function RefreshButton({ onRefresh }: { onRefresh: () => Promise<void> }) {
  const { loading, error } = useFogMode()
  const [state, setState] = useState<'idle' | 'busy' | 'done'>('idle')
  const busy = loading || state === 'busy'
  const done = state === 'done' && !error

  useEffect(() => {
    if (state !== 'done') return
    const timer = window.setTimeout(() => setState('idle'), 1600)
    return () => window.clearTimeout(timer)
  }, [state])

  async function refresh() {
    setState('busy')
    await onRefresh()
    setState('done')
  }

  return (
    <button type="button" className="refresh" onClick={refresh} disabled={busy} aria-label="Refresh">
      {done ? <Check /> : <RefreshCw className={busy ? 'animate-spin' : ''} />}
      <span aria-live="polite">{busy ? 'Updating…' : done ? 'Updated' : 'Refresh'}</span>
    </button>
  )
}
