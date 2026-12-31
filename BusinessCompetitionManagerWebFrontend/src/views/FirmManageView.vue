<script setup lang="ts">
// 商社管理（仅系统超级管理员）：商社主数据维护——账号的「所在商社」归属即从此处维护。
// 删除商社不删账号（后端 User.firm 为 SET_NULL，仅清空归属）。
import { onMounted, reactive, ref } from 'vue'
import TableSkeleton from '@/components/common/TableSkeleton.vue'
import MobileCards from '@/components/common/MobileCards.vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { notify, dialogs } from '@/utils/feedback'
import { Plus, Refresh, Search } from '@element-plus/icons-vue'
import { createFirm, deleteFirm, getFirms, updateFirm } from '@/api'
import type { Firm } from '@/api/types'

const { isPhone } = useBreakpoint()
const mobileColumns = [
  { label: '地区', formatter: (row: Firm) => row.region || '—' },
]
import { useResourceRefresh } from '@/composables/useNotifications'
const firms = ref<Firm[]>([])
const fieldErrors = ref<Record<string, string>>({})
const loading = ref(false)
/** 首屏骨架 → 之后刷新用 v-loading */
const hasLoaded = ref(false);
const keyword = ref('')
async function load(): Promise<void> {
  loading.value = true
  try {
    firms.value = await getFirms(keyword.value.trim() || undefined)
  } catch (err) {
    notify.error(err, '商社加载失败')
  } finally {
    loading.value = false;
  hasLoaded.value = true;
  }
}
// 实时同步：其他超级管理员增删改商社后自动刷新（400ms 去抖合并）
useResourceRefresh(['firms'], load)
// ---------- 新建 / 编辑 ----------
const dialogVisible = ref(false)
const submitting = ref(false)
const editingId = ref<number | null>(null)
const form = reactive({ name: '', region: '' })
function openCreate(): void {
  editingId.value = null
  form.name = ''
  form.region = ''
  dialogVisible.value = true
}
function openEdit(row: Firm): void {
  editingId.value = row.id
  form.name = row.name
  form.region = row.region || ''
  dialogVisible.value = true
}
async function onSubmit(): Promise<void> {
  const name = form.name.trim()
  if (!name) {
    fieldErrors.value.name = '请输入商社名称'
    return
  }
  submitting.value = true
  try {
    const payload = { name, region: form.region.trim() }
    if (editingId.value === null) {
      await createFirm(payload)
      notify.success('商社已创建')
    } else {
      await updateFirm(editingId.value, payload)
      notify.success('商社已更新')
    }
    dialogVisible.value = false
    await load()
  } catch (err) {
    notify.error(err, '保存失败')
  } finally {
    submitting.value = false
  }
}
async function onDelete(row: Firm): Promise<void> {
  try {
    await dialogs.danger(
      `确定删除商社「${row.name}」？该商社下的账号会保留，仅清空商社归属。`,
      '删除商社',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return // 用户取消
  }
  try {
    await deleteFirm(row.id)
    notify.success('商社已删除')
    await load()
  } catch (err) {
    notify.error(err, '删除失败')
  }
}
onMounted(() => void load())
</script>
<template>
  <div class="firm-view page">
    <PageHeader title="商社管理">
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreate">新建商社</el-button>
      </template>
    </PageHeader>
    <el-card shadow="never" class="firm-card anim-fade-in-up">
      <template #header>
        <div class="card-head">
          <div class="card-heading">
            <span class="section-title">商社列表</span>
            <span class="count-tip value-num">共 {{ firms.length }} 家</span>
          </div>
          <div class="filter-bar">
            <el-input
              v-model="keyword"
              placeholder="按名称搜索"
              clearable
              class="search-input"
              @keyup.enter="load"
              @clear="load"
            />
            <el-button :icon="Search" @click="load">查询</el-button>
          </div>
        </div>
      </template>
            <TableSkeleton v-if="loading && !hasLoaded" :rows="6" />
<el-table v-else-if="!isPhone" :data="firms" v-loading="loading && hasLoaded" row-key="id" stripe size="small" border>
        <el-table-column prop="name" label="商社名称" min-width="220" show-overflow-tooltip />
        <el-table-column label="地区" min-width="160">
          <template #default="{ row }">{{ row.region || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" size="small" class="op-danger" @click="onDelete(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无商社，点击「新建商社」创建" :image-size="72" />
        </template>
      </el-table>
      <MobileCards
        v-else
        :data="firms"
        :columns="mobileColumns"
        :loading="loading && hasLoaded"
        :row-key="(row: Firm) => row.id"
        title-key="name"
        empty-text="暂无商社，点击「新建商社」创建"
      >
        <template #actions="{ row }">
          <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" size="small" class="op-danger" @click="onDelete(row)">
            删除
          </el-button>
        </template>
      </MobileCards>
    </el-card>
    <el-dialog
      v-model="dialogVisible" @open="fieldErrors = {}"
      :title="editingId === null ? '新建商社' : '编辑商社'"
      width="var(--dialog-sm)"
    >
      <el-form label-width="96px" @submit.prevent>
        <el-form-item label="名称" :error="fieldErrors.name" required>
          <el-input v-model="form.name" @update:model-value="fieldErrors.name = ''" maxlength="120" placeholder="商社名称（唯一）" />
        </el-form-item>
        <el-form-item label="地区">
          <el-input v-model="form.region" maxlength="120" placeholder="可选，如：华东" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="onSubmit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>
<style scoped>
.firm-card {
  margin-bottom: 16px;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
/* 标题 + 数量：标题用统一 section-title，数量弱化为辅助信息 */
.card-heading {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.card-heading .section-title {
  margin-bottom: 0;
}
.count-tip {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
/* 危险操作视觉降级：平时弱化，悬停才亮起，避免与主操作抢注意力 */
:deep(.op-danger.el-button.is-link) {
  color: var(--color-text-tertiary);
}
:deep(.op-danger.el-button.is-link:hover) {
  color: var(--color-danger);
}
.filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
