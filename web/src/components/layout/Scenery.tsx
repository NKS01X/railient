import type { PointerEvent } from 'react'

/** Keep the light effects pinned to the artwork, including when the poster is cropped. */
export function Scenery() {
  function pan(event: PointerEvent<HTMLDivElement>) {
    if (event.pointerType !== 'mouse') return
    const frame = event.currentTarget
    const bounds = frame.getBoundingClientRect()
    frame.style.setProperty('--pan-x', ((event.clientX - bounds.left) / bounds.width - 0.5) * -14 + 'px')
    frame.style.setProperty('--pan-y', ((event.clientY - bounds.top) / bounds.height - 0.5) * -8 + 'px')
  }

  return (
    <div className="scenery" aria-hidden="true" onPointerMove={pan}>
      <div className="landscape">
        <span className="headlamp" />
        <span className="headlamp" />
      </div>
    </div>
  )
}
