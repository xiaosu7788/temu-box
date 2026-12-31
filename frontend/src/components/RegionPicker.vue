<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Location } from '@element-plus/icons-vue'
import { getRegions } from '../api'
import { notifyError } from '../feedback'
import { regionOptionsLoaded, regionOptionsLoading } from '../regionState'
import type { RegionSummary } from '../types'

const props = withDefaults(defineProps<{ modelValue: string; compact?: boolean; module?: 'orders' | 'activities' }>(), { compact: false })
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const regions = ref<RegionSummary[]>([])
const loading = regionOptionsLoading
const eligibleRegions = computed(() => regions.value.filter((item) => (
  !props.module || !item.enabled_modules || item.enabled_modules.includes(props.module)
)))

function syncSelection() {
  if (!eligibleRegions.value.some((item) => item.code === props.modelValue)) {
    const fallback = eligibleRegions.value.find((item) => item.is_default) || eligibleRegions.value[0]
    if (fallback) emit('update:modelValue', fallback.code)
    else if (props.modelValue) emit('update:modelValue', '')
  }
}

async function load() {
  loading.value = true
  regionOptionsLoaded.value = false
  try {
    regions.value = await getRegions()
    syncSelection()
    regionOptionsLoaded.value = true
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

watch(() => props.modelValue, syncSelection)
watch(() => props.module, () => {
  if (regions.value.length) {
    regionOptionsLoaded.value = true
    loading.value = false
  }
  syncSelection()
}, { flush: 'sync' })
watch(regions, syncSelection)
onMounted(load)
</script>

<template>
  <div class="region-picker" :class="{ 'region-picker--compact': props.compact }">
    <span><el-icon><Location /></el-icon>业务区域</span>
    <el-select :model-value="modelValue" :loading="loading" :disabled="!loading && !eligibleRegions.length" :placeholder="loading ? '加载中…' : (eligibleRegions.length ? '选择区域' : '暂无可用区域')" no-data-text="暂无可用区域" @update:model-value="emit('update:modelValue', $event)">
      <el-option v-for="region in eligibleRegions" :key="region.code" :label="region.name" :value="region.code">
        <span>{{ region.name }}</span><small>{{ region.code }} · {{ region.currency }}</small>
      </el-option>
    </el-select>
  </div>
</template>
