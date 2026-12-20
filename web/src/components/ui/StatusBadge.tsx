import { Check, CircleAlert, Clock3, TriangleAlert, WifiOff, X } from 'lucide-react'
import type { PublicTripStatus } from '../../types/risk'
import { STATUS_STYLES } from '../../utils/status'

const icons = {
  SAFE: Check,
  WATCH: Clock3,
  AT_RISK: TriangleAlert,
  STALE: WifiOff,
  CANCELLED: CircleAlert,
  MISSED: X,
  CONNECTED: Check,
}

interface StatusBadgeProps {
  status: PublicTripStatus
  size?: 'sm' | 'md' | 'lg'
}

export function StatusBadge({ status, size = 'md' }: StatusBadgeProps) {
  const Icon = icons[status] ?? CircleAlert
  return (
    <span className={`status status-${size} ${status}`}>
      <Icon aria-hidden="true" />
      {STATUS_STYLES[status]?.label ?? 'Unknown'}
    </span>
  )
}
