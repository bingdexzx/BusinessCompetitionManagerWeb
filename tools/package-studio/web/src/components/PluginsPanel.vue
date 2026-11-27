<template>
  <div class="panel">
    <div class="panel-toolbar">
      <el-button size="small" @click="openCreate('CONTRACT')">新建合同插件</el-button>
      <el-button size="small" @click="openCreate('INDUSTRY')">新建产业插件</el-button>
      <el-button size="small" :disabled="!current" type="primary" :loading="saving" @click="save">
        保存当前文件
      </el-button>
      <el-button size="small" :disabled="!current" @click="remove">删除当前文件</el-button>
      <span class="spacer" />
      <span v-if="dirty" class="muted">有未保存修改</span>
    </div>
    <div class="plugin-layout">
      <div class="plugin-list">
        <button
          v-for="item in files"
          :key="item.file"
          :class="{ active: item.file === current?.file }"
          @click="select(item)"
        >
          {{ item.file.replace('plugins/', '') }}
          <span v-if="item.manifest && item.manifest.sha256 !== item.sha256" class="badge">待构建</span>
        </button>
        <div v-if="!files.length" class="muted" style="padding: 12px">还没有插件</div>
      </div>
      <div>
        <el-alert
          v-if="!current"
          title="选择左侧插件，或新建一个合同/产业插件"
          type="info"
          :closable="false"
        />
        <CodeEditor v-else v-model="content" language="python" />
      </div>
    </div>

    <el-dialog v-model="dialogVisible" :title="dialogKind === 'CONTRACT' ? '新建合同插件' : '新建产业插件'" width="460px">
      <el-form label-width="90px">
        <el-form-item label="key">
          <el-input v-model="newKey" placeholder="例如 purchase / manufacturer" />
        </el-form-item>
        <el-form-item label="名称">
          <el-input v-model="newName" placeholder="采购合同 / 制造业" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="create">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import CodeEditor from './CodeEditor.vue'
import {
  addPlugin, deletePlugin, errorMessage, listPlugins, savePluginFile,
} from '@/api'

const props = defineProps({
  workspace: { type: String, required: true },
  summary: { type: Object, required: true },
})
const emit = defineEmits(['refresh'])
const files = ref([])
const current = ref(null)
const content = ref('')
const original = ref('')
const saving = ref(false)
const dirty = computed(() => content.value !== original.value)
const dialogVisible = ref(false)
const dialogKind = ref('CONTRACT')
const newKey = ref('')
const newName = ref('')
const creating = ref(false)

async function load(preferred = '') {
  const { data } = await listPlugins(props.workspace)
  files.value = data.plugins
  const target = files.value.find((item) => item.file === (preferred || current.value?.file)) || files.value[0]
  if (target) apply(target)
}

function apply(item) {
  current.value = item
  content.value = item.content
  original.value = item.content
}

async function select(item) {
  if (dirty.value) {
    try {
      await ElMessageBox.confirm('当前文件有未保存修改，确定切换？', '提示', {
        type: 'warning', confirmButtonText: '切换', cancelButtonText: '取消',
      })
    } catch {
      return
    }
  }
  apply(item)
}

async function save() {
  if (!current.value) return
  saving.value = true
  try {
    const { data } = await savePluginFile(props.workspace, current.value.file, content.value)
    current.value.sha256 = data.sha256
    original.value = content.value
    ElMessage.success('插件已保存')
    await load(current.value.file)
    emit('refresh')
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存失败'))
  } finally {
    saving.value = false
  }
}

function openCreate(kind) {
  dialogKind.value = kind
  newKey.value = ''
  newName.value = ''
  dialogVisible.value = true
}

async function create() {
  if (!newKey.value.trim()) {
    ElMessage.warning('请填写 key')
    return
  }
  creating.value = true
  try {
    const { data } = await addPlugin({
      path: props.workspace,
      kind: dialogKind.value,
      key: newKey.value.trim(),
      name: newName.value.trim(),
      content: '',
    })
    dialogVisible.value = false
    ElMessage.success('插件已创建')
    await load(data.file)
    emit('refresh')
  } catch (error) {
    ElMessage.error(errorMessage(error, '创建失败'))
  } finally {
    creating.value = false
  }
}

async function remove() {
  if (!current.value) return
  try {
    await ElMessageBox.confirm(`确定删除 ${current.value.file}？`, '删除插件', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await deletePlugin(props.workspace, current.value.file)
    current.value = null
    content.value = ''
    original.value = ''
    await load()
    emit('refresh')
    ElMessage.success('已删除')
  } catch (error) {
    ElMessage.error(errorMessage(error, '删除失败'))
  }
}

watch(() => props.summary, () => { void load() }, { deep: true })
onMounted(() => { void load() })
</script>
