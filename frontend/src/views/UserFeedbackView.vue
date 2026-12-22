<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Star, StarFilled } from '@element-plus/icons-vue'
import { qaApi, feedbackApi, favoriteApi, suggestionApi } from '../api'
import { useAuthStore } from '../stores/auth'
import { plainAnswer } from '../utils/answerText'
import type { SuggestionCategory, SuggestionStatus, UserSuggestion } from '../types'

const auth = useAuthStore()

/**
 * 意见反馈（用户侧入口）：
 * 1) 反馈指引；2) 从我的最近问答中直接对答案点赞 / 点踩（与问答页同一接口）。
 */
interface AnswerItem {
  messageId: number
  sessionNo: string
  question: string
  answer: string
  createdAt?: string
  feedbackRating: number | null
  favorited: boolean
}

const loading = ref(false)
const items = ref<AnswerItem[]>([])

const REASONS: Record<string, string> = {
  inaccurate: '答案不准确',
  incomplete: '答案不完整',
  outdated: '条文过时',
  wrong_citation: '引用错误',
  other: '其他',
}

async function load() {
  loading.value = true
  try {
    const data: any = await qaApi.sessions(1, 5, auth.user?.id ? { user_id: auth.user.id } : undefined)
    const sessions: any[] = data.items || []
    const details = await Promise.allSettled(
      sessions.map((s) => qaApi.sessionDetail(s.session_no)),
    )
    const out: AnswerItem[] = []
    details.forEach((d, i) => {
      if (d.status !== 'fulfilled') return
      const msgs: any[] = (d.value as any).messages || (d.value as any).items || []
      let lastQuestion = ''
      msgs.forEach((m) => {
        if (m.role === 'user') {
          lastQuestion = m.content || ''
        } else if (m.role === 'assistant' && m.message_id) {
          out.push({
            messageId: m.message_id,
            sessionNo: sessions[i].session_no,
            question: lastQuestion,
            answer: plainAnswer(m.content).replace(/\s+/g, ' ').slice(0, 160),
            createdAt: m.created_at,
            feedbackRating: m.feedback?.rating ?? null,
            favorited: !!m.favorited,
          })
        }
      })
    })
    items.value = out.slice(0, 12)
  } catch (e: any) {
    ElMessage.error(e?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

// ---------------------------------------------------------------- 反馈提交（与问答页一致）
const dlg = ref(false)
const target = ref<AnswerItem | null>(null)
const form = reactive<{ reason: string; comment: string }>({ reason: '', comment: '' })

async function like(it: AnswerItem) {
  if (it.feedbackRating === 1) {
    await clearFeedback(it)
    return
  }
  try {
    await feedbackApi.submit(it.messageId, { rating: 1 })
    it.feedbackRating = 1
    ElMessage.success('已点赞，感谢反馈')
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

async function clearFeedback(it: AnswerItem) {
  try {
    await feedbackApi.remove(it.messageId)
    it.feedbackRating = null
    ElMessage.success('已取消反馈')
  } catch (e: any) {
    ElMessage.error(e?.message || '取消反馈失败')
  }
}

async function openDislike(it: AnswerItem) {
  // 已点踩时再次点击即撤回；点赞后点击点踩则进入纠错弹窗并覆盖为点踩。
  if (it.feedbackRating === -1) {
    await clearFeedback(it)
    return
  }
  target.value = it
  form.reason = ''
  form.comment = ''
  dlg.value = true
}

async function submitDislike() {
  const it = target.value
  if (!it) return
  try {
    await feedbackApi.submit(it.messageId, {
      rating: -1,
      reason: form.reason || undefined,
      comment: form.comment || undefined,
    })
    it.feedbackRating = -1
    dlg.value = false
    ElMessage.success('反馈已提交，我们会持续改进')
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

async function toggleFavorite(it: AnswerItem) {
  try {
    if (it.favorited) {
      await favoriteApi.remove(it.messageId)
      it.favorited = false
    } else {
      await favoriteApi.add(it.messageId)
      it.favorited = true
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  }
}

// ---------------------------------------------------------------- 直接提意见（不依附某条回答）
const SUGGESTION_CATEGORIES: Record<SuggestionCategory, string> = {
  feature: '功能建议',
  content: '内容纠错',
  experience: '使用体验',
  other: '其他',
}
const SUGGESTION_STATUS: Record<SuggestionStatus, { label: string; type: 'warning' | 'success' | 'info' }> = {
  open: { label: '待处理', type: 'warning' },
  handled: { label: '已处理', type: 'success' },
  ignored: { label: '已忽略', type: 'info' },
}
const suggestionLoading = ref(false)
const suggestionSubmitting = ref(false)
const suggestions = ref<UserSuggestion[]>([])
const suggestionTotal = ref(0)
const suggestionForm = reactive<{ category: SuggestionCategory; content: string }>({
  category: 'feature',
  content: '',
})

async function loadSuggestions() {
  suggestionLoading.value = true
  try {
    const data = await suggestionApi.mine(1, 5)
    suggestions.value = data.items || []
    suggestionTotal.value = data.total || 0
  } catch (e: any) {
    ElMessage.error(e?.message || '我的意见加载失败')
  } finally {
    suggestionLoading.value = false
  }
}

async function submitSuggestion() {
  const content = suggestionForm.content.trim()
  if (content.length < 2) {
    ElMessage.warning('请至少输入 2 个字的意见内容')
    return
  }
  if (suggestionSubmitting.value) return
  suggestionSubmitting.value = true
  try {
    await suggestionApi.create({ category: suggestionForm.category, content })
    suggestionForm.content = ''
    ElMessage.success('意见已提交，感谢你的反馈')
    await loadSuggestions()
  } catch (e: any) {
    ElMessage.error(e?.message || '提交失败')
  } finally {
    suggestionSubmitting.value = false
  }
}

function suggestionStatusLabel(status: SuggestionStatus): string {
  return SUGGESTION_STATUS[status]?.label || status
}

onMounted(() => {
  void Promise.allSettled([load(), loadSuggestions()])
})
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>意见反馈</h1>
        <p>对答案质量点赞 / 点踩，也可以直接向团队提出意见和建议；再次点击已选评价可撤回</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="panel guide-panel">
      <div class="guide-step">
        <div class="guide-num">1</div>
        <div>
          <div class="guide-title">在「智能问答」中提问</div>
          <div class="guide-desc">系统基于制度知识库生成带引用出处的答案</div>
        </div>
      </div>
      <div class="guide-step">
        <div class="guide-num">2</div>
        <div>
          <div class="guide-title">对答案点赞 / 点踩</div>
          <div class="guide-desc">答案下方有点赞、点踩与收藏按钮；也可在本页快捷操作，再次点击已选评价可撤回</div>
        </div>
      </div>
      <div class="guide-step">
        <div class="guide-num">3</div>
        <div>
          <div class="guide-title">直接提意见或补充说明</div>
          <div class="guide-desc">点踩可填写原因；不针对单条回答的问题，可直接在下方窗口提交给团队</div>
        </div>
      </div>
    </div>

    <div class="direct-grid">
      <div class="panel direct-panel">
        <div class="direct-head">
          <div>
            <h2>直接提意见</h2>
            <p>不依附于某一条回答，也可以把功能需求、内容纠错或使用体验直接告诉我们。</p>
          </div>
          <span class="direct-chip">直达管理员</span>
        </div>
        <div class="direct-row">
          <el-select v-model="suggestionForm.category" style="width: 150px">
            <el-option v-for="(label, key) in SUGGESTION_CATEGORIES" :key="key" :value="key" :label="label" />
          </el-select>
          <span class="direct-count">{{ suggestionForm.content.length }} / 1000</span>
        </div>
        <el-input
          v-model="suggestionForm.content"
          type="textarea"
          :rows="4"
          maxlength="1000"
          resize="none"
          placeholder="请描述你遇到的问题、希望增加的功能或任何建议（2~1000 字）…"
        />
        <div class="direct-foot">
          <span>提交后可在右侧查看处理进度；被处理/忽略时会显示管理员回复。</span>
          <el-button
            type="primary"
            :loading="suggestionSubmitting"
            :disabled="suggestionForm.content.trim().length < 2"
            @click="submitSuggestion"
          >提交意见</el-button>
        </div>
      </div>

      <div class="panel mine-panel">
        <div class="mine-head">
          <h2>我的意见记录</h2>
          <span>共 {{ suggestionTotal }} 条</span>
        </div>
        <div v-if="suggestionLoading && !suggestions.length" class="mine-empty">加载中…</div>
        <div v-else-if="!suggestions.length" class="mine-empty">还没有直接提交过意见</div>
        <div v-else class="mine-list">
          <div v-for="s in suggestions" :key="s.id" class="mine-item">
            <div class="mine-meta">
              <span class="mine-category">{{ SUGGESTION_CATEGORIES[s.category] || s.category }}</span>
              <el-tag size="small" :type="SUGGESTION_STATUS[s.status]?.type || 'info'">
                {{ suggestionStatusLabel(s.status) }}
              </el-tag>
              <span class="mine-time">{{ s.created_at }}</span>
            </div>
            <div class="mine-content">{{ s.content }}</div>
            <div v-if="s.reply" class="mine-reply"><b>管理员回复：</b>{{ s.reply }}</div>
          </div>
        </div>
        <div v-if="suggestionTotal > suggestions.length" class="mine-more">仅显示最近 {{ suggestions.length }} 条</div>
      </div>
    </div>

    <h3 class="panel-title" style="margin: 22px 0 10px">我的最近问答 · 快捷反馈</h3>

    <div v-if="loading" class="empty-state">加载中…</div>
    <el-empty v-else-if="!items.length" description="暂无问答记录，先去「智能问答」提问吧" />

    <div v-else class="fb-list">
      <div v-for="it in items" :key="it.messageId" class="panel fb-card">
        <div class="fb-q">{{ it.question || '（未命名问题）' }}</div>
        <div class="fb-a">{{ it.answer }}…</div>
        <div class="fb-foot">
          <span class="fb-time">{{ it.createdAt || '' }}</span>
          <span class="spacer"></span>
          <span v-if="it.feedbackRating === 1" class="done-tip">已点赞</span>
          <span v-else-if="it.feedbackRating === -1" class="done-tip">已反馈</span>
          <el-button
            size="small"
            :type="it.feedbackRating === 1 ? 'primary' : 'default'"
            :title="it.feedbackRating === 1 ? '取消点赞' : '点赞'"
            @click="like(it)"
          >👍 点赞</el-button>
          <el-button
            size="small"
            :type="it.feedbackRating === -1 ? 'primary' : 'default'"
            :title="it.feedbackRating === -1 ? '取消点踩' : '点踩'"
            @click="openDislike(it)"
          >👎 点踩</el-button>
          <el-button
            size="small"
            :type="it.favorited ? 'warning' : 'default'"
            :icon="it.favorited ? StarFilled : Star"
            @click="toggleFavorite(it)"
          >{{ it.favorited ? '已收藏' : '收藏' }}</el-button>
        </div>
      </div>
    </div>

    <el-dialog v-model="dlg" title="点踩反馈" width="480px">
      <label class="form-label">问题原因</label>
      <el-select v-model="form.reason" style="width: 100%" placeholder="请选择（可选）">
        <el-option v-for="(label, k) in REASONS" :key="k" :value="k" :label="label" />
      </el-select>
      <label class="form-label">补充说明</label>
      <el-input v-model="form.comment" type="textarea" :rows="4" placeholder="可选，说明答案哪里有问题" />
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" @click="submitDislike">提交反馈</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.guide-panel {
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
}

.guide-step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  flex: 1;
  min-width: 220px;
}

.guide-num {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--primary);
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.guide-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
}

.guide-desc {
  margin-top: 3px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 1.6;
}

.direct-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(300px, 1fr);
  gap: 14px;
  margin-top: 14px;
  align-items: stretch;
}

.direct-panel,
.mine-panel {
  padding: 18px 20px;
}

.direct-head,
.mine-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.direct-head h2,
.mine-head h2 {
  margin: 0;
  font-size: 16px;
  color: var(--text-1);
}

.direct-head p {
  margin: 5px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.65;
}

.direct-chip {
  flex-shrink: 0;
  padding: 3px 9px;
  border-radius: 999px;
  background: #eef4ff;
  color: #2f62cc;
  font-size: 11.5px;
}

.direct-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 14px 0 8px;
}

.direct-count {
  color: var(--text-3);
  font-size: 12px;
}

.direct-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.6;
}

.direct-foot .el-button {
  flex-shrink: 0;
}

.mine-head {
  align-items: center;
}

.mine-head span {
  color: var(--text-3);
  font-size: 12px;
}

.mine-empty {
  display: flex;
  min-height: 165px;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
  font-size: 12.5px;
  text-align: center;
}

.mine-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 260px;
  overflow-y: auto;
}

.mine-item {
  padding: 9px 11px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fbfcff;
}

.mine-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.mine-category {
  font-weight: 600;
  color: var(--text-1);
}

.mine-time {
  margin-left: auto;
  color: var(--text-3);
  font-size: 11px;
  white-space: nowrap;
}

.mine-content {
  margin-top: 6px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--text-2);
  overflow-wrap: anywhere;
}

.mine-reply {
  margin-top: 6px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #eef8f1;
  color: #25673a;
  font-size: 12px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.mine-more {
  margin-top: 8px;
  font-size: 11.5px;
  color: var(--text-3);
  text-align: right;
}

@media (max-width: 980px) {
  .direct-grid {
    grid-template-columns: 1fr;
  }
}

.fb-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 900px;
}

.fb-q {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
}

.fb-a {
  margin-top: 6px;
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.fb-foot {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.fb-time {
  font-size: 11.5px;
  color: var(--text-3);
}

.spacer {
  flex: 1;
}

.done-tip {
  font-size: 12px;
  color: var(--text-3);
}

.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 12px 0 6px;
}

.form-label:first-child {
  margin-top: 0;
}
</style>
