import { useEffect, useState } from 'react'
import { apiClient } from '../../services/api'
import type { TrainSearchResult } from '../../types/train'
import { trainOptions } from '../../utils/trainRoutes'

export function useTrainSearch(mock: boolean, from: string, to: string, other: string, value: string) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<TrainSearchResult[]>([])
  const [message, setMessage] = useState('')

  useEffect(() => {
    setMessage('')
    if (mock || query.trim().length < 3) return
    let active = true
    setMessage('Checking trains…')
    const timer = setTimeout(async () => {
      try {
        const response = await apiClient.searchTrains(query.trim())
        if (!active) return
        setResults(previous => [
          ...previous.filter(train => train.train_no === value),
          ...response.results,
        ])
        setMessage('')
      } catch {
        if (active) setMessage('Live search unavailable. Showing corridor trains only.')
      }
    }, 250)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [query, mock, value])

  return {
    options: trainOptions(results, from, to, other),
    onQueryChange: setQuery,
    emptyMessage: message || `No matching trains from ${from} to ${to}.`,
  }
}
