<script setup lang="ts">
/**
 * 公司管理：维护「公司分组（数据域）」与用户归属。
 *
 * 公司板块集中承载用户、业务计算档案、区域参数和库存启用状态。
 */
import { onMounted, reactive, ref } from 'vue'
import { Delete, Edit, Plus, Refresh } from '@element-plus/icons-vue'
import { createCompany, deleteCompany, getCompanies, updateCompany, updateCompanyBusinessProfile } from '../api'
import type { Company } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const companies = ref<Company[]>([])
const loading = ref(false)
const saving = ref(false)
const createVisible = ref(false)
const editVisible = ref(false)
const editing = ref<Company | null>(null)

const createForm = reactive({ code: '', name: '', note: '' })
const editForm = reactive({ code: '', name: '', status: 'active' as 'active' | 'disabled', note: '' })
const businessProfile = reactive({ profile: 'set_based' as 'set_based' | 'no_set' | 'custom_set', setTypesText: '4,5,6,8,10,12' })
const businessProfileSaving = ref(false)
const businessProfileVisible = ref(false)
const editingBusinessCompany = ref<Company | null>(null)

const DEFAULT_CODE = 'default'

async function load() {
  loading.value = true
  try {
    companies.value = await getCompanies()
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function openCreate() {
  Object.assign(createForm, { code: '', name: '', note: '' })
  createVisible.value = true
}

function openBusinessProfile(company: Company) {
  editingBusinessCompany.value = company
  selectDefaultProfile(company)
  businessProfileVisible.value = true
}

function selectDefaultProfile(company: Company) {
  businessProfile.profile = company.business_profile || 'set_based'
  businessProfile.setTypesText = (company.business_set_types || [4, 5, 6, 8, 10, 12]).join(',')
}

async function saveBusinessProfile(company: Company) {
  const setTypes = businessProfile.profile === 'custom_set'
    ? [...new Set(businessProfile.setTypesText.split(/[，,\s]+/).map(Number).filter((n) => Number.isInteger(n) && n >= 2 && n <= 30))]
    : []
  if (businessProfile.profile === 'custom_set' && !setTypes.length) {
    notifyError(new Error('请输入至少一个 2–30 的套装件数档位'))
    return
  }
  businessProfileSaving.value = true
  try {
    await updateCompanyBusinessProfile(businessProfile.profile, setTypes, company.id)
    notifySuccess(`已更新「${company.name}」业务档案`)
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    businessProfileSaving.value = false
  }
}

async function submitCreate() {
  const code = createForm.code.trim().toLowerCase()
  const name = createForm.name.trim()
  if (!code || !name) {
    notifyError(new Error('公司代号和名称都要填'))
    return
  }
  saving.value = true
  try {
    await createCompany({ code, name, note: createForm.note.trim() })
    createVisible.value = false
    notifySuccess('公司已创建，请切换到该公司并先创建主区域')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

function openEdit(company: Company) {
  editing.value = company
  Object.assign(editForm, { code: company.code, name: company.name, status: company.status, note: company.note })
  editVisible.value = true
}

async function submitEdit() {
  if (!editing.value) return
  const target = editing.value
  if (!editForm.name.trim()) {
    notifyError(new Error('公司名称不能为空'))
    return
  }
  saving.value = true
  try {
    await updateCompany(target.id, {
      name: editForm.name.trim(),
      status: editForm.status,
      note: editForm.note.trim(),
      // 默认公司的代号锁定在服务端，这里不提交，避免无意义地触发一次校验
      ...(target.code === DEFAULT_CODE ? {} : { code: editForm.code.trim().toLowerCase() }),
    })
    editVisible.value = false
    notifySuccess('公司信息已保存')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function setDefault(company: Company) {
  const ok = await confirmAction(
    `把「${company.name}」设为默认公司？之后新注册的账号会自动归到这家公司。`,
    '设置默认公司',
  )
  if (!ok) return
  saving.value = true
  try {
    await updateCompany(company.id, { is_default: true })
    notifySuccess(`默认公司已改为「${company.name}」`)
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

/** 有业务数据的公司不能停用/删除：停用等于让这些数据不可访问，删除会让它们失去归属 */
function dataText(company: Company): string {
  const summary = company.data_summary
  if (!summary) return ''
  const parts: string[] = []
  if (summary.regions) parts.push(`${summary.regions} 个区域`)
  if (summary.inventory_items) parts.push(`${summary.inventory_items} 条库存`)
  if (summary.tasks) parts.push(`${summary.tasks} 个任务`)
  if (summary.activity_jobs) parts.push(`${summary.activity_jobs} 个活动任务`)
  if (summary.half_headcost) parts.push(`${summary.half_headcost} 条头程减半名单`)
  if (summary.weight_headcost) parts.push(`${summary.weight_headcost} 条克重头程名单`)
  return parts.join('、')
}

function statusBlockedReason(company: Company): string {
  if (company.status !== 'active') return ''
  if (company.is_default) return '默认公司不可停用，请先把默认公司改成别家'
  const data = dataText(company)
  if (data) return `该公司下还有 ${data}，停用后这些数据将无法访问`
  return ''
}

function deleteBlockedReason(company: Company): string {
  if (company.is_default) return '默认公司不可删除，请先把默认公司改成别家'
  if (company.user_count > 0) return `该公司下还有 ${company.user_count} 个用户，请先把他们转移到其他公司`
  const data = dataText(company)
  if (data) return `该公司下还有 ${data}，删除后这些数据会失去归属`
  return ''
}

async function toggleStatus(company: Company) {
  const next = company.status === 'active' ? 'disabled' : 'active'
  saving.value = true
  try {
    await updateCompany(company.id, { status: next })
    notifySuccess(next === 'active' ? '公司已启用' : '公司已停用')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function remove(company: Company) {
  const ok = await confirmAction(
    `删除公司「${company.name}」后不可恢复。只有该公司下没有用户、也没有业务数据时才能删除。`,
    '删除公司',
  )
  if (!ok) return
  saving.value = true
  try {
    await deleteCompany(company.id)
    notifySuccess('公司已删除')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="admin-page">
    <section class="section-band">
      <AdminPageHeader>
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
          <el-button type="primary" :icon="Plus" @click="openCreate">新建公司</el-button>
        </template>
      </AdminPageHeader>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="淼龙业务档案已明确"
        description="其他公司的订单与活动处理规则尚待确定，确认前不会套用淼龙档案。"
        style="margin-bottom: 16px"
      />

      <el-table :data="companies" v-loading="loading" stripe scrollbar-always-on>
        <el-table-column prop="name" label="公司名称" min-width="180">
          <template #default="scope">
            <span>{{ scope.row.name }}</span>
            <el-tag v-if="scope.row.is_default" size="small" type="primary" style="margin-left: 8px">默认</el-tag>
            <el-tag v-if="!scope.row.is_anchor" size="small" type="info" style="margin-left: 8px">业务规则待定</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="code" label="代号" width="140">
          <template #default="scope"><code class="company-code">{{ scope.row.code }}</code></template>
        </el-table-column>
        <el-table-column label="主区域" width="140">
          <template #default="scope">
            <el-tag v-if="scope.row.primary_region" size="small" type="success" effect="plain">{{ scope.row.primary_region.name }}</el-tag>
            <el-tag v-else size="small" type="danger" effect="plain">未绑定</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="user_count" label="用户数" width="100" align="right">
          <template #default="scope">{{ scope.row.user_count }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="scope">
            <el-tag :type="scope.row.status === 'active' ? 'success' : 'info'">
              {{ scope.row.status === 'active' ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="note" label="备注" min-width="180">
          <template #default="scope">
            <span :class="{ 'table-muted': !scope.row.note }">{{ scope.row.note || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="320" align="right">
          <template #default="scope">
            <div class="admin-row-actions">
              <el-button v-if="scope.row.is_anchor" link type="primary" :icon="Edit" @click="openBusinessProfile(scope.row)">业务档案</el-button>
              <el-button link type="primary" :icon="Edit" @click="openEdit(scope.row)">编辑</el-button>
              <el-tooltip
                :disabled="scope.row.is_default || (Boolean(scope.row.primary_region) && Boolean(scope.row.business_profile))"
                :content="scope.row.is_default ? '已经是默认公司' : !scope.row.primary_region ? '公司尚未绑定主区域' : '业务处理规则尚未确定，暂不能设为默认公司'"
                placement="top"
              >
                <span>
                  <el-button
                    link
                    type="primary"
                    :disabled="scope.row.is_default || scope.row.status !== 'active' || !scope.row.business_profile || !scope.row.primary_region"
                    @click="setDefault(scope.row)"
                  >设为默认</el-button>
                </span>
              </el-tooltip>
              <el-tooltip
                :disabled="!statusBlockedReason(scope.row)"
                :content="statusBlockedReason(scope.row)"
                placement="top"
              >
                <span>
                  <el-button
                    link
                    type="primary"
                    :disabled="Boolean(statusBlockedReason(scope.row))"
                    @click="toggleStatus(scope.row)"
                  >
                    {{ scope.row.status === 'active' ? '停用' : '启用' }}
                  </el-button>
                </span>
              </el-tooltip>
              <el-tooltip
                :disabled="!deleteBlockedReason(scope.row)"
                :content="deleteBlockedReason(scope.row)"
                placement="top"
              >
                <span>
                  <el-button
                    link
                    type="danger"
                    :icon="Delete"
                    :disabled="Boolean(deleteBlockedReason(scope.row))"
                    @click="remove(scope.row)"
                  >
                    删除
                  </el-button>
                </span>
              </el-tooltip>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <p class="company-hint">
        <strong>默认</strong>：新注册的账号自动归到这家公司；业务规则待定的公司暂不能设为默认。<br />
        <strong>主区域</strong>：每家公司必须先创建并指定一个主区域；区域可分别启用订单计算和批量活动。<br />
        <strong>有业务数据的公司不能停用或删除</strong>：那样会让已有的库存、任务失去归属。
        把数据清空（或迁到别家）后即可操作。<br />
        淼龙的订单与活动业务结构由业务档案决定；其他公司的档案入口保持关闭，相关处理需待规则确定后启用。
        换绑用户请到 <router-link to="/admin/users">用户管理</router-link>。
      </p>
    </section>

    <el-dialog v-model="businessProfileVisible" :title="`业务档案 · ${editingBusinessCompany?.name || ''}`" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="档案类型">
          <el-select v-model="businessProfile.profile" style="width: 100%">
            <el-option label="套装型（完整套装档位）" value="set_based" />
            <el-option label="无套装（仅单品）" value="no_set" />
            <el-option label="自定义套装档位" value="custom_set" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="businessProfile.profile === 'custom_set'" label="套装件数">
          <el-input v-model="businessProfile.setTypesText" placeholder="例如：4, 6, 8" />
          <div class="company-code-hint">输入 2–30 的件数，用逗号分隔。</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="businessProfileVisible = false">取消</el-button>
        <el-button type="primary" :loading="businessProfileSaving" @click="editingBusinessCompany && saveBusinessProfile(editingBusinessCompany)">保存业务档案</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createVisible" title="新建公司" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="公司名称" required>
          <el-input v-model="createForm.name" maxlength="80" placeholder="例如：Acme 贸易" />
        </el-form-item>
        <el-form-item label="公司代号" required>
          <el-input v-model="createForm.code" maxlength="32" placeholder="小写字母/数字/短横线，例如 acme" />
          <div class="company-code-hint">代号唯一且创建后可修改，未来用于按公司分目录存放文件</div>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="createForm.note" type="textarea" :rows="2" maxlength="500" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" title="编辑公司" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="公司名称" required>
          <el-input v-model="editForm.name" maxlength="80" />
        </el-form-item>
        <el-form-item label="公司代号">
          <el-input v-model="editForm.code" maxlength="32" :disabled="editing?.code === DEFAULT_CODE" />
          <div v-if="editing?.code === DEFAULT_CODE" class="company-code-hint">
            这家公司是升级时创建的初始公司，代号用于系统定位历史数据，不可修改；名称与备注可以随便改
          </div>
          <div v-else class="company-code-hint">小写字母/数字/短横线，公司内唯一</div>
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="editForm.status" style="width: 100%">
            <el-option label="启用" value="active" />
            <el-option label="停用" value="disabled" />
          </el-select>
          <div class="company-code-hint">停用后，该公司下用户将无法访问业务数据</div>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="editForm.note" type="textarea" :rows="2" maxlength="500" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.company-code {
  padding: 2px 7px;
  color: var(--tb-color-text-muted, #667085);
  background: var(--tb-color-surface-subtle, #f8fafc);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: var(--tb-radius-xs, 6px);
  font: 12px/1.55 var(--tb-font-mono, ui-monospace, monospace);
}

.company-code-hint {
  margin-top: 4px;
  color: var(--tb-color-text-muted, #667085);
  font-size: 12px;
  line-height: 1.5;
}

.company-hint {
  margin: 12px 0 0;
  color: var(--tb-color-text-muted, #667085);
  font-size: 12px;
}
</style>
