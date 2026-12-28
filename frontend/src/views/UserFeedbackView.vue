<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ChatDotRound,
  Delete,
  Refresh,
  Star,
  StarFilled,
} from '@element-plus/icons-vue'
import { qaApi, feedbackApi, favoriteApi, suggestionApi } from '../api'
import { useAuthStore } from '../stores/auth'
import { plainAnswer } from '../utils/answerText'
import type {
  FeedbackItem,
  FeedbackStatus,
  SuggestionCategory,
  SuggestionStatus,
  UserSuggestion,
} from '../types'

const router = useRouter()
const auth = useAuthStore()

// ================================================================ 最近问答快捷反馈
interface AnswerItem {
  messageId: number
  sessionNo: string
  question: string
  answer: string
  createdAt?: string
  feedbackRating: number | null
  feedbackReason?: string | null
  feedbackComment?: string | null
  feedbackStatus?: FeedbackStatus | null
  feedbackHandleNote?: string | null
  feedbackHandledAt?: string | null
  favorited: boolean
}

const loading = ref(false)
const items = ref<AnswerItem[]>([])
const qaFilter = ref<'all' | 'unrated' | 'dislike' | 'like'>('all')

const REASONS: Record<string, string> = {
  inaccurate: '答案不准确',
  incomplete: '答案不完整',
  outdated: '条文过时',
  wrong_citation: '引用错误',
  other: '其他',
}

const STATUS_META: Record<string, { label: string; type: 'warning' | 'success' | 'info' }> = {
  open: { label: '待处理', type: 'warning' },
  handled: { label: '已处理', type: 'success' },
  ignored: { label: '已忽略', type: 'info' },
}

const filteredItems = computed(() => {
  if (qaFilter.value === 'unrated') return items.value.filter((i) => i.feedbackRating == null)
  if (qaFilter.value === 'dislike') return items.value.filter((i) => i.feedbackRating === -1)
  if (qaFilter.value === 'like') return items.value.filter((i) => i.feedbackRating === 1)
  return items.value
})

const qaCounts = computed(() => ({
  all: items.value.length,
  unrated: items.value.filter((i) => i.feedbackRating == null).length,
  dislike: items.value.filter((i) => i.feedbackRating === -1).length,
  like: items.value.filter((i) => i.feedbackRating === 1).length,
}))

async function load() {
  loading.value = true
  try {
    const data: any = await qaApi.sessions(1, 8, auth.user?.id ? { user_id: auth.user.id } : undefined)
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
          const fb = m.feedback
          out.push({
            messageId: m.message_id,
            sessionNo: sessions[i].session_no,
            question: lastQuestion,
            answer: plainAnswer(m.content).replace(/\s+/g, ' ').trim(),
            createdAt: m.created_at,
            feedbackRating: fb?.rating ?? null,
            feedbackReason: fb?.reason ?? null,
            feedbackComment: fb?.comment ?? null,
            feedbackStatus: fb?.status ?? null,
            feedbackHandleNote: fb?.handle_note ?? null,
            feedbackHandledAt: fb?.handled_at ?? null,
            favorited: !!m.favorited,
          })
        }
      })
    })
    items.value = out.slice(0, 18)
  } catch (e: any) {
    ElMessage.error(e?.message || '加载最近问答失败')
  } finally {
    loading.value = false
  }
}

// ---------------------------------------------------------------- 点赞 / 点踩
const dlg = ref(false)
const target = ref<AnswerItem | null>(null)
const form = reactive<{ reason: string; comment: string }>({ reason: '', comment: '' })
const dislikeSubmitting = ref(false)

