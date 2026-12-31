<template>
  <div class="page data-modeling">
    <PageHeader
      title="数据建模"
    >
      <template #actions>
        <el-button :icon="Download" :loading="exportingConfig" @click="handleExportConfig">
          导出配置
        </el-button>
        <el-button :icon="Upload" @click="openConfigImport">导入配置</el-button>
        <el-button :icon="Download" :loading="exportingData" @click="handleExportData">
          导出数据
        </el-button>
        <el-button :icon="Upload" @click="openDataImport">导入数据</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreateType">新建类型</el-button>
      </template>
    </PageHeader>

    <div class="schema-toolbar">
      <div class="metric-grid schema-stats anim-fade-in-up">
        <div class="metric-card">
          <div class="metric-label">数据类型</div>
          <div class="metric-value">{{ types.length }}<span class="metric-unit">个</span></div>
        </div>
        <div class="metric-card">
          <div class="metric-label">字段</div>
          <div class="metric-value">{{ totalFields }}<span class="metric-unit">个</span></div>
        </div>
        <div class="metric-card">
          <div class="metric-label">关系</div>
          <div class="metric-value">{{ allRelations.length }}<span class="metric-unit">条</span></div>
        </div>
        <div class="metric-card">
          <div class="metric-label">记录</div>
          <div class="metric-value">{{ totalRecords }}<span class="metric-unit">条</span></div>
        </div>
      </div>
      <div class="view-switch">
        <button
          type="button"
          :class="{ active: viewMode === 'design' }"
          @click="switchView('design')"
        >
          字段设计
        </button>
        <button
          type="button"
          :class="{ active: viewMode === 'graph' }"
          @click="switchView('graph')"
        >
          关系图
        </button>
      </div>
    </div>

    <el-card v-show="viewMode === 'graph'" shadow="never" class="dm-card graph-card">
      <template #header>
        <div class="card-head">
          <div class="card-heading">
            <span class="section-title">数据类型关系图</span>
            <span class="graph-hint">拖动节点、滚轮缩放；点击类型回到字段设计</span>
          </div>
          <el-button size="small" @click="relayoutGraph">重新布局</el-button>
        </div>
      </template>
      <div v-if="!types.length" class="graph-empty">
        <el-empty :image-size="72" description="还没有数据类型，先新建类型" />
      </div>
      <div
        v-show="types.length"
        ref="graphRef"
        class="schema-graph"
        role="img"
        :aria-label="`数据类型关系图，共 ${types.length} 个类型，展示类型之间的引用关系`"
      />
    </el-card>

    <div v-show="viewMode === 'design'" class="modeling-layout">
      <el-card shadow="never" class="dm-card type-list-card">
        <template #header>
          <div class="card-head">
            <div class="card-heading">
              <span class="section-title">数据类型</span>
              <span class="count-tip value-num">共 {{ filteredTypes.length }} 个</span>
            </div>
          </div>
        </template>
        <div v-if="types.length" class="type-search">
          <el-input
            v-model="typeKeyword"
            size="small"
            clearable
            placeholder="搜索类型名称或键"
          />
        </div>
        <div v-if="loadingTypes" v-loading="true" class="type-loading" />
        <div v-else-if="!types.length" class="type-empty">
          <el-empty :image-size="72" description="还没有数据类型" />
        </div>
        <div v-else-if="!filteredTypes.length" class="type-empty">
          <el-empty :image-size="72" description="没有匹配的数据类型" />
        </div>
        <div v-else class="type-list">
          <button
            v-for="item in filteredTypes"
            :key="item.id"
            class="type-item"
            :class="{ active: item.id === selectedTypeId }"
            type="button"
            @click="selectType(item.id)"
          >
            <span class="type-avatar">{{ item.name.slice(0, 1) }}</span>
            <span class="type-item-main">
              <span class="type-item-name">{{ item.name }}</span>
              <span class="type-item-key">{{ item.key }}</span>
            </span>
            <span class="type-item-meta">
              <el-tag v-if="!item.isActive" size="small" type="warning">停用</el-tag>
              <span>{{ item.recordCount }} 条</span>
            </span>
          </button>
        </div>
      </el-card>

      <div v-if="detail" class="type-detail">
        <el-card shadow="never" class="dm-card type-header-card">
          <div class="type-head">
            <div class="type-head-main">
              <div class="type-title-row">
                <h2>{{ detail.name }}</h2>
                <code>{{ detail.key }}</code>
                <el-tag v-if="!detail.isActive" size="small" type="warning">已停用</el-tag>
              </div>
              <p class="type-desc">{{ detail.description || '暂无说明' }}</p>
              <div class="type-meta">
                <span>字段 {{ detail.fieldCount }}</span>
                <span>记录 {{ detail.recordCount }}</span>
                <span>结构版本 v{{ detail.schemaVersion }}</span>
                <span v-if="detail.tableName">物理表 {{ detail.tableName }}</span>
              </div>
            </div>
            <div class="type-actions">
              <el-button size="small" @click="goData">查看数据</el-button>
              <el-button size="small" @click="openEditType">编辑类型</el-button>
              <el-button size="small" type="primary" :loading="publishing" @click="handlePublish">
                校验并发布
              </el-button>
              <el-button size="small" type="danger" plain @click="handleDeleteType">删除</el-button>
            </div>
          </div>
        </el-card>

        <el-card shadow="never" class="dm-card">
          <el-tabs v-model="activeTab">
            <el-tab-pane :label="`字段（${detail.fields?.length ?? 0}）`" name="fields">
              <div class="tab-toolbar">
                <span class="toolbar-hint">字段定义直接决定通用数据页的表格列和录入表单</span>
                <el-button size="small" type="primary" :icon="Plus" @click="openCreateField">
                  添加字段
                </el-button>
              </div>
              <div v-if="!detail.fields?.length" class="field-empty">
                <el-empty :image-size="72" description="还没有字段" />
              </div>
              <div v-else class="field-grid">
                <div
                  v-for="row in detail.fields"
                  :key="row.id"
                  class="field-card"
                  :class="{ inactive: !row.isActive }"
                >
                  <div class="field-card-head">
                    <span class="field-type-badge" :class="`ft-${row.fieldType}`">
                      {{ fieldTypeGlyph(row.fieldType) }}
                    </span>
                    <div class="field-card-title">
                      <div class="field-card-name">{{ row.name }}</div>
                      <code>{{ row.key }}</code>
                    </div>
                    <div class="field-card-actions">
                      <el-button link type="primary" size="small" @click="openEditField(row)">编辑</el-button>
                      <el-button link type="danger" size="small" @click="handleDeleteField(row)">删除</el-button>
                    </div>
                  </div>
                  <div class="field-card-meta">
                    <el-tag size="small" effect="plain">{{ row.fieldTypeLabel }}</el-tag>
                    <span v-if="row.columnName" class="meta-unit">列 {{ row.columnName }}</span>
                    <span v-if="row.unit" class="meta-unit">{{ row.unit }}</span>
                    <el-tag v-if="row.required" size="small" type="danger" effect="light">必填</el-tag>
                    <el-tag v-if="row.unique" size="small" type="warning" effect="light">唯一</el-tag>
                    <el-tag v-if="!row.isActive" size="small" type="info">停用</el-tag>
                  </div>
                  <div v-if="row.options?.length" class="field-card-options">
                    <span v-for="option in row.options.slice(0, 6)" :key="option" class="option-chip">
                      {{ option }}
                    </span>
                    <span v-if="row.options.length > 6" class="muted">+{{ row.options.length - 6 }}</span>
                  </div>
                  <div v-if="row.description" class="field-card-desc">{{ row.description }}</div>
                </div>
                <button type="button" class="field-card add-card" @click="openCreateField">
                  ＋ 添加字段
                </button>
              </div>
            </el-tab-pane>

            <el-tab-pane :label="`关系（${detail.relations?.length ?? 0}）`" name="relations">
              <div class="tab-toolbar">
                <span class="toolbar-hint">关系用于产品—零件、零件—原料、技术前置等对象间关联</span>
                <el-button size="small" type="primary" :icon="Plus" @click="openCreateRelation">
                  添加关系
                </el-button>
              </div>
              <div v-if="!detail.relations?.length" class="field-empty">
                <el-empty :image-size="72" description="还没有关系" />
              </div>
              <div v-else class="relation-grid">
                <div v-for="row in detail.relations" :key="row.id" class="relation-card">
                  <div class="relation-card-head">
                    <div>
                      <div class="relation-name">{{ row.name }}</div>
                      <code>{{ row.key }}</code>
                    </div>
                    <div class="relation-actions">
                      <el-button link type="primary" size="small" @click="openEditRelation(row)">编辑</el-button>
                      <el-button link type="danger" size="small" @click="handleDeleteRelation(row)">删除</el-button>
                    </div>
                  </div>
                  <div class="relation-route">
                    <span class="type-pill">{{ row.fromTypeName }}</span>
                    <span class="relation-arrow">→</span>
                    <span class="type-pill target">{{ row.toTypeName }}</span>
                  </div>
                  <div class="relation-meta">
                    <el-tag size="small" effect="plain">{{ row.cardinalityLabel }}</el-tag>
                    <span v-for="attr in row.attrsSchema" :key="attr.key" class="attr-chip">
                      {{ attr.name }}<template v-if="attr.unit">（{{ attr.unit }}）</template>
                    </span>
                  </div>
                  <div v-if="row.description" class="relation-desc">{{ row.description }}</div>
                </div>
                <button type="button" class="relation-card add-card" @click="openCreateRelation">
                  ＋ 添加关系
                </button>
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-card>
      </div>

      <el-card v-else shadow="never" class="dm-card empty-detail">
        <el-empty description="从左侧选择一个数据类型，编辑字段和关系" />
      </el-card>
    </div>

    <!-- 类型 -->
    <el-dialog
      v-model="typeDialogVisible"
      :title="typeForm.id ? '编辑类型' : '新建类型'"
      width="var(--dialog-md)"
      append-to-body
    >
      <el-form label-width="96px" @submit.prevent>
        <el-form-item label="名称" required>
          <el-input v-model="typeForm.name" placeholder="例如：仓库类型" />
        </el-form-item>
        <el-form-item label="类型键">
          <el-input
            v-model="typeForm.key"
            :disabled="!!typeForm.id"
            placeholder="留空自动生成，英文小写"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="typeForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item v-if="typeForm.id" label="启用">
          <el-switch v-model="typeForm.isActive" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="typeDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSaveType">保存</el-button>
      </template>
    </el-dialog>

    <!-- 字段 -->
    <el-dialog
      v-model="fieldDialogVisible"
      :title="fieldForm.id ? '编辑字段' : '添加字段'"
      width="var(--dialog-lg)"
      append-to-body
      destroy-on-close
    >
      <el-form label-width="96px" @submit.prevent>
        <el-form-item label="字段名" required>
          <el-input v-model="fieldForm.name" placeholder="例如：等级" />
        </el-form-item>
        <el-form-item label="字段键">
          <el-input
            v-model="fieldForm.key"
            :disabled="!!fieldForm.id"
            placeholder="留空自动生成；数据录入的键"
          />
        </el-form-item>
        <el-form-item label="类型" required>
          <el-select v-model="fieldForm.fieldType" style="width: 100%">
            <el-option
              v-for="item in fieldTypeOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="fieldForm.fieldType === 'ENUM'" label="枚举选项">
          <el-select
            v-model="fieldForm.options"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车添加"
            style="width: 100%"
          >
            <el-option v-for="item in fieldForm.options" :key="item" :label="item" :value="item" />
          </el-select>
        </el-form-item>
        <el-form-item label="单位">
          <el-input v-model="fieldForm.unit" placeholder="kg、元、人、L/100km…" />
        </el-form-item>
        <div class="form-grid">
          <el-form-item label="必填">
            <el-switch v-model="fieldForm.required" />
          </el-form-item>
          <el-form-item label="唯一">
            <el-switch v-model="fieldForm.unique" />
          </el-form-item>
        </div>
        <el-form-item label="默认值">
          <el-input v-model="fieldForm.defaultText" placeholder="留空不设；LIST/JSON 需填合法 JSON" />
        </el-form-item>
        <el-form-item label="排序">
          <el-input-number v-model="fieldForm.sortOrder" :min="0" :step="1" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="fieldForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item v-if="fieldForm.id" label="启用">
          <el-switch v-model="fieldForm.isActive" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="fieldDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSaveField">保存</el-button>
      </template>
    </el-dialog>

    <!-- 关系 -->
    <el-dialog
      v-model="relationDialogVisible"
      :title="relationForm.id ? '编辑关系' : '添加关系'"
      width="var(--dialog-lg)"
      append-to-body
      destroy-on-close
    >
      <el-form label-width="96px" @submit.prevent>
        <el-form-item label="关系名" required>
          <el-input v-model="relationForm.name" placeholder="例如：产品—零件配比" />
        </el-form-item>
        <el-form-item label="关系键">
          <el-input
            v-model="relationForm.key"
            :disabled="!!relationForm.id"
            placeholder="留空自动生成"
          />
        </el-form-item>
        <div class="form-grid">
          <el-form-item label="来源类型" required>
            <el-select v-model="relationForm.fromTypeKey" :disabled="!!relationForm.id" style="width: 100%">
              <el-option
                v-for="item in types"
                :key="item.key"
                :label="`${item.name}（${item.key}）`"
                :value="item.key"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="目标类型" required>
            <el-select v-model="relationForm.toTypeKey" :disabled="!!relationForm.id" style="width: 100%">
              <el-option
                v-for="item in types"
                :key="item.key"
                :label="`${item.name}（${item.key}）`"
                :value="item.key"
              />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="基数">
          <el-select v-model="relationForm.cardinality" style="width: 100%">
            <el-option
              v-for="item in cardinalityOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="关系属性">
          <div class="attrs-editor">
            <div class="attrs-editor-head">
              <span>属性键</span>
              <span>显示名</span>
              <span>类型</span>
              <span>单位</span>
              <span>必填</span>
              <span />
            </div>
            <div v-for="(attr, index) in relationForm.attrs" :key="index" class="attrs-editor-row">
              <el-input v-model="attr.key" placeholder="quantity" />
              <el-input v-model="attr.name" placeholder="数量" />
              <el-select v-model="attr.fieldType">
                <el-option
                  v-for="item in relationAttrTypeOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
              <el-input v-model="attr.unit" placeholder="个 / kg" />
              <el-switch v-model="attr.required" />
              <el-button link type="danger" @click="relationForm.attrs.splice(index, 1)">删除</el-button>
            </div>
            <el-button size="small" @click="addRelationAttr">添加关系属性</el-button>
          </div>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="relationForm.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="relationDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSaveRelation">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="configImportDialogVisible"
      title="导入数据建模配置"
      width="var(--dialog-md)"
      append-to-body
      destroy-on-close
    >
      <div class="import-tip">
        合并导入：按类型键、字段键和关系键匹配，缺失项新建、已有项更新；文件之外的类型、字段、关系和现有记录不受影响。若已有数据与文件变更冲突，将取消整次导入。导出文件不包含记录数据。
      </div>
      <div class="config-file-picker">
        <el-button :disabled="importingConfig" @click="pickConfigFile">
          选择 .json 配置文件
        </el-button>
        <span
          v-if="configImportFile"
          class="config-file-name"
          :title="configImportFile.name"
        >
          {{ configImportFile.name }}
        </span>
        <input
          ref="configFileInput"
          type="file"
          accept=".json,application/json"
          style="display: none"
          @change="onConfigImportFileChange"
        />
      </div>
      <div v-if="configImportError" class="import-error">{{ configImportError }}</div>
      <div v-if="configImportPreview && !configImportReport" class="config-import-preview">
        <div>
          包含 {{ configImportPreview.types }} 个类型、{{ configImportPreview.fields }} 个字段、{{ configImportPreview.relations }} 条关系
        </div>
      </div>
      <div v-if="configImportReport" class="import-report">
        <div class="import-report-title">导入完成</div>
        <div>类型：新增 {{ configImportReport.typesCreated }}，更新 {{ configImportReport.typesUpdated }}</div>
        <div>字段：新增 {{ configImportReport.fieldsCreated }}，更新 {{ configImportReport.fieldsUpdated }}</div>
        <div>关系：新增 {{ configImportReport.relationsCreated }}，更新 {{ configImportReport.relationsUpdated }}</div>
      </div>
      <template #footer>
        <el-button @click="configImportDialogVisible = false">
          {{ configImportReport ? '完成' : '取消' }}
        </el-button>
        <el-button
          v-if="!configImportReport"
          type="primary"
          :loading="importingConfig"
          :disabled="!configImportPreview"
          @click="submitConfigImport"
        >
          开始导入
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="dataImportDialogVisible"
      title="导入数据文件（记录 + 关系）"
      width="var(--dialog-md)"
      append-to-body
      destroy-on-close
    >
      <div class="import-tip">
        导入本系统导出的数据文件：包含各类型的记录与记录之间的关系。要求模型配置已先行导入（类型、字段、关系定义需已存在）。合并导入：记录按编码（其次名称）匹配，已存在跳过、缺失新建；关系按关系键和两端记录建立，已存在跳过。失败项逐条列出，不影响其他数据。
      </div>
      <div class="config-file-picker">
        <el-button :disabled="importingData" @click="pickDataFile">
          选择 .json 数据文件
        </el-button>
        <span
          v-if="dataImportFile"
          class="config-file-name"
          :title="dataImportFile.name"
        >
          {{ dataImportFile.name }}
        </span>
        <input
          ref="dataFileInput"
          type="file"
          accept=".json,application/json"
          style="display: none"
          @change="onDataImportFileChange"
        />
      </div>
      <div v-if="dataImportError" class="import-error">{{ dataImportError }}</div>
      <div v-if="dataImportPreview && !dataImportReport" class="config-import-preview">
        <div>
          包含 {{ dataImportPreview.types }} 个类型、{{ dataImportPreview.records }} 条记录、{{ dataImportPreview.relations }} 条关系
        </div>
      </div>
      <div v-if="dataImportReport" class="import-report">
        <div class="import-report-title">导入完成</div>
        <div v-if="dataImportReport.typesMissing.length" class="import-error">
          缺失类型（请先导入数据建模配置）：{{ dataImportReport.typesMissing.join('、') }}
        </div>
        <div>
          记录：新建 {{ dataImportReport.recordsCreated }}，跳过 {{
            dataImportReport.recordsSkipped
          }}
        </div>
        <div>
          关系：新建 {{ dataImportReport.linksCreated }}，跳过 {{
            dataImportReport.linksSkipped
          }}，未建立 {{ dataImportReport.linksMissing }}
        </div>
        <ul v-if="dataImportReport.errors.length" class="import-report-errors">
          <li v-for="(item, index) in dataImportReport.errors" :key="index">
            {{ item }}
          </li>
        </ul>
      </div>
      <template #footer>
        <el-button @click="dataImportDialogVisible = false">
          {{ dataImportReport ? '完成' : '取消' }}
        </el-button>
        <el-button
          v-if="!dataImportReport"
          type="primary"
          :loading="importingData"
          :disabled="!dataImportPreview"
          @click="submitDataImport"
        >
          开始导入
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Download, Plus, Upload } from '@element-plus/icons-vue'
import * as echarts from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { UI_COLORS } from '@/utils/themeColors'
import { saveBlob } from '@/api'
import PageHeader from '@/components/common/PageHeader.vue'
import { useResourceRefresh } from '@/composables/useNotifications'
import { errorMessage } from '@/utils/errors'
import {
  DATA_MODEL_CONFIG_FORMAT,
  DATA_MODEL_CONFIG_VERSION,
  DATA_MODEL_DATA_FORMAT,
  DATA_MODEL_DATA_VERSION,
  dataModelApi,
  type DataField,
  type DataFieldPayload,
  type DataFieldType,
  type DataModelConfigImportReport,
  type DataModelDataImportReport,
  type DataModelType,
  type DataRelationCardinality,
  type DataRelationPayload,
  type DataRelationType,
} from '@/api/dataModelApi'

