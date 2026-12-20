import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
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
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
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

  function choose(option: SelectOption) {
    onChange(option.value)
    setQuery('')
    onQueryChange?.('')
    setOpen(false)
    trigger.current?.focus()
  }

  return (
    <div
      ref={containerRef}
      className="relative"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
      onKeyDown={(event) => {
        if (!open) return
        if (event.key === 'Escape') {
          setOpen(false)
          trigger.current?.focus()
        }
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault()
          const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('input, [data-option]'))
          const index = items.indexOf(document.activeElement as HTMLElement)
          const next = index + (event.key === 'ArrowDown' ? 1 : -1)
          items[(next + items.length) % items.length]?.focus()
        }
      }}
    >
      <label htmlFor={id} className="mb-1.5 block text-sm font-semibold text-slate-800">{label}</label>
      <button
        id={id}
        ref={trigger}
        aria-expanded={open}
        aria-controls={open ? id + '-results' : undefined}
        aria-describedby={error ? id + '-error' : undefined}
        aria-invalid={!!error}
        type="button"
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className={`flex min-h-11 w-full items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-left text-sm transition-colors ${error ? 'border-rose-500/60 bg-rose-500/10' : 'border-slate-200 hover:border-slate-600'}`}
      >
        <span className={selected ? 'text-slate-900' : 'text-slate-600'}>
          {selected?.label ?? placeholder}
        </span>
        <ChevronDown className="size-4 text-slate-600" />
      </button>

      {error && <p role="alert" id={id + '-error'} className="mt-1 text-xs text-rose-800">{error}</p>}

      {open && (
        <div id={id + '-results'} className="absolute z-40 mt-1.5 w-full rounded-xl border border-slate-200 bg-white shadow-xl">
          <div className="flex items-center gap-2 border-b border-slate-200 px-3 py-2.5">
            <Search className="size-4 text-slate-600" />
            <input
              type="text"
              aria-label={'Search ' + label}
              value={query}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  if (filtered.length === 1) choose(filtered[0])
                }
              }}
              onChange={(event) => {
                setQuery(event.target.value)
                onQueryChange?.(event.target.value)
              }}
              placeholder="Type to filter…"
              className="w-full bg-transparent text-sm placeholder-slate-500"
              autoFocus
            />
          </div>
          <div className="max-h-52 overflow-y-auto overscroll-contain p-1.5">
            {filtered.length === 0 ? (
              <div className="px-3 py-2.5 text-sm text-slate-600">{emptyMessage}</div>
            ) : filtered.map((opt) => (
              <button
                key={opt.value}
                type="button"
                data-option
                onClick={() => choose(opt)}
                className={`flex min-h-11 w-full flex-wrap items-center justify-between gap-x-2 rounded-lg px-3 py-2 text-left text-sm ${
                  opt.value === value ? 'bg-teal-500/10 text-teal-800' : 'text-slate-800 hover:bg-slate-100'
                }`}
              >
                <span className="font-semibold">{opt.label}</span>
                {opt.sublabel && <span className="text-xs text-slate-600">{opt.sublabel}</span>}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
