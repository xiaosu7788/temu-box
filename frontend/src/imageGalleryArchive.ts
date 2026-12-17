export const IMAGE_GALLERY_FORMAT = 'xsu-cloud/image-gallery/v1'
export const IMAGE_GALLERY_MAX_JOBS = 50
const MAX_ASSETS = 200
const MAX_MANIFEST_BYTES = 2 * 1024 * 1024
const MAX_IMAGE_BYTES = 20 * 1024 * 1024
const MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
const EOCD_SIGNATURE = 0x06054b50
const CENTRAL_SIGNATURE = 0x02014b50
const LOCAL_SIGNATURE = 0x04034b50

export interface ImageGalleryManifestAsset {
  sourceAssetId: string
  file: string
  mime: 'image/png' | 'image/jpeg' | 'image/webp'
  width: number | null
  height: number | null
  revisedPrompt: string | null
  sortOrder: number
}

export interface ImageGalleryManifestJob {
  sourceJobId: string
  prompt: string
  negativePrompt: string | null
  model: string
  size: string
  quality: 'auto' | 'low' | 'medium' | 'high'
  outputFormat: 'png' | 'jpeg' | 'webp'
  count: number
  createdAt: string
  favoriteCollectionNames: string[]
  assets: ImageGalleryManifestAsset[]
}

export interface ImageGalleryManifest {
  format: typeof IMAGE_GALLERY_FORMAT
  archiveId: string
  exportedAt: string
  jobs: ImageGalleryManifestJob[]
}

export async function readImageGalleryArchive(file: File) {
  if (!file.size || file.size > MAX_ARCHIVE_BYTES) throw new Error('备份 ZIP 为空或超过 512 MB。')
  const entries = await readZipEntries(new Uint8Array(await file.arrayBuffer()))
  const manifestBytes = entries.get('manifest.json')
  if (!manifestBytes || manifestBytes.byteLength > MAX_MANIFEST_BYTES) throw new Error('ZIP 中缺少有效的 manifest.json。')
  let raw: unknown
  try {
    raw = JSON.parse(new TextDecoder().decode(manifestBytes))
  } catch {
    throw new Error('manifest.json 不是有效 JSON。')
  }
  const manifest = validateManifest(raw)
  const images = new Map<string, File>()
  for (const job of manifest.jobs) {
    for (const asset of job.assets) {
      const bytes = entries.get(asset.file)
      if (!bytes || !bytes.byteLength || bytes.byteLength > MAX_IMAGE_BYTES) throw new Error(`图片 ${asset.file} 缺失、为空或超过 20 MB。`)
      images.set(asset.file, new File([bytes.slice().buffer], asset.file.split('/').pop() || 'image.png', { type: asset.mime }))
    }
  }
  return { manifest, images }
}

