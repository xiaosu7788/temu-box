<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { getHalfHeadcost } from '../api'
import { notifyError } from '../feedback'
import type { HalfHeadcostItem } from '../types'

const query = ref('')
const items = ref<HalfHeadcostItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 10
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const data = await getHalfHeadcost(query.value, page.value, pageSize)
    items.value = data.items
    total.value = data.total
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  void load()
}

onMounted(() => { void load() })
</script>

<template>
  <div class="half-headcost-page">
    <div class="inventory-toolbar half-headcost-toolbar">
      <el-input v-model="query" clearable placeholder="搜索 SKU" :prefix-icon="Search" @keyup.enter="search" @clear="search" />
      <el-button type="primary" :icon="Search" @click="search">查询</el-button>
      <span class="half-headcost-readonly-hint">名单按公司维护</span>
    </div>

    <section class="section-band half-headcost-content">
      <div class="section-heading"><div><h2>名单数据</h2><p>共 {{ total }} 个 SKU</p></div></div>
      <el-table v-loading="loading" :data="items" stripe scrollbar-always-on>
        <el-table-column prop="sku" label="SKU" min-width="180" />
        <el-table-column prop="set_type" label="类型" width="130" />
      </el-table>
      <el-pagination v-if="total > pageSize" v-model:current-page="page" class="pagination" layout="prev, pager, next" :page-size="pageSize" :total="total" @current-change="load" />
    </section>
  </div>
</template>

<style scoped>
.half-headcost-toolbar { margin-bottom: 0; }
.half-headcost-readonly-hint { font-size: 12px; color: var(--el-text-color-secondary); }
.half-headcost-content { padding-top: 8px; }
</style>
