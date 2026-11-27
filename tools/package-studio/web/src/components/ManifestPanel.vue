<template>
  <div class="panel">
    <div class="panel-toolbar">
      <el-button type="primary" :loading="saving" @click="save">保存 manifest</el-button>
      <span class="spacer" />
      <span class="muted">manifest.yaml</span>
    </div>
    <el-form label-width="130px" style="max-width: 760px">
      <el-form-item label="包格式版本">
        <el-input v-model="form.packageVersion" placeholder="1.0" />
      </el-form-item>
      <el-form-item label="比赛名称">
        <el-input v-model="form.competition.name" placeholder="2027 商业模拟创享会" />
      </el-form-item>
      <el-form-item label="封面图 URL">
        <el-input v-model="form.competition.coverImage" />
      </el-form-item>
      <el-form-item label="主席团信息">
        <el-input v-model="form.competition.staffingInfo" />
      </el-form-item>
      <el-form-item label="仪表盘文件">
        <el-input v-model="form.dashboard" placeholder="dashboard.json" />
      </el-form-item>
      <el-form-item label="区域字段文件">
        <el-input v-model="form.regionFields" placeholder="region-fields.json" />
      </el-form-item>
    </el-form>

    <h3 class="section-title">插件清单</h3>
    <el-table :data="summary.plugins" border size="small">
      <el-table-column prop="kind" label="类型" width="100" />
      <el-table-column prop="key" label="key" width="160" />
      <el-table-column prop="name" label="名称" min-width="160" />
      <el-table-column prop="version" label="版本" width="90" />
      <el-table-column prop="file" label="文件" min-width="240" show-overflow-tooltip />
      <el-table-column label="哈希" width="100">
        <template #default="{ row }">
          <el-tag v-if="row.exists && row.sha256 === row.actualSha256" type="success" size="small">一致</el-tag>
          <el-tag v-else-if="row.exists" type="warning" size="small">待更新</el-tag>
          <el-tag v-else type="danger" size="small">缺失</el-tag>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { saveManifest, errorMessage } from '@/api'

const props = defineProps({
  workspace: { type: String, required: true },
  summary: { type: Object, required: true },
})
const emit = defineEmits(['refresh'])
const saving = ref(false)
const form = reactive({
  packageVersion: '1.0',
  competition: { name: '', coverImage: '', staffingInfo: '' },
  dashboard: 'dashboard.json',
  regionFields: 'region-fields.json',
})

function fill() {
  const manifest = props.summary?.manifest || {}
  form.packageVersion = manifest.packageVersion || '1.0'
  form.competition = {
    name: manifest.competition?.name || '',
    coverImage: manifest.competition?.coverImage || '',
    staffingInfo: manifest.competition?.staffingInfo || '',
  }
  form.dashboard = manifest.dashboard || 'dashboard.json'
  form.regionFields = manifest.regionFields || 'region-fields.json'
}
watch(() => props.summary, fill, { immediate: true, deep: true })

async function save() {
  saving.value = true
  try {
    const manifest = {
      ...(props.summary.manifest || {}),
      packageVersion: form.packageVersion.trim() || '1.0',
      competition: {
        ...(props.summary.manifest?.competition || {}),
        name: form.competition.name.trim(),
        coverImage: form.competition.coverImage.trim(),
        staffingInfo: form.competition.staffingInfo.trim(),
      },
      dashboard: form.dashboard.trim() || 'dashboard.json',
      regionFields: form.regionFields.trim() || 'region-fields.json',
    }
    await saveManifest(props.workspace, manifest)
    ElMessage.success('manifest 已保存')
    emit('refresh')
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存失败'))
  } finally {
    saving.value = false
  }
}
</script>