echarts.use([GraphChart, TooltipComponent, LegendComponent, CanvasRenderer])

const props = defineProps<{ cid: string }>()
const route = useRoute()
const router = useRouter()

const types = ref<DataModelType[]>([])
const typeKeyword = ref('')
const allRelations = ref<DataRelationType[]>([])
const selectedTypeId = ref<number | null>(null)
const detail = ref<DataModelType | null>(null)
const loadingTypes = ref(false)
const publishing = ref(false)
const saving = ref(false)
const exportingConfig = ref(false)
const configImportDialogVisible = ref(false)
const configImportFile = ref<File | null>(null)
const configImportPreview = ref<ConfigImportPreview | null>(null)
const configImportError = ref('')
const configImportReport = ref<DataModelConfigImportReport | null>(null)
const importingConfig = ref(false)
const configFileInput = ref<HTMLInputElement | null>(null)
const exportingData = ref(false)
const dataImportDialogVisible = ref(false)
const dataImportFile = ref<File | null>(null)
const dataImportPreview = ref<DataImportPreview | null>(null)
const dataImportError = ref('')
const dataImportReport = ref<DataModelDataImportReport | null>(null)
const importingData = ref(false)
const dataFileInput = ref<HTMLInputElement | null>(null)
const activeTab = ref('fields')
const viewMode = ref<'design' | 'graph'>('design')
const graphRef = ref<HTMLElement | null>(null)
type EChartsInstance = ReturnType<typeof echarts.init>
let graphChart: EChartsInstance | null = null

