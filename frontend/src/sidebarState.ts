import { ref, watch } from 'vue'

const STORAGE_KEY = 'temubox.sidebar.collapsed'

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

export const sidebarCollapsed = ref(readCollapsed())

watch(sidebarCollapsed, (collapsed) => {
  try {
    localStorage.setItem(STORAGE_KEY, collapsed ? '1' : '0')
  } catch {
    // 本地存储不可用时只保留当前会话状态
  }
})

export function toggleSidebarCollapsed(): void {
  sidebarCollapsed.value = !sidebarCollapsed.value
}
