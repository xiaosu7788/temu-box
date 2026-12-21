export interface ImageStudioEditHandoff {
  version: 1
  prompt: string
  negative_prompt: string
  model: string
  size: string
  quality: string
  output_format: string
  count: number
  reference: {
    id: string
    url: string
    filename: string
    mime: string
  }
}

const EDIT_HANDOFF_KEY = 'temu-box:image-studio:edit-handoff'

export function storeImageStudioEditHandoff(payload: Omit<ImageStudioEditHandoff, 'version'>) {
  const handoff: ImageStudioEditHandoff = { version: 1, ...payload }
  sessionStorage.setItem(EDIT_HANDOFF_KEY, JSON.stringify(handoff))
}

export function consumeImageStudioEditHandoff(): ImageStudioEditHandoff | null {
  let raw = ''
  try {
    raw = sessionStorage.getItem(EDIT_HANDOFF_KEY) || ''
    sessionStorage.removeItem(EDIT_HANDOFF_KEY)
  } catch {
    return null
  }
  if (!raw) return null
  try {
    const value = JSON.parse(raw) as Partial<ImageStudioEditHandoff>
    const reference = value.reference
    if (
      value.version !== 1
      || typeof value.prompt !== 'string'
      || !value.prompt.trim()
      || !reference
      || typeof reference.id !== 'string'
      || !reference.id
      || typeof reference.url !== 'string'
      || !reference.url.startsWith('/api/image-uploads/')
    ) {
      return null
    }
    const parsedCount = Number(value.count)
    const count = Number.isFinite(parsedCount)
      ? Math.max(1, Math.min(4, Math.trunc(parsedCount)))
      : 1
    return {
      version: 1,
      prompt: value.prompt,
      negative_prompt: typeof value.negative_prompt === 'string' ? value.negative_prompt : '',
      model: typeof value.model === 'string' ? value.model : '',
      size: typeof value.size === 'string' ? value.size : '1:1',
      quality: typeof value.quality === 'string' ? value.quality : 'auto',
      output_format: typeof value.output_format === 'string' ? value.output_format : 'png',
      count,
      reference: {
        id: reference.id,
        url: reference.url,
        filename: typeof reference.filename === 'string' ? reference.filename : '编辑输出',
        mime: typeof reference.mime === 'string' ? reference.mime : '',
      },
    }
  } catch {
    return null
  }
}
