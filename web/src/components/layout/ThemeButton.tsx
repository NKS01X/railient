import { useState } from 'react'

const root = document.documentElement
const key = 'railient-night'
root.classList.toggle('night', localStorage.getItem(key) === 'true')

export function ThemeButton() {
  const [night, setNight] = useState(root.classList.contains('night'))
  const label = night ? 'Switch to day mode' : 'Switch to night mode'

  function toggle() {
    root.classList.toggle('night', !night)
    setNight(!night)
    localStorage.setItem(key, String(!night))
  }

  return (
    <button
      type="button"
      className="theme-switch"
      role="switch"
      aria-label="Night mode"
      aria-checked={night}
      title={label}
      onClick={toggle}
    >
      <span className="theme-rocker" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <circle cx="12" cy="12" r="5.5" />
          <path d="M12 1.5v2M12 20.5v2M1.5 12h2M20.5 12h2M4.6 4.6 6 6M18 18l1.4 1.4M4.6 19.4 6 18M18 6l1.4-1.4" />
        </svg>
        <svg viewBox="0 0 24 24">
          <path d="M9.4 2.1A10.1 10.1 0 1 0 22 14 10.4 10.4 0 0 1 9.4 2.1Z" />
        </svg>
      </span>
    </button>
  )
}