interface ConfigImportPreview {
  types: number
  fields: number
  relations: number
}

interface DataImportPreview {
  types: number
  records: number
  relations: number
}

const totalFields = computed(() =>
  types.value.reduce((sum, item) => sum + (item.fieldCount || 0), 0),
)
const totalRecords = computed(() =>
  types.value.reduce((sum, item) => sum + (item.recordCount || 0), 0),
)

const fieldTypeOptions: { value: DataFieldType; label: string }[] = [
  { value: 'TEXT', label: '文本' },
  { value: 'NUMBER', label: '数值' },
  { value: 'INTEGER', label: '整数' },
  { value: 'BOOLEAN', label: '布尔' },
  { value: 'DATE', label: '日期' },
  { value: 'DATETIME', label: '日期时间' },
  { value: 'ENUM', label: '枚举' },
  { value: 'LIST', label: '列表' },
  { value: 'JSON', label: 'JSON' },
]
const cardinalityOptions: { value: DataRelationCardinality; label: string }[] = [
  { value: 'one_to_one', label: '一对一' },
  { value: 'one_to_many', label: '一对多' },
  { value: 'many_to_one', label: '多对一' },
  { value: 'many_to_many', label: '多对多' },
]
const relationAttrTypeOptions = fieldTypeOptions.filter((item) => item.value !== 'ENUM')

