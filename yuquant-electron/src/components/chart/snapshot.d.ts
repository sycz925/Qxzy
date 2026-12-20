export interface SnapshotItem {
  key: string
  label: string
  value: string
  color?: string
  tone?: string
  [key: string]: unknown
}

export interface SnapshotPrimaryValue {
  text: string
  tone: string
}

export interface SnapshotPrimary {
  close: SnapshotPrimaryValue
  change: SnapshotPrimaryValue
}

export const SNAPSHOT_FONT: string
export const SNAPSHOT_FIELDS: Array<{ key: string; label: string; color: string }>

export function toneForPrice(value: unknown, prevClose: unknown): 'up' | 'down' | 'flat'
export function formatSnapshotVolume(shares: unknown): string
export function formatSnapshotMoney(value: unknown): string
export function formatSnapshotPrice(value: unknown, decimals?: number): string
export function buildSnapshotPrimary(snapshot: unknown, marketType?: string): SnapshotPrimary | null
export function buildSnapshotItems(snapshot: unknown, marketType?: string): SnapshotItem[]
