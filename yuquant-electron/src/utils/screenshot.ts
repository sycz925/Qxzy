/**
 * 桌面端截图压缩适配 —— 照搬上游 app/server/api/screenshot.py 的压缩逻辑
 *
 * 上游 CalendarReview.jsx / ReviewDetail.jsx：toPng → fetch POST /api/screenshot/compress（返回 JPEG 流）。
 * 桌面端无 HTTP 服务器：改走 JSON-RPC screenshot:compress（python/screenshot.py），返回 base64 后还原 Blob。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface ScreenshotCompressResult {
  success?: boolean
  image_base64?: string
  size_kb?: number
  original_kb?: number
  quality?: number
  filename?: string
}

export async function compressScreenshot(imageData: string, maxSizeKb = 500): Promise<Blob> {
  const res: ScreenshotCompressResult = await electronApi.callPython('screenshot:compress', {
    image_data: imageData,
    max_size_kb: maxSizeKb,
  })
  if (!res || !res.success || !res.image_base64) throw new Error('压缩失败')
  const bin = atob(res.image_base64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i)
  return new Blob([bytes], { type: 'image/jpeg' })
}
