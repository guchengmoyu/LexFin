<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowLeft,
  ChatDotRound,
  Check,
  Close,
  CopyDocument,
  Delete,
  Download,
  EditPen,
  Plus,
  RefreshLeft,
  Search,
  Star,
  StarFilled,
} from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { favoriteApi, qaApi } from '../api'
import { useAuthStore } from '../stores/auth'
import { parseAnswer } from '../utils/answerText'
import type { SessionSummary } from '../types'

const router = useRouter()
const auth = useAuthStore()
const isAdmin = computed(() => auth.isAdmin)

// ================================================================ 列表与筛选
const loading = ref(false)
const sessions = ref<SessionSummary[]>([])
const total = ref(0)
const page = ref(1)
const size = 20

const filters = reactive({
  days: null as number | null, // null=全部, 1=今天, 7=近7天, 30=近30天
  date: '',
  keyword: '',
  scope: 'all' as 'all' | 'mine', // 管理员快捷切换：全部用户 / 仅看我的
  userId: '',
})

const activeKeyword = ref('')

const hasActiveFilters = computed(
  () =>
    filters.days !== null ||
    !!filters.date ||
    !!filters.keyword.trim() ||
    (isAdmin.value && (filters.scope === 'mine' || !!filters.userId.trim())),
)

const emptyText = computed(() =>
  hasActiveFilters.value ? '没有符合条件的历史会话，试试调整筛选条件' : '暂无问答历史，去智能问答开启第一段对话吧',
)

// ================================================================ 批量管理
const batchMode = ref(false)
const selectedNos = ref<string[]>([])
const batchDeleting = ref(false)

const allChecked = computed(
  () => sessions.value.length > 0 && sessions.value.every((s) => selectedNos.value.includes(s.session_no)),
)

function toggleBatchMode(): void {
  batchMode.value = !batchMode.value
  selectedNos.value = []
}

function toggleSelectNo(sessionNo: string): void {
  const idx = selectedNos.value.indexOf(sessionNo)
  if (idx >= 0) {
    selectedNos.value.splice(idx, 1)
  } else {
    selectedNos.value.push(sessionNo)
  }
}

function toggleSelectAll(): void {
  if (allChecked.value) {
    selectedNos.value = []
  } else {
    selectedNos.value = sessions.value.map((s) => s.session_no)
  }
}

async function batchDelete(): Promise<void> {
  if (!selectedNos.value.length) return
  const ok = await ElMessageBox.confirm(
    `确定删除已选中的 ${selectedNos.value.length} 个会话吗？删除后无法恢复。`,
    '批量删除确认',
    { type: 'warning' },
  )
    .then(() => true)
    .catch(() => false)
  if (!ok) return

  batchDeleting.value = true
  try {
    const res = await qaApi.batchDeleteSessions(selectedNos.value)
    const deletedSet = new Set(res.deleted_session_nos || selectedNos.value)
    if (selected.value && deletedSet.has(selected.value.session_no)) {
      selected.value = null
      detail.value = null
    }
    selectedNos.value = []
    batchMode.value = false
    if (sessions.value.length <= deletedSet.size && page.value > 1) {
      page.value -= 1
    }
    ElMessage.success(`已删除 ${res.deleted_count ?? deletedSet.size} 个会话`)
    await load(true)
  } catch (e: any) {
    ElMessage.error(e.message || '批量删除失败')
  } finally {
    batchDeleting.value = false
  }
}

// ================================================================ 右侧即时预览
const selected = ref<SessionSummary | null>(null)
const detail = ref<any>(null)
const detailLoading = ref(false)
const expandedCites = ref<Record<number, boolean>>({})

// 重命名
const renaming = ref(false)
const renameDraft = ref('')
const renameSaving = ref(false)

const isOwnSelectedSession = computed(() => {
  if (!selected.value || !auth.user?.id) return false
  return Number(selected.value.user_id) === Number(auth.user.id)
})