const filteredTypes = computed(() => {
  const keyword = typeKeyword.value.trim().toLowerCase()
  if (!keyword) return types.value
  return types.value.filter(
    (item) =>
      item.name.toLowerCase().includes(keyword) ||
      item.key.toLowerCase().includes(keyword),
  )
})

function queryTypeKey(): string {
  const raw = route.query.type
  return typeof raw === 'string' ? raw.trim() : ''
}

function typeIdFromQuery(): number | null {
  const key = queryTypeKey()
  if (!key) return null
  return types.value.find((item) => item.key === key)?.id ?? null
}

function rememberedTypeKey(): string {
  try {
    return window.localStorage
      .getItem(`bcm.data-modeling.last-type.${props.cid}`)
      ?.trim() ?? ''
  } catch {
    return ''
  }
}

function typeIdFromRememberedKey(): number | null {
  const key = rememberedTypeKey()
  if (!key) return null
  return types.value.find((item) => item.key === key)?.id ?? null
}

function rememberTypeKey(typeKey: string): void {
  try {
    window.localStorage.setItem(
      `bcm.data-modeling.last-type.${props.cid}`,
      typeKey,
    )
  } catch {
    // 浏览器禁用本地存储时不影响类型切换
  }
}

function syncTypeQuery(typeKey: string): void {
  if (!typeKey || queryTypeKey() === typeKey) return
  void router.replace({
    path: route.path,
    query: { ...route.query, type: typeKey },
    hash: route.hash,
  })
}

async function loadTypes(preferId?: number | null) {
  loadingTypes.value = true
  try {
    const result = await dataModelApi.listTypes(props.cid)
    types.value = result.items
    const relationResult = await dataModelApi.listRelations(props.cid)
    allRelations.value = relationResult.items
    const targetId =
      preferId ??
      typeIdFromQuery() ??
      typeIdFromRememberedKey() ??
      selectedTypeId.value ??
      types.value[0]?.id ??
      null
    if (targetId && types.value.some((item) => item.id === targetId)) {
      selectedTypeId.value = targetId
      const target = types.value.find((item) => item.id === targetId)
      if (target) {
        rememberTypeKey(target.key)
        syncTypeQuery(target.key)
      }
      await loadDetail(targetId)
    } else {
      selectedTypeId.value = null
      detail.value = null
    }
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载数据类型失败'))
  } finally {
    loadingTypes.value = false
  }
}

async function loadDetail(id: number) {
  try {
    detail.value = await dataModelApi.getType(props.cid, id)
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载类型详情失败'))
  }
}

async function selectType(id: number) {
  const target = types.value.find((item) => item.id === id)
  if (target) {
    rememberTypeKey(target.key)
    syncTypeQuery(target.key)
  }
  selectedTypeId.value = id
  await loadDetail(id)
}

async function loadAll() {
  await loadTypes(selectedTypeId.value)
}

onMounted(() => {
  window.addEventListener('resize', handleGraphResize)
  void loadAll()
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', handleGraphResize)
  graphChart?.dispose()
  graphChart = null
})
watch(
  () => props.cid,
  () => {
    selectedTypeId.value = null
    detail.value = null
    typeKeyword.value = ''
    graphChart?.dispose()
    graphChart = null
    void loadAll()
  },
)
watch(
  [types, allRelations],
  () => {
    if (viewMode.value === 'graph') void nextTick(() => renderGraph())
  },
)

function fieldTypeGlyph(fieldType: DataFieldType | string): string {
  const glyphs: Record<string, string> = {
    TEXT: 'Aa',
    NUMBER: '#',
    INTEGER: '01',
    BOOLEAN: '☑',
    DATE: '日',
    DATETIME: '时',
    ENUM: '≡',
    LIST: '[]',
    JSON: '{}',
  }
  return glyphs[fieldType] || '·'
}

function switchView(mode: 'design' | 'graph') {
  viewMode.value = mode
  if (mode === 'graph') void nextTick(() => renderGraph())
}

function relayoutGraph() {
  graphChart?.dispose()
  graphChart = null
  void nextTick(() => renderGraph())
}

function handleGraphResize() {
  graphChart?.resize()
}

interface GraphTooltipData {
  typeId?: number
  key?: string
  displayName?: string
  fieldCount?: number
  recordCount?: number
  relationName?: string
  cardinality?: string
  attrs?: string
  from?: string
  to?: string
}

interface GraphTooltipParams {
  dataType?: string
  data?: GraphTooltipData
}

