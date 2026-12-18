<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Promotion, Star, StarFilled, VideoPause } from '@element-plus/icons-vue'
import { qaApi, documentApi, feedbackApi, favoriteApi, kpApi } from '../api'
import { streamAsk } from '../api/sse'
import { useKbStore } from '../stores/kb'
import type {
  Citation,
  DocFulltext,
  FeedbackReason,
  QaDoneEvent,
  QaMetaEvent,
  RetrieveMode,
  SessionSummary,
} from '../types'

const kbStore = useKbStore()
const route = useRoute()
const router = useRouter()

// ---------------------------------------------------------------- 类型
/** 消息视图模型：会话消息叠加本地流式/反馈状态；后端字段不确定处保持宽松 */
interface ChatItem {
  id: number | string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  done: QaDoneEvent | null
  error: string | null
  streaming: boolean
  retrieved?: boolean
  favorited?: boolean
  feedbackRating?: number | null
  createdAt?: string
  startedAt?: number
}

interface ContentSeg {
  badge?: number
  text?: string
}

// ---------------------------------------------------------------- 状态
const sessions = ref<SessionSummary[]>([])
const currentSessionNo = ref<string | null>(null)
const messages = ref<ChatItem[]>([])
const question = ref('')
const sending = ref(false)
const loadingSession = ref(false)
const sessionsLoading = ref(false)

const settings = reactive({
  kbIds: [] as number[],
  mode: 'hybrid' as RetrieveMode,
  topK: 5,
  useHistory: true,
})

let controller: AbortController | null = null
const messagesEl = ref<HTMLElement | null>(null)
const highlightCitation = ref<{ msgId: number | string; index: number } | null>(null)

// 右侧证据面板（docs/07 §4.1）：宽 380px，可折叠。
// 只展示用户点击的那一条引用，并加载其所属文档的整篇全文。
const evidenceOpen = ref(true)
const selectedCite = ref<{ msgId: number | string; citeIndex: number } | null>(null)
const selectedMsg = computed<ChatItem | null>(() =>
  messages.value.find((m) => m.id === selectedCite.value?.msgId) || null,
)
const selectedCitation = computed<Citation | null>(() => {
  const sel = selectedCite.value
  if (!sel) return null
  return selectedMsg.value?.citations.find((c) => c.cite_index === sel.citeIndex) || null
})

// 文档整篇全文：按 document_id 缓存，避免重复请求
const docCache = reactive<Record<number, DocFulltext | null>>({})
const activeDocId = ref<number | null>(null)
const docLoading = ref(false)
const docFulltext = computed(() => {
  const id = activeDocId.value
  return id != null ? docCache[id] ?? null : null
})
const evidenceListEl = ref<HTMLElement | null>(null)

/** 在全文段落中定位选中引用对应的条文（优先条号，其次摘要文本） */
function findParagraphIndex(paragraphs: string[], c: Citation): number {
  const compact = (s: string) => String(s || '').replace(/\s+/g, '')
  const articleNo = compact(c.article_no || '')
  if (articleNo) {
    const idx = paragraphs.findIndex((p) => compact(p).startsWith(articleNo))
    if (idx >= 0) return idx
  }
  const probe = compact((c.snippet || '').slice(0, 40))
  if (probe) {
    const idx = paragraphs.findIndex((p) => compact(p).includes(probe))
    if (idx >= 0) return idx
  }
  return -1
}

/** 全文渲染完成后把右侧面板滚到选中条文的位置 */
async function scrollToCitedParagraph(c: Citation) {
  const paragraphs = docFulltext.value?.paragraphs || []
  const idx = findParagraphIndex(paragraphs, c)
  if (idx < 0) return
  await nextTick()
  const container = evidenceListEl.value
  const el = document.getElementById(`doc-para-${idx}`)
  if (!container || !el) return
  const top = el.getBoundingClientRect().top - container.getBoundingClientRect().top
  container.scrollTop += top - 8
}

async function loadDocFulltext(docId: number) {
  if (docCache[docId] !== undefined) return
  docLoading.value = true
  try {
    docCache[docId] = await documentApi.fulltext(docId)
  } catch {
    docCache[docId] = null
  } finally {
    docLoading.value = false
  }
}

/** 引用所属文档：chunk 引用直接带 document_id；知识点引用回查其来源文档 */
async function resolveDocId(c: Citation): Promise<number | null> {
  if (c.document_id) return Number(c.document_id)
  if (c.knowledge_point_id) {
    try {
      const kp = await kpApi.article(c.knowledge_point_id)
      return kp.items?.[0]?.document_id ?? null
    } catch {
      return null
    }
  }
  return null
}

