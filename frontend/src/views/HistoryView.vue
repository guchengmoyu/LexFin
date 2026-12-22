<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Delete, RefreshLeft, Search } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { qaApi } from '../api'
import { useAuthStore } from '../stores/auth'
import type { SessionSummary } from '../types'

const router = useRouter()
const auth = useAuthStore()
const isAdmin = computed(() => auth.isAdmin)
const loading = ref(false)
const sessions = ref<SessionSummary[]>([])
const total = ref(0)
const pages = ref(1)
const page = ref(1)
const size = 20
const filters = reactive({
  date: '',
  keyword: '',
  userId: '',
})
const hasActiveFilters = computed(
  () => !!filters.date || !!filters.keyword.trim() || (isAdmin.value && !!filters.userId.trim()),
)
const emptyText = computed(() =>
  hasActiveFilters.value ? '没有符合条件的历史会话' : '暂无历史会话',
)

// 日期选择器更新 v-model 后再触发查询，确保读取的是新日期
watch(
  () => filters.date,
  () => search(),
)

async function load(): Promise<void> {
  loading.value = true
  try {
    const params: Record<string, any> = {}
    if (filters.date) params.date = filters.date
    if (filters.keyword.trim()) params.keyword = filters.keyword.trim()
    if (isAdmin.value && filters.userId.trim()) params.user_id = Number(filters.userId.trim())
    const data: any = await qaApi.sessions(page.value, size, params)
    sessions.value = data.items || []
    total.value = data.total || 0
    pages.value = data.pages || 1
  } catch (e: any) {
    ElMessage.error(e.message || '历史会话加载失败')
  } finally {
    loading.value = false
  }
}

function search(): void {
  const id = filters.userId.trim()
  if (isAdmin.value && id && !/^[1-9]\d*$/.test(id)) {
    ElMessage.warning('用户编号需为正整数')
    return
  }
  page.value = 1
  load()
}

function resetFilters(): void {
  const hadDate = !!filters.date
  filters.date = ''
  filters.keyword = ''
  filters.userId = ''
  page.value = 1
  // 日期非空时，清空日期会触发上面的 watch 查询；否则手动加载
  if (!hadDate) load()
}

function goPage(p: number): void {
  if (p < 1 || p > pages.value) return
  page.value = p
  load()
}

function open(s: SessionSummary): void {
  router.push({ name: 'chat-session', params: { sessionNo: s.session_no } })
}

async function remove(s: SessionSummary): Promise<void> {
  const ok = await ElMessageBox.confirm(`删除会话「${s.title || s.session_no}」？`, '提示', {
    type: 'warning',
  })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await qaApi.deleteSession(s.session_no)
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

onMounted(load)
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>问答历史</h1>
        <p>
          共 {{ total }} 个会话<span v-if="hasActiveFilters">（当前筛选结果）</span>，点击进入可完整回看回答与引用
        </p>
      </div>
    </div>

    <div class="filter-bar">
      <span class="filter-label">日期</span>
      <el-date-picker
        v-model="filters.date"
        class="filter-item"
        type="date"
        value-format="YYYY-MM-DD"
        format="YYYY-MM-DD"
        placeholder="年-月-日"
        clearable
      />
      <span class="filter-label">关键词</span>
      <el-input
        v-model="filters.keyword"
        class="filter-item grow"
        placeholder="搜索会话标题或问答内容"
        clearable
        :prefix-icon="Search"
        @keyup.enter="search"
      />
      <template v-if="isAdmin">
        <span class="filter-label">用户编号</span>
        <el-input
          v-model="filters.userId"
          class="filter-item user-no"
          placeholder="如 2，留空为全部"
          clearable
          maxlength="12"
          @keyup.enter="search"
        />
      </template>
      <el-button type="primary" :icon="Search" :loading="loading" @click="search">检索</el-button>
      <el-button :icon="RefreshLeft" @click="resetFilters">重置</el-button>
    </div>
    <p v-if="isAdmin" class="filter-hint">
      管理员默认查看全部用户的问答历史；可按日期、关键词或用户编号组合筛选。
    </p>

    <div v-if="loading" class="empty-state">加载中…</div>
    <el-empty v-else-if="!sessions.length" :description="emptyText" />

    <div v-else class="history-list">
      <div v-for="s in sessions" :key="s.session_no" class="history-item" @click="open(s)">
        <div class="history-main">
          <div class="history-title">{{ s.title || '未命名会话' }}</div>
          <div class="history-meta">
            <el-tag v-if="isAdmin" size="small" type="warning">
              用户 #{{ s.user_id ?? '—' }}<template v-if="s.username"> · {{ s.username }}</template>
            </el-tag>
            <el-tag size="small" type="info">{{ s.message_count }} 条消息</el-tag>
            <span>{{ s.last_active_at || '—' }}</span>
            <span class="doc-no">{{ s.session_no }}</span>
          </div>
        </div>
        <el-button size="small" type="danger" plain :icon="Delete" @click.stop="remove(s)">删除</el-button>
      </div>
    </div>

    <div class="pager-row">
      <el-pagination
        v-model:current-page="page"
        layout="total, prev, pager, next"
        :total="total"
        :page-size="size"
        @current-change="goPage"
      />
    </div>
  </section>
</template>

<style scoped>
.filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.filter-label {
  font-size: 13px;
  color: var(--text-2);
  white-space: nowrap;
}

.filter-item {
  width: 148px;
}

.filter-item.grow {
  flex: 1;
  min-width: 190px;
  width: auto;
}

.filter-item.user-no {
  width: 150px;
}

.filter-hint {
  margin: 0 0 14px;
  font-size: 12px;
  color: var(--text-3);
}

.filter-bar + .filter-hint {
  margin-top: -2px;
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.history-item {
  display: flex;
  align-items: center;
  gap: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  padding: 12px 16px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.history-item:hover {
  border-color: var(--primary);
  box-shadow: 0 2px 8px rgba(47, 111, 237, 0.08);
}

.history-main {
  flex: 1;
  min-width: 0;
}

.history-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-3);
}
</style>