async function like(it: AnswerItem) {
  if (it.feedbackRating === 1) {
    await clearFeedback(it)
    return
  }
  try {
    await feedbackApi.submit(it.messageId, { rating: 1 })
    it.feedbackRating = 1
    it.feedbackReason = null
    it.feedbackComment = null
    it.feedbackStatus = 'open'
    it.feedbackHandleNote = null
    it.feedbackHandledAt = null
    ElMessage.success('已点赞，感谢反馈')
    void loadMyFeedbacks()
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

async function clearFeedback(it: AnswerItem) {
  try {
    await feedbackApi.remove(it.messageId)
    it.feedbackRating = null
    it.feedbackReason = null
    it.feedbackComment = null
    it.feedbackStatus = null
    it.feedbackHandleNote = null
    it.feedbackHandledAt = null
    ElMessage.success('已撤回评价')
    void loadMyFeedbacks()
  } catch (e: any) {
    ElMessage.error(e?.message || '撤回失败')
  }
}

async function openDislike(it: AnswerItem) {
  if (it.feedbackRating === -1) {
    await clearFeedback(it)
    return
  }
  target.value = it
  form.reason = 'inaccurate'
  form.comment = ''
  dlg.value = true
}

async function submitDislike() {
  const it = target.value
  if (!it || dislikeSubmitting.value) return
  dislikeSubmitting.value = true
  try {
    await feedbackApi.submit(it.messageId, {
      rating: -1,
      reason: form.reason || undefined,
      comment: form.comment.trim() || undefined,
    })
    it.feedbackRating = -1
    it.feedbackReason = form.reason || null
    it.feedbackComment = form.comment.trim() || null
    it.feedbackStatus = 'open'
    it.feedbackHandleNote = null
    it.feedbackHandledAt = null
    dlg.value = false
    ElMessage.success('反馈已提交，已自动失效该问题的热点缓存')
    void loadMyFeedbacks()
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  } finally {
    dislikeSubmitting.value = false
  }
}

async function toggleFavorite(it: AnswerItem) {
  try {
    if (it.favorited) {
      await favoriteApi.remove(it.messageId)
      it.favorited = false
      ElMessage.success('已取消收藏')
    } else {
      await favoriteApi.add(it.messageId)
      it.favorited = true
      ElMessage.success('已加入「我的收藏」')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  }
}

function goSession(sessionNo: string) {
  router.push({ name: 'chat-session', params: { sessionNo } })
}

const recordTab = ref<'qa' | 'suggestion'>('qa')

// ================================================================ 我的问答反馈记录（全量历史，不受最近8个会话限制）
const myFbLoading = ref(false)
const myFeedbacks = ref<FeedbackItem[]>([])
const myFbTotal = ref(0)
const myFbPage = ref(1)
const myFbSize = 5
const myFbStatusFilter = ref<'' | FeedbackStatus>('')
const myFbCounts = ref<{ open: number; handled: number; ignored: number }>({
  open: 0,
  handled: 0,
  ignored: 0,
})

const myFbTotalAll = computed(
  () => myFbCounts.value.open + myFbCounts.value.handled + myFbCounts.value.ignored,
)

async function loadMyFeedbacks() {
  myFbLoading.value = true
  try {
    const data = await feedbackApi.mine(
      myFbPage.value,
      myFbSize,
      myFbStatusFilter.value || undefined,
    )
    myFeedbacks.value = data.items || []
    myFbTotal.value = data.total || 0
    if (data.status_counts) {
      myFbCounts.value = {
        open: Number(data.status_counts.open || 0),
        handled: Number(data.status_counts.handled || 0),
        ignored: Number(data.status_counts.ignored || 0),
      }
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '问答反馈记录加载失败')
  } finally {
    myFbLoading.value = false
  }
}

function setMyFbStatus(st: '' | FeedbackStatus) {
  myFbStatusFilter.value = st
  myFbPage.value = 1
  loadMyFeedbacks()
}

// ================================================================ 直接提意见 & 跟踪
const SUGGESTION_CATEGORIES: Array<{ key: SuggestionCategory; label: string }> = [
  { key: 'feature', label: '功能建议' },
  { key: 'content', label: '内容纠错' },
  { key: 'experience', label: '使用体验' },
  { key: 'other', label: '其他' },
]

const CATEGORY_LABEL_MAP: Record<SuggestionCategory, string> = {
  feature: '功能建议',
  content: '内容纠错',
  experience: '使用体验',
  other: '其他',
}

const QUICK_TEMPLATES: Array<{ label: string; category: SuggestionCategory; text: string }> = [
  {
    label: '补充监管新规',
    category: 'content',
    text: '建议补充以下现行金融监管制度文件：\n- 制度名称：\n- 发文机关/文号：\n- 涉及业务场景：',
  },
  {
    label: '条文引用偏差',
    category: 'content',
    text: '在提问某制度要点时，引用条文存在偏差或过时：\n- 提问内容：\n- 期望命中条文：',
  },
  {
    label: '功能 / 交互建议',
    category: 'feature',
    text: '希望在以下页面优化交互体验：\n- 所在页面：\n- 建议改动：',
  },
]

const suggestionLoading = ref(false)
const suggestionSubmitting = ref(false)
const suggestions = ref<UserSuggestion[]>([])
const suggestionTotal = ref(0)
const suggestionPage = ref(1)
const suggestionSize = 5
const suggestionStatusFilter = ref<'' | SuggestionStatus>('')
const statusCounts = ref<{ open: number; handled: number; ignored: number }>({
  open: 0,
  handled: 0,
  ignored: 0,
})

const suggestionTotalAll = computed(
  () => statusCounts.value.open + statusCounts.value.handled + statusCounts.value.ignored,
)

const suggestionForm = reactive<{ category: SuggestionCategory; content: string }>({
  category: 'feature',
  content: '',
})

function applyTemplate(tpl: { category: SuggestionCategory; text: string }) {
  suggestionForm.category = tpl.category
  suggestionForm.content = tpl.text
}

async function loadSuggestions() {
  suggestionLoading.value = true
  try {
    const data = await suggestionApi.mine(
      suggestionPage.value,
      suggestionSize,
      suggestionStatusFilter.value || undefined,
    )
    suggestions.value = data.items || []
    suggestionTotal.value = data.total || 0
    if (data.status_counts) {
      statusCounts.value = {
        open: Number(data.status_counts.open || 0),
        handled: Number(data.status_counts.handled || 0),
        ignored: Number(data.status_counts.ignored || 0),
      }
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '我的意见加载失败')
  } finally {
    suggestionLoading.value = false
  }
}

function setSuggestionStatus(st: '' | SuggestionStatus) {
  suggestionStatusFilter.value = st
  suggestionPage.value = 1
  loadSuggestions()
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
    suggestionStatusFilter.value = ''
    suggestionPage.value = 1
    recordTab.value = 'suggestion'
    ElMessage.success('意见已提交，感谢反馈')
    await loadSuggestions()
  } catch (e: any) {
    ElMessage.error(e?.message || '提交失败')
  } finally {
    suggestionSubmitting.value = false
  }
}

async function withdrawSuggestion(s: UserSuggestion) {
  const ok = await ElMessageBox.confirm('确定撤回这条待处理的意见吗？', '撤回确认', {
    type: 'warning',
  })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await suggestionApi.remove(s.id)
    if (suggestions.value.length === 1 && suggestionPage.value > 1) {
      suggestionPage.value -= 1
    }
    ElMessage.success('已撤回')
    await loadSuggestions()
  } catch (e: any) {
    ElMessage.error(e?.message || '撤回失败')
  }
}

const totalOpenAll = computed(() => statusCounts.value.open + myFbCounts.value.open)
const totalHandledAll = computed(() => statusCounts.value.handled + myFbCounts.value.handled)

async function refreshAll() {
  await Promise.allSettled([load(), loadSuggestions(), loadMyFeedbacks()])
  // 若问答反馈为空但有直接意见，自动切到直接意见 Tab
  if (myFbTotalAll.value === 0 && suggestionTotalAll.value > 0) {
    recordTab.value = 'suggestion'
  }
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <section class="feedback-page">
    <header class="doc-header">
      <div>
        <h1>意见反馈</h1>
        <p>提交产品与法规库建议、追踪处理回复，或对近期问答质量进行快捷评价与纠错</p>
      </div>
      <el-button :icon="Refresh" @click="refreshAll">刷新</el-button>
    </header>

    <!-- 轻量概览指标条 -->
    <div class="kpi-strip">
      <div class="panel kpi-card">
        <span class="kpi-label">待处理反馈（意见 + 问答）</span>
        <strong class="kpi-val warn">{{ totalOpenAll }}</strong>
      </div>
      <div class="panel kpi-card">
        <span class="kpi-label">已回复 / 已处理</span>
        <strong class="kpi-val ok">{{ totalHandledAll }}</strong>
      </div>
      <div class="panel kpi-card">
        <span class="kpi-label">近期问答评价</span>
        <strong class="kpi-val">{{ qaCounts.like + qaCounts.dislike }} / {{ qaCounts.all }}</strong>
      </div>
    </div>

    <!-- 上半区：左提交意见 + 右我的意见记录（带状态筛选与分页） -->
    <div class="direct-grid">
      <div class="panel direct-panel">
        <div class="section-head">
          <div>
            <h2>直接提意见</h2>
            <p>功能需求、法规库缺漏或使用体验问题，提交后直达管理员并在此追踪回复</p>
          </div>
          <span class="direct-chip">直达团队</span>
        </div>

        <div class="category-row">
          <div class="pill-group">
            <button
              v-for="cat in SUGGESTION_CATEGORIES"
              :key="cat.key"
              type="button"
              class="pill"
              :class="{ active: suggestionForm.category === cat.key }"
              @click="suggestionForm.category = cat.key"
            >{{ cat.label }}</button>
          </div>
          <span class="direct-count">{{ suggestionForm.content.length }} / 1000</span>
        </div>

        <div class="tpl-row">
          <span class="tpl-label">快捷模板：</span>
          <button
            v-for="tpl in QUICK_TEMPLATES"
            :key="tpl.label"
            type="button"
            class="tpl-chip"
            @click="applyTemplate(tpl)"
          >+ {{ tpl.label }}</button>
        </div>

        <el-input
          v-model="suggestionForm.content"
          type="textarea"
          :rows="5"
          maxlength="1000"
          resize="none"
          placeholder="请描述你遇到的问题、需要补充的金融法规或希望改进的功能（2~1000 字）…"
        />

        <div class="direct-foot">
          <span>待处理状态下支持随时撤回；处理完成后右侧将展示管理员回复。</span>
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
          <h2>处理进度与回复</h2>
          <div class="record-tabs">
            <button
              type="button"
              class="record-tab"
              :class="{ active: recordTab === 'qa' }"
              @click="recordTab = 'qa'"
            >
              问答反馈 {{ myFbTotalAll }}
              <span v-if="myFbCounts.handled > 0" class="replied-dot" title="已有已处理/回复"></span>
            </button>
            <button
              type="button"
              class="record-tab"
              :class="{ active: recordTab === 'suggestion' }"
              @click="recordTab = 'suggestion'"
            >
              直接意见 {{ suggestionTotalAll }}
              <span v-if="statusCounts.handled > 0" class="replied-dot" title="已有已处理/回复"></span>
            </button>
          </div>
        </div>

        <!-- Tab 1: 我的问答反馈记录（含点赞/点踩与管理员回复） -->
        <template v-if="recordTab === 'qa'">
          <div class="mine-filters">
            <button class="pill small" :class="{ active: myFbStatusFilter === '' }" @click="setMyFbStatus('')">
              全部 {{ myFbTotalAll }}
            </button>
            <button class="pill small" :class="{ active: myFbStatusFilter === 'handled' }" @click="setMyFbStatus('handled')">
              已处理 {{ myFbCounts.handled }}
            </button>
            <button class="pill small" :class="{ active: myFbStatusFilter === 'open' }" @click="setMyFbStatus('open')">
              待处理 {{ myFbCounts.open }}
            </button>
            <button class="pill small" :class="{ active: myFbStatusFilter === 'ignored' }" @click="setMyFbStatus('ignored')">
              已忽略 {{ myFbCounts.ignored }}
            </button>
          </div>

          <div v-if="myFbLoading && !myFeedbacks.length" class="mine-empty">加载中…</div>
          <div v-else-if="!myFeedbacks.length" class="mine-empty">
            {{ myFbStatusFilter ? '当前状态下暂无问答反馈记录' : '还没有对问答点过赞或点过踩' }}
          </div>
          <div v-else class="mine-list">
            <div v-for="fb in myFeedbacks" :key="fb.id" class="mine-item">
              <div class="mine-meta">
                <el-tag size="small" :type="fb.rating === 1 ? 'success' : 'danger'" effect="plain">
                  {{ fb.rating === 1 ? '👍 点赞' : '👎 点踩' }}
                </el-tag>
                <el-tag v-if="fb.reason" size="small" type="info" effect="plain">
                  {{ REASONS[fb.reason] || fb.reason }}
                </el-tag>
                <el-tag size="small" :type="STATUS_META[fb.status || 'open']?.type || 'info'">
                  {{ STATUS_META[fb.status || 'open']?.label || fb.status }}
                </el-tag>
                <span class="mine-time">{{ fb.handled_at || fb.created_at }}</span>
                <el-button
                  v-if="fb.session_no"
                  size="small"
                  link
                  type="primary"
                  @click="goSession(fb.session_no)"
                >原对话</el-button>
              </div>
              <div class="mine-q">{{ fb.question || (fb.answer_digest ? plainAnswer(fb.answer_digest) : `消息 #${fb.message_id}`) }}</div>
              <div v-if="fb.comment" class="mine-comment">我的说明：{{ fb.comment }}</div>
              <div v-if="fb.handle_note" class="mine-reply">
                <div class="mine-reply-head">
                  <strong>管理员回复</strong>
                  <span v-if="fb.handled_at">{{ fb.handled_at }}</span>
                </div>
                <div>{{ fb.handle_note }}</div>
              </div>
              <div v-else-if="fb.status === 'handled'" class="mine-reply">
                <strong>管理员已处理</strong>
                <span v-if="fb.handled_at">（{{ fb.handled_at }}）</span>
              </div>
            </div>
          </div>

          <div v-if="myFbTotal > myFbSize" class="mine-pager">
            <el-pagination
              small
              background
              layout="prev, pager, next"
              :total="myFbTotal"
              :page-size="myFbSize"
              v-model:current-page="myFbPage"
              @current-change="loadMyFeedbacks"
            />
          </div>
        </template>

        <!-- Tab 2: 我的直接意见记录 -->
        <template v-else>
          <div class="mine-filters">
            <button class="pill small" :class="{ active: suggestionStatusFilter === '' }" @click="setSuggestionStatus('')">
              全部 {{ suggestionTotalAll }}
            </button>
            <button class="pill small" :class="{ active: suggestionStatusFilter === 'open' }" @click="setSuggestionStatus('open')">
              待处理 {{ statusCounts.open }}
            </button>
            <button class="pill small" :class="{ active: suggestionStatusFilter === 'handled' }" @click="setSuggestionStatus('handled')">
              已处理 {{ statusCounts.handled }}
            </button>
            <button class="pill small" :class="{ active: suggestionStatusFilter === 'ignored' }" @click="setSuggestionStatus('ignored')">
              已忽略 {{ statusCounts.ignored }}
            </button>
          </div>

          <div v-if="suggestionLoading && !suggestions.length" class="mine-empty">加载中…</div>
          <div v-else-if="!suggestions.length" class="mine-empty">
            {{ suggestionStatusFilter ? '当前状态下暂无意见记录' : '还没有提交过意见，可在左侧填写' }}
          </div>
          <div v-else class="mine-list">
            <div v-for="s in suggestions" :key="s.id" class="mine-item">
              <div class="mine-meta">
                <span class="mine-category">{{ CATEGORY_LABEL_MAP[s.category] || s.category }}</span>
                <el-tag size="small" :type="STATUS_META[s.status]?.type || 'info'">
                  {{ STATUS_META[s.status]?.label || s.status }}
                </el-tag>
                <span class="mine-time">{{ s.created_at }}</span>
                <el-button
                  v-if="s.status === 'open'"
                  size="small"
                  link
                  type="danger"
                  :icon="Delete"
                  @click="withdrawSuggestion(s)"
                >撤回</el-button>
              </div>
              <div class="mine-content">{{ s.content }}</div>
              <div v-if="s.reply" class="mine-reply">
                <div class="mine-reply-head">
                  <strong>管理员回复</strong>
                  <span v-if="s.handled_at">{{ s.handled_at }}</span>
                </div>
                <div>{{ s.reply }}</div>
              </div>
            </div>
          </div>

          <div v-if="suggestionTotal > suggestionSize" class="mine-pager">
            <el-pagination
              small
              background
              layout="prev, pager, next"
              :total="suggestionTotal"
              :page-size="suggestionSize"
              v-model:current-page="suggestionPage"
              @current-change="loadSuggestions"
            />
          </div>
        </template>
      </div>
    </div>

    <!-- 下半区：最近问答 · 快捷反馈（全宽双列卡片） -->
    <div class="qa-section">
      <div class="qa-section-head">
        <div>
          <h3 class="panel-title">我的最近问答 · 快捷反馈</h3>
          <span class="qa-sub">对回答点赞、点踩纠错或收藏，再次点击已选评价可撤回</span>
        </div>
        <div class="pill-group">
          <button class="pill small" :class="{ active: qaFilter === 'all' }" @click="qaFilter = 'all'">
            全部 {{ qaCounts.all }}
          </button>
          <button class="pill small" :class="{ active: qaFilter === 'unrated' }" @click="qaFilter = 'unrated'">
            待评价 {{ qaCounts.unrated }}
          </button>
          <button class="pill small" :class="{ active: qaFilter === 'dislike' }" @click="qaFilter = 'dislike'">
            已点踩 {{ qaCounts.dislike }}
          </button>
          <button class="pill small" :class="{ active: qaFilter === 'like' }" @click="qaFilter = 'like'">
            已点赞 {{ qaCounts.like }}
          </button>
        </div>
      </div>

      <div v-if="loading" class="empty-tip">加载中…</div>
      <el-empty
        v-else-if="!filteredItems.length"
        :description="items.length ? '当前筛选下暂无问答记录' : '暂无问答记录，先去「智能问答」提问吧'"
      >
        <el-button v-if="!items.length" type="primary" @click="router.push({ name: 'chat' })">前往智能问答</el-button>
      </el-empty>

      <div v-else class="fb-grid">
        <article v-for="it in filteredItems" :key="it.messageId" class="panel fb-card">
          <div class="fb-head">
            <div class="fb-q" :title="it.question">{{ it.question || '（未命名问题）' }}</div>
            <el-button size="small" link type="primary" :icon="ChatDotRound" @click="goSession(it.sessionNo)">
              原对话
            </el-button>
          </div>

          <div class="fb-a">{{ it.answer }}</div>

          <!-- 反馈跟踪条（无论点赞还是点踩，只要有处理状态或管理员回复即完整展示） -->
          <div
            v-if="
              it.feedbackRating === -1 ||
              (it.feedbackRating === 1 &&
                (it.feedbackStatus === 'handled' || it.feedbackStatus === 'ignored' || !!it.feedbackHandleNote))
            "
            class="fb-track"
          >
            <div class="fb-track-top">
              <span class="fb-track-label">{{ it.feedbackRating === 1 ? '点赞反馈' : '我的纠错' }}</span>
              <el-tag v-if="it.feedbackReason" size="small" type="danger" effect="plain">
                {{ REASONS[it.feedbackReason] || it.feedbackReason }}
              </el-tag>
              <el-tag
                v-if="it.feedbackStatus"
                size="small"
                :type="STATUS_META[it.feedbackStatus]?.type || 'info'"
              >{{ STATUS_META[it.feedbackStatus]?.label || it.feedbackStatus }}</el-tag>
            </div>
            <div v-if="it.feedbackComment" class="fb-track-comment">{{ it.feedbackComment }}</div>
            <div v-if="it.feedbackHandleNote" class="fb-track-reply">
              <strong>管理员回复：</strong>{{ it.feedbackHandleNote }}
              <span v-if="it.feedbackHandledAt" class="fb-track-time">（{{ it.feedbackHandledAt }}）</span>
            </div>
          </div>

          <div class="fb-foot">
            <span class="fb-time">{{ it.createdAt || '' }}</span>
            <div class="fb-actions">
              <el-button
                size="small"
                :type="it.feedbackRating === 1 ? 'primary' : 'default'"
                :plain="it.feedbackRating !== 1"
                :title="it.feedbackRating === 1 ? '点击撤回点赞' : '点赞'"
                @click="like(it)"
              >👍 {{ it.feedbackRating === 1 ? '已点赞' : '点赞' }}</el-button>
              <el-button
                size="small"
                :type="it.feedbackRating === -1 ? 'danger' : 'default'"
                :plain="it.feedbackRating !== -1"
                :title="it.feedbackRating === -1 ? '点击撤回点踩' : '点踩纠错'"
                @click="openDislike(it)"
              >👎 {{ it.feedbackRating === -1 ? '已点踩' : '点踩' }}</el-button>
              <el-button
                size="small"
                :type="it.favorited ? 'warning' : 'default'"
                plain
                :icon="it.favorited ? StarFilled : Star"
                @click="toggleFavorite(it)"
              >{{ it.favorited ? '已收藏' : '收藏' }}</el-button>
            </div>
          </div>
        </article>
      </div>
    </div>

    <!-- 点踩纠错弹窗 -->
    <el-dialog v-model="dlg" title="点踩纠错反馈" width="500px">
      <div v-if="target" class="dlg-question">{{ target.question }}</div>

      <label class="form-label">问题原因</label>
      <div class="reason-pills">
        <button
          v-for="(label, k) in REASONS"
          :key="k"
          type="button"
          class="pill"
          :class="{ active: form.reason === k }"
          @click="form.reason = k"
        >{{ label }}</button>
      </div>

      <label class="form-label">补充说明（可选）</label>
      <el-input
        v-model="form.comment"
        type="textarea"
        :rows="4"
        maxlength="1000"
        show-word-limit
        placeholder="请说明答案哪里不准确、漏了哪条规定，或应引用哪份文件"
      />
      <p class="dlg-hint">提交点踩后将自动失效该问题的热点缓存，避免错误答案继续复用。</p>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="dislikeSubmitting" @click="submitDislike">提交反馈</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.feedback-page {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.kpi-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  padding: 12px 16px;
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.kpi-label {
  font-size: 12.5px;
  color: var(--text-3);
}

.kpi-val {
  font-size: 20px;
  font-weight: 700;
  color: var(--text-1);
}

.kpi-val.warn {
  color: #d97706;
}

.kpi-val.ok {
  color: #16a34a;
}

.direct-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(360px, 1fr);
  gap: 14px;
  align-items: stretch;
}

.direct-panel,
.mine-panel {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
}

.section-head,
.mine-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.section-head h2,
.mine-head h2 {
  margin: 0;
  font-size: 15.5px;
  color: var(--text-1);
}

.section-head p {
  margin: 4px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.6;
}

.direct-chip {
  flex-shrink: 0;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 11.5px;
  font-weight: 500;
}

.category-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin: 14px 0 10px;
}

.pill-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.pill {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}

.pill.small {
  padding: 3px 10px;
  font-size: 11.5px;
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

.direct-count {
  color: var(--text-3);
  font-size: 12px;
}

.tpl-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.tpl-label {
  font-size: 11.5px;
  color: var(--text-3);
}

.tpl-chip {
  border: 1px dashed var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  border-radius: 6px;
  padding: 2px 8px;
  font-size: 11.5px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s;
}

.tpl-chip:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.direct-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: auto;
  padding-top: 12px;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.55;
}

.mine-head {
  align-items: center;
  flex-wrap: wrap;
}

.record-tabs {
  display: inline-flex;
  gap: 6px;
}

.record-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  border-radius: 7px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s;
}