const ANSWER_TYPE_LABEL: Record<string, string> = {
  answered: '已作答',
  partial: '部分命中',
  refused: '知识库未命中',
  smalltalk: '寒暄',
  clarify: '需澄清',
  error: '生成失败',
}

async function load(autoSelectFirst = true): Promise<void> {
  loading.value = true
  try {
    const params: Record<string, any> = {}
    if (filters.date) {
      params.date = filters.date
    } else if (filters.days !== null) {
      params.days = filters.days
    }
    const kw = filters.keyword.trim()
    if (kw) params.keyword = kw
    if (isAdmin.value) {
      if (filters.scope === 'mine' && auth.user?.id) {
        params.user_id = auth.user.id
      } else if (filters.userId.trim()) {
        params.user_id = Number(filters.userId.trim())
      }
    }

    const data: any = await qaApi.sessions(page.value, size, params)
    sessions.value = data.items || []
    total.value = data.total || 0
    activeKeyword.value = kw
    selectedNos.value = selectedNos.value.filter((no) =>
      sessions.value.some((s) => s.session_no === no),
    )

    if (!sessions.value.length) {
      selected.value = null
      detail.value = null
      renaming.value = false
      return
    }

    const existing = selected.value
      ? sessions.value.find((s) => s.session_no === selected.value?.session_no)
      : null
    if (existing) {
      selected.value = existing
    } else if (autoSelectFirst) {
      await openPreview(sessions.value[0])
    }
  } catch (e: any) {
    ElMessage.error(e.message || '历史会话加载失败')
  } finally {
    loading.value = false
  }
}

function search(): void {
  const id = filters.userId.trim()
  if (isAdmin.value && filters.scope === 'all' && id && !/^[1-9]\d*$/.test(id)) {
    ElMessage.warning('用户编号需为正整数')
    return
  }
  page.value = 1
  load(true)
}

function selectDays(days: number | null): void {
  filters.days = days
  filters.date = ''
  page.value = 1
  load(true)
}

function onDateChange(val: string | null): void {
  filters.date = val || ''
  if (filters.date) filters.days = null
  page.value = 1
  load(true)
}

function selectScope(scope: 'all' | 'mine'): void {
  filters.scope = scope
  if (scope === 'mine') filters.userId = ''
  page.value = 1
  load(true)
}

function resetFilters(): void {
  filters.days = null
  filters.date = ''
  filters.keyword = ''
  filters.scope = 'all'
  filters.userId = ''
  page.value = 1
  load(true)
}

async function openPreview(s: SessionSummary): Promise<void> {
  selected.value = s
  detail.value = null
  renaming.value = false
  expandedCites.value = {}
  detailLoading.value = true
  try {
    const data: any = await qaApi.sessionDetail(s.session_no)
    if (selected.value?.session_no !== s.session_no) return
    detail.value = data
  } catch (e: any) {
    if (selected.value?.session_no !== s.session_no) return
    ElMessage.error(e.message || '加载会话详情失败')
  } finally {
    if (selected.value?.session_no === s.session_no) detailLoading.value = false
  }
}

function onCardClick(s: SessionSummary): void {
  if (batchMode.value) {
    toggleSelectNo(s.session_no)
    return
  }
  openPreview(s)
}

function continueChat(s: SessionSummary | null): void {
  if (!s) return
  router.push({ name: 'chat-session', params: { sessionNo: s.session_no } })
}

// ================================================================ 重命名
function startRename(): void {
  if (!selected.value) return
  renameDraft.value = detail.value?.title || selected.value.title || ''
  renaming.value = true
}

function cancelRename(): void {
  renaming.value = false
}

async function saveRename(): Promise<void> {
  if (!selected.value) return
  const nextTitle = renameDraft.value.trim()
  if (!nextTitle) {
    ElMessage.warning('会话标题不能为空')
    return
  }
  renameSaving.value = true
  try {
    const res = await qaApi.renameSession(selected.value.session_no, nextTitle)
    const updatedTitle = res?.title || nextTitle
    selected.value.title = updatedTitle
    if (detail.value) detail.value.title = updatedTitle
    const row = sessions.value.find((s) => s.session_no === selected.value?.session_no)
    if (row) row.title = updatedTitle
    renaming.value = false
    ElMessage.success('会话已重命名')
  } catch (e: any) {
    ElMessage.error(e.message || '重命名失败')
  } finally {
    renameSaving.value = false
  }
}

