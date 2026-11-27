<template>
  <div class="panel">
    <div class="panel-toolbar">
      <el-button type="primary" :loading="saving" @click="save">保存 JSON</el-button>
      <el-button @click="restoreExample">插入示例</el-button>
      <span class="spacer" />
      <el-tag v-if="!exists" type="warning" size="small">文件不存在，保存后创建</el-tag>
      <span class="muted">{{ file }}</span>
    </div>
    <CodeEditor v-model="content" language="json" />
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import CodeEditor from './CodeEditor.vue'
import { errorMessage, readFile, writeFile } from '@/api'

const props = defineProps({
  workspace: { type: String, required: true },
  file: { type: String, required: true },
})
const content = ref('{}')
const exists = ref(false)
const saving = ref(false)

function example() {
  if (props.file.includes('dashboard')) {
    return JSON.stringify({
      title: '经营看板',
      components: [
        {
          id: 'cash', type: 'number', title: '现金合计',
          bind: { table: 'finance', fieldKey: 'cash', aggregate: 'sum' },
        },
        { id: 'note', type: 'text', title: '说明', text: '在这里写看板说明' },
      ],
      industries: {},
    }, null, 2)
  }
  return JSON.stringify({
    fields: [
      {
        key: 'market_capacity', name: '市场容量', type: 'NUMBER', default: 100,
        condition: { source: 'COMPANY', fieldKey: 'license', op: 'eq', value: true },
      },
    ],
  }, null, 2)
}

async function load() {
  try {
    const { data } = await readFile(props.workspace, props.file)
    exists.value = Boolean(data.exists)
    content.value = data.exists ? data.content : example()
  } catch (error) {
    ElMessage.error(errorMessage(error, '读取失败'))
  }
}

function restoreExample() {
  content.value = example()
}

async function save() {
  let parsed
  try {
    parsed = JSON.parse(content.value || '{}')
  } catch (error) {
    ElMessage.error(`JSON 不合法：${error.message}`)
    return
  }
  saving.value = true
  try {
    await writeFile(props.workspace, props.file, JSON.stringify(parsed, null, 2))
    exists.value = true
    ElMessage.success('已保存')
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存失败'))
  } finally {
    saving.value = false
  }
}

watch(() => props.file, () => { void load() })
onMounted(() => { void load() })
</script>
