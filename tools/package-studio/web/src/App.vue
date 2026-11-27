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
        placeholder="选择比赛包目录"
        readonly
      />
      <el-button type="primary" :loading="loading" @click="chooseWorkspace">选择目录</el-button>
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
          <el-input v-model="createPath" placeholder="选择一个空目录" readonly />
          <el-button style="margin-left: 8px" @click="browseCreate">选择…</el-button>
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
          <el-input v-model="importTarget" placeholder="选择一个空目录" readonly />
          <el-button style="margin-left: 8px" @click="browseImportTarget">选择…</el-button>
        </el-form-item>
        <el-form-item label="zip 文件">
          <el-input v-model="importZipPathValue" placeholder="选择 .zip 文件" readonly />
          <el-button style="margin-left: 8px" @click="browseZip">选择…</el-button>
        </el-form-item>
      </el-form>
      <div class="muted">目标目录必须不存在或为空。</div>
      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button type="primary" :loading="importing" :disabled="!importZipPathValue" @click="doImport">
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
  chooseDirectory, chooseOpenFile, createWorkspace, errorMessage, importZipPath, openWorkspace,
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
const importZipPathValue = ref('')
const importing = ref(false)

function setWorkspace(path, data) {
  workspace.value = path
  summary.value = data
  localStorage.setItem('bcm.studio.workspace', path)
  refreshKey.value += 1
}

async function open() {
  if (!workspace.value.trim()) {
    ElMessage.warning('请先选择比赛包目录')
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

async function chooseWorkspace() {
  try {
    const { data } = await chooseDirectory(workspace.value)
    if (!data.path) return
    workspace.value = data.path
    await open()
  } catch (error) {
    ElMessage.error(errorMessage(error, '选择目录失败'))
  }
}

async function browseCreate() {
  try {
    const { data } = await chooseDirectory(createPath.value)
    if (data.path) createPath.value = data.path
  } catch (error) {
    ElMessage.error(errorMessage(error, '选择目录失败'))
  }
}

async function browseImportTarget() {
  try {
    const { data } = await chooseDirectory(importTarget.value)
    if (data.path) importTarget.value = data.path
  } catch (error) {
    ElMessage.error(errorMessage(error, '选择目录失败'))
  }
}

async function browseZip() {
  try {
    const { data } = await chooseOpenFile(importZipPathValue.value)
    if (data.path) importZipPathValue.value = data.path
  } catch (error) {
    ElMessage.error(errorMessage(error, '选择文件失败'))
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
  importZipPathValue.value = ''
  importVisible.value = true
}

async function doImport() {
  if (!importTarget.value.trim() || !importZipPathValue.value.trim()) {
    ElMessage.warning('请选择目标目录和 zip 文件')
    return
  }
  importing.value = true
  try {
    const { data } = await importZipPath(
      importTarget.value.trim(), importZipPathValue.value.trim())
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
