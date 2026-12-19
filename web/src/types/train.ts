export interface TrainStop {
  station_code: string
  seq: number
  arr_min: number | null
  dep_min: number | null
  day_offset: number
  platform_hint?: string
}

export interface CorridorTrain {
  train_no: string
  name: string
  train_type: string
  runs_on: boolean[]
  source?: string
  stops: TrainStop[]
}

export interface TrainSearchResult {
  train_no: string
  name: string
  train_type: string
  src_code?: string
  dst_code?: string
  runs_on?: boolean[]
  stops?: TrainStop[]
}

export interface StationMeta {
  station_code: string
  name: string
  tier: 'A' | 'B' | 'C'
  min_transfer_min: number
  typical_transfer_min: number
  worst_case_transfer_min: number
  same_platform_possible: boolean
  source: string
  notes: string
}