// ================================================================ 单条删除
async function remove(s: SessionSummary): Promise<void> {
  const ok = await ElMessageBox.confirm(`删除会话「${s.title || s.session_no}」？删除后无法恢复。`, '提示', {
    type: 'warning',
  })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await qaApi.deleteSession(s.session_no)
    if (selected.value?.session_no === s.session_no) {
      selected.value = null
      detail.value = null
    }
    if (sessions.value.length === 1 && page.value > 1) page.value -= 1
    ElMessage.success('会话已删除')
    await load(true)
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

// ================================================================ 预览内快捷动作
async function toggleFavoriteMessage(msg: any): Promise<void> {
  if (!msg?.message_id) return
  try {
    if (msg.favorited) {
      await favoriteApi.remove(msg.message_id)
      msg.favorited = false
      ElMessage.success('已取消收藏')
    } else {
      await favoriteApi.add(msg.message_id)
      msg.favorited = true
      ElMessage.success('已加入「我的收藏」')
    }
  } catch (e: any) {
    ElMessage.error(e.message || '收藏操作失败')
  }
}

async function copyMessage(msg: any): Promise<void> {
  const lines: string[] = [msg.content || '']
  if (msg.citations?.length) {
    lines.push('', '参考依据：')
    for (const c of msg.citations) {
      const title = c.doc_title || (c.knowledge_point_id ? `知识点 KP-${c.knowledge_point_id}` : '参考条文')
      const loc = [c.article_no, c.page_no != null ? `第 ${c.page_no} 页` : ''].filter(Boolean).join(' · ')
      lines.push(`[${c.cite_index}] ${title}${loc ? `（${loc}）` : ''}`)
    }
  }
  try {
    await navigator.clipboard.writeText(lines.join('\n'))
    ElMessage.success('已复制回答与参考依据')
  } catch {
    ElMessage.error('复制失败，请检查剪贴板权限')
  }
}

function buildSessionMarkdown(): string {
  const title = detail.value?.title || selected.value?.title || '未命名会话'
  const lines: string[] = [`# ${title}`, '']
  if (detail.value?.created_at || selected.value?.last_active_at) {
    lines.push(
      `> 会话编号：${selected.value?.session_no || ''} · 创建时间：${detail.value?.created_at || selected.value?.last_active_at || ''}`,
      '',
    )
  }
  const msgs = detail.value?.messages || []
  let round = 0
  for (const m of msgs) {
    if (m.role === 'user') {
      round += 1
      lines.push(`## Q${round}. ${m.content || ''}`, '')
    } else {
      lines.push(m.content || '', '')
      if (m.citations?.length) {
        lines.push('**参考依据：**', '')
        for (const c of m.citations) {
          const doc = c.doc_title || (c.knowledge_point_id ? `知识点 KP-${c.knowledge_point_id}` : '参考条文')
          const loc = [c.article_no, c.page_no != null ? `第 ${c.page_no} 页` : ''].filter(Boolean).join(' · ')
          lines.push(`- [${c.cite_index}] **${doc}**${loc ? `（${loc}）` : ''}：${(c.snippet || '').trim()}`)
        }
        lines.push('')
      }
    }
  }
  return lines.join('\n')
}

function exportSessionMarkdown(): void {
  if (!detail.value || !selected.value) return
  const md = buildSessionMarkdown()
  const safeName = (detail.value.title || selected.value.title || selected.value.session_no)
    .replace(/[\\/:*?"<>|]/g, '_')
    .slice(0, 40)
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${safeName}.md`
  a.click()
  URL.revokeObjectURL(url)
  ElMessage.success('已导出整段会话为 Markdown')
}

function canOpenCitation(c: any): boolean {
  return Boolean(c?.document_id || c?.knowledge_point_id)
}

function openCitation(c: any): void {
  if (c?.document_id) {
    router.push({ name: 'document-detail', params: { id: c.document_id } })
  } else if (c?.knowledge_point_id) {
    router.push({ name: 'knowledge-point-detail', params: { id: c.knowledge_point_id } })
  }
}

function toggleCites(messageId: number): void {
  expandedCites.value[messageId] = !expandedCites.value[messageId]
}

// ================================================================ 时间分组 & 关键词安全高亮
interface SessionGroup {
  label: string
  items: SessionSummary[]
}

function dayDiffFromToday(dateStr?: string | null): number | null {
  if (!dateStr) return null
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr)
  if (!match) return null
  const target = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.floor((today.getTime() - target.getTime()) / 86400000)
}

const groupedSessions = computed<SessionGroup[]>(() => {
  const buckets: Record<string, SessionSummary[]> = {
    今天: [],
    昨天: [],
    近7天: [],
    更早: [],
  }
  for (const s of sessions.value) {
    const diff = dayDiffFromToday(s.last_active_at)
    if (diff === 0) buckets['今天'].push(s)
    else if (diff === 1) buckets['昨天'].push(s)
    else if (diff !== null && diff > 1 && diff < 7) buckets['近7天'].push(s)
    else buckets['更早'].push(s)
  }
  return Object.entries(buckets)
    .filter(([, items]) => items.length > 0)
    .map(([label, items]) => ({ label, items }))
})

function formatShortTime(dateStr?: string | null): string {
  if (!dateStr) return '—'
  const diff = dayDiffFromToday(dateStr)
  if (diff === 0) return dateStr.slice(11, 16)
  if (diff === 1) return `昨天 ${dateStr.slice(11, 16)}`
  return dateStr.slice(5, 16)
}

function roundCount(s: SessionSummary): number {
  return Math.max(1, Math.ceil((s.message_count || 0) / 2))
}

function splitHighlight(text: string, kw: string): Array<{ text: string; hit: boolean }> {
  if (!text) return []
  if (!kw) return [{ text, hit: false }]
  const lowerText = text.toLowerCase()
  const lowerKw = kw.toLowerCase()
  const parts: Array<{ text: string; hit: boolean }> = []
  let cursor = 0
  while (cursor < text.length) {
    const idx = lowerText.indexOf(lowerKw, cursor)
    if (idx < 0) {
      parts.push({ text: text.slice(cursor), hit: false })
      break
    }
    if (idx > cursor) {
      parts.push({ text: text.slice(cursor, idx), hit: false })
    }
    parts.push({ text: text.slice(idx, idx + kw.length), hit: true })
    cursor = idx + kw.length
  }
  return parts
}

onMounted(() => load(true))
</script>

<template>
  <section class="history-page">
    <header class="doc-header">
      <div>
        <h1>问答历史</h1>
        <p>按时间轴快速检索与回溯历史合规对话，支持原地预览、重命名、收藏、溯源与导出</p>
      </div>
      <div class="header-actions">
        <el-button type="primary" :icon="Plus" @click="router.push({ name: 'chat' })">
          发起新对话
        </el-button>
      </div>
    </header>

    <!-- 筛选条 -->
    <section class="panel filter-panel">
      <div class="filter-row">
        <div class="pill-group">
          <span class="pill-label">时间</span>
          <button class="pill" :class="{ active: filters.days === null && !filters.date }" @click="selectDays(null)">
            全部
          </button>
          <button class="pill" :class="{ active: filters.days === 1 }" @click="selectDays(1)">今天</button>
          <button class="pill" :class="{ active: filters.days === 7 }" @click="selectDays(7)">近 7 天</button>
          <button class="pill" :class="{ active: filters.days === 30 }" @click="selectDays(30)">近 30 天</button>
        </div>

        <el-date-picker
          :model-value="filters.date"
          class="date-picker"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          placeholder="指定某一天"
          clearable
          @update:model-value="onDateChange"
        />

        <el-input
          v-model="filters.keyword"
          class="search-input"
          placeholder="搜索会话标题或问答正文…"
          clearable
          :prefix-icon="Search"
          @keyup.enter="search"
          @clear="search"
        />

        <template v-if="isAdmin">
          <div class="pill-group">
            <span class="pill-label">范围</span>
            <button class="pill" :class="{ active: filters.scope === 'all' }" @click="selectScope('all')">
              全部用户
            </button>
            <button class="pill" :class="{ active: filters.scope === 'mine' }" @click="selectScope('mine')">
              仅看我的
            </button>
          </div>
          <el-input
            v-if="filters.scope === 'all'"
            v-model="filters.userId"
            class="user-input"
            placeholder="用户编号"
            clearable
            maxlength="12"
            @keyup.enter="search"
            @clear="search"
          />
        </template>

        <el-button type="primary" plain :icon="Search" :loading="loading" @click="search">检索</el-button>
        <el-button v-if="hasActiveFilters" text :icon="RefreshLeft" @click="resetFilters">重置</el-button>
        <span class="filter-count">共 {{ total }} 个会话</span>
      </div>
    </section>

    <div v-if="loading && !sessions.length" class="empty-tip">加载中…</div>
    <el-empty v-else-if="!sessions.length" :description="emptyText">
      <el-button v-if="hasActiveFilters" @click="resetFilters">清空筛选</el-button>
      <el-button v-else type="primary" @click="router.push({ name: 'chat' })">前往智能问答</el-button>
    </el-empty>

    <!-- 双栏工作台 -->
    <div v-else class="history-workspace" :class="{ 'has-selection': !!selected }">
      <!-- 左侧时间轴列表 -->
      <div class="history-list-col">
        <div class="list-toolbar">
          <template v-if="batchMode">
            <el-checkbox :model-value="allChecked" @change="toggleSelectAll">全选本页</el-checkbox>
            <div class="list-toolbar-right">
              <el-button
                size="small"
                type="danger"
                :disabled="!selectedNos.length"
                :loading="batchDeleting"
                @click="batchDelete"
              >删除已选 ({{ selectedNos.length }})</el-button>
              <el-button size="small" text @click="toggleBatchMode">完成</el-button>
            </div>
          </template>
          <template v-else>
            <span class="list-toolbar-hint">按最近活跃时间排序</span>
            <el-button size="small" text @click="toggleBatchMode">批量管理</el-button>
          </template>
        </div>

        <div class="timeline-groups">
          <div v-for="group in groupedSessions" :key="group.label" class="timeline-group">
            <div class="group-label">{{ group.label }}</div>
            <div
              v-for="s in group.items"
              :key="s.session_no"
              class="session-card"
              :class="{
                active: !batchMode && selected?.session_no === s.session_no,
                checked: batchMode && selectedNos.includes(s.session_no),
              }"
              @click="onCardClick(s)"
            >
              <el-checkbox
                v-if="batchMode"
                class="card-checkbox"
                :model-value="selectedNos.includes(s.session_no)"
                @click.stop
                @change="toggleSelectNo(s.session_no)"
              />
              <div class="card-body">
                <div class="card-head">
                  <div class="card-title" :title="s.title || '未命名会话'">
                    <template v-for="(seg, idx) in splitHighlight(s.title || '未命名会话', activeKeyword)" :key="idx">
                      <mark v-if="seg.hit" class="kw-mark">{{ seg.text }}</mark>
                      <span v-else>{{ seg.text }}</span>
                    </template>
                  </div>
                  <span class="card-time">{{ formatShortTime(s.last_active_at) }}</span>
                </div>

                <!-- 命中片段优先展示，否则展示最新摘要 -->
                <div v-if="activeKeyword && s.matched_snippet" class="card-snippet hit-snippet">
                  <span class="snippet-badge">命中</span>
                  <template v-for="(seg, idx) in splitHighlight(s.matched_snippet, activeKeyword)" :key="idx">
                    <mark v-if="seg.hit" class="kw-mark">{{ seg.text }}</mark>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </div>
                <div v-else-if="s.last_preview" class="card-snippet">
                  {{ s.last_preview }}
                </div>

                <div class="card-meta">
                  <span class="meta-chip">{{ roundCount(s) }} 轮 · {{ s.message_count || 0 }} 条</span>
                  <el-tag v-if="s.last_answer_type === 'refused'" size="small" type="warning" effect="plain">
                    未命中
                  </el-tag>
                  <el-tag v-if="isAdmin && filters.scope === 'all'" size="small" type="info" effect="plain">
                    #{{ s.user_id }}<template v-if="s.username"> · {{ s.username }}</template>
                  </el-tag>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div v-if="total > size" class="list-pager">
          <el-pagination
            small
            background
            layout="prev, pager, next"
            :total="total"
            :page-size="size"
            v-model:current-page="page"
            @current-change="() => load(true)"
          />
        </div>
      </div>

      <!-- 右侧即时对话预览 -->
      <aside class="history-preview-col">
        <el-button
          class="preview-back"
          size="small"
          text
          :icon="ArrowLeft"
          @click="selected = null; detail = null"
        >返回列表</el-button>

        <div v-if="!selected" class="empty-tip" style="padding: 48px 0">选择左侧会话即可快速预览对话内容</div>
        <div v-else-if="detailLoading" class="empty-tip" style="padding: 48px 0">正在加载会话记录…</div>
        <template v-else-if="detail">
          <div class="preview-header">
            <div class="preview-title-wrap">
              <template v-if="renaming">
                <el-input
                  v-model="renameDraft"
                  size="small"
                  maxlength="120"
                  class="rename-input"
                  placeholder="输入新的会话标题"
                  @keyup.enter="saveRename"
                  @keyup.esc="cancelRename"
                />
                <el-button size="small" type="primary" :icon="Check" :loading="renameSaving" @click="saveRename">
                  保存
                </el-button>
                <el-button size="small" :icon="Close" @click="cancelRename">取消</el-button>
              </template>
              <template v-else>
                <h2 class="preview-title">{{ detail.title || selected.title || '未命名会话' }}</h2>
                <el-button size="small" link type="primary" :icon="EditPen" @click="startRename">
                  重命名
                </el-button>
              </template>
            </div>

            <div class="preview-actions">
              <el-button size="small" type="primary" :icon="ChatDotRound" @click="continueChat(selected)">
                进入对话继续聊
              </el-button>
              <el-button size="small" plain :icon="Download" @click="exportSessionMarkdown">
                导出 MD
              </el-button>
              <el-button size="small" type="danger" plain :icon="Delete" @click="remove(selected)">
                删除
              </el-button>
            </div>
          </div>

          <div class="preview-submeta">
            <span>共 {{ detail.messages?.length || 0 }} 条消息</span>
            <span v-if="detail.created_at">创建于 {{ detail.created_at }}</span>
            <span v-if="isAdmin && !isOwnSelectedSession" class="readonly-tip">
              用户 #{{ detail.user_id }}<template v-if="detail.username">（{{ detail.username }}）</template> 的会话
            </span>
            <span class="session-code">ID: {{ selected.session_no }}</span>
          </div>

          <!-- 完整多轮对话流 -->
          <div class="preview-messages">
            <div
              v-for="m in detail.messages || []"
              :key="m.message_id"
              class="msg-block"
              :class="m.role === 'user' ? 'msg-user' : 'msg-assistant'"
            >
              <template v-if="m.role === 'user'">
                <div class="msg-user-head">
                  <span class="role-badge user-badge">提问</span>
                  <span v-if="m.created_at" class="msg-time">{{ m.created_at }}</span>
                </div>
                <div class="msg-user-text">
                  <template v-for="(seg, idx) in splitHighlight(m.content || '', activeKeyword)" :key="idx">
                    <mark v-if="seg.hit" class="kw-mark">{{ seg.text }}</mark>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </div>
              </template>

              <template v-else>
                <div class="msg-ai-head">
                  <span class="role-badge ai-badge">AI 回答</span>
                  <el-tag v-if="m.answer_type" size="small" type="info">
                    {{ ANSWER_TYPE_LABEL[m.answer_type] || m.answer_type }}
                  </el-tag>
                  <el-tag
                    v-if="m.confidence != null && m.answer_type !== 'refused'"
                    size="small"
                    type="info"
                  >可信度 {{ (Number(m.confidence) * 100).toFixed(0) }}分</el-tag>
                  <span v-if="m.latency_ms != null" class="msg-time">{{ (m.latency_ms / 1000).toFixed(1) }}s</span>
                  <span v-if="m.created_at" class="msg-time">{{ m.created_at }}</span>
                </div>

                <div class="msg-ai-text">
                  <template v-for="(seg, i) in parseAnswer(m.content || '')" :key="i">
                    <sup v-if="seg.badge !== undefined" class="cite-mark">{{ seg.badge }}</sup>
                    <strong v-else-if="seg.strong">{{ seg.text }}</strong>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </div>

                <div class="msg-ai-actions">
                  <el-button
                    v-if="isOwnSelectedSession"
                    size="small"
                    link
                    :type="m.favorited ? 'warning' : 'primary'"
                    :icon="m.favorited ? StarFilled : Star"
                    @click="toggleFavoriteMessage(m)"
                  >{{ m.favorited ? '已收藏' : '收藏回答' }}</el-button>
                  <el-button size="small" link :icon="CopyDocument" @click="copyMessage(m)">
                    复制回答
                  </el-button>
                  <el-button
                    v-if="m.citations?.length"
                    size="small"
                    link
                    type="primary"
                    @click="toggleCites(m.message_id)"
                  >
                    {{ expandedCites[m.message_id] ? '收起参考依据' : `查看参考依据 (${m.citations.length})` }}
                  </el-button>
                </div>

                <div v-if="m.citations?.length && expandedCites[m.message_id]" class="msg-cites">
                  <div
                    v-for="c in m.citations"
                    :key="c.cite_index"
                    class="cite-item"
                    :class="{ clickable: canOpenCitation(c) }"
                    @click="canOpenCitation(c) && openCitation(c)"
                  >
                    <div class="cite-top">
                      <span class="cite-idx">[{{ c.cite_index }}]</span>
                      <span class="cite-doc">{{ c.doc_title || ('知识点 KP-' + c.knowledge_point_id) }}</span>
                      <span v-if="c.article_no" class="cite-article">{{ c.article_no }}</span>
                      <span v-if="canOpenCitation(c)" class="cite-jump">
                        {{ c.document_id ? '查看文档 →' : '查看知识点 →' }}
                      </span>
                    </div>
                    <div class="cite-snippet">{{ c.snippet }}</div>
                    <div v-if="c.page_no != null" class="cite-page">第 {{ c.page_no }} 页</div>
                  </div>
                </div>
              </template>
            </div>
          </div>
        </template>
        <div v-else class="empty-tip" style="padding: 48px 0">会话详情加载失败</div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.history-page {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 筛选面板 */
.filter-panel {
  padding: 12px 16px;
}

.filter-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.pill-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pill-label {
  font-size: 12px;
  color: var(--text-3);
}

.pill {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  border-radius: 999px;
  padding: 4px 11px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}

.pill:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.pill.active {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-ink);
  font-weight: 600;
}

.date-picker {
  width: 145px;
}

.search-input {
  width: 240px;
  flex: 1;
  min-width: 180px;
  max-width: 320px;
}

.user-input {
  width: 108px;
}

.filter-count {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-3);
}

/* 双栏工作台 */
.history-workspace {
  display: grid;
  grid-template-columns: minmax(300px, 380px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.history-list-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.list-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 2px 4px;
  min-height: 28px;
}

.list-toolbar-hint {
  font-size: 12px;
  color: var(--text-3);
}

.list-toolbar-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.timeline-groups {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.timeline-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.group-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-3);
  padding: 0 4px;
  letter-spacing: 0.3px;
}

.session-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.session-card:hover {
  border-color: var(--primary);
}

.session-card.active,
.session-card.checked {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px var(--primary-soft);
}

.card-checkbox {
  margin-top: 2px;
}

.card-body {
  flex: 1;
  min-width: 0;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.card-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.45;
  flex: 1;
  min-width: 0;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.card-time {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-3);
  margin-top: 2px;
}

.card-snippet {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hit-snippet {
  background: var(--surface-2);
  padding: 5px 8px;
  border-radius: 6px;
}

.snippet-badge {
  display: inline-block;
  margin-right: 5px;
  padding: 0 5px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 10.5px;
  font-weight: 600;
}

.kw-mark {
  background: rgba(250, 204, 21, 0.35);
  color: inherit;
  padding: 0 2px;
  border-radius: 3px;
}

.card-meta {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.meta-chip {
  font-size: 11px;
  color: var(--text-3);
}

.list-pager {
  display: flex;
  justify-content: center;
  margin-top: 4px;
}

/* 右侧预览区 */
.history-preview-col {
  min-width: 0;
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 110px);
  overflow-y: auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 18px 22px;
}

.preview-back {
  display: none;
}

.preview-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}

.preview-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 220px;
}

.preview-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.45;
}

.rename-input {
  max-width: 340px;
}

.preview-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.preview-submeta {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-3);
}

.readonly-tip {
  color: #b45309;
  font-weight: 500;
}

.session-code {
  margin-left: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  color: var(--text-3);
}

/* 对话流 */
.preview-messages {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.msg-block {
  border-radius: var(--radius-sm);
  padding: 12px 14px;
}

.msg-user {
  background: var(--primary-soft);
  border: 1px solid rgba(59, 130, 246, 0.16);
}

.msg-assistant {
  background: var(--surface-2);
  border: 1px solid var(--border);
}

.msg-user-head,
.msg-ai-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.role-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 4px;
}

.user-badge {
  background: var(--primary);
  color: var(--primary-ink);
}

.ai-badge {
  background: var(--surface);
  color: var(--text-1);
  border: 1px solid var(--border);
}

.msg-time {
  font-size: 11px;
  color: var(--text-3);
}

.msg-user-text {
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1.65;
  color: var(--text-1);
  white-space: pre-wrap;
  word-break: break-word;
}

.msg-ai-text {
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-2);
  white-space: pre-wrap;
  word-break: break-word;
}

.msg-ai-text strong {
  font-weight: 600;
  color: var(--text-1);
}

.cite-mark {
  color: var(--primary);
  font-size: 10px;
  margin: 0 1px;
  vertical-align: super;
  line-height: 0;
}

.msg-ai-actions {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.msg-cites {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cite-item {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  padding: 8px 10px;
  transition: border-color 0.15s;
}

.cite-item.clickable {
  cursor: pointer;
}

.cite-item.clickable:hover {
  border-color: var(--primary);
}

.cite-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.cite-doc {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-1);
}

.cite-jump {
  margin-left: auto;
  font-size: 11px;
  color: var(--primary);
}

.cite-snippet {
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-2);
}

.cite-page {
  margin-top: 4px;
  font-size: 11px;
  color: var(--text-3);
}

@media (max-width: 1100px) {
  .history-workspace {
    grid-template-columns: 1fr;
  }
  .history-workspace:not(.has-selection) .history-preview-col {
    display: none;
  }
  .history-workspace.has-selection .history-list-col {
    display: none;
  }
  .history-preview-col {
    position: static;
    max-height: none;
  }
  .preview-back {
    display: inline-flex;
    margin-bottom: 8px;
    margin-left: -8px;
  }
}
</style>
