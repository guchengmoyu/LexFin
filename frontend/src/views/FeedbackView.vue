<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ChatDotRound, Refresh } from '@element-plus/icons-vue'
import { feedbackApi, suggestionApi } from '../api'
import { parseAnswer, plainAnswer } from '../utils/answerText'
import type {
  FeedbackItem,
  SuggestionCategory,
  SuggestionStatus,
  UserSuggestion,
} from '../types'

const router = useRouter()

type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'
type TabKey = 'qa' | 'suggestions'

const tab = ref<TabKey>('qa')

// 待处理数量角标（不受当前筛选条件影响）
const qaOpenCount = ref(0)
const sOpenCount = ref(0)

async function loadOpenCounts() {
  const [qaRes, sugRes] = await Promise.allSettled([
    feedbackApi.list({ status: 'open', page: 1, size: 1 }),
    suggestionApi.list({ status: 'open', page: 1, size: 1 }),
  ])
  if (qaRes.status === 'fulfilled') {
    qaOpenCount.value = Number((qaRes.value as any)?.total || 0)
  }
  if (sugRes.status === 'fulfilled') {
    sOpenCount.value = Number((sugRes.value as any)?.total || 0)
  }
}

// ================================================================ 问答评价反馈
const loading = ref(false)
const items = ref<FeedbackItem[]>([])
const total = ref(0)
const pages = ref(1)
const page = ref(1)
const size = ref(10)
const filters = reactive({ status: '', rating: '', reason: '' })
const busy = ref<number | null>(null)

// 详情抽屉
const detailOpen = ref(false)
const detailItem = ref<FeedbackItem | null>(null)

// 处理回复弹窗（接通 handle_note）
const qaDlg = ref(false)
const qaTarget = ref<FeedbackItem | null>(null)
const qaSaving = ref(false)
const qaForm = reactive<{ status: 'handled' | 'ignored'; handle_note: string }>({
  status: 'handled',
  handle_note: '',
})

const REASON_MAP: Record<string, string> = {
  inaccurate: '答案不准确',
  incomplete: '答案不完整',
  outdated: '条文过时',
  wrong_citation: '引用错误',
  other: '其他',
}
const STATUS_MAP: Record<string, { label: string; type: TagType }> = {
  open: { label: '待处理', type: 'warning' },
  handled: { label: '已处理', type: 'success' },
  ignored: { label: '已忽略', type: 'info' },
}

async function load() {
  loading.value = true
  try {
    const data: any = await feedbackApi.list({
      status: filters.status,
      rating: filters.rating,
      reason: filters.reason,
      page: page.value,
      size: size.value,
    })
    items.value = data.items || []
    total.value = data.total || 0
    pages.value = data.pages || 1
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈列表加载失败')
  } finally {
    loading.value = false
  }
}

function goPage(p: number) {
  if (p < 1 || p > pages.value) return
  page.value = p
  load()
}

function onSizeChange() {
  page.value = 1
  load()
}

function openDetail(row: FeedbackItem) {
  detailItem.value = row
  detailOpen.value = true
}

function openQaHandleDialog(row: FeedbackItem) {
  qaTarget.value = row
  qaForm.status = row.status === 'ignored' ? 'ignored' : 'handled'
  qaForm.handle_note = row.handle_note || ''
  qaDlg.value = true
}

