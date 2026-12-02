import { computed, ref } from 'vue'
import { getCompanies } from './api'
import type { Company } from './api'

/**
 * 公司视角（数据域）。
 *
 * 普通用户的视角恒等于自己绑定的公司，这里存的值不会生效（后端会忽略请求头）。
 * 管理员可以在顶栏切换，切换后所有接口都会带上 `X-Company-Id`，看到的数据整体
 * 切到目标公司——包括品类、区域、成本参数、库存等。
 *
 * 业务配置不需要「绑定」动作：品类 / 区域 / 成本参数在新建时就归属当前视角的公司。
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

/** 管理员可见的公司列表（普通用户拉不到，保持为空） */
export const companies = ref<Company[]>([])

/** 自己绑定的公司（用于「我的公司」这一项的真实名称） */
export const homeCompanyName = ref('')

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
  companies.value = []
  homeCompanyName.value = ''
  setActiveCompany(null)
}

export function setHomeCompany(name: string): void {
  homeCompanyName.value = name || ''
}

/** 拉一次公司列表（仅管理员会成功；普通用户 403 时静默留空） */
export async function loadCompanies(): Promise<void> {
  try {
    companies.value = await getCompanies()
  } catch {
    companies.value = []
  }
}

/** 当前正在操作的公司名称——切换器与面包屑都用它，保证两处口径一致 */
export const activeCompanyLabel = computed(() => {
  if (activeCompanyId.value) {
    const hit = companies.value.find((item) => item.id === activeCompanyId.value)
    if (hit) return hit.name
  }
  return homeCompanyName.value || '我的公司'
})

/** 是否处于「切到别家公司」的状态（用于加醒目标记） */
export const isSwitched = computed(() => Boolean(activeCompanyId.value))