function renderGraph() {
  if (viewMode.value !== 'graph' || !types.value.length || !graphRef.value) return
  if (!graphChart) {
    graphChart = echarts.init(graphRef.value)
    graphChart.on('click', (params: unknown) => {
      const payload = params as GraphTooltipParams
      if (payload.dataType === 'node' && payload.data?.typeId) {
        viewMode.value = 'design'
        void selectType(payload.data.typeId)
      }
    })
  }
  const displayNames = new Map<string, string>()
  const used = new Set<string>()
  for (const item of types.value) {
    let label = item.name
    if (used.has(label)) label = `${item.name}（${item.key}）`
    used.add(label)
    displayNames.set(item.key, label)
  }
  const categories = [
    { name: '启用', itemStyle: { color: UI_COLORS.primary } },
    { name: '已停用', itemStyle: { color: UI_COLORS.textTertiary } },
  ]
  const nodes = types.value.map((item) => ({
    name: displayNames.get(item.key) || item.name,
    displayName: item.name,
    key: item.key,
    typeId: item.id,
    fieldCount: item.fieldCount,
    recordCount: item.recordCount,
    category: item.isActive ? 0 : 1,
    symbol: 'roundRect',
    symbolSize: [Math.min(150, 80 + item.name.length * 10), 46],
    itemStyle: { borderColor: '#ffffff', borderWidth: 2, borderRadius: 8 },
    label: { show: true, color: item.isActive ? '#ffffff' : UI_COLORS.textSecondary, fontSize: 12, fontWeight: 600 },
  }))
  const links = allRelations.value
    .filter(
      (relation) =>
        relation.isActive &&
        displayNames.has(relation.fromTypeKey) &&
        displayNames.has(relation.toTypeKey),
    )
    .map((relation) => ({
      source: displayNames.get(relation.fromTypeKey),
      target: displayNames.get(relation.toTypeKey),
      relationName: relation.name,
      cardinality: relation.cardinalityLabel,
      attrs: (relation.attrsSchema || []).map((attr) => attr.name).join('、'),
      from: relation.fromTypeName,
      to: relation.toTypeName,
    }))

  graphChart.setOption(
    {
      animationDuration: 450,
      tooltip: {
        trigger: 'item',
        confine: true,
        extraCssText: 'white-space: pre-wrap; max-width: 320px;',
        formatter: (params: unknown) => {
          const payload = params as GraphTooltipParams
          const data = payload.data || {}
          if (payload.dataType === 'edge') {
            const lines = [
              data.relationName || '关系',
              `${data.from || ''} → ${data.to || ''}`,
              `基数：${data.cardinality || ''}`,
            ]
            if (data.attrs) lines.push(`属性：${data.attrs}`)
            return lines.join('\n')
          }
          return [
            data.displayName || '',
            `键：${data.key || ''}`,
            `字段 ${data.fieldCount ?? 0} · 记录 ${data.recordCount ?? 0}`,
          ].join('\n')
        },
      },
      legend: {
        bottom: 2,
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: UI_COLORS.textTertiary, fontSize: 11 },
        data: categories.map((item) => item.name),
      },
      series: [
        {
          type: 'graph',
          layout: 'circular',
          roam: true,
          draggable: true,
          top: 36,
          bottom: 58,
          left: 40,
          right: 40,
          categories,
          data: nodes,
          links,
          edgeSymbol: ['none', 'arrow'],
          edgeSymbolSize: [0, 7],
          lineStyle: { color: 'source', curveness: 0.12, width: 1.5, opacity: 0.5 },
          label: { show: true, position: 'inside' },
          emphasis: {
            focus: 'adjacency',
            lineStyle: { width: 2.5, opacity: 0.9 },
          },
        },
      ],
    },
    true,
  )
  graphChart.resize()
}

const typeDialogVisible = ref(false)
const typeForm = reactive({
  id: null as number | null,
  name: '',
  key: '',
  description: '',
  isActive: true,
})

