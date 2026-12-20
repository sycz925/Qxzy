import type { FC } from 'react'

export interface Stage2Detail {
  checks?: Record<string, boolean>
  close?: number | null
  [key: string]: unknown
}

interface Stage2CellProps {
  isStage2?: boolean | null
  detail?: Stage2Detail | null
  labelPrefix?: string
}

declare const Stage2Cell: FC<Stage2CellProps>
export default Stage2Cell
