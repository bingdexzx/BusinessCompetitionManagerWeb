<template>
  <div class="panel">
    <div class="panel-toolbar">
      <el-select v-model="currentFile" placeholder="选择表格" style="width: 280px" @change="selectFile">
        <el-option v-for="file in files" :key="file.file" :label="file.file" :value="file.file" />
      </el-select>
      <el-select v-if="sheets.length" v-model="currentSheet" placeholder="工作表" style="width: 180px" @change="selectSheet">
        <el-option v-for="name in sheets" :key="name" :label="name" :value="name" />
      </el-select>
      <el-button type="primary" :loading="saving" :disabled="!currentFile || !currentSheet" @click="save">
        保存表格
      </el-button>
      <span class="spacer" />
      <span class="muted">{{ mode === 'basedata' ? '数据管理 10 类表' : '产业 / 合同表' }}</span>
    </div>

    <div v-if="mode === 'basedata'" class="panel-toolbar">
      <span class="muted">缺失的表可直接创建：</span>
      <el-button
        v-for="key in missingTables"
        :key="key"
        size="small"
        @click="createBasedata(key)"
      >
        + {{ key }}
      </el-button>
      <span v-if="!missingTables.length" class="muted">10 类表都已存在</span>
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" />
    <template v-else-if="currentFile && currentSheet">
      <DataGrid v-model:headers="headers" v-model:rows="rows" />
    </template>
    <el-empty v-else description="没有可编辑的表格" :image-size="80" />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import DataGrid from './DataGrid.vue'
import { errorMessage, listSheets, saveSheet } from '@/api'

const props = defineProps({
  workspace: { type: String, required: true },
  summary: { type: Object, required: true },
  mode: { type: String, default: 'core' },
})
const emit = defineEmits(['refresh'])
const files = ref([])
const basedata = ref([])
const basedataHeaders = ref({})
const currentFile = ref('')
const currentSheet = ref('')
const headers = ref([])
const rows = ref([])
const saving = ref(false)
const loadError = ref('')

const sheets = computed(() => {
  const file = files.value.find((item) => item.file === currentFile.value)
  return file ? Object.keys(file.sheets || {}) : []
})
const missingTables = computed(() => {
  const present = new Set(files.value.map((item) => item.file.split('/').pop()?.replace('.xlsx', '')))
  return basedata.value.filter((key) => !present.has(key))
})

async function load(preferredFile = '') {
  const { data } = await listSheets(props.workspace)
  files.value = data.files
  basedata.value = data.basedata || []
  basedataHeaders.value = data.basedataHeaders || {}
  loadError.value = files.value.find((item) => item.error)?.error || ''
  const fallback = props.mode === 'basedata'
    ? (files.value.find((item) => item.file.includes('/fuels.')) || files.value[0])
    : (files.value.find((item) => item.file.includes('industries.xlsx'))
      || files.value.find((item) => item.file.includes('contracts.xlsx'))
      || files.value[0])
  const target = files.value.find((item) => item.file === preferredFile) || fallback
  if (target) {
    currentFile.value = target.file
    selectFile(target.file)
  } else {
    currentFile.value = ''
    currentSheet.value = ''
    headers.value = []
    rows.value = []
  }
}

function selectFile(file) {
  const item = files.value.find((entry) => entry.file === file)
  if (!item) return
  currentSheet.value = Object.keys(item.sheets || {})[0] || ''
  selectSheet(currentSheet.value)
}
function selectSheet(name) {
  const item = files.value.find((entry) => entry.file === currentFile.value)
  const sheet = item?.sheets?.[name]
  headers.value = sheet ? [...sheet.headers] : []
  rows.value = sheet ? sheet.rows.map((row) => [...row]) : []
}

async function save() {
  if (!currentFile.value || !currentSheet.value) return
  saving.value = true
  try {
    await saveSheet({
      path: props.workspace,
      file: currentFile.value,
      sheet: currentSheet.value,
      headers: headers.value,
      rows: rows.value,
    })
    ElMessage.success('表格已保存')
    await load(currentFile.value)
    emit('refresh')
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存失败'))
  } finally {
    saving.value = false
  }
}

async function createBasedata(key) {
  const file = `sheets/${key}.xlsx`
  try {
    await saveSheet({
      path: props.workspace,
      file,
      sheet: key,
      headers: basedataHeaders.value[key] || ['code', 'name'],
      rows: [],
    })
    await load(file)
    emit('refresh')
    ElMessage.success(`已创建 ${file}`)
  } catch (error) {
    ElMessage.error(errorMessage(error, '创建失败'))
  }
}

watch(() => props.summary, () => { void load(currentFile.value) }, { deep: true })
onMounted(() => { void load() })
</script>