async function selectCitation(msg: ChatItem, c: Citation) {
  evidenceOpen.value = true
  selectedCite.value = { msgId: msg.id, citeIndex: c.cite_index }
  activeDocId.value = null
  highlightCitation.value = null
  nextTick(() => {
    highlightCitation.value = { msgId: msg.id, index: c.cite_index }
    document
      .getElementById(`cite-${msg.id}-${c.cite_index}`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
  const docId = await resolveDocId(c)
  // 加载期间用户可能已切换到别的引用，避免旧请求覆盖
  if (selectedCite.value?.msgId !== msg.id || selectedCite.value?.citeIndex !== c.cite_index) return
  if (docId == null) return
  activeDocId.value = docId
  await loadDocFulltext(docId)
  if (selectedCite.value?.msgId !== msg.id || selectedCite.value?.citeIndex !== c.cite_index) return
  await scrollToCitedParagraph(c)
}

const EXAMPLES: string[] = [
  '商业银行资本管理办法中核心一级资本充足率的最低要求是多少？',
  '流动性覆盖率的监管标准是什么？',
  '理财产品的销售新规有哪些要点？',
]

const TIMELINESS_MAP: Record<string, { label: string; type: 'success' | 'warning' | 'info' | 'danger' }> = {
  effective: { label: '现行有效', type: 'success' },
  amended: { label: '已修订', type: 'warning' },
  unknown: { label: '时效未知', type: 'info' },
  repealed: { label: '已废止', type: 'danger' },
}

const CONF_MAP: Record<string, { label: string; type: 'success' | 'warning' | 'info' | 'danger' }> = {
  high: { label: '可信度高', type: 'success' },
  medium: { label: '可信度中', type: 'warning' },
  low: { label: '可信度低', type: 'danger' },
}

// ---------------------------------------------------------------- 工具
function scrollBottom() {
  nextTick(() => {
    const el = messagesEl.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

/** 计时口径 tooltip：区分「完整回答」「首字耗时」「生成耗时」「缓存命中」 */
function latencyTitle(done: any): string {
  const d = done?.latency_detail || {}
  const parts: string[] = []
  if (d.cache === 'hit') parts.push('命中答案缓存（同键直接回放，未调用模型）')
  if (d.expansion === 'timeout') parts.push('快速检索：检索式扩展没等到，本次只用原问题证据（可能少 1~3 条）')
  parts.push(`完整回答 ${((done?.latency_ms || 0) / 1000).toFixed(1)}s`)
  // 详细拆分；llm_ttft 是首字累计值（含前置耗时），各阶段自身耗时见 stages
  if (d.pre_llm_ms != null || d.llm_wait != null) {
    if (d.pre_llm_ms != null) parts.push(`LLM 调用前 ${d.pre_llm_ms}ms（${[d.prepare, d.rewrite, d.race_ms, d.pre_encode_ms, d.retrieve, d.rerank, d.pre_refuse, d.prompt].filter((v) => v != null).join(' / ')}）`)
    if (d.llm_wait != null) parts.push(`模型首字 ${d.llm_wait}ms`)
    if (d.gen_ms != null) parts.push(`生成 ${d.gen_ms}ms`)
  }
  if (d.otps) parts.push(`输出速度 ${d.otps} tok/s`)
  if (d.answer_chars) parts.push(`含引用共 ${d.answer_chars} 字`)
  return parts.join(' · ')
}

interface LatStage {
  key: string
  label: string
  ms: number
  share: number
}

/** 首字耗时分层：优先后端 stages（新消息），旧消息按已有字段兜底拼一版 */
function latencyStages(done: any): LatStage[] {
  const d = done?.latency_detail || {}
  if (Array.isArray(d.stages) && d.stages.length) return d.stages as LatStage[]
  const race = Number(d.race_ms || 0)
  const encode = Number(d.pre_encode_ms || 0)
  const beforeLlm =
    Number(d.rewrite || 0) + race + encode + Number(d.retrieve || 0) + Number(d.rerank || 0)
  const list = [
    { key: 'rewrite', label: '查询改写', ms: Number(d.rewrite || 0) },
    { key: 'race_ms', label: '扩展竞速', ms: race },
    { key: 'pre_encode_ms', label: '向量编码', ms: encode },
    { key: 'retrieve', label: '检索', ms: Number(d.retrieve || 0) },
    { key: 'rerank', label: '重排', ms: Number(d.rerank || 0) },
    { key: 'llm_wait', label: '模型首字', ms: Math.max(Number(d.llm_ttft || 0) - beforeLlm, 0) },
    { key: 'gen_ms', label: '生成', ms: Number(d.gen_ms || 0) },
  ].filter((s) => s.ms > 0)
  const total = Number(done?.latency_ms || 0) || list.reduce((acc, s) => acc + s.ms, 0)
  const other = total - list.reduce((acc, s) => acc + s.ms, 0)
  if (total && other > 1) list.push({ key: 'other', label: '其他开销', ms: other })
  return list
    .map((s) => ({ ...s, share: total ? s.ms / total : 0 }))
    .sort((a, b) => b.ms - a.ms)
}

/**
 * 把分层拆成「首字之前」与「首字之后（生成）」两组。
 * 生成是首字之后的时间，和首字体感无关；混在一起排名时它总是最长，
 * 会让人误以为瓶颈在生成，所以分组显示、组内各自算比例。
 */
function splitStages(done: any): { pre: LatStage[]; after: LatStage[] } {
  const all = latencyStages(done)
  const pre = all.filter((s) => s.key !== 'gen_ms')
  const after = all.filter((s) => s.key === 'gen_ms')
  const rescale = (list: LatStage[]): LatStage[] => {
    const sum = list.reduce((acc, s) => acc + s.ms, 0)
    return list.map((s) => ({ ...s, share: sum ? s.ms / sum : 0 }))
  }
  return { pre: rescale(pre), after: rescale(after) }
}

/** 展开哪条消息的耗时明细（null = 全部收起） */
const latOpenId = ref<number | string | null>(null)

function toggleLatency(id: number | string) {
  latOpenId.value = latOpenId.value === id ? null : id
}

function parseContent(content: string | null | undefined): ContentSeg[] {
  // [n] 角标 → 可点击标记；越界角标后端已过滤，但渲染层只点亮存在的引用
  return String(content || '')
    .split(/(\[\d{1,2}\])/g)
    .map((seg) => {
      const m = seg.match(/^\[(\d{1,2})\]$/)
      return m ? { badge: Number(m[1]) } : { text: seg }
    })
}

function onBadgeClick(msg: ChatItem, n: number) {
  const c = msg.citations.find((item) => item.cite_index === n)
  if (c) selectCitation(msg, c)
}

function citationDoc(meta: any): string {
  if (meta.knowledge_point_id) return `知识点 KP-${meta.knowledge_point_id}`
  return meta.doc_title || '未知文档'
}

async function downloadCitation(c: any) {
  if (!c.document_id) return
  try {
    await documentApi.download(c.document_id, `${c.doc_title || 'document'}.pdf`)
  } catch (e: any) {
    ElMessage.error(e?.message || '下载失败')
  }
}

// ---------------------------------------------------------------- 会话列表
async function loadSessions() {
  sessionsLoading.value = true
  try {
    const data = await qaApi.sessions(1, 50)
    sessions.value = data.items || []
  } catch {
    /* 忽略 */
  } finally {
    sessionsLoading.value = false
  }
}

function newChat() {
  if (sending.value) return
  currentSessionNo.value = null
  messages.value = []
  selectedCite.value = null
  if (route.name === 'chat-session') router.replace({ name: 'chat' })
}

async function openSession(s: SessionSummary) {
  if (sending.value || s.session_no === currentSessionNo.value) return
  await loadSessionNo(s.session_no)
}

/** 会话回看（/chat/:sessionNo 直达或侧栏点击共用） */
async function loadSessionNo(sessionNo: string) {
  loadingSession.value = true
  try {
    const data = await qaApi.sessionDetail(sessionNo)
    currentSessionNo.value = sessionNo
    messages.value = ((data.messages || data.items || []) as any[]).map((m): ChatItem => ({
      id: m.message_id,
      role: m.role,
      content: m.content || '',
      citations: m.role === 'assistant' ? m.citations || [] : [],
      done: m.role === 'assistant'
        ? {
            answer_type: m.answer_type,
            confidence: m.confidence,
            // 拒答（含无覆盖）没有可评分的答案，不展示「可信度低 0分」
            confidence_level:
              m.answer_type === 'refused' || m.confidence == null
                ? null
                : m.confidence >= 0.8
                  ? 'high'
                  : m.confidence >= 0.6
                    ? 'medium'
                    : 'low',
            latency_ms: m.latency_ms,
            latency_detail: m.latency_detail,
            token_usage: m.token_usage,
            model_name: m.model_name,
            used_citations: m.used_citations,
            suggestions: m.suggestions,
          }
        : null,
      streaming: false,
      error: null,
      favorited: !!m.favorited,
      feedbackRating: m.feedback?.rating ?? null,
      createdAt: m.created_at,
    }))
    selectedCite.value = null
    scrollBottom()
  } catch (e: any) {
    ElMessage.error(e?.message || '加载会话失败')
  } finally {
    loadingSession.value = false
  }
}

function syncSessionRoute() {
  if (!currentSessionNo.value) return
  if (currentSessionNo.value === route.params.sessionNo) return
  router.replace({ name: 'chat-session', params: { sessionNo: currentSessionNo.value } })
}

async function removeSession(s: SessionSummary) {
  const ok = await ElMessageBox
    .confirm(`删除会话「${s.title || s.session_no}」？`, '提示', { type: 'warning' })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await qaApi.deleteSession(s.session_no)
    if (s.session_no === currentSessionNo.value) newChat()
    await loadSessions()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

// ---------------------------------------------------------------- 问答
/** 流式等待期的实时计时：每 200ms 推一次，让「已等 X s」真的在走 */
const nowTick = ref(Date.now())
let tickTimer: number | undefined

function ensureTicker() {
  if (tickTimer) return
  tickTimer = window.setInterval(() => {
    nowTick.value = Date.now()
  }, 200)
}

function stopTicker() {
  if (!tickTimer) return
  window.clearInterval(tickTimer)
  tickTimer = undefined
}

function statusText(msg: ChatItem): string {
  const start = msg.startedAt || nowTick.value
  const sec = ((nowTick.value - start) / 1000).toFixed(1)
  if (!msg.retrieved) return `正在检索知识库… 已等 ${sec}s`
  const n = msg.citations.length
  const hit = n ? `（命中 ${n} 条依据）` : ''
  return `检索完成${hit}，正在生成答案… 已等 ${sec}s`
}

function newPlaceholder(): ChatItem {
  const id = `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const msg = reactive<ChatItem>({
    id,
    role: 'assistant',
    content: '',
    citations: [],
    done: null,
    error: null,
    streaming: true,
    retrieved: false,
    startedAt: Date.now(),
  })
  messages.value.push(msg)
  ensureTicker()
  scrollBottom()
  return msg
}

async function send(text?: string) {
  const q = (text ?? question.value).trim()
  if (!q || sending.value) return
  if (q.length > 500) {
    ElMessage.warning('问题最多 500 字')
    return
  }

  question.value = ''
  selectedCite.value = null
  messages.value.push({ id: `u-${Date.now()}`, role: 'user', content: q, citations: [], done: null, error: null, streaming: false })
  const assistant = newPlaceholder()
  sending.value = true
  const ctrl = new AbortController()
  controller = ctrl

  await streamAsk(
    {
      question: q,
      session_no: currentSessionNo.value || undefined,
      kb_ids: settings.kbIds.length ? settings.kbIds : undefined,
      mode: settings.mode,
      top_k: settings.topK,
      use_history: settings.useHistory,
    },
    {
      onMeta(data: QaMetaEvent) {
        assistant.retrieved = true
        assistant.citations = data.citations || []
        if (data.message_id) assistant.id = data.message_id
        if (data.session_no) currentSessionNo.value = data.session_no
        scrollBottom()
      },
      onToken(delta: string) {
        assistant.content += delta
        scrollBottom()
      },
      onDone(data: QaDoneEvent) {
        // 用后端清理后的干净答案替换 token 流（LLM 有时在末尾额外输出角标汇总行）
        if (data.answer && data.answer !== assistant.content) {
          assistant.content = data.answer
        }
        assistant.done = data
        assistant.streaming = false
        sending.value = false
        controller = null
        stopTicker()
        syncSessionRoute()
        loadSessions()
      },
      onError(e: any) {
        assistant.error = e?.message || '生成失败'
        assistant.streaming = false
        sending.value = false
        controller = null
        stopTicker()
      },
    },
    ctrl,
  )
  // 客户端中断时也结束流式态
  if (assistant.streaming) {
    assistant.streaming = false
    sending.value = false
    controller = null
    stopTicker()
  }
}

function stopStream() {
  controller?.abort()
}

function onKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Enter' && (e.ctrlKey || !e.shiftKey)) {
    e.preventDefault()
    send()
  }
}

// ---------------------------------------------------------------- 反馈与收藏
const feedbackDlg = ref(false)
const feedbackTarget = ref<ChatItem | null>(null)
const feedbackForm = reactive<{ reason: FeedbackReason | ''; comment: string }>({ reason: '', comment: '' })
const FEEDBACK_REASONS: { value: FeedbackReason; label: string }[] = [
  { value: 'inaccurate', label: '答案不准确' },
  { value: 'incomplete', label: '答案不完整' },
  { value: 'outdated', label: '条文过时' },
  { value: 'wrong_citation', label: '引用错误' },
  { value: 'other', label: '其他' },
]

async function submitFeedback(msg: ChatItem, rating: number) {
  try {
    await feedbackApi.submit(msg.id, { rating })
    msg.feedbackRating = rating
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

function openFeedbackDlg(msg: ChatItem) {
  feedbackTarget.value = msg
  feedbackForm.reason = ''
  feedbackForm.comment = ''
  feedbackDlg.value = true
}

async function submitNegativeFeedback() {
  const msg = feedbackTarget.value
  if (!msg) return
  try {
    await feedbackApi.submit(msg.id, {
      rating: -1,
      reason: feedbackForm.reason || undefined,
      comment: feedbackForm.comment || undefined,
    })
    msg.feedbackRating = -1
    feedbackDlg.value = false
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

async function toggleFavorite(msg: ChatItem) {
  try {
    if (msg.favorited) {
      await favoriteApi.remove(msg.id)
      msg.favorited = false
    } else {
      await favoriteApi.add(msg.id)
      msg.favorited = true
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  }
}

onMounted(() => {
  loadSessions()
  kbStore.ensureLoaded()
  if (route.params.sessionNo) loadSessionNo(route.params.sessionNo as string)
})
</script>

<template>
  <div class="chat-page">
    <!-- ============ 会话侧栏 ============ -->
    <aside class="session-panel">
      <el-button type="primary" class="new-chat" @click="newChat">＋ 新对话</el-button>
      <div v-if="sessionsLoading" class="empty-tip">加载中…</div>
      <div v-else-if="!sessions.length" class="empty-tip">暂无历史会话</div>
      <div v-else class="session-list">
        <div
          v-for="s in sessions"
          :key="s.session_no"
          class="session-item"
          :class="{ active: s.session_no === currentSessionNo }"
          @click="openSession(s)"
        >
          <div class="session-title">{{ s.title || '未命名会话' }}</div>
          <div class="session-meta">
            <span>{{ s.message_count }} 条消息</span>
            <span>{{ s.last_active_at || '' }}</span>
          </div>
          <el-button
            class="session-del"
            link
            type="danger"
            size="small"
            title="删除会话"
            @click.stop="removeSession(s)"
          >✕</el-button>
        </div>
      </div>
    </aside>

    <!-- ============ 主对话区 ============ -->
    <section class="chat-main">
      <el-button
        size="small"
        round
        class="evidence-toggle"
        @click="evidenceOpen = !evidenceOpen"
      >
        {{ evidenceOpen ? '证据 »' : '« 证据' }}
      </el-button>
      <div ref="messagesEl" class="messages">
        <!-- 空状态 -->
        <div v-if="!messages.length" class="welcome">
          <div class="welcome-logo">LF</div>
          <h2>金融制度知识问答</h2>
          <p>基于混合检索与角标溯源，每条答案均可回溯至具体条文与页码</p>
          <div class="examples">
            <el-button v-for="ex in EXAMPLES" :key="ex" class="example-card" @click="send(ex)">
              {{ ex }}
            </el-button>
          </div>
        </div>

        <!-- 消息流 -->
        <template v-for="msg in messages" :key="msg.id">
          <!-- 用户消息 -->
          <div v-if="msg.role === 'user'" class="row user">
            <div class="bubble user-bubble">{{ msg.content }}</div>
          </div>

          <!-- 助手消息 -->
          <div v-else class="row assistant">
            <div class="assistant-avatar">AI</div>
            <div class="assistant-body">
              <!-- 生成状态行：只在还没有正文时显示，避免和流式文字重叠 -->
              <div v-if="msg.streaming && !msg.content" class="status-line">
                <span v-if="!msg.retrieved" class="spin dark" />
                <span v-else class="dot-stream">•</span>
                <span>{{ statusText(msg) }}</span>
              </div>

              <!-- 答案正文 -->
              <div v-if="msg.content" class="answer-text">
                <template v-for="(seg, i) in parseContent(msg.content)" :key="i">
                  <sup
                    v-if="seg.badge !== undefined"
                    class="cite-badge"
                    :class="{ on: msg.citations.some((c) => c.cite_index === seg.badge) }"
                    @click="onBadgeClick(msg, seg.badge)"
                  >{{ seg.badge }}</sup>
                  <span v-else class="pre-wrap">{{ seg.text }}</span>
                </template>
              </div>

              <!-- 错误 -->
              <div v-if="msg.error" class="answer-error">⚠ {{ msg.error }}</div>

              <!-- 溯源引用 -->
              <div v-if="msg.citations.length" class="citations">
                <div class="citations-head">参考依据（{{ msg.citations.length }}）</div>
                <div
                  v-for="c in msg.citations"
                  :id="`cite-${msg.id}-${c.cite_index}`"
                  :key="c.cite_index"
                  class="cite-card"
                  :class="{
                    dim: msg.done?.used_citations && !msg.done.used_citations.includes(c.cite_index),
                    hl: highlightCitation && highlightCitation.msgId === msg.id && highlightCitation.index === c.cite_index,
                  }"
                  @click="selectCitation(msg, c)"
                >
                  <div class="cite-top">
                    <span class="cite-idx">[{{ c.cite_index }}]</span>
                    <span class="cite-doc" :title="c.doc_title">{{ citationDoc(c) }}</span>
                    <span v-if="c.article_no" class="cite-article">{{ c.article_no }}</span>
                    <el-tag
                      v-if="c.timeliness"
                      size="small"
                      :type="TIMELINESS_MAP[c.timeliness]?.type || 'info'"
                    >{{ TIMELINESS_MAP[c.timeliness]?.label || c.timeliness }}</el-tag>
                  </div>
                  <div class="cite-snippet">{{ c.snippet }}</div>
                  <div class="cite-foot">
                    <span v-if="c.doc_no">{{ c.doc_no }}</span>
                    <span v-if="c.issuing_authority">{{ c.issuing_authority }}</span>
                    <a
                      v-if="c.page_no != null"
                      class="cite-page"
                      @click.stop.prevent="downloadCitation(c)"
                      href="javascript:;"
                    >第 {{ c.page_no }} 页 · 下载原文</a>
                  </div>
                </div>
              </div>

              <!-- 完成态指标 -->
              <div v-if="msg.done && !msg.streaming" class="metrics">
                <el-tag
                  v-if="msg.done.confidence_level && msg.done.answer_type !== 'refused'"
                  size="small"
                  :type="CONF_MAP[msg.done.confidence_level]?.type || 'info'"
                >{{ CONF_MAP[msg.done.confidence_level]?.label }} {{ ((msg.done.confidence ?? 0) * 100).toFixed(0) }}分</el-tag>
                <el-tag
                  v-if="msg.done.answer_type === 'refused'"
                  size="small"
                  type="warning"
                >知识库未命中，已拒答</el-tag>
                <span
                  v-if="msg.done.answer_type === 'smalltalk'"
                  class="metric-item"
                  :title="`寒暄类问题走快速通道，未检索条文、未调用模型（${msg.done.latency_ms}ms）`"
                >即时响应</span>
                <span
                  v-else-if="msg.done.latency_detail?.gen_ms != null"
                  class="metric-item"
                  :title="latencyTitle(msg.done)"
                >
                  <template v-if="msg.done.latency_detail.cache === 'hit'">缓存 · {{ ((msg.done.latency_ms ?? 0) / 1000).toFixed(1) }}s · {{ msg.done.latency_detail.streamed_chars || 0 }} 字</template>
                  <template v-else>首字 {{ ((msg.done.latency_detail.llm_ttft || 0) / 1000).toFixed(1) }}s · 生成 {{ ((msg.done.latency_detail.gen_ms || 0) / 1000).toFixed(1) }}s · {{ msg.done.latency_detail.streamed_chars || 0 }} 字</template>
                </span>
                <button
                  v-if="msg.done.latency_detail?.gen_ms != null"
                  class="metric-toggle"
                  :class="{ 'is-open': latOpenId === msg.id }"
                  title="把首字耗时拆成各层级，定位到底哪一段在拖后腿"
                  @click="toggleLatency(msg.id)"
                >耗时明细 {{ latOpenId === msg.id ? '▴' : '▾' }}</button>
                <span v-else-if="msg.done.latency_ms != null" class="metric-item">耗时 {{ (msg.done.latency_ms / 1000).toFixed(1) }}s</span>
                <span v-if="msg.done.latency_detail?.retrieve != null" class="metric-item">检索 {{ msg.done.latency_detail.retrieve }}ms</span>
                <span
                  v-if="msg.done.latency_detail?.expansion === 'timeout'"
                  class="metric-item metric-muted"
                  title="检索式扩展在竞速窗口内没返回，本次先用原问题证据作答；扩展结果已进缓存，下次同问可用"
                >快速检索</span>
                <span v-if="msg.done.model_name" class="metric-item">{{ msg.done.model_name }}</span>
              </div>

              <!-- 耗时明细：首字之前/之后分组，组内按耗时降序，条长 = 组内占比 -->
              <div v-if="latOpenId === msg.id && msg.done" class="lat-panel">
                <div class="lat-head">首字之前 · 降序（共 {{ msg.done.latency_detail?.llm_ttft || 0 }}ms）</div>
                <div v-for="(s, i) in splitStages(msg.done).pre" :key="s.key" class="lat-row">
                  <span class="lat-label" :title="i === 0 ? '这一段最慢' : ''">{{ s.label }}</span>
                  <span class="lat-track"><i class="lat-fill" :style="{ width: Math.max(2, s.share * 100) + '%' }" /></span>
                  <span class="lat-ms">{{ s.ms }}ms</span>
                </div>
                <template v-if="splitStages(msg.done).after.length">
                  <div class="lat-head lat-head-after">首字之后（不影响首字，只影响整体时长）</div>
                  <div v-for="s in splitStages(msg.done).after" :key="s.key" class="lat-row lat-row-after">
                    <span class="lat-label">{{ s.label }}</span>
                    <span class="lat-track"><i class="lat-fill lat-fill-muted" :style="{ width: '100%' }" /></span>
                    <span class="lat-ms">{{ s.ms }}ms</span>
                  </div>
                </template>
                <div class="lat-foot">
                  首字 {{ ((msg.done.latency_detail?.llm_ttft || 0) / 1000).toFixed(2) }}s
                  · 完成 {{ ((msg.done.latency_ms || 0) / 1000).toFixed(2) }}s
                  <template v-if="msg.done.latency_detail?.otps"> · {{ msg.done.latency_detail.otps }} tok/s</template>
                </div>
              </div>

              <!-- 拒答建议检索词 -->
              <div v-if="msg.done?.suggestions?.length" class="suggestions">
                <span class="sug-label">建议尝试：</span>
                <el-button
                  v-for="s in msg.done.suggestions"
                  :key="s"
                  size="small"
                  round
                  class="sug-chip"
                  @click="send(s)"
                >{{ s }}</el-button>
              </div>

              <!-- 反馈与收藏（仅真实消息 id，本地占位 id 不展示） -->
              <div v-if="msg.done && !msg.streaming && typeof msg.id === 'number'" class="msg-actions">
                <el-button
                  size="small"
                  :type="msg.feedbackRating === 1 ? 'primary' : 'default'"
                  title="点赞"
                  @click="submitFeedback(msg, 1)"
                >👍</el-button>
                <el-button
                  size="small"
                  :type="msg.feedbackRating === -1 ? 'primary' : 'default'"
                  title="点踩/纠错"
                  @click="openFeedbackDlg(msg)"
                >👎</el-button>
                <el-button
                  size="small"
                  :type="msg.favorited ? 'warning' : 'default'"
                  :icon="msg.favorited ? StarFilled : Star"
                  title="收藏答案"
                  @click="toggleFavorite(msg)"
                />
                <span v-if="msg.feedbackRating === 1" class="act-tip">已点赞</span>
                <span v-else-if="msg.feedbackRating === -1" class="act-tip">已反馈</span>
                <span v-if="msg.favorited" class="act-tip">已收藏</span>
              </div>
            </div>
          </div>
        </template>

        <div v-if="loadingSession" class="empty-tip">加载会话中…</div>
      </div>

      <!-- ============ 输入区 ============ -->
      <div class="composer">
        <div class="composer-settings">
          <div class="kb-picker">
            <span class="picker-label">知识库</span>
            <el-select
              v-model="settings.kbIds"
              class="kb-select"
              multiple
              clearable
              :multiple-limit="5"
              placeholder="选择知识库（最多 5 个）"
            >
              <el-option
                v-for="kb in kbStore.list"
                :key="kb.id"
                :label="kb.name"
                :value="kb.id"
                :title="kb.description || kb.name"
              />
            </el-select>
            <span v-if="!kbStore.list.length" class="picker-empty">未加载到知识库</span>
          </div>
          <div class="settings-right">
            <label class="picker-label">
              检索
              <el-select v-model="settings.mode" class="mini-select">
                <el-option label="混合" value="hybrid" />
                <el-option label="向量" value="vector" />
                <el-option label="关键词" value="keyword" />
              </el-select>
            </label>
            <label class="picker-label">
              引用数
              <el-select v-model="settings.topK" class="mini-select">
                <el-option v-for="n in [3, 5, 8, 10]" :key="n" :label="String(n)" :value="n" />
              </el-select>
            </label>
            <el-checkbox v-model="settings.useHistory">多轮</el-checkbox>
          </div>
        </div>

        <div class="composer-input">
          <el-input
            v-model="question"
            type="textarea"
            class="composer-textarea"
            :autosize="{ minRows: 2, maxRows: 5 }"
            :maxlength="500"
            show-word-limit
            placeholder="输入金融制度相关问题，Enter / Ctrl+Enter 发送，Shift+Enter 换行（最多 500 字）"
            :disabled="sending"
            @keydown="onKeydown"
          />
          <el-button v-if="sending" class="stop-btn" :icon="VideoPause" @click="stopStream">
            停止
          </el-button>
          <el-button v-else type="primary" class="send-btn" :icon="Promotion" :disabled="!question.trim()" @click="send()">
            发送
          </el-button>
        </div>
      </div>
    </section>

    <!-- ============ 右侧证据面板 ============ -->
    <aside v-if="evidenceOpen" class="evidence-panel">
      <div class="evidence-head">
        <span>本次回答参考条文</span>
        <el-tag size="small" type="info">{{ selectedCitation ? 1 : 0 }}</el-tag>
      </div>
      <div v-if="!selectedCitation" class="empty-tip" style="padding: 24px 0">
        点击答案中的角标，查看该文档完整全文
      </div>
      <div v-else ref="evidenceListEl" class="evidence-list">
        <div class="cite-card evidence-card hl">
          <div class="cite-top">
            <span class="cite-idx">[{{ selectedCitation.cite_index }}]</span>
            <span class="cite-doc" :title="selectedCitation.doc_title">{{ citationDoc(selectedCitation) }}</span>
            <el-tag
              v-if="selectedMsg?.done?.used_citations?.includes(selectedCitation.cite_index)"
              size="small"
              type="success"
            >已采用</el-tag>
          </div>
          <div v-if="selectedCitation.article_no" class="evidence-article">{{ selectedCitation.article_no }}</div>

          <!-- 展示引用所属文档的整篇全文，而不是仅该条条文 -->
          <div v-if="docLoading" class="cite-snippet">正在加载文档全文…</div>
          <template v-else-if="docFulltext">
            <div class="article-meta">
              <span>{{ docFulltext.title }}</span>
              <span v-if="docFulltext.doc_no"> · {{ docFulltext.doc_no }}</span>
              <span v-if="docFulltext.page_count"> · 共 {{ docFulltext.page_count }} 页</span>
              <span v-if="docFulltext.chunk_count"> · {{ docFulltext.chunk_count }} 段</span>
            </div>
            <div v-if="docFulltext.paragraphs?.length" class="doc-paragraphs">
              <p v-for="(p, i) in docFulltext.paragraphs" :id="`doc-para-${i}`" :key="i">{{ p }}</p>
            </div>
            <div v-else class="cite-snippet doc-fulltext">{{ docFulltext.content }}</div>
          </template>
          <div v-else class="cite-snippet">{{ selectedCitation.snippet }}</div>

          <div class="cite-foot">
            <span v-if="selectedCitation.page_no != null">第 {{ selectedCitation.page_no }} 页</span>
            <span v-if="selectedCitation.timeliness">{{ TIMELINESS_MAP[selectedCitation.timeliness]?.label || selectedCitation.timeliness }}</span>
            <a v-if="selectedCitation.page_no != null" class="cite-page" href="javascript:;" @click.stop="downloadCitation(selectedCitation)">
              下载原文
            </a>
          </div>
        </div>
      </div>
    </aside>

    <!-- ============ 点踩反馈弹窗 ============ -->
    <el-dialog v-model="feedbackDlg" title="答案纠错反馈" width="440px">
      <div class="form-label">问题类型</div>
      <el-select v-model="feedbackForm.reason" class="dialog-select" clearable placeholder="请选择（可不选）">
        <el-option v-for="r in FEEDBACK_REASONS" :key="r.value" :label="r.label" :value="r.value" />
      </el-select>
      <div class="form-label">补充说明</div>
      <el-input
        v-model="feedbackForm.comment"
        type="textarea"
        :rows="4"
        placeholder="请描述答案存在的问题，帮助改进检索与生成质量（可选）"
      />
      <template #footer>
        <el-button @click="feedbackDlg = false">取消</el-button>
        <el-button type="primary" @click="submitNegativeFeedback">提交反馈</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.chat-page {
  display: flex;
  height: 100%;
  min-height: 0;
}

/* ---------------- 会话侧栏 ---------------- */
.session-panel {
  width: 250px;
  flex-shrink: 0;
  border-right: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  padding: 14px 10px;
  min-height: 0;
}

.new-chat {
  width: 100%;
  margin-bottom: 12px;
}

.session-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.session-item {
  position: relative;
  padding: 9px 26px 9px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
}

.session-item:hover {
  background: var(--surface-2);
}

.session-item.active {
  background: var(--primary-soft);
}

.session-title {
  font-size: 13px;
  color: var(--text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.session-meta {
  display: flex;
  gap: 8px;
  font-size: 11px;
  color: var(--text-3);
  margin-top: 3px;
}

.session-del {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  opacity: 0;
  transition: opacity 0.15s;
}

.session-item:hover .session-del {
  opacity: 1;
}

/* ---------------- 消息区 ---------------- */
.chat-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  position: relative;
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 28px 8% 12px;
  min-height: 0;
}

.welcome {
  text-align: center;
  padding-top: 9vh;
}

.welcome-logo {
  width: 56px;
  height: 56px;
  border-radius: 16px;
  background: linear-gradient(135deg, #2f6fed, #67a1ff);
  color: #fff;
  font-weight: 700;
  font-size: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0 auto 16px;
}

.welcome h2 {
  margin: 0 0 8px;
  font-size: 22px;
}

.welcome p {
  margin: 0 0 28px;
  color: var(--text-3);
  font-size: 13px;
}

.examples {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 520px;
  margin: 0 auto;
}

.example-card {
  width: 100%;
  justify-content: flex-start;
}

.row {
  display: flex;
  margin-bottom: 22px;
  gap: 12px;
}

.row.user {
  justify-content: flex-end;
}

.bubble.user-bubble {
  max-width: 72%;
  background: var(--primary);
  color: #fff;
  padding: 11px 16px;
  border-radius: 14px 14px 4px 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-avatar {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #2f6fed, #67a1ff);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}

.assistant-body {
  flex: 1;
  min-width: 0;
}

.status-line {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-3);
  font-size: 13px;
  padding: 6px 0;
}

.dot-stream {
  color: var(--primary);
  animation: blink 1s infinite;
  font-size: 20px;
  line-height: 14px;
}

.answer-text {
  font-size: 14.5px;
  line-height: 1.8;
  color: var(--text-1);
  word-break: break-word;
}

.pre-wrap {
  white-space: pre-wrap;
}

.cite-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  margin: 0 2px;
  border-radius: 5px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
  vertical-align: super;
  transition: all 0.12s;
}

.cite-badge.on:hover {
  background: var(--primary);
  color: #fff;
}

.answer-error {
  margin-top: 8px;
  padding: 10px 14px;
  background: var(--danger-soft);
  color: var(--danger);
  border-radius: var(--radius-sm);
  font-size: 13px;
}

/* ---------------- 引用卡片（详情在右侧证据面板） ---------------- */
/* 消息内只保留「查看参考条文」入口，避免每次回答末尾重复整片条文 */
.cite-link {
  margin-top: 10px;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
  transition: color 0.2s, border-color 0.2s, background 0.2s;
}

.cite-link:hover {
  color: var(--primary);
  border-color: var(--primary);
  background: var(--primary-soft);
}

.cite-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-bottom: 8px;
  background: var(--surface-2);
  transition: border-color 0.2s, box-shadow 0.2s, opacity 0.2s;
}

.cite-card.dim {
  opacity: 0.55;
}

.cite-card.hl {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px rgba(26, 86, 219, 0.18);
  background: var(--primary-soft);
}

.cite-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.cite-idx {
  color: var(--primary);
  font-weight: 700;
  font-size: 12px;
  flex-shrink: 0;
}

.cite-doc {
  font-weight: 600;
  font-size: 13px;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cite-article {
  font-size: 12px;
  color: var(--primary);
  background: var(--primary-soft);
  padding: 1px 6px;
  border-radius: 4px;
  flex-shrink: 0;
}

.cite-snippet {
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.6;
}

/* 答案下方的参考依据保持紧凑（3 行），条文全文在右侧证据面板查看 */
.citations .cite-snippet {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cite-foot {
  display: flex;
  gap: 12px;
  margin-top: 6px;
  font-size: 11.5px;
  color: var(--text-3);
  flex-wrap: wrap;
}

.cite-page {
  color: var(--primary);
  cursor: pointer;
  text-decoration: none;
}

.cite-page:hover {
  text-decoration: underline;
}

/* ---------------- 指标行 ---------------- */
.metrics {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  flex-wrap: wrap;
}

.metric-item {
  font-size: 12px;
  color: var(--text-3);
}

.metric-muted {
  opacity: 0.75;
  border-bottom: 1px dashed currentColor;
  cursor: help;
}

.metric-toggle {
  font-size: 12px;
  color: var(--text-3);
  background: none;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0 8px;
  line-height: 18px;
  cursor: pointer;
}

.metric-toggle:hover,
.metric-toggle.is-open {
  color: var(--primary);
  border-color: var(--primary);
}

/* ---------------- 耗时明细 ---------------- */
.lat-panel {
  margin-top: 10px;
  padding: 10px 12px;
  max-width: 460px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-2, rgba(0, 0, 0, 0.02));
}

.lat-head {
  font-size: 11px;
  color: var(--text-3);
  margin-bottom: 8px;
}

.lat-head-after {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}

.lat-row-after .lat-label {
  color: var(--text-3);
}

.lat-fill-muted {
  background: var(--text-3);
  opacity: 0.45;
}

.lat-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
}

.lat-label {
  width: 72px;
  flex-shrink: 0;
  font-size: 12px;
  color: var(--text-2);
}

.lat-track {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background: var(--border);
  overflow: hidden;
}

.lat-fill {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--primary);
  opacity: 0.75;
}

.lat-ms {
  width: 56px;
  text-align: right;
  font-size: 11px;
  color: var(--text-3);
  flex-shrink: 0;
}

.lat-foot {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
  font-size: 11px;
  color: var(--text-3);
}

/* ---------------- 输入区 ---------------- */
.composer {
  border-top: 1px solid var(--border);
  background: var(--surface);
  padding: 12px 8% 16px;
}

.composer-settings {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.kb-picker {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.picker-label {
  font-size: 12px;
  color: var(--text-3);
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.picker-empty {
  font-size: 12px;
  color: var(--text-3);
}

.kb-picker .el-select {
  max-width: 320px;
}

.settings-right {
  display: flex;
  align-items: center;
  gap: 14px;
}

.mini-select {
  width: 88px;
}

.composer-input {
  display: flex;
  align-items: flex-end;
  gap: 10px;
}

.composer-input :deep(.el-textarea) {
  flex: 1;
}

.send-btn {
  height: 58px;
  min-width: 84px;
  font-size: 15px;
}

/* ---------------- 建议词 ---------------- */
.suggestions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.sug-label {
  font-size: 12px;
  color: var(--text-3);
}

/* ---------------- 反馈与收藏 ---------------- */
.msg-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

.act-tip {
  font-size: 12px;
  color: var(--text-3);
}

/* el-button 相邻间距与 flex gap 叠加，重置 */
.examples .el-button + .el-button,
.suggestions .el-button + .el-button,
.msg-actions .el-button + .el-button {
  margin-left: 0;
}

/* ---------------- 反馈弹窗 ---------------- */
.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 14px 0 6px;
}

.form-label:first-child {
  margin-top: 0;
}

.dialog-select {
  width: 100%;
}

/* ---------------- 右侧证据面板 ---------------- */
.evidence-toggle {
  position: absolute;
  top: 10px;
  right: 12px;
  z-index: 5;
}

.evidence-panel {
  width: 380px;
  flex-shrink: 0;
  border-left: 1px solid var(--border);
  background: var(--surface-2);
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.evidence-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 14px 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  border-bottom: 1px solid var(--border);
}

.evidence-list {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
}

.evidence-card {
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.evidence-card:hover {
  border-color: var(--primary);
}

.evidence-card.hl {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px var(--primary-soft);
}

.evidence-card.dim {
  opacity: 0.55;
}

.evidence-article {
  font-size: 12px;
  color: var(--primary);
  margin-bottom: 4px;
}

/* 右侧证据面板展示条文全文，不截断 */
.evidence-card .cite-snippet {
  white-space: normal;
  word-break: break-word;
}

/* 整篇文档全文：保留原文分段 */
.doc-fulltext {
  white-space: pre-wrap;
}

/* 每条条文一个自然段 */
.doc-paragraphs {
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--text-2);
}

.doc-paragraphs p {
  margin: 0 0 8px;
  text-align: justify;
  word-break: break-word;
}

.article-meta {
  font-size: 11.5px;
  color: var(--text-3);
  margin-bottom: 4px;
}

/* 答案下方引用卡片可点击，选中后在右侧查看条文全文 */
.citations .cite-card {
  cursor: pointer;
}
</style>
