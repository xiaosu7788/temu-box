import { ref } from 'vue'

/**
 * 公司视角（数据域）。
 *
 * 普通用户的视角恒等于自己绑定的公司，这里存的值不会生效（后端会忽略请求头）。
 * 管理员可以在顶栏切换，切换后所有接口都会带上 `X-Company-Id`，看到的数据整体
 * 切到目标公司——包括品类、区域、成本参数、库存等。
 */
const STORAGE_KEY = 'temubox.company.view'

function load(): number | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const value = Number(raw)
    return Number.isFinite(value) && value > 0 ? value : null
  } catch {
    return null
  }
}

/** 当前选中的公司 id；null = 用自己绑定的公司（默认视角） */
export const activeCompanyId = ref<number | null>(load())

export function setActiveCompany(companyId: number | null): void {
  activeCompanyId.value = companyId
  try {
    if (companyId && companyId > 0) localStorage.setItem(STORAGE_KEY, String(companyId))
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    /* 本地存储不可用时只在内存里生效 */
  }
}

/** 退出登录时清掉视角，避免下一个账号继承上一个人的公司 */
export function clearActiveCompany(): void {
  setActiveCompany(null)
}