async function saveQaHandle() {
  const row = qaTarget.value
  if (!row?.id || qaSaving.value) return
  qaSaving.value = true
  try {
    await feedbackApi.updateStatus(row.id, {
      status: qaForm.status,
      handle_note: qaForm.handle_note.trim() || undefined,
    })
    ElMessage.success(qaForm.status === 'handled' ? '已标记为已处理并保存说明' : '已忽略该反馈')
    qaDlg.value = false
    if (detailItem.value?.id === row.id) {
      detailItem.value.status = qaForm.status
      detailItem.value.handle_note = qaForm.handle_note.trim() || null
    }
    await Promise.allSettled([load(), loadOpenCounts()])
    if (!items.value.length && page.value > 1) {
      page.value -= 1
      await load()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈状态更新失败')
  } finally {
    qaSaving.value = false
  }
}

async function reopenQa(row: FeedbackItem) {
  if (row.id == null || busy.value !== null) return
  busy.value = row.id
  try {
    await feedbackApi.updateStatus(row.id, { status: 'open' })
    ElMessage.success('已恢复为待处理')
    if (detailItem.value?.id === row.id) {
      detailItem.value.status = 'open'
      detailItem.value.handle_note = null
    }
    await Promise.allSettled([load(), loadOpenCounts()])
  } catch (e: any) {
    ElMessage.error(e?.message || '重新打开失败')
  } finally {
    busy.value = null
  }
}

function goSession(sessionNo?: string | null) {
  if (!sessionNo) return
  detailOpen.value = false
  router.push({ name: 'chat-session', params: { sessionNo } })
}

// ================================================================ 用户直接提交的意见与建议
const SUGGESTION_CATEGORIES: Record<SuggestionCategory, string> = {
  feature: '功能建议',
  content: '内容纠错',
  experience: '使用体验',
  other: '其他',
}
const SUGGESTION_STATUS_MAP: Record<SuggestionStatus, { label: string; type: TagType }> = {
  open: { label: '待处理', type: 'warning' },
  handled: { label: '已处理', type: 'success' },
  ignored: { label: '已忽略', type: 'info' },
}
function suggestionCategoryLabel(category: string): string {
  return SUGGESTION_CATEGORIES[category as SuggestionCategory] || category
}

const sLoading = ref(false)
const sItems = ref<UserSuggestion[]>([])
const sTotal = ref(0)
const sPage = ref(1)
const sSize = ref(10)
const sFilters = reactive({ status: '', category: '' })
const sBusy = ref<number | null>(null)
const sDlg = ref(false)
const sTarget = ref<UserSuggestion | null>(null)
const sSaving = ref(false)
const sForm = reactive<{ status: 'handled' | 'ignored'; reply: string }>({
  status: 'handled',
  reply: '',
})

async function loadSuggestions() {
  sLoading.value = true
  try {
    const data: any = await suggestionApi.list({
      status: sFilters.status,
      category: sFilters.category,
      page: sPage.value,
      size: sSize.value,
    })
    sItems.value = data.items || []
    sTotal.value = data.total || 0
  } catch (e: any) {
    ElMessage.error(e?.message || '意见建议加载失败')
  } finally {
    sLoading.value = false
  }
}

function onSuggestionFilter() {
  sPage.value = 1
  loadSuggestions()
}

function goSuggestionPage(p: number) {
  if (p < 1 || p > Math.max(1, Math.ceil(sTotal.value / sSize.value))) return
  sPage.value = p
  loadSuggestions()
}

function onSuggestionSizeChange() {
  sPage.value = 1
  loadSuggestions()
}

function openSuggestionDialog(row: UserSuggestion) {
  sTarget.value = row
  sForm.status = row.status === 'ignored' ? 'ignored' : 'handled'
  sForm.reply = row.reply || ''
  sDlg.value = true
}

async function saveSuggestion() {
  const row = sTarget.value
  if (!row || sSaving.value) return
  sSaving.value = true
  try {
    await suggestionApi.update(row.id, {
      status: sForm.status,
      reply: sForm.reply.trim() || undefined,
    })
    ElMessage.success(sForm.status === 'handled' ? '已标记为已处理并保存回复' : '已忽略并保存回复')
    sDlg.value = false
    await Promise.allSettled([loadSuggestions(), loadOpenCounts()])
    if (!sItems.value.length && sPage.value > 1) {
      sPage.value -= 1
      await loadSuggestions()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '意见建议处理失败')
  } finally {
    sSaving.value = false
  }
}

async function reopenSuggestion(row: UserSuggestion) {
  if (sBusy.value !== null) return
  sBusy.value = row.id
  try {
    await suggestionApi.update(row.id, { status: 'open' })
    ElMessage.success('已恢复为待处理')
    await Promise.allSettled([loadSuggestions(), loadOpenCounts()])
  } catch (e: any) {
    ElMessage.error(e?.message || '重新打开失败')
  } finally {
    sBusy.value = null
  }
}

function refreshAll() {
  void Promise.allSettled([load(), loadSuggestions(), loadOpenCounts()])
}

onMounted(refreshAll)
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>反馈处理</h1>
        <p>查看用户问答点踩详情与直接提交的意见建议，处理并填写回复闭环同步给用户</p>
      </div>
      <el-button :icon="Refresh" @click="refreshAll">刷新</el-button>
    </div>

    <el-tabs v-model="tab" class="feedback-tabs">
      <el-tab-pane name="qa">
        <template #label>
          <span>问答评价反馈</span>
          <span v-if="qaOpenCount > 0" class="tab-badge">{{ qaOpenCount }}</span>
        </template>

        <div class="page-toolbar">
          <el-select v-model="filters.status" class="filter-item" style="width:130px" clearable placeholder="全部状态" @change="page = 1; load()">
            <el-option v-for="(v, k) in STATUS_MAP" :key="k" :value="k" :label="v.label" />
          </el-select>
          <el-select v-model="filters.rating" class="filter-item" style="width:120px" clearable placeholder="全部评价" @change="page = 1; load()">
            <el-option value="1" label="点赞" />
            <el-option value="-1" label="点踩" />
          </el-select>
          <el-select v-model="filters.reason" class="filter-item" style="width:130px" clearable placeholder="全部原因" @change="page = 1; load()">
            <el-option v-for="(label, k) in REASON_MAP" :key="k" :value="k" :label="label" />
          </el-select>
          <span class="spacer"></span>
          <span class="tag gray">共 {{ total }} 条</span>
        </div>

        <el-table :data="items" v-loading="loading" stripe>
          <template #empty>
            <el-empty description="暂无反馈" />
          </template>
          <el-table-column prop="id" label="ID" width="54" />
          <el-table-column label="用户" width="110">
            <template #default="{ row }">
              {{ row.username ? `${row.username}（#${row.user_id}）` : `#${row.user_id}` }}
            </template>
          </el-table-column>
          <el-table-column label="评价 / 原因" width="130">
            <template #default="{ row }">
              <div class="rating-cell">
                <el-tag v-if="row.rating === 1" size="small" type="success">👍 点赞</el-tag>
                <el-tag v-else size="small" type="danger">👎 点踩</el-tag>
                <span v-if="row.reason" class="reason-sub">{{ REASON_MAP[row.reason] || row.reason }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="原问题与回答摘要" min-width="240">
            <template #default="{ row }">
              <div class="qa-cell" @click="openDetail(row)">
                <div class="qa-cell-q">{{ row.question || `消息 #${row.message_id}` }}</div>
                <div class="digest">{{ row.answer_digest ? plainAnswer(row.answer_digest) : '—' }}</div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="用户说明" min-width="120">
            <template #default="{ row }">
              <div class="digest">{{ row.comment || '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="处理回复" min-width="130">
            <template #default="{ row }">
              <div class="digest">{{ row.handle_note || '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag size="small" :type="STATUS_MAP[row.status]?.type">{{ STATUS_MAP[row.status]?.label || row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="时间" width="158" />
          <el-table-column label="操作" width="185" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openDetail(row)">详情</el-button>
              <template v-if="row.status === 'open'">
                <el-button link type="success" @click="openQaHandleDialog(row)">处理并回复</el-button>
              </template>
              <template v-else>
                <el-button link type="primary" @click="openQaHandleDialog(row)">修改回复</el-button>
                <el-button
                  link
                  type="warning"
                  :loading="busy === row.id"
                  :disabled="busy !== null && busy !== row.id"
                  @click="reopenQa(row)"
                >重开</el-button>
              </template>
            </template>
          </el-table-column>
        </el-table>

        <div class="pager-row" style="margin-top:14px">
          <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="total"
            :page-sizes="[10, 20, 50]"
            v-model:current-page="page"
            v-model:page-size="size"
            @current-change="goPage"
            @size-change="onSizeChange"
          />
        </div>
      </el-tab-pane>

      <el-tab-pane name="suggestions">
        <template #label>
          <span>用户意见建议</span>
          <span v-if="sOpenCount > 0" class="tab-badge">{{ sOpenCount }}</span>
        </template>

        <div class="page-toolbar">
          <el-select v-model="sFilters.status" class="filter-item" style="width:130px" clearable placeholder="全部状态" @change="onSuggestionFilter">
            <el-option v-for="(v, k) in SUGGESTION_STATUS_MAP" :key="k" :value="k" :label="v.label" />
          </el-select>
          <el-select v-model="sFilters.category" class="filter-item" style="width:130px" clearable placeholder="全部分类" @change="onSuggestionFilter">
            <el-option v-for="(label, k) in SUGGESTION_CATEGORIES" :key="k" :value="k" :label="label" />
          </el-select>
          <span class="spacer"></span>
          <span class="tag gray">共 {{ sTotal }} 条</span>
        </div>

        <el-table :data="sItems" v-loading="sLoading" stripe>
          <template #empty>
            <el-empty description="暂无用户直接提交的意见建议" />
          </template>
          <el-table-column prop="id" label="ID" width="54" />
          <el-table-column label="用户" width="115">
            <template #default="{ row }">
              {{ row.username ? `${row.username}（#${row.user_id}）` : `#${row.user_id}` }}
            </template>
          </el-table-column>
          <el-table-column label="分类" width="92">
            <template #default="{ row }">
              <el-tag size="small" type="primary" effect="plain">{{ suggestionCategoryLabel(row.category) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="意见内容" min-width="200">
            <template #default="{ row }">
              <div class="suggestion-content">{{ row.content }}</div>
            </template>
          </el-table-column>
          <el-table-column label="回复" min-width="150">
            <template #default="{ row }">
              <div class="digest">{{ row.reply || '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag size="small" :type="SUGGESTION_STATUS_MAP[row.status as SuggestionStatus]?.type">
                {{ SUGGESTION_STATUS_MAP[row.status as SuggestionStatus]?.label || row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="提交时间" width="158" />
          <el-table-column label="操作" width="155" fixed="right">
            <template #default="{ row }">
              <template v-if="row.status === 'open'">
                <el-button link type="primary" @click="openSuggestionDialog(row)">处理并回复</el-button>
              </template>
              <template v-else>
                <el-button link type="primary" @click="openSuggestionDialog(row)">修改回复</el-button>
                <el-button
                  link
                  type="warning"
                  :loading="sBusy === row.id"
                  :disabled="sBusy !== null && sBusy !== row.id"
                  @click="reopenSuggestion(row)"
                >重新打开</el-button>
              </template>
            </template>
          </el-table-column>
        </el-table>

        <div class="pager-row" style="margin-top:14px">
          <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="sTotal"
            :page-sizes="[10, 20, 50]"
            v-model:current-page="sPage"
            v-model:page-size="sSize"
            @current-change="goSuggestionPage"
            @size-change="onSuggestionSizeChange"
          />
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 问答反馈详情抽屉 -->
    <el-drawer v-model="detailOpen" title="问答反馈详情" size="540px">
      <template v-if="detailItem">
        <div class="drawer-meta">
          <el-tag v-if="detailItem.rating === 1" size="small" type="success">👍 点赞</el-tag>
          <el-tag v-else size="small" type="danger">👎 点踩</el-tag>
          <el-tag v-if="detailItem.reason" size="small" type="warning" effect="plain">
            {{ REASON_MAP[detailItem.reason] || detailItem.reason }}
          </el-tag>
          <el-tag size="small" :type="STATUS_MAP[detailItem.status || 'open']?.type">
            {{ STATUS_MAP[detailItem.status || 'open']?.label || detailItem.status }}
          </el-tag>
          <span class="drawer-time">
            {{ detailItem.username ? `${detailItem.username}（#${detailItem.user_id}）` : `用户 #${detailItem.user_id}` }}
            · {{ detailItem.created_at }}
          </span>
        </div>

        <div class="drawer-block">
          <div class="drawer-label">用户提问</div>
          <div class="drawer-q">{{ detailItem.question || `（消息 #${detailItem.message_id} 无父问题记录）` }}</div>
        </div>

        <div class="drawer-block">
          <div class="drawer-label">AI 回答全文</div>
          <div class="drawer-a">
            <template v-for="(seg, i) in parseAnswer(detailItem.answer_content || detailItem.answer_digest || '')" :key="i">
              <sup v-if="seg.badge !== undefined" class="cite-mark">{{ seg.badge }}</sup>
              <strong v-else-if="seg.strong">{{ seg.text }}</strong>
              <span v-else>{{ seg.text }}</span>
            </template>
          </div>
        </div>

        <div v-if="detailItem.comment" class="drawer-block">
          <div class="drawer-label">用户补充说明</div>
          <div class="drawer-note">{{ detailItem.comment }}</div>
        </div>

        <div v-if="detailItem.handle_note" class="drawer-block">
          <div class="drawer-label">处理回复</div>
          <div class="drawer-reply">{{ detailItem.handle_note }}</div>
        </div>

        <div class="drawer-actions">
          <el-button
            v-if="detailItem.session_no"
            type="primary"
            plain
            :icon="ChatDotRound"
            @click="goSession(detailItem.session_no)"
          >查看原会话与引用</el-button>
          <el-button type="primary" @click="openQaHandleDialog(detailItem)">
            {{ detailItem.status === 'open' ? '处理并回复' : '修改处理结果' }}
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 问答反馈处理弹窗 -->
    <el-dialog v-model="qaDlg" title="处理问答评价反馈" width="520px">
      <div v-if="qaTarget" class="s-target">
        <div class="s-target-meta">
          <span>{{ qaTarget.rating === 1 ? '👍 点赞' : '👎 点踩' }}</span>
          <span v-if="qaTarget.reason">· {{ REASON_MAP[qaTarget.reason] || qaTarget.reason }}</span>
          <span>· {{ qaTarget.username ? `${qaTarget.username}（#${qaTarget.user_id}）` : `用户 #${qaTarget.user_id}` }}</span>
        </div>
        <div class="s-target-content">{{ qaTarget.question || qaTarget.answer_digest || `消息 #${qaTarget.message_id}` }}</div>
        <div v-if="qaTarget.comment" class="s-target-sub">用户说明：{{ qaTarget.comment }}</div>
      </div>

      <label class="form-label">处理结果</label>
      <el-radio-group v-model="qaForm.status">
        <el-radio value="handled">已处理</el-radio>
        <el-radio value="ignored">已忽略</el-radio>
      </el-radio-group>

      <label class="form-label">处理回复（可选，将同步展示给反馈用户）</label>
      <el-input
        v-model="qaForm.handle_note"
        type="textarea"
        :rows="4"
        maxlength="500"
        show-word-limit
        placeholder="例如：已补录最新监管条文并重建索引，原热点缓存已清理"
      />
      <template #footer>
        <el-button @click="qaDlg = false">取消</el-button>
        <el-button type="primary" :loading="qaSaving" @click="saveQaHandle">确认处理</el-button>
      </template>
    </el-dialog>

    <!-- 用户意见处理弹窗 -->
    <el-dialog v-model="sDlg" title="处理用户意见" width="520px">
      <div v-if="sTarget" class="s-target">
        <div class="s-target-meta">
          <span>{{ SUGGESTION_CATEGORIES[sTarget.category] || sTarget.category }}</span>
          <span>·</span>
          <span>{{ sTarget.username ? `${sTarget.username}（#${sTarget.user_id}）` : `用户 #${sTarget.user_id}` }}</span>
          <span>·</span>
          <span>{{ sTarget.created_at }}</span>
        </div>
        <div class="s-target-content">{{ sTarget.content }}</div>
      </div>
      <label class="form-label">处理结果</label>
      <el-radio-group v-model="sForm.status">
        <el-radio value="handled">已处理</el-radio>
        <el-radio value="ignored">已忽略</el-radio>
      </el-radio-group>
      <label class="form-label">回复用户（可选）</label>
      <el-input
        v-model="sForm.reply"
        type="textarea"
        :rows="4"
        maxlength="1000"
        show-word-limit
        placeholder="填写处理结果或说明，用户会在「意见反馈」页看到"
      />
      <template #footer>
        <el-button @click="sDlg = false">取消</el-button>
        <el-button type="primary" :loading="sSaving" @click="saveSuggestion">确认处理</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  margin-left: 6px;
  border-radius: 4px;
  background: var(--primary);
  color: var(--primary-ink);
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.rating-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.reason-sub {
  font-size: 11.5px;
  color: var(--text-3);
}

.qa-cell {
  cursor: pointer;
}

.qa-cell:hover .qa-cell-q {
  color: var(--primary);
}

.qa-cell-q {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  margin-bottom: 3px;
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.digest {
  max-width: 280px;
  font-size: 12.5px;
  color: var(--text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.suggestion-content {
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-1);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.feedback-tabs {
  margin-top: 4px;
}

.drawer-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}

.drawer-time {
  font-size: 12px;
  color: var(--text-3);
}

.drawer-block {
  margin-top: 14px;
}

.drawer-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-3);
  margin-bottom: 6px;
}

.drawer-q {
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--primary-soft);
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.6;
}

.drawer-a {
  padding: 12px 14px;
  border-radius: 6px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-2);
  white-space: pre-wrap;
  word-break: break-word;
}

.drawer-a strong {
  color: var(--text-1);
}

.cite-mark {
  color: var(--primary);
  font-size: 10px;
  margin: 0 1px;
  vertical-align: super;
  line-height: 0;
}

.drawer-note {
  padding: 9px 12px;
  border-radius: 6px;
  background: var(--highlight-bg);
  border-left: 2px solid var(--primary);
  color: var(--text-1);
  font-size: 13px;
  line-height: 1.65;
}

.drawer-reply {
  padding: 9px 12px;
  border-radius: 6px;
  background: var(--success-soft);
  border-left: 2px solid var(--success);
  color: var(--success);
  font-size: 13px;
  line-height: 1.65;
}

.drawer-actions {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.s-target {
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--surface-2);
  margin-bottom: 4px;
}

.s-target-meta {
  display: flex;
  gap: 6px;
  color: var(--text-3);
  font-size: 12px;
  flex-wrap: wrap;
}

.s-target-content {
  margin-top: 7px;
  color: var(--text-1);
  font-size: 13.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.s-target-sub {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-2);
}

.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 14px 0 6px;
}
</style>
