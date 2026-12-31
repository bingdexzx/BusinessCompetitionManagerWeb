<template>
  <div ref="pager" class="table-pager">
    <el-pagination
      background
      :layout="isPhone ? 'total, prev, slot, next' : fixedSize ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'"
      :pager-count="5"
      @current-change="changePage"
      @size-change="emit('sizeChange', $event)"
      :total="total"
      :current-page="page"
      :page-size="pageSize"
      :page-sizes="pageSizes"
      @update:current-page="(value: number) => emit('update:page', value)"
      @update:page-size="(value: number) => emit('update:pageSize', value)"
    >
      <span v-if="isPhone">{{ page }} / {{ Math.max(1, Math.ceil(total / pageSize)) }}</span>
    </el-pagination>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

const { isPhone } = useBreakpoint()
const pager = ref<HTMLElement>()
async function changePage(value: number) {
  emit('currentChange', value)
  if (!isPhone.value) return
  await nextTick()
  const list = pager.value?.parentElement?.querySelector('.mc-cards, .el-table, .list-panel')
  if (list && list.getBoundingClientRect().top < 0) list.scrollIntoView({ block: 'start' })
}
withDefaults(
  defineProps<{
    total: number
    page: number
    pageSize: number
    pageSizes?: number[]
    fixedSize?: boolean
  }>(),
  { pageSizes: () => [20, 50, 100] },
)
const emit = defineEmits<{
  (event: 'currentChange', value: number): void
  (event: 'sizeChange', value: number): void
  (event: 'update:page', value: number): void
  (event: 'update:pageSize', value: number): void
}>()
</script>

<style scoped>
.table-pager {
  display: flex;
  justify-content: flex-end;
  padding-top: var(--space-4);
  min-width: 0;
  max-width: 100%;
}
.table-pager :deep(.el-pagination) {
  flex-wrap: wrap;
  row-gap: var(--control-gap);
  max-width: 100%;
}
</style>
