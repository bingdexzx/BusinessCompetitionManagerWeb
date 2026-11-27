<template>
  <div class="studio">
    <header class="studio-header">
      <h1>BCM 比赛包工坊</h1>
      <p>本地图形化制作比赛包 · 独立工具，不写入 BCM 主系统</p>
    </header>

    <div class="workspace-bar">
      <el-input
        v-model="workspace"
        class="path-input"
        placeholder="比赛包目录，例如 D:\bcm-packages\2027-spring"
        clearable
        @keyup.enter="open"
      />
      <el-button type="primary" :loading="loading" @click="open">打开目录</el-button>
      <el-button @click="showCreate">新建</el-button>
      <el-button @click="showImport">导入 zip</el-button>
      <el-tag v-if="summary" type="success" effect="plain">{{ summary.plugins.length }} 个插件</el-tag>
    </div>

    <main class="studio-body">
      <el-empty v-if="!summary" description="选择或新建一个比赛包目录开始">
        <el-button type="primary" @click="showCreate">新建比赛包</el-button>
      </el-empty>
      <el-tabs v-else v-model="activeTab" type="border-card" :key="refreshKey">
        <el-tab-pane label="包信息" name="info">
          <ManifestPanel :workspace="workspace" :summary="summary" @refresh="refresh" />
        </el-tab-pane>
        <el-tab-pane label="插件" name="plugins">
          <PluginsPanel :workspace="workspace" :summary="summary" @refresh="refresh" />
        </el-tab-pane>
        <el-tab-pane label="产业 / 合同表" name="sheets">
          <SheetsPanel :workspace="workspace" :summary="summary" mode="core" @refresh="refresh" />
        </el-tab-pane>
        <el-tab-pane label="基础数据" name="basedata">
          <SheetsPanel :workspace="workspace" :summary="summary" mode="basedata" @refresh="refresh" />
        </el-tab-pane>
        <el-tab-pane label="仪表盘" name="dashboard">
          <JsonPanel :workspace="workspace" :file="summary.manifest.dashboard || 'dashboard.json'" />
        </el-tab-pane>
        <el-tab-pane label="区域字段" name="regions">
          <JsonPanel :workspace="workspace" :file="summary.manifest.regionFields || 'region-fields.json'" />
        </el-tab-pane>
        <el-tab-pane label="校验 / 打包" name="build">
          <ValidatePanel :workspace="workspace" />
        </el-tab-pane>
      </el-tabs>
    </main>

    <el-dialog v-model="createVisible" title="新建比赛包" width="560px">
      <el-form label-width="90px">
        <el-form-item label="目录">
          <el-input v-model="createPath" placeholder="D:\bcm-packages\new-package" />
        </el-form-item>
      </el-form>
      <div class="muted">目录必须不存在或为空；会生成 manifest、示例插件、表格、dashboard、region-fields。</div>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="create">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="importVisible" title="导入比赛包 zip" width="560px">
      <el-form label-width="90px">
        <el-form-item label="目标目录">
          <el-input v-model="importTarget" placeholder="解压到哪个目录" />
        </el-form-item>
        <el-form-item label="zip 文件">
          <input ref="fileInput" type="file" accept=".zip" @change="onFile" />
        </el-form-item>
      </el-form>
      <div class="muted">目标目录必须不存在或为空。</div>
      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button type="primary" :loading="importing" :disabled="!importFile" @click="doImport">
          导入
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import ManifestPanel from './components/ManifestPanel.vue'
import PluginsPanel from './components/PluginsPanel.vue'
import SheetsPanel from './components/SheetsPanel.vue'
import JsonPanel from './components/JsonPanel.vue'
import ValidatePanel from './components/ValidatePanel.vue'
import {
  createWorkspace, errorMessage, importZip, openWorkspace,
} from '@/api'

const workspace = ref(localStorage.getItem('bcm.studio.workspace') || '')
const summary = ref(null)
const activeTab = ref('info')
const loading = ref(false)
const refreshKey = ref(0)

const createVisible = ref(false)
const createPath = ref('')
const creating = ref(false)
const importVisible = ref(false)
const importTarget = ref('')
const importFile = ref(null)
const importing = ref(false)
const fileInput = ref(null)

function setWorkspace(path, data) {
  workspace.value = path
  summary.value = data
  localStorage.setItem('bcm.studio.workspace', path)
  refreshKey.value += 1
}

async function open() {
  if (!workspace.value.trim()) {
    ElMessage.warning('请先填写比赛包目录')
    return
  }
  loading.value = true
  try {
    const { data } = await openWorkspace(workspace.value.trim())
    setWorkspace(data.path, data)
    ElMessage.success('已打开比赛包')
  } catch (error) {
    ElMessage.error(errorMessage(error, '打开失败'))
  } finally {
    loading.value = false
  }
}

async function refresh() {
  try {
    const { data } = await openWorkspace(workspace.value)
    setWorkspace(data.path, data)
  } catch (error) {
    ElMessage.error(errorMessage(error, '刷新失败'))
  }
}

function showCreate() {
  createPath.value = workspace.value ? `${workspace.value}-new` : ''
  createVisible.value = true
}

async function create() {
  if (!createPath.value.trim()) {
    ElMessage.warning('请填写目录')
    return
  }
  creating.value = true
  try {
    const { data } = await createWorkspace(createPath.value.trim())
    createVisible.value = false
    setWorkspace(data.path, data)
    ElMessage.success('比赛包已创建')
  } catch (error) {
    ElMessage.error(errorMessage(error, '创建失败'))
  } finally {
    creating.value = false
  }
}

function showImport() {
  importTarget.value = workspace.value ? `${workspace.value}-imported` : ''
  importFile.value = null
  if (fileInput.value) fileInput.value.value = ''
  importVisible.value = true
}

function onFile(event) {
  importFile.value = event.target.files?.[0] || null
}

async function doImport() {
  if (!importTarget.value.trim() || !importFile.value) {
    ElMessage.warning('请填写目标目录并选择 zip')
    return
  }
  importing.value = true
  try {
    const { data } = await importZip(importTarget.value.trim(), importFile.value)
    importVisible.value = false
    setWorkspace(data.path, data)
    ElMessage.success('zip 已导入')
  } catch (error) {
    ElMessage.error(errorMessage(error, '导入失败'))
  } finally {
    importing.value = false
  }
}

onMounted(() => {
  if (workspace.value) void open()
})
</script>
