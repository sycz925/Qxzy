import type { FC, ForwardRefExoticComponent, RefAttributes } from 'react'

export interface PositionKlineChartHandle {
  shift: (dir?: number, stepBars?: number) => void
  reset: () => void
}

interface PositionKlineChartProps {
  bars?: any[]
  daily?: any[]
  markers?: any[]
  priceLines?: any[]
  atrSeries?: any[]
  buyDate?: string | null
  priceDec?: number
  height?: number
  showAtr?: boolean
  atrPeriod?: number
  atrBandK?: number
  dynamicTpSeries?: any[]
}

declare const PositionKlineChart: ForwardRefExoticComponent<
  PositionKlineChartProps & RefAttributes<PositionKlineChartHandle>
>
export default PositionKlineChart
