import React from 'react'

interface CardProps {
  children: React.ReactNode
  className?: string
}

export const Card: React.FC<CardProps> = ({ children, className = '' }) => {
  return (
    <div
      className={`rounded-2xl border border-slate-800/80 bg-slate-900/65 backdrop-blur-md shadow-xl shadow-black/25 ${className}`}
    >
      {children}
    </div>
  )
}
