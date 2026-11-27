<template>
  <div class="panel">
    <div class="panel-toolbar">
      <el-button :loading="validating" @click="validate">校验比赛包</el-button>
      <el-button type="primary" :loading="building" @click="build">校验并打包 zip</el-button>
      <span class="spacer" />
      <span v-if="lastOk === true" class="state-ok">校验通过</span>
      <span v-else-if="lastOk === false" class="state-bad">校验未通过</span>
    </div>
    <el-alert
      title="打包会重新计算 manifest 里的 sha256，并在临时目录生成 zip，不会改动 BCM 系统。"
      type="info"
      :closable="false"
      show-icon
    />
    <pre v-if="output" class="output-panel">{{ output }}</pre>
    <el-empty v-else description="点击「校验比赛包」查看结果" :image-size="80" />
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { buildPackage, errorMessage, validateWorkspace } from '@/api'

const props = defineProps({ workspace: { type: String, required: true } })
const validating = ref(false)
const building = ref(false)
const output = ref('')
const lastOk = ref(null)

async function validate() {
  validating.value = true
  try {
    const { data } = await validateWorkspace(props.workspace)
    lastOk.value = data.ok
    output.value = data.output || (data.ok ? '校验通过' : '校验失败')
    if (data.ok) ElMessage.success('校验通过')
    else ElMessage.warning('校验未通过，请看下方输出')
  } catch (error) {
    lastOk.value = false
    output.value = errorMessage(error, '校验失败')
    ElMessage.error('校验失败')
  } finally {
    validating.value = false
  }
}

async function build() {
  building.value = true
  try {
    const response = await buildPackage(props.workspace)
    const blob = new Blob([response.data], { type: 'application/zip' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const disposition = response.headers?.['content-disposition'] || ''
    const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition)
    link.download = match ? decodeURIComponent(match[1]) : 'package.zip'
    link.click()
    URL.revokeObjectURL(url)
    lastOk.value = true
    output.value = '打包成功，zip 已开始下载。'
    ElMessage.success('打包成功')
  } catch (error) {
    lastOk.value = false
    if (error?.response?.data instanceof Blob) {
      try {
        const text = await error.response.data.text()
        const parsed = JSON.parse(text)
        output.value = parsed.detail || text
      } catch {
        output.value = '打包失败'
      }
    } else {
      output.value = errorMessage(error, '打包失败')
    }
    ElMessage.error('打包失败，请先校验')
  } finally {
    building.value = false
  }
}
</script>
