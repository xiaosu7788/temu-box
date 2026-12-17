export const DEFAULT_IMAGE_SIZES: readonly string[] = [
  '1:1',
  '4:3',
  '3:4',
  '3:2',
  '2:3',
  '16:9',
  '9:16',
  '1024x1024',
]

const SIZE_LABELS: Record<string, string> = {
  '1:1': '方形 1:1',
  '4:3': '横向 4:3',
  '3:4': '竖向 3:4',
  '3:2': '横向 3:2',
  '2:3': '竖向 2:3',
  '16:9': '宽屏 16:9',
  '9:16': '竖屏 9:16',
  '1024x1024': '自定义 1024×1024',
}

export function imageSizeLabel(size: string) {
  return SIZE_LABELS[size] || size
}
