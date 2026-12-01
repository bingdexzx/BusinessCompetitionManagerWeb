<script setup lang="ts">
// 站内信（系统级，独立于比赛）：收件箱 / 发件箱
// 消息中心只读，管理员与参赛选手均不可发信。
import { onMounted, ref } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Check, Refresh } from '@element-plus/icons-vue'
import { getInbox, getSentInmails, readAllInmails, readInmail } from '@/api'
import type { InmailKind, InmailMessage } from '@/api/types'
import { formatDateTime } from '@/utils/format'
import { errorMessage } from '@/utils/errors'
import {
  setUnread,
  useNotifications,
  useResourceRefresh,
} from '@/composables/useNotifications'

const router = useRouter()
const activeTab = ref<'inbox' | 'sent'>('inbox')

// ---------- 收件箱 ----------
const inbox = ref<InmailMessage[]>([])
const unreadCount = ref(0)
const inboxTotal = ref(0)
const inboxLoading = ref(false)
const unreadOnly = ref(false)
const kindFilter = ref<InmailKind | ''>('')

const KIND_META: Record<InmailKind, { label: string; type: 'primary' | 'warning' | 'info' }> = {
  PERSONAL: { label: '站内信', type: 'primary' },
  ANNOUNCE: { label: '公告', type: 'warning' },
  SYSTEM: { label: '系统通知', type: 'info' },
}

async function loadInbox(): Promise<void> {
  inboxLoading.value = true
  try {
    const page = await getInbox({
      unread: unreadOnly.value,
      kind: kindFilter.value || undefined,
      limit: 100,
    })
    inbox.value = page.items
    inboxTotal.value = page.total
    unreadCount.value = page.unread
    setUnread(page.unread)
  } catch (e) {
    ElMessage.error(errorMessage(e, '加载失败'))
  } finally {
    inboxLoading.value = false
  }
}

async function markRead(item: InmailMessage & { recipientId?: number }): Promise<void> {
  if (item.readAt || item.recipientId == null) return
  try {
    await readInmail(item.recipientId) // 收件人记录 id（MessageRecipient）
    item.readAt = new Date().toISOString()
    unreadCount.value = Math.max(0, unreadCount.value - 1)
    setUnread(unreadCount.value)
  } catch (e) {
    ElMessage.error(errorMessage(e, '操作失败'))
  }
}

async function markAllRead(): Promise<void> {
  try {
    const result = await readAllInmails()
    ElMessage.success(`消息已标记 ${result.updated} 条为已读`)
    setUnread(0)
    await loadInbox()
  } catch (e) {
    ElMessage.error(errorMessage(e, '操作失败'))
  }
}

/** 消息来源链接：优先用后端给的 link，其次按 payload 里的业务对象拼出页面地址 */
function sourceLink(item: InmailMessage): string {
  const payload = item.payload || {}
  const raw = typeof payload.link === 'string' ? payload.link.trim() : ''
  if (raw.startsWith('/')) return raw

  // 只接受有效数字 id（系统通知的 competitionId 可能为空，防 /competitions/undefined）
  const cid = Number(item.competitionId)
  if (!Number.isInteger(cid) || cid <= 0) return ''

  // 合同类通知：直接落到那张合同的详情页，而不是比赛仪表盘
  const contractId = Number(payload.contractId)
  if (Number.isInteger(contractId) && contractId > 0) {
    return `/competitions/${cid}/contracts/${contractId}`
  }
  return `/competitions/${cid}/dashboard`
}

function openSource(item: InmailMessage): void {
  const link = sourceLink(item)
  if (link) void router.push(link)
}

const hasSource = (item: InmailMessage): boolean => Boolean(sourceLink(item))

// ---------- 消息详情（抽屉：正文不再被列表的 2 行截断） ----------
const detailVisible = ref(false)
const detailItem = ref<InmailMessage | null>(null)

function openMessage(item: InmailMessage): void {
  detailItem.value = item
  detailVisible.value = true
  void markRead(item)
}

/** 发件箱阅读比（已读/总数） */
const readRatio = (item: InmailMessage): string => {
  const list = item.recipients ?? []
  return `${list.filter((r) => r.readAt).length}/${list.length}`
}

const recipientCount = (item: InmailMessage): number => item.recipients?.length ?? 0

// ---------- 发件箱 ----------
const sent = ref<InmailMessage[]>([])
const sentLoading = ref(false)

async function loadSent(): Promise<void> {
  sentLoading.value = true
  try {
    sent.value = await getSentInmails()
  } catch (e) {
    ElMessage.error(errorMessage(e, '加载失败'))
  } finally {
    sentLoading.value = false
  }
}

/** 实时重拉：收件箱 + 发件箱（保留当前页签与筛选条件） */
async function load(): Promise<void> {
  await Promise.all([loadInbox(), loadSent()])
}

