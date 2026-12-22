<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { feedbackApi, suggestionApi } from '../api'
import { plainAnswer } from '../utils/answerText'
import type {
  FeedbackItem,
  FeedbackStatus,
  SuggestionCategory,
  SuggestionStatus,
  UserSuggestion,
} from '../types'

type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'
type TabKey = 'qa' | 'suggestions'

const tab = ref<TabKey>('qa')
const loading = ref(false)
const items = ref<FeedbackItem[]>([])
const total = ref(0)
const pages = ref(1)
const page = ref(1)
const size = ref(10)
const filters = reactive({ status: '', rating: '', reason: '' })
const busy = ref<number | null>(null)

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

async function updateStatus(row: FeedbackItem, status: FeedbackStatus) {
  if (row.id == null || busy.value !== null) return
  busy.value = row.id
  try {
    await feedbackApi.updateStatus(row.id, { status })
    const text: Record<FeedbackStatus, string> = {
      open: '已恢复为待处理',
      handled: '已标记为已处理',
      ignored: '已忽略该反馈',
    }
    ElMessage.success(text[status])
    await load()
    // 在“待处理”筛选下处理完当前页最后一条时，自动回到上一页。
    if (!items.value.length && page.value > 1) {
      page.value -= 1
      await load()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈状态更新失败')
  } finally {
    busy.value = null
  }
}

// ---------------------------------------------------------------- 用户直接提交的意见与建议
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
    await loadSuggestions()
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
    await loadSuggestions()
  } catch (e: any) {
    ElMessage.error(e?.message || '重新打开失败')
  } finally {
    sBusy.value = null
  }
}

onMounted(() => {
  void Promise.allSettled([load(), loadSuggestions()])
})
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>反馈处理</h1>
        <p>用户点赞 / 点踩记录与直接提交的意见建议，处理并回复</p>
      </div>
      <el-button @click="tab === 'qa' ? load() : loadSuggestions()">刷新</el-button>
    </div>

    <el-tabs v-model="tab" class="feedback-tabs">
      <el-tab-pane label="问答评价反馈" name="qa">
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
          <el-table-column prop="id" label="ID" width="48" />
          <el-table-column label="消息" width="70">
            <template #default="{ row }">#{{ row.message_id }}</template>
          </el-table-column>
          <el-table-column label="用户" width="56">
            <template #default="{ row }">#{{ row.user_id }}</template>
          </el-table-column>
          <el-table-column label="评价" width="90">
            <template #default="{ row }">
              <el-tag v-if="row.rating === 1" size="small" type="success">👍 点赞</el-tag>
              <el-tag v-else size="small" type="danger">👎 点踩</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="原因" width="100">
            <template #default="{ row }">{{ REASON_MAP[row.reason] || row.reason || '—' }}</template>
          </el-table-column>
          <el-table-column label="答案摘要" min-width="130">
            <template #default="{ row }">
              <div class="digest">{{ row.answer_digest ? plainAnswer(row.answer_digest) : '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="说明" width="90">
            <template #default="{ row }">
              <div class="digest">{{ row.comment || '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="78">
            <template #default="{ row }">
              <el-tag size="small" :type="STATUS_MAP[row.status]?.type">{{ STATUS_MAP[row.status]?.label || row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="时间" width="168" />
          <el-table-column label="操作" width="160" fixed="right">
            <template #default="{ row }">
              <template v-if="row.status === 'open'">
                <el-button
                  link
                  type="success"
                  :loading="busy === row.id"
                  :disabled="busy !== null && busy !== row.id"
                  @click="updateStatus(row, 'handled')"
                >标记已处理</el-button>
                <el-button
                  link
                  type="info"
                  :disabled="busy !== null"
                  @click="updateStatus(row, 'ignored')"
                >忽略</el-button>
              </template>
              <el-button
                v-else
                link
                type="warning"
                :loading="busy === row.id"
                :disabled="busy !== null && busy !== row.id"
                @click="updateStatus(row, 'open')"
              >重新打开</el-button>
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

      <el-tab-pane label="用户意见建议" name="suggestions">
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
          <el-table-column prop="id" label="ID" width="48" />
          <el-table-column label="用户" width="110">
            <template #default="{ row }">
              {{ row.username ? `${row.username}（#${row.user_id}）` : `#${row.user_id}` }}
            </template>
          </el-table-column>
          <el-table-column label="分类" width="92">
            <template #default="{ row }">
              <el-tag size="small" type="primary" effect="plain">{{ suggestionCategoryLabel(row.category) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="意见内容" min-width="180">
            <template #default="{ row }">
              <div class="suggestion-content">{{ row.content }}</div>
            </template>
          </el-table-column>
          <el-table-column label="回复" min-width="140">
            <template #default="{ row }">
              <div class="digest">{{ row.reply || '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="78">
            <template #default="{ row }">
              <el-tag size="small" :type="SUGGESTION_STATUS_MAP[row.status as SuggestionStatus]?.type">
                {{ SUGGESTION_STATUS_MAP[row.status as SuggestionStatus]?.label || row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="提交时间" width="158" />
          <el-table-column label="操作" width="150" fixed="right">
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

.s-target {
  padding: 12px 14px;
  border-radius: 8px;
  background: #f7f9fc;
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
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 14px 0 6px;
}
</style>