export async function createImageGalleryZip(files: Array<{ name: string; blob: Blob }>) {
  if (!files.length) throw new Error('压缩包中没有文件。')
  if (files.length > 0xffff) throw new Error('ZIP 文件数量超过上限。')
  const encoder = new TextEncoder()
  const { time, date } = zipTimestamp(new Date())
  const localParts: BlobPart[] = []
  const centralParts: Uint8Array[] = []
  let localOffset = 0

  for (const entry of files) {
    const name = encoder.encode(entry.name)
    const bytes = new Uint8Array(await entry.blob.arrayBuffer())
    if (bytes.byteLength > 0xffffffff) throw new Error('单个文件超过 ZIP 大小限制。')
    const checksum = crc32(bytes)
    const local = new Uint8Array(30 + name.byteLength)
    const localView = new DataView(local.buffer)
    writeUint32(localView, 0, LOCAL_SIGNATURE)
    writeUint16(localView, 4, 20)
    writeUint16(localView, 6, 0x0800)
    writeUint16(localView, 8, 0)
    writeUint16(localView, 10, time)
    writeUint16(localView, 12, date)
    writeUint32(localView, 14, checksum)
    writeUint32(localView, 18, bytes.byteLength)
    writeUint32(localView, 22, bytes.byteLength)
    writeUint16(localView, 26, name.byteLength)
    local.set(name, 30)
    localParts.push(toArrayBuffer(local), toArrayBuffer(bytes))

    const central = new Uint8Array(46 + name.byteLength)
    const centralView = new DataView(central.buffer)
    writeUint32(centralView, 0, CENTRAL_SIGNATURE)
    writeUint16(centralView, 4, 20)
    writeUint16(centralView, 6, 20)
    writeUint16(centralView, 8, 0x0800)
    writeUint16(centralView, 10, 0)
    writeUint16(centralView, 12, time)
    writeUint16(centralView, 14, date)
    writeUint32(centralView, 16, checksum)
    writeUint32(centralView, 20, bytes.byteLength)
    writeUint32(centralView, 24, bytes.byteLength)
    writeUint16(centralView, 28, name.byteLength)
    writeUint32(centralView, 42, localOffset)
    central.set(name, 46)
    centralParts.push(central)
    localOffset += local.byteLength + bytes.byteLength
  }

  const centralOffset = localOffset
  const centralSize = centralParts.reduce((total, part) => total + part.byteLength, 0)
  const end = new Uint8Array(22)
  const endView = new DataView(end.buffer)
  writeUint32(endView, 0, EOCD_SIGNATURE)
  writeUint16(endView, 8, files.length)
  writeUint16(endView, 10, files.length)
  writeUint32(endView, 12, centralSize)
  writeUint32(endView, 16, centralOffset)
  return new Blob([...localParts, ...centralParts.map(toArrayBuffer), toArrayBuffer(end)], { type: 'application/zip' })
}

export function downloadBlob(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = fileName
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 2000)
}

function validateManifest(raw: unknown): ImageGalleryManifest {
  if (!isRecord(raw) || raw.format !== IMAGE_GALLERY_FORMAT) throw new Error('不是受支持的图库备份格式。')
  if (!isValidDate(raw.exportedAt) || !isSafeId(raw.archiveId) || !Array.isArray(raw.jobs) || !raw.jobs.length || raw.jobs.length > IMAGE_GALLERY_MAX_JOBS) throw new Error('备份标识、导出时间或任务数量无效。')
  let assetCount = 0
  const sourceIds = new Set<string>()
  const fileNames = new Set<string>()
  const jobs = raw.jobs.map((item): ImageGalleryManifestJob => {
    if (!isRecord(item) || !isSafeId(item.sourceJobId) || sourceIds.has(item.sourceJobId) || typeof item.prompt !== 'string' || !item.prompt.trim() || item.prompt.length > 8000 || typeof item.model !== 'string' || !item.model.trim() || item.model.length > 200 || typeof item.size !== 'string' || !item.size.trim() || !isValidDate(item.createdAt) || !Number.isInteger(item.count) || Number(item.count) < 1 || Number(item.count) > 4 || !['auto', 'low', 'medium', 'high'].includes(String(item.quality)) || !['png', 'jpeg', 'webp'].includes(String(item.outputFormat)) || !Array.isArray(item.assets) || !item.assets.length) throw new Error('备份任务参数无效。')
    sourceIds.add(item.sourceJobId)
    const sortOrders = new Set<number>()
    const assets = item.assets.map((rawAsset): ImageGalleryManifestAsset => {
      if (!isRecord(rawAsset) || !isSafeId(rawAsset.sourceAssetId) || typeof rawAsset.file !== 'string' || !rawAsset.file.startsWith('images/') || rawAsset.file.includes('..') || rawAsset.file.includes('\\') || rawAsset.file.length > 300 || fileNames.has(rawAsset.file) || !['image/png', 'image/jpeg', 'image/webp'].includes(String(rawAsset.mime)) || !Number.isInteger(rawAsset.sortOrder) || Number(rawAsset.sortOrder) < 0 || Number(rawAsset.sortOrder) >= Number(item.count) || sortOrders.has(Number(rawAsset.sortOrder)) || !validDimension(rawAsset.width) || !validDimension(rawAsset.height)) throw new Error('备份图片路径、类型、尺寸或顺序无效。')
      fileNames.add(rawAsset.file)
      sortOrders.add(Number(rawAsset.sortOrder))
      assetCount += 1
      if (assetCount > MAX_ASSETS) throw new Error(`单个备份最多包含 ${MAX_ASSETS} 张图片。`)
      return {
        sourceAssetId: rawAsset.sourceAssetId,
        file: rawAsset.file,
        mime: rawAsset.mime as ImageGalleryManifestAsset['mime'],
        width: rawAsset.width as number | null,
        height: rawAsset.height as number | null,
        revisedPrompt: typeof rawAsset.revisedPrompt === 'string' ? rawAsset.revisedPrompt.slice(0, 4000) : null,
        sortOrder: Number(rawAsset.sortOrder),
      }
    }).sort((left, right) => left.sortOrder - right.sortOrder)
    return {
      sourceJobId: item.sourceJobId,
      prompt: item.prompt.trim(),
      negativePrompt: typeof item.negativePrompt === 'string' ? item.negativePrompt.slice(0, 8000) : null,
      model: item.model.trim(),
      size: item.size.trim(),
      quality: item.quality as ImageGalleryManifestJob['quality'],
      outputFormat: item.outputFormat as ImageGalleryManifestJob['outputFormat'],
      count: Number(item.count),
      createdAt: new Date(item.createdAt).toISOString(),
      favoriteCollectionNames: Array.isArray(item.favoriteCollectionNames) ? item.favoriteCollectionNames.filter((name): name is string => typeof name === 'string').slice(0, 30) : [],
      assets,
    }
  })
  return { format: IMAGE_GALLERY_FORMAT, archiveId: raw.archiveId, exportedAt: new Date(raw.exportedAt).toISOString(), jobs }
}

