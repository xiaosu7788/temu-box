import { ElMessage, ElMessageBox } from 'element-plus'
import { errorMessage } from './api'

const messageOptions = {
  duration: 3500,
  grouping: true,
  offset: 20,
  showClose: true,
} as const

export function notifySuccess(message: string) {
  ElMessage({ ...messageOptions, message, type: 'success' })
}

export function notifyWarning(message: string) {
  ElMessage({ ...messageOptions, message, type: 'warning' })
}

export function notifyError(error: unknown) {
  ElMessage({ ...messageOptions, duration: 5000, message: errorMessage(error), type: 'error' })
}

export async function confirmAction(message: string, title = '确认操作'): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning',
      confirmButtonText: '确认',
      cancelButtonText: '取消',
      closeOnClickModal: false,
      closeOnPressEscape: true,
      distinguishCancelAndClose: true,
      autofocus: false,
    })
    return true
  } catch {
    return false
  }
}

export async function chooseDialogAction(
  message: string,
  title: string,
  confirmText: string,
  cancelText: string,
): Promise<'confirm' | 'cancel' | null> {
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning',
      confirmButtonText: confirmText,
      cancelButtonText: cancelText,
      closeOnClickModal: false,
      closeOnPressEscape: true,
      distinguishCancelAndClose: true,
      autofocus: false,
    })
    return 'confirm'
  } catch (action) {
    return action === 'cancel' ? 'cancel' : null
  }
}

/**
 * 让用户输入一行文字（例如给预设起名）。取消返回 null。
 *
 * 统一收在 feedback.ts 里：项目有脚本检查，禁止业务代码直接 import ElMessageBox。
 */
export async function promptText(
  message: string,
  title = '请输入',
  options: { initialValue?: string; placeholder?: string; validate?: (value: string) => string | true } = {},
): Promise<string | null> {
  try {
    const result = await ElMessageBox.prompt(message, title, {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: options.initialValue || '',
      inputPlaceholder: options.placeholder || '',
      inputValidator: (value: string) => {
        const text = (value || '').trim()
        if (!text) return '内容不能为空'
        return options.validate ? options.validate(text) : true
      },
      closeOnClickModal: false,
      distinguishCancelAndClose: true,
      autofocus: false,
    })
    return String(result.value ?? '').trim()
  } catch {
    return null
  }
}
