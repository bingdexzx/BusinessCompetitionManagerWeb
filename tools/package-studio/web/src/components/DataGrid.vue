<template>
  <div>
    <div class="panel-toolbar">
      <el-button size="small" @click="addRow">添加行</el-button>
      <el-button size="small" @click="addColumn">添加列</el-button>
      <el-button size="small" :disabled="!rows.length" @click="removeLastRow">删除末行</el-button>
      <el-button size="small" :disabled="headers.length <= 1" @click="removeLastColumn">删除末列</el-button>
      <span class="spacer" />
      <span class="muted">{{ rows.length }} 行 × {{ headers.length }} 列</span>
    </div>
    <div class="grid-headers">
      <div v-for="(header, index) in headers" :key="index" class="grid-header">
        <el-input
          :model-value="header"
          size="small"
          @update:model-value="(value) => updateHeader(index, value)"
        />
      </div>
    </div>
    <el-table :data="rows" border size="small" max-height="520">
      <el-table-column
        v-for="(header, index) in headers"
        :key="index"
        :label="header || `列 ${index + 1}`"
        min-width="140"
      >
        <template #default="{ row, $index }">
          <el-input
            :model-value="row[index] ?? ''"
            size="small"
            @update:model-value="(value) => updateCell($index, index, value)"
          />
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'

const props = defineProps({
  headers: { type: Array, default: () => [] },
  rows: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:headers', 'update:rows'])
const headers = ref([...props.headers])
const rows = ref(props.rows.map((row) => [...row]))

watch(
  () => props.headers,
  (value) => { headers.value = [...value] },
  { deep: true },
)
watch(
  () => props.rows,
  (value) => { rows.value = value.map((row) => [...row]) },
  { deep: true },
)

function emitAll() {
  emit('update:headers', [...headers.value])
  emit('update:rows', rows.value.map((row) => [...row]))
}
function updateHeader(index, value) {
  headers.value[index] = value
  emitAll()
}
function updateCell(rowIndex, colIndex, value) {
  rows.value[rowIndex][colIndex] = value
  emitAll()
}
function addRow() {
  rows.value.push(headers.value.map(() => ''))
  emitAll()
}
function removeLastRow() {
  rows.value.pop()
  emitAll()
}
function addColumn() {
  ElMessageBox.prompt('新列名', '添加列', { inputValue: '' })
    .then(({ value }) => {
      if (!value) return
      headers.value.push(value)
      rows.value.forEach((row) => row.push(''))
      emitAll()
    })
    .catch(() => {})
}
function removeLastColumn() {
  if (headers.value.length <= 1) return
  headers.value.pop()
  rows.value.forEach((row) => row.pop())
  emitAll()
}
</script>
