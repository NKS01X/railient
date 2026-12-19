import type { PublicTripStatus } from '../../types/risk'
import { STATUS_STYLES } from '../../utils/status'

interface StatusBadgeProps {
  status: PublicTripStatus
  size?: 'sm' | 'md' | 'lg'
}

export function StatusBadge({ status, size = 'md' }: StatusBadgeProps) {
  const style = STATUS_STYLES[status] ?? STATUS_STYLES.SAFE
  const sizeClass = size === 'lg' ? 'text-base' : size === 'sm' ? 'text-xs' : 'text-sm'

  return (
    <span className={`whitespace-nowrap font-semibold ${style.textClass} ${sizeClass}`}>
      {style.label}
    </span>
  )
}
