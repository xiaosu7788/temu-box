export const REFERENCE_WEBP_QUALITY = 0.9

export async function imageFileToWebp(
  file: File,
  quality = REFERENCE_WEBP_QUALITY,
): Promise<File> {
  let image: ImageBitmap | HTMLImageElement
  if (typeof createImageBitmap === 'function') {
    image = await createImageBitmap(file)
  } else {
    const sourceUrl = URL.createObjectURL(file)
    try {
      const element = new Image()
      element.src = sourceUrl
      await element.decode()
      image = element
    } finally {
      URL.revokeObjectURL(sourceUrl)
    }
  }
  const width = image instanceof HTMLImageElement ? image.naturalWidth : image.width
  const height = image instanceof HTMLImageElement ? image.naturalHeight : image.height
  try {
    if (!width || !height) throw new Error('图片尺寸无效')
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('浏览器无法处理该图片')
    context.drawImage(image, 0, 0, width, height)
    const blob = await new Promise<Blob | null>((resolve) => (
      canvas.toBlob(resolve, 'image/webp', quality)
    ))
    if (!blob || blob.type !== 'image/webp') {
      throw new Error('当前浏览器不支持 WebP 图片处理')
    }
    const stem = (file.name || 'reference').replace(/\.[^.]+$/, '').slice(0, 220) || 'reference'
    return new File([blob], `${stem}.webp`, {
      type: 'image/webp',
      lastModified: Date.now(),
    })
  } finally {
    if ('close' in image) image.close()
  }
}
