import React from 'react'
import type { PublicTripStatus } from '../../types/risk'
import { STATUS_STYLES } from '../../utils/status'

interface StatusBadgeProps {
  status: PublicTripStatus
  size?: 'sm' | 'md' | 'lg'
  pulse?: boolean
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  status,
  size = 'md',
  pulse = false,
}) => {
  const style = STATUS_STYLES[status] ?? STATUS_STYLES.SAFE
  const sizeClass =
    size === 'sm'
      ? 'px-2 py-0.5 text-[11px] gap-1.5'
      : size === 'lg'
        ? 'px-3.5 py-1.5 text-sm gap-2'
        : 'px-2.5 py-1 text-xs gap-1.5'

  return (
    <span
      className={`inline-flex items-center rounded-full border font-semibold tracking-wide ${style.badgeClass} ${sizeClass}`}
    >
      <span className="relative flex h-2 w-2">
        {pulse && (
          <span
            className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-75 ${style.dotClass}`}
          />
        )}
        <span className={`relative inline-flex h-2 w-2 rounded-full ${style.dotClass}`} />
      </span>
      {style.label}
    </span>
  )
}
