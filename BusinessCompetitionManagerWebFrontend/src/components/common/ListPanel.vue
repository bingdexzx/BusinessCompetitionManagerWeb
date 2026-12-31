<script setup lang="ts">
import TableSkeleton from './TableSkeleton.vue'

defineProps<{ initialLoading?: boolean }>()
</script>

<template>
  <section class="panel list-panel" :aria-busy="initialLoading">
    <div v-if="$slots.filters" class="filter-bar">
      <slot name="filters" />
    </div>
    <TableSkeleton v-if="initialLoading" />
    <slot v-else />
  </section>
</template>

<style scoped>
.list-panel {
  padding: var(--panel-inset);
  min-width: 0;
}
.filter-bar {
  margin-bottom: var(--space-4);
}
</style>
