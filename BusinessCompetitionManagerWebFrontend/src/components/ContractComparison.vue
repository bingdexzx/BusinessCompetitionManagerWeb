<script setup lang="ts">
defineProps<{
  rows: { label: string; before: string; after: string }[]
  rollback?: boolean
  partial?: boolean
}>()
</script>

<template>
  <section class="comparison">
    <strong v-if="rollback">回滚影响预览{{ partial ? '（仅所辖公司）' : '' }}</strong>
    <p v-if="rollback">按当前账目试算，实际终止时将重新校验。</p>
    <div class="scroll">
      <table v-if="rows.length">
        <thead>
          <tr><th>项目</th><th>当前值</th><th>{{ rollback ? '回滚后' : '拟修改为' }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in rows" :key="i">
            <th scope="row">{{ row.label }}</th><td>{{ row.before }}</td><td>{{ row.after }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else>{{ rollback ? '可见范围内没有字段值变化' : '输入和参与方无变化' }}</p>
    </div>
  </section>
</template>

<style scoped>
.comparison { margin: 12px 0; font-size: var(--font-base); text-align: left; }
.scroll { max-height: 35vh; overflow: auto; }
table { table-layout: fixed; width: 100%; border-collapse: collapse; }
th, td { padding: 8px; text-align: left; overflow-wrap: anywhere; border-bottom: 1px solid var(--el-border-color-light); }
thead th { position: sticky; top: 0; background: var(--el-fill-color-light); }
td:last-child { color: var(--el-color-primary); font-weight: 600; }
</style>
