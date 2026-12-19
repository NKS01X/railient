import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, Search } from 'lucide-react'

export interface SelectOption {
  value: string
  label: string
  sublabel?: string
}

interface SearchableSelectProps {
  label: string
  emptyMessage?: string
  placeholder?: string
  options: SelectOption[]
  value: string
  onChange: (value: string) => void
  onQueryChange?: (q: string) => void
  error?: string
  disabled?: boolean
}

export const SearchableSelect: React.FC<SearchableSelectProps> = ({
  label,
  emptyMessage = 'No matches found',
  placeholder = 'Search...',
  options,
  value,
  onChange,
  onQueryChange,
  error,
  disabled = false,
}) => {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const containerRef = useRef<HTMLDivElement>(null)

  const selected = useMemo(
    () => options.find((opt) => opt.value === value),
    [options, value]
  )

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return options
    return options.filter(
      (opt) =>
        opt.label.toLowerCase().includes(q) ||
        opt.value.toLowerCase().includes(q) ||
        (opt.sublabel?.toLowerCase().includes(q) ?? false)
    )
  }, [options, query])

  return (
    <div ref={containerRef} className="relative">
      <label className="mb-1.5 block text-xs font-medium text-slate-800">{label}</label>
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left text-sm transition-colors ${
          error
            ? 'border-rose-500/60 bg-rose-950/20 text-slate-900'
            : 'border-slate-200 bg-white text-slate-800 hover:border-slate-600'
        } ${disabled ? 'cursor-not-allowed opacity-60' : ''}`}
      >
        <span className={selected ? 'text-slate-800' : 'text-slate-600'}>
          {selected ? `${selected.label}${selected.sublabel ? ` · ${selected.sublabel}` : ''}` : placeholder}
        </span>
        <ChevronDown className="h-4 w-4 text-slate-600 shrink-0" />
      </button>

      {error && <p className="mt-1 text-xs text-rose-800">{error}</p>}

      {open && (
        <div className="absolute z-40 mt-1.5 w-full rounded-xl border border-slate-200 bg-white shadow-2xl shadow-black/60">
          <div className="flex items-center gap-2 border-b border-slate-200 px-3 py-2">
            <Search className="h-3.5 w-3.5 text-slate-600" />
            <input
              type="text"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                onQueryChange?.(e.target.value)
              }}
              placeholder="Type to filter..."
              className="w-full bg-transparent text-xs text-slate-900 placeholder-slate-500 focus:outline-none"
              autoFocus
            />
          </div>
          <div className="max-h-52 overflow-y-auto p-1">
            {filtered.length === 0 ? (
              <div className="px-3 py-2.5 text-xs text-slate-600">{emptyMessage}</div>
            ) : (
              filtered.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => {
                    onChange(opt.value)
                    setOpen(false)
                    setQuery('')
                    onQueryChange?.('')
                  }}
                  className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs transition-colors ${
                    opt.value === value
                      ? 'bg-teal-500/20 text-teal-800'
                      : 'text-slate-800 hover:bg-slate-100'
                  }`}
                >
                  <span className="font-medium">{opt.label}</span>
                  {opt.sublabel && <span className="text-[11px] text-slate-600">{opt.sublabel}</span>}
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  )
}