async function readZipEntries(bytes: Uint8Array) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  const endOffset = findEnd(view)
  if (endOffset < 0) throw new Error('ZIP 目录损坏或格式不受支持。')
  const count = view.getUint16(endOffset + 10, true)
  const centralOffset = view.getUint32(endOffset + 16, true)
  const centralSize = view.getUint32(endOffset + 12, true)
  if (!count || count > 1000 || centralOffset >= bytes.byteLength || centralOffset + centralSize > endOffset) throw new Error('ZIP 文件数量或目录位置无效。')
  const files = new Map<string, Uint8Array>()
  let offset = centralOffset
  let totalUncompressedBytes = 0
  for (let index = 0; index < count; index += 1) {
    if (offset + 46 > bytes.byteLength || view.getUint32(offset, true) !== CENTRAL_SIGNATURE) throw new Error('ZIP 中央目录条目损坏。')
    const flags = view.getUint16(offset + 8, true)
    const method = view.getUint16(offset + 10, true)
    const expectedChecksum = view.getUint32(offset + 16, true)
    const compressedSize = view.getUint32(offset + 20, true)
    const uncompressedSize = view.getUint32(offset + 24, true)
    const nameLength = view.getUint16(offset + 28, true)
    const extraLength = view.getUint16(offset + 30, true)
    const commentLength = view.getUint16(offset + 32, true)
    const localOffset = view.getUint32(offset + 42, true)
    const nameEnd = offset + 46 + nameLength
    if (nameEnd > bytes.byteLength) throw new Error('ZIP 文件名长度无效。')
    const name = new TextDecoder().decode(bytes.subarray(offset + 46, nameEnd))
    if (!name || name.length > 500 || name.startsWith('/') || name.includes('\\') || name.split('/').includes('..') || name.includes('\0')) throw new Error('ZIP 包含不安全的文件路径。')
    if (!name.endsWith('/')) {
      const maxEntrySize = name === 'manifest.json' ? MAX_MANIFEST_BYTES : MAX_IMAGE_BYTES
      if (uncompressedSize > maxEntrySize) throw new Error(`ZIP 文件 ${name} 超过解压大小限制。`)
      totalUncompressedBytes += uncompressedSize
      if (totalUncompressedBytes > MAX_ARCHIVE_BYTES) throw new Error('ZIP 解压后的内容超过 512 MB。')
      if ((flags & 1) || compressedSize === 0xffffffff || uncompressedSize === 0xffffffff || localOffset + 30 > bytes.byteLength || view.getUint32(localOffset, true) !== LOCAL_SIGNATURE) throw new Error('ZIP 使用了不支持的加密或 ZIP64 格式。')
      const dataStart = localOffset + 30 + view.getUint16(localOffset + 26, true) + view.getUint16(localOffset + 28, true)
      const dataEnd = dataStart + compressedSize
      if (dataEnd > bytes.byteLength) throw new Error(`ZIP 文件 ${name} 数据不完整。`)
      const compressed = bytes.subarray(dataStart, dataEnd)
      let content: Uint8Array
      if (method === 0) content = Uint8Array.from(compressed)
      else if (method === 8 && typeof DecompressionStream !== 'undefined') {
        const stream = new Blob([compressed.slice().buffer]).stream().pipeThrough(new DecompressionStream('deflate-raw' as CompressionFormat))
        content = new Uint8Array(await new Response(stream).arrayBuffer())
      } else throw new Error(`ZIP 文件 ${name} 使用了不支持的压缩方式。`)
      if (content.byteLength !== uncompressedSize) throw new Error(`ZIP 文件 ${name} 解压后大小不一致。`)
      if (crc32(content) !== expectedChecksum) throw new Error(`ZIP 文件 ${name} 校验失败。`)
      files.set(name, content)
    }
    offset = nameEnd + extraLength + commentLength
  }
  return files
}