function openCreateType() {
  Object.assign(typeForm, { id: null, name: '', key: '', description: '', isActive: true })
  typeDialogVisible.value = true
}
function openEditType() {
  if (!detail.value) return
  Object.assign(typeForm, {
    id: detail.value.id,
    name: detail.value.name,
    key: detail.value.key,
    description: detail.value.description,
    isActive: detail.value.isActive,
  })
  typeDialogVisible.value = true
}
async function handleSaveType() {
  if (!typeForm.name.trim()) {
    ElMessage.warning('请填写类型名称')
    return
  }
  saving.value = true
  try {
    let saved: DataModelType
    if (typeForm.id) {
      saved = await dataModelApi.updateType(props.cid, typeForm.id, {
        name: typeForm.name,
        description: typeForm.description,
        isActive: typeForm.isActive,
      })
    } else {
      saved = await dataModelApi.createType(props.cid, {
        name: typeForm.name,
        key: typeForm.key || undefined,
        description: typeForm.description,
      })
    }
    typeDialogVisible.value = false
    ElMessage.success('类型已保存')
    await loadTypes(saved.id)
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存类型失败'))
  } finally {
    saving.value = false
  }
}
async function handleDeleteType() {
  if (!detail.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除类型「${detail.value.name}」吗？只有没有记录、未被关系引用的类型可以删除。`,
      '删除类型',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await dataModelApi.deleteType(props.cid, detail.value.id)
    ElMessage.success('类型已删除')
    detail.value = null
    selectedTypeId.value = null
    await loadTypes(null)
  } catch (error) {
    ElMessage.error(errorMessage(error, '删除类型失败'))
  }
}

async function handlePublish() {
  if (!detail.value) return
  publishing.value = true
  try {
    const result = await dataModelApi.publishType(props.cid, detail.value.id)
    ElMessage.success(`校验通过，已发布结构版本 v${result.schemaVersion}`)
    await loadDetail(detail.value.id)
    await loadTypes(detail.value.id)
  } catch (error) {
    ElMessage.error(errorMessage(error, '发布失败'))
  } finally {
    publishing.value = false
  }
}

function goData() {
  if (!detail.value) return
  void router.push({
    name: 'competition-dynamic-data',
    params: { cid: props.cid },
    query: { type: detail.value.key },
  })
}

// ---------------------------------------------------------------- 配置导入导出

function configDownloadName(): string {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `数据建模配置-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}.json`
}

async function handleExportConfig(): Promise<void> {
  exportingConfig.value = true
  try {
    const config = await dataModelApi.exportConfig(props.cid)
    saveBlob(
      new Blob([JSON.stringify(config, null, 2)], {
        type: 'application/json;charset=utf-8',
      }),
      configDownloadName(),
    )
    ElMessage.success('数据建模配置已导出')
  } catch (error) {
    ElMessage.error(errorMessage(error, '导出配置失败'))
  } finally {
    exportingConfig.value = false
  }
}

function openConfigImport(): void {
  configImportFile.value = null
  configImportPreview.value = null
  configImportError.value = ''
  configImportReport.value = null
  importingConfig.value = false
  configImportDialogVisible.value = true
}

function pickConfigFile(): void {
  configFileInput.value?.click()
}

function parseConfigPreview(data: unknown): ConfigImportPreview {
  if (typeof data !== 'object' || data === null || Array.isArray(data)) {
    throw new Error('配置文件格式不正确')
  }
  const config = data as {
    format?: unknown
    version?: unknown
    types?: unknown
    relations?: unknown
  }
  if (config.format !== DATA_MODEL_CONFIG_FORMAT) {
    throw new Error('不是有效的数据建模配置文件')
  }
  if (config.version !== DATA_MODEL_CONFIG_VERSION) {
    throw new Error('配置文件版本不受支持，请使用当前版本导出的文件')
  }
  if (!Array.isArray(config.types) || !Array.isArray(config.relations)) {
    throw new Error('配置缺少类型或关系列表')
  }
  let fields = 0
  for (const type of config.types) {
    if (
      typeof type === 'object'
      && type !== null
      && Array.isArray((type as { fields?: unknown }).fields)
    ) {
      fields += (type as { fields: unknown[] }).fields.length
    }
  }
  return {
    types: config.types.length,
    fields,
    relations: config.relations.length,
  }
}

async function onConfigImportFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  configImportFile.value = null
  configImportPreview.value = null
  configImportError.value = ''
  configImportReport.value = null
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.json')) {
    configImportError.value = '仅支持 .json 配置文件'
    input.value = ''
    return
  }

  let text: string
  try {
    text = (await file.text()).replace(/^\uFEFF/, '')
  } catch {
    configImportError.value = '无法读取所选文件'
    input.value = ''
    return
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    configImportError.value = '配置文件不是有效的 JSON'
    input.value = ''
    return
  }
  try {
    configImportFile.value = file
    configImportPreview.value = parseConfigPreview(parsed)
    input.value = ''
  } catch (error) {
    configImportError.value =
      error instanceof Error ? error.message : '配置文件格式不正确'
    input.value = ''
  }
}

async function submitConfigImport(): Promise<void> {
  if (!configImportFile.value) return
  importingConfig.value = true
  configImportError.value = ''
  try {
    const report = await dataModelApi.importConfig(props.cid, configImportFile.value)
    configImportReport.value = report
    typeKeyword.value = ''
    await loadTypes(selectedTypeId.value)
    ElMessage.success('数据建模配置已导入')
  } catch (error) {
    configImportError.value = errorMessage(error, '导入配置失败')
    ElMessage.error(configImportError.value)
  } finally {
    importingConfig.value = false
  }
}

// ---------------------------------------------------------------- 数据文件导入导出

function dataDownloadName(): string {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `数据文件-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}.json`
}

async function handleExportData(): Promise<void> {
  exportingData.value = true
  try {
    const dataFile = await dataModelApi.exportDataFile(props.cid)
    saveBlob(
      new Blob([JSON.stringify(dataFile, null, 2)], {
        type: 'application/json;charset=utf-8',
      }),
      dataDownloadName(),
    )
    ElMessage.success('数据文件（含记录与关系）已导出')
  } catch (error) {
    ElMessage.error(errorMessage(error, '导出数据失败'))
  } finally {
    exportingData.value = false
  }
}

function openDataImport(): void {
  dataImportFile.value = null
  dataImportPreview.value = null
  dataImportError.value = ''
  dataImportReport.value = null
  importingData.value = false
  dataImportDialogVisible.value = true
}

function pickDataFile(): void {
  dataFileInput.value?.click()
}

function parseDataPreview(data: unknown): DataImportPreview {
  if (typeof data !== 'object' || data === null || Array.isArray(data)) {
    throw new Error('数据文件格式不正确')
  }
  const file = data as {
    format?: unknown
    version?: unknown
    types?: unknown
    relations?: unknown
  }
  if (file.format !== DATA_MODEL_DATA_FORMAT) {
    throw new Error('不是有效的数据文件，请使用本系统导出的数据文件')
  }
  if (file.version !== DATA_MODEL_DATA_VERSION) {
    throw new Error('数据文件版本不受支持，请使用当前版本导出的文件')
  }
  if (!Array.isArray(file.types) || !Array.isArray(file.relations)) {
    throw new Error('数据文件缺少类型记录或关系列表')
  }
  let records = 0
  for (const type of file.types) {
    if (
      typeof type === 'object'
      && type !== null
      && Array.isArray((type as { records?: unknown }).records)
    ) {
      records += (type as { records: unknown[] }).records.length
    }
  }
  return {
    types: file.types.length,
    records,
    relations: file.relations.length,
  }
}

async function onDataImportFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  dataImportFile.value = null
  dataImportPreview.value = null
  dataImportError.value = ''
  dataImportReport.value = null
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.json')) {
    dataImportError.value = '仅支持 .json 数据文件'
    input.value = ''
    return
  }

  let text: string
  try {
    text = (await file.text()).replace(/^\uFEFF/, '')
  } catch {
    dataImportError.value = '无法读取所选文件'
    input.value = ''
    return
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    dataImportError.value = '数据文件不是有效的 JSON'
    input.value = ''
    return
  }
  try {
    dataImportFile.value = file
    dataImportPreview.value = parseDataPreview(parsed)
    input.value = ''
  } catch (error) {
    dataImportError.value =
      error instanceof Error ? error.message : '数据文件格式不正确'
    input.value = ''
  }
}

async function submitDataImport(): Promise<void> {
  if (!dataImportFile.value) return
  importingData.value = true
  dataImportError.value = ''
  try {
    const report = await dataModelApi.importDataFile(props.cid, dataImportFile.value)
    dataImportReport.value = report
    typeKeyword.value = ''
    await loadTypes(selectedTypeId.value)
    if (report.errors.length || report.typesMissing.length) {
      ElMessage.warning('数据文件已导入，但部分条目失败，请查看报告')
    } else {
      ElMessage.success('数据文件已导入')
    }
  } catch (error) {
    dataImportError.value = errorMessage(error, '导入数据失败')
    ElMessage.error(dataImportError.value)
  } finally {
    importingData.value = false
  }
}

// ---------------------------------------------------------------- 字段
const fieldDialogVisible = ref(false)
const fieldForm = reactive({
  id: null as number | null,
  name: '',
  key: '',
  fieldType: 'TEXT' as DataFieldType,
  unit: '',
  required: false,
  unique: false,
  defaultText: '',
  options: [] as string[],
  description: '',
  sortOrder: 0,
  isActive: true,
})

function resetFieldForm() {
  Object.assign(fieldForm, {
    id: null, name: '', key: '', fieldType: 'TEXT', unit: '', required: false,
    unique: false, defaultText: '', options: [], description: '', sortOrder: 0, isActive: true,
  })
}
function openCreateField() {
  if (!detail.value) return
  resetFieldForm()
  fieldForm.sortOrder = detail.value.fields?.length ?? 0
  fieldDialogVisible.value = true
}
function openEditField(field: DataField) {
  Object.assign(fieldForm, {
    id: field.id,
    name: field.name,
    key: field.key,
    fieldType: field.fieldType,
    unit: field.unit,
    required: field.required,
    unique: field.unique,
    defaultText:
      field.defaultValue === null || field.defaultValue === undefined
        ? ''
        : field.fieldType === 'LIST' || field.fieldType === 'JSON'
          ? JSON.stringify(field.defaultValue)
          : String(field.defaultValue),
    options: [...(field.options || [])],
    description: field.description,
    sortOrder: field.sortOrder,
    isActive: field.isActive,
  })
  fieldDialogVisible.value = true
}
function parseFieldDefault(): unknown {
  const text = fieldForm.defaultText.trim()
  if (!text) return null
  if (fieldForm.fieldType === 'LIST' || fieldForm.fieldType === 'JSON') {
    try {
      return JSON.parse(text)
    } catch {
      throw new Error('默认值不是合法的 JSON')
    }
  }
  if (fieldForm.fieldType === 'BOOLEAN') {
    if (['true', '1', '是', 'yes'].includes(text.toLowerCase())) return true
    if (['false', '0', '否', 'no'].includes(text.toLowerCase())) return false
    throw new Error('布尔默认值请填 true/false 或 是/否')
  }
  return text
}
async function handleSaveField() {
  if (!detail.value) return
  if (!fieldForm.name.trim()) {
    ElMessage.warning('请填写字段名')
    return
  }
  let defaultValue: unknown
  try {
    defaultValue = parseFieldDefault()
  } catch (error) {
    ElMessage.warning(errorMessage(error, '默认值不正确'))
    return
  }
  const payload: DataFieldPayload = {
    name: fieldForm.name,
    fieldType: fieldForm.fieldType,
    unit: fieldForm.unit,
    required: fieldForm.required,
    unique: fieldForm.unique,
    options: fieldForm.fieldType === 'ENUM' ? fieldForm.options : [],
    defaultValue,
    description: fieldForm.description,
    sortOrder: fieldForm.sortOrder,
    isActive: fieldForm.isActive,
  }
  if (!fieldForm.id) {
    payload.key = fieldForm.key || undefined
  }
  saving.value = true
  try {
    if (fieldForm.id) {
      await dataModelApi.updateField(props.cid, fieldForm.id, payload)
    } else {
      await dataModelApi.createField(props.cid, detail.value.id, payload)
    }
    fieldDialogVisible.value = false
    ElMessage.success('字段已保存')
    await loadDetail(detail.value.id)
    await loadTypes(detail.value.id)
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存字段失败'))
  } finally {
    saving.value = false
  }
}
async function handleDeleteField(field: DataField) {
  try {
    await ElMessageBox.confirm(
      `确定删除字段「${field.name}」吗？已有数据的字段不能删除，可以改为停用。`,
      '删除字段',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await dataModelApi.deleteField(props.cid, field.id)
    ElMessage.success('字段已删除')
    if (detail.value) await loadDetail(detail.value.id)
    await loadTypes(selectedTypeId.value)
  } catch (error) {
    ElMessage.error(errorMessage(error, '删除字段失败'))
  }
}

// ---------------------------------------------------------------- 关系
const relationDialogVisible = ref(false)
interface RelationAttrForm {
  key: string
  name: string
  fieldType: DataFieldType
  unit: string
  required: boolean
  options: string[]
}
const relationForm = reactive({
  id: null as number | null,
  name: '',
  key: '',
  fromTypeKey: '',
  toTypeKey: '',
  cardinality: 'many_to_many' as DataRelationCardinality,
  attrs: [] as RelationAttrForm[],
  description: '',
})

function openCreateRelation() {
  if (!detail.value) return
  const other = types.value.find((item) => item.key !== detail.value?.key)?.key ?? detail.value.key
  Object.assign(relationForm, {
    id: null, name: '', key: '', fromTypeKey: detail.value.key, toTypeKey: other,
    cardinality: 'many_to_many' as DataRelationCardinality, attrs: [], description: '',
  })
  relationDialogVisible.value = true
}
function openEditRelation(relation: DataRelationType) {
  Object.assign(relationForm, {
    id: relation.id,
    name: relation.name,
    key: relation.key,
    fromTypeKey: relation.fromTypeKey,
    toTypeKey: relation.toTypeKey,
    cardinality: relation.cardinality,
    attrs: (relation.attrsSchema || []).map((attr) => ({
      key: attr.key,
      name: attr.name,
      fieldType: attr.fieldType,
      unit: attr.unit || '',
      required: !!attr.required,
      options: [...(attr.options || [])],
    })),
    description: relation.description,
  })
  relationDialogVisible.value = true
}
function addRelationAttr() {
  relationForm.attrs.push({
    key: '', name: '', fieldType: 'TEXT', unit: '', required: false, options: [],
  })
}
function buildAttrsSchema() {
  return relationForm.attrs
    .filter((attr) => attr.key.trim() || attr.name.trim())
    .map((attr) => ({
      key: attr.key.trim() || undefined,
      name: attr.name.trim() || attr.key.trim(),
      fieldType: attr.fieldType,
      unit: attr.unit,
      required: attr.required,
      ...(attr.fieldType === 'ENUM' ? { options: attr.options } : {}),
    }))
}
async function handleSaveRelation() {
  if (!relationForm.name.trim()) {
    ElMessage.warning('请填写关系名称')
    return
  }
  if (!relationForm.fromTypeKey || !relationForm.toTypeKey) {
    ElMessage.warning('请选择来源类型和目标类型')
    return
  }
  const payload: DataRelationPayload = {
    name: relationForm.name,
    cardinality: relationForm.cardinality,
    attrsSchema: buildAttrsSchema() as DataRelationPayload['attrsSchema'],
    description: relationForm.description,
  }
  if (!relationForm.id) {
    payload.key = relationForm.key || undefined
    payload.fromTypeKey = relationForm.fromTypeKey
    payload.toTypeKey = relationForm.toTypeKey
  }
  saving.value = true
  try {
    if (relationForm.id) {
      await dataModelApi.updateRelation(props.cid, relationForm.id, payload)
    } else {
      await dataModelApi.createRelation(props.cid, payload)
    }
    relationDialogVisible.value = false
    ElMessage.success('关系已保存')
    if (detail.value) await loadDetail(detail.value.id)
    await loadTypes(selectedTypeId.value)
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存关系失败'))
  } finally {
    saving.value = false
  }
}
async function handleDeleteRelation(relation: DataRelationType) {
  try {
    await ElMessageBox.confirm(
      `确定删除关系「${relation.name}」吗？已有关系数据的定义不能删除。`,
      '删除关系',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await dataModelApi.deleteRelation(props.cid, relation.id)
    ElMessage.success('关系已删除')
    if (detail.value) await loadDetail(detail.value.id)
    await loadTypes(selectedTypeId.value)
  } catch (error) {
    ElMessage.error(errorMessage(error, '删除关系失败'))
  }
}

useResourceRefresh(['data-model', 'basedata'], () => {
  if (saving.value) return
  void loadAll()
})
</script>

<style scoped>
.data-modeling {
  --dm-violet-soft: rgba(var(--color-accent-rgb), 0.12);
  --dm-cyan-soft: rgba(var(--color-accent-2-rgb), 0.12);
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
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
.schema-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.schema-stats {
  flex: 1;
  min-width: 0;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.view-switch {
  display: inline-flex;
  padding: 3px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-surface-2);
  flex-shrink: 0;
}
.view-switch button {
  border: none;
  background: transparent;
  padding: 6px 14px;
  border-radius: var(--radius-xs);
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
  cursor: pointer;
  transition: all var(--dur-fast) var(--ease-standard);
}
.view-switch button.active {
  background: var(--color-surface);
  color: var(--el-color-primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}
.graph-card :deep(.el-card__body) {
  padding: 8px 12px 10px;
}
.graph-hint {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
  font-weight: 400;
}
.schema-graph {
  width: 100%;
  height: 500px;
}
.graph-empty {
  padding: 24px 0;
}
.modeling-layout {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.type-list-card {
  min-height: 360px;
}
.type-loading {
  min-height: 200px;
}
.type-search {
  margin-bottom: 10px;
}
.type-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.type-item {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition: all 0.16s ease;
}
.type-avatar {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: linear-gradient(135deg, var(--el-color-primary-light-7), var(--el-color-primary-light-9));
  color: var(--el-color-primary);
  font-size: var(--font-base);
  font-weight: 700;
}
.type-item:hover {
  background: var(--el-color-primary-light-9);
}
.type-item.active {
  background: var(--el-color-primary-light-8);
  border-color: var(--el-color-primary-light-5);
}
.type-item-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
  gap: 2px;
}
.type-item-name {
  font-weight: 600;
  font-size: var(--font-base);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.type-item-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  flex-shrink: 0;
  font-size: var(--font-caption);
  color: var(--color-text-tertiary);
}
.type-item-key {
  color: var(--color-text-tertiary);
  font-size: var(--font-caption);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.type-empty {
  padding: 24px 0;
  text-align: center;
}
.type-detail {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.type-header-card :deep(.el-card__body) {
  padding: 16px 18px;
}
.type-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.type-head-main {
  min-width: 260px;
  flex: 1;
}
.type-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.type-title-row h2 {
  margin: 0;
  font-size: var(--font-2xl);
}
.type-title-row code,
.key-code {
  color: var(--color-text-tertiary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--font-xs);
}
.type-desc {
  margin: 8px 0 6px;
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
}
.type-meta {
  display: flex;
  gap: 14px;
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.type-actions {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  flex-wrap: wrap;
}
.tab-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.toolbar-hint {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.arrow {
  margin: 0 6px;
  color: var(--color-text-tertiary);
}
.attr-tag {
  margin: 2px 4px 2px 0;
}
.muted {
  color: var(--color-text-tertiary);
}
.field-empty {
  padding: 8px 0 18px;
}
.field-grid,
.relation-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(270px, 1fr));
  gap: 12px;
}
.field-card,
.relation-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 13px 14px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-surface);
  transition: all var(--dur-fast) var(--ease-standard);
  min-width: 0;
}
.field-card:hover,
.relation-card:hover {
  border-color: var(--el-color-primary-light-5);
  box-shadow: var(--shadow-sm);
  transform: translateY(-1px);
}
.field-card.inactive {
  opacity: 0.65;
  background: var(--color-surface-2);
}
.field-card-head,
.relation-card-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}
.field-type-badge {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: var(--font-caption);
  font-weight: 700;
  letter-spacing: -0.02em;
}
.ft-TEXT {
  background: var(--el-color-primary-light-9);
  color: var(--color-primary);
}
.ft-NUMBER {
  background: var(--color-warning-soft);
  color: var(--color-warning-soft-fg);
}
.ft-INTEGER {
  background: var(--color-success-soft);
  color: var(--color-success-soft-fg);
}
.ft-BOOLEAN {
  background: var(--color-info-soft);
  color: var(--color-info-soft-fg);
}
.ft-DATE,
.ft-DATETIME {
  background: var(--dm-violet-soft);
  color: var(--color-accent);
}
.ft-ENUM {
  background: var(--el-color-primary-light-8);
  color: var(--color-primary);
}
.ft-LIST,
.ft-JSON {
  background: var(--dm-cyan-soft);
  color: var(--color-accent-2);
}
.field-card-title {
  flex: 1;
  min-width: 0;
}
.field-card-name,
.relation-name {
  font-weight: 600;
  font-size: var(--font-base);
  color: var(--color-text-primary);
  line-height: 1.35;
}
.field-card-title code,
.relation-card-head code {
  display: block;
  margin-top: 2px;
  color: var(--color-text-tertiary);
  font-size: var(--font-caption);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.field-card-actions,
.relation-actions {
  display: flex;
  align-items: center;
  gap: 0;
  flex-shrink: 0;
}
.field-card-meta,
.relation-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-height: 22px;
}
.meta-unit {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.field-card-options {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.option-chip,
.attr-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--el-fill-color-lighter);
  color: var(--color-text-secondary);
  font-size: var(--font-caption);
  line-height: 1.5;
}
.field-card-desc,
.relation-desc {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
  line-height: 1.55;
  margin: 0;
}
.add-card {
  align-items: center;
  justify-content: center;
  min-height: 120px;
  border-style: dashed;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  cursor: pointer;
  font-size: var(--font-sm);
  font-weight: 500;
}
.add-card:hover {
  background: var(--el-color-primary-light-8);
  border-color: var(--el-color-primary-light-5);
  color: var(--el-color-primary);
}
.relation-route {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.type-pill {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-size: var(--font-xs);
  font-weight: 500;
}
.type-pill.target {
  background: var(--dm-cyan-soft);
  color: var(--color-accent-2);
}
.relation-arrow {
  color: var(--color-text-tertiary);
  font-size: var(--font-lg);
}
.empty-detail {
  min-height: 360px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 16px;
}
.attrs-editor {
  width: 100%;
}
.attrs-editor-head,
.attrs-editor-row {
  display: grid;
  grid-template-columns: 1.1fr 1.1fr 1fr 0.8fr 56px 44px;
  gap: 8px;
  align-items: center;
}
.attrs-editor-head {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
  margin-bottom: 6px;
}
.attrs-editor-row {
  margin-bottom: 8px;
}
.import-tip {
  margin-bottom: 12px;
  font-size: var(--font-sm);
  line-height: 1.6;
  color: var(--color-text-secondary);
}
.config-file-picker {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.config-file-name {
  max-width: 260px;
  overflow: hidden;
  font-size: var(--font-xs);
  color: var(--color-text-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.import-error {
  margin-top: 10px;
  font-size: var(--font-xs);
  line-height: 1.6;
  color: var(--color-danger);
}
.config-import-preview,
.import-report {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-surface-2);
  font-size: var(--font-xs);
  line-height: 1.7;
}
.import-report-title {
  color: var(--color-text-primary);
  font-weight: 600;
}
.import-report-errors {
  max-height: 180px;
  margin: 6px 0 0;
  padding-left: 18px;
  overflow-y: auto;
  color: var(--color-danger);
}
@media (max-width: 960px) {
  .modeling-layout {
    grid-template-columns: 1fr;
  }
  .schema-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .type-list {
    max-height: 240px;
    overflow-y: auto;
  }
  .form-grid {
    grid-template-columns: 1fr;
  }
  .schema-graph {
    height: 400px;
  }
  .field-grid,
  .relation-grid {
    grid-template-columns: 1fr;
  }
}
</style>
