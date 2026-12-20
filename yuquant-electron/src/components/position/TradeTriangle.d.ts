import type { FC, ReactNode } from 'react'

export const BREAKEVEN_TABLE: Array<Record<string, number>>
export function breakevenWinRate(riskPct: number, rewardPct: number): number | null
export function BreakevenTable(): JSX.Element
export function TradeTriangleTip(props: { children?: ReactNode }): JSX.Element

interface TradeTriangleProps {
  riskPct?: number | null
  rewardPct?: number | null
  ratio?: number | null
  breakeven?: number | null
}

declare const TradeTriangle: FC<TradeTriangleProps>
export default TradeTriangle