function findEnd(view: DataView) {
  const min = Math.max(0, view.byteLength - 65557)
  for (let offset = view.byteLength - 22; offset >= min; offset -= 1) if (view.getUint32(offset, true) === EOCD_SIGNATURE) return offset
  return -1
}

function isRecord(value: unknown): value is Record<string, any> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isSafeId(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length >= 1 && value.trim().length <= 120 && /^[A-Za-z0-9_-]+$/.test(value.trim())
}

function isValidDate(value: unknown) {
  return typeof value === 'string' && Number.isFinite(new Date(value).getTime())
}

function validDimension(value: unknown) {
  return value === null || value === undefined || Number.isInteger(value) && Number(value) >= 1 && Number(value) <= 20000
}

function crc32(bytes: Uint8Array) {
  let crc = 0xffffffff
  for (const byte of bytes) {
    crc ^= byte
    for (let bit = 0; bit < 8; bit += 1) crc = (crc & 1) ? (0xedb88320 ^ (crc >>> 1)) : (crc >>> 1)
  }
  return (crc ^ 0xffffffff) >>> 0
}

function writeUint16(view: DataView, offset: number, value: number) { view.setUint16(offset, value, true) }
function writeUint32(view: DataView, offset: number, value: number) { view.setUint32(offset, value, true) }

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const buffer = new ArrayBuffer(bytes.byteLength)
  new Uint8Array(buffer).set(bytes)
  return buffer
}

function zipTimestamp(date: Date) {
  const year = Math.max(1980, date.getFullYear())
  return {
    time: ((date.getHours() & 0x1f) << 11) | ((date.getMinutes() & 0x3f) << 5) | (Math.floor(date.getSeconds() / 2) & 0x1f),
    date: (((year - 1980) & 0x7f) << 9) | (((date.getMonth() + 1) & 0x0f) << 5) | (date.getDate() & 0x1f),
  }
}