.record-tab.active {
  background: var(--primary-soft);
  border-color: var(--primary);
  color: var(--primary);
  font-weight: 600;
}

.replied-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #16a34a;
}

.mine-q {
  margin-top: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mine-comment {
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.55;
}

.mine-filters {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin: 12px 0 10px;
}

.mine-empty {
  flex: 1;
  display: flex;
  min-height: 180px;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
  font-size: 12.5px;
  text-align: center;
}

.mine-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
}

.mine-item {
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2);
}

.mine-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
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
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.mine-reply {
  margin-top: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  background: var(--success-soft);
  border-left: 2px solid var(--success);
  color: var(--success);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.mine-reply-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.5px;
  margin-bottom: 2px;
}

.mine-pager {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
}

/* 下半区问答快捷反馈 */
.qa-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.qa-section-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.qa-sub {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-3);
}

.fb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(430px, 1fr));
  gap: 12px;
}

.fb-card {
  display: flex;
  flex-direction: column;
  padding: 14px 16px;
}

.fb-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.fb-q {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--text-1);
  flex: 1;
  min-width: 0;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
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

.fb-track {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-size: 12px;
}

.fb-track-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.fb-track-label {
  font-weight: 600;
  color: var(--text-2);
}

.fb-track-comment {
  margin-top: 5px;
  color: var(--text-2);
  line-height: 1.55;
}

.fb-track-reply {
  margin-top: 6px;
  padding: 5px 8px;
  border-radius: 5px;
  background: var(--success-soft);
  border-left: 2px solid var(--success);
  color: var(--success);
  line-height: 1.55;
}

.fb-track-time {
  font-size: 11px;
  opacity: 0.85;
}

.fb-foot {
  margin-top: auto;
  padding-top: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.fb-time {
  font-size: 11.5px;
  color: var(--text-3);
}

.fb-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dlg-question {
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--surface-2);
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.55;
  margin-bottom: 12px;
}

.reason-pills {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.dlg-hint {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--text-3);
}

.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 12px 0 6px;
}

@media (max-width: 1024px) {
  .direct-grid {
    grid-template-columns: 1fr;
  }
  .kpi-strip {
    grid-template-columns: 1fr;
  }
  .fb-grid {
    grid-template-columns: 1fr;
  }
}
</style>