// ---------- 初始化 ----------
async function switchTab(tab: 'inbox' | 'sent'): Promise<void> {
  activeTab.value = tab
  if (tab === 'inbox') await loadInbox()
  else await loadSent()
}

onMounted(() => {
  void loadInbox()
})

// 实时站内信：新消息走 WebSocket notification 帧；已读状态等资源变更走 messages 事件
useNotifications((message) => {
  if (message.type === 'notification') void load()
})
useResourceRefresh(['messages'], () => {
  void load()
})
</script>

<template>
  <div class="messages-page page">
    <PageHeader title="消息中心">
      <template #actions>
        <el-button :icon="Refresh" @click="activeTab === 'inbox' ? loadInbox() : loadSent()">
          刷新
        </el-button>
      </template>
    </PageHeader>

    <el-tabs :model-value="activeTab" @tab-change="(v: string) => switchTab(v as 'inbox' | 'sent')">
      <!-- ===== 收件箱 ===== -->
      <el-tab-pane name="inbox">
        <template #label>
          收件箱
          <el-badge v-if="unreadCount" :value="unreadCount" :max="99" class="inbox-badge" />
        </template>

        <div class="filter-row">
          <el-checkbox v-model="unreadOnly" @change="loadInbox">只看未读</el-checkbox>
          <el-select v-model="kindFilter" clearable placeholder="全部类型" class="kind-select" @change="loadInbox">
            <el-option label="站内信" value="PERSONAL" />
            <el-option label="公告" value="ANNOUNCE" />
            <el-option label="系统通知" value="SYSTEM" />
          </el-select>
          <el-button :icon="Check" @click="markAllRead">全部标记已读</el-button>
          <span class="total-tip">共 {{ inboxTotal }} 条</span>
        </div>

        <!-- 首屏骨架；实时重拉时保留列表，避免闪白 -->
        <div v-if="inboxLoading && !inbox.length" class="mail-skeleton">
          <div v-for="i in 4" :key="i" class="skeleton mail-skeleton-row" />
        </div>
        <div v-else-if="inbox.length" class="mail-list mail-list--inbox anim-stagger">
          <article
            v-for="row in inbox"
            :key="row.id"
            class="mail-item"
            :class="{ 'is-unread': !row.readAt }"
            role="button"
            tabindex="0"
            @click="openMessage(row)"
            @keydown.enter.prevent="openMessage(row)"
          >
            <div class="mail-kind">
              <el-tag size="small" :type="KIND_META[row.kind as InmailKind]?.type ?? 'info'">
                {{ KIND_META[row.kind as InmailKind]?.label ?? row.kindLabel }}
              </el-tag>
            </div>
            <div class="mail-main">
              <div class="mail-title" :class="{ unread: !row.readAt }">
                <span v-if="!row.readAt" class="dot" />{{ row.title }}
              </div>
              <div class="mail-body">{{ row.body }}</div>
            </div>
            <div class="mail-side">
              <span class="mail-sender">{{ row.senderName }}</span>
              <span class="mail-time value-num">{{ formatDateTime(row.createdAt) }}</span>
              <el-tag v-if="row.readAt" size="small" type="info" effect="plain">已读</el-tag>
              <el-tag v-else size="small" type="danger" effect="plain">未读</el-tag>
              <el-button
                v-if="hasSource(row)"
                link
                type="primary"
                size="small"
                class="mail-source"
                @click.stop="openSource(row)"
              >
                查看来源
              </el-button>
            </div>
          </article>
        </div>
        <el-empty v-else description="暂无消息"  :image-size="72" />
      </el-tab-pane>

      <!-- ===== 发件箱 ===== -->
      <el-tab-pane name="sent" label="发件箱">
        <div v-if="sentLoading && !sent.length" class="mail-skeleton">
          <div v-for="i in 4" :key="i" class="skeleton mail-skeleton-row" />
        </div>
        <div v-else-if="sent.length" class="mail-list anim-stagger">
          <article v-for="row in sent" :key="row.id" class="mail-item">
            <div class="mail-kind">
              <el-tag size="small" :type="KIND_META[row.kind as InmailKind]?.type ?? 'info'">
                {{ KIND_META[row.kind as InmailKind]?.label ?? row.kindLabel }}
              </el-tag>
            </div>
            <div class="mail-main">
              <div class="mail-title">{{ row.title }}</div>
              <div class="mail-body">{{ row.body }}</div>
              <div class="mail-recipients">
                <span class="mail-label">收件人（已读/总数）</span>
                <el-tag
                  v-for="r in (row.recipients ?? []).slice(0, 6)"
                  :key="r.userId"
                  size="small"
                  :type="r.readAt ? 'success' : 'info'"
                  class="recipient-tag"
                >
                  {{ r.username }}
                </el-tag>
                <span v-if="recipientCount(row) > 6" class="more-tip">
                  等 {{ recipientCount(row) }} 人
                </span>
                <span class="read-ratio">（{{ readRatio(row) }}）</span>
              </div>
            </div>
            <div class="mail-side">
              <span class="mail-time value-num">{{ formatDateTime(row.createdAt) }}</span>
            </div>
          </article>
        </div>
        <el-empty v-else description="暂无发送记录"  :image-size="72" />
      </el-tab-pane>
    </el-tabs>

    <!-- ===== 消息详情（抽屉，不打断列表上下文） ===== -->
    <el-drawer v-model="detailVisible" title="消息详情" size="min(420px, 92vw)" append-to-body>
      <div v-if="detailItem" class="detail">
        <div class="detail-head">
          <el-tag size="small" :type="KIND_META[detailItem.kind]?.type ?? 'info'">
            {{ KIND_META[detailItem.kind]?.label ?? detailItem.kindLabel }}
          </el-tag>
          <span class="detail-time value-num">{{ formatDateTime(detailItem.createdAt) }}</span>
        </div>
        <h3 class="detail-title">{{ detailItem.title }}</h3>
        <div class="detail-sender">发件人：{{ detailItem.senderName }}</div>
        <div class="detail-body">{{ detailItem.body }}</div>
        <el-button
          v-if="hasSource(detailItem)"
          link
          type="primary"
          @click="openSource(detailItem)"
        >
          查看来源
        </el-button>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.messages-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.inbox-badge {
  margin-left: 6px;
}
.filter-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.kind-select {
  width: 160px;
}
.total-tip {
  color: var(--color-text-secondary);
  font-size: 13px;
  margin-left: auto;
}
/* ===== 消息列表（看板式行）：类型 / 标题摘要 / 发件人与时间三栏 ===== */
.mail-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mail-skeleton-row {
  height: 84px;
}
.mail-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mail-item {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr) 200px;
  gap: 14px;
  align-items: start;
  padding: 12px 14px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-left: 3px solid transparent;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-xs);
  transition:
    background-color var(--dur-fast) var(--ease-standard),
    border-color var(--dur-fast) var(--ease-standard),
    box-shadow var(--dur-fast) var(--ease-standard);
}
/* 未读：左侧品牌色标记 + 标题加重，语义一眼可辨 */
.mail-item.is-unread {
  border-left-color: var(--color-primary);
}
.mail-list--inbox .mail-item {
  cursor: pointer;
}
.mail-item:hover {
  background: var(--color-surface-2);
  border-color: var(--color-border-strong);
  box-shadow: var(--shadow-sm);
}
/* 悬停时保留未读标记（否则 border-color 简写会把左侧色条覆盖掉） */
.mail-item.is-unread:hover {
  border-left-color: var(--color-primary);
}
.mail-item:focus-visible {
  outline: 2px solid rgba(var(--color-primary-rgb), 0.55);
  outline-offset: 2px;
}
.mail-kind {
  padding-top: 1px;
}
.mail-main {
  min-width: 0;
}
.mail-side {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
  min-width: 0;
}
.mail-sender {
  max-width: 100%;
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--color-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mail-time {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
.mail-recipients {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
}
.mail-label {
  margin-right: 2px;
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
.mail-title {
  font-weight: 600;
  color: var(--color-text-primary);
  display: flex;
  align-items: center;
  gap: 6px;
}
.mail-title.unread,
.unread {
  color: var(--color-primary);
  font-weight: 600;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--color-danger);
  display: inline-block;
}
.mail-body {
  color: var(--color-text-secondary);
  font-size: 12px;
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
.recipient-tag {
  margin-right: 4px;
}
.more-tip {
  color: var(--color-text-tertiary);
  font-size: 12px;
}
.read-ratio {
  color: var(--color-text-secondary);
  font-size: 12px;
}
/* ===== 消息详情抽屉 ===== */
.detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.detail-time {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
.detail-title {
  margin: 12px 0 6px;
  font-size: var(--font-lg);
  font-weight: 700;
  color: var(--color-text-primary);
}
.detail-sender {
  margin-bottom: 12px;
  font-size: var(--font-xs);
  color: var(--color-text-secondary);
}
.detail-body {
  margin-bottom: 16px;
  font-size: var(--font-base);
  line-height: 1.7;
  color: var(--color-text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

/* 窄屏：三栏收成一栏，发件人/时间/状态排到标题下方 */
@media (max-width: 640px) {
  .mail-item {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
  }
  .mail-side {
    flex-direction: row;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
  .mail-sender {
    margin-right: auto;
  }
}
</style>
