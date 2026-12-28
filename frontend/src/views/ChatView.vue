<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Promotion, Refresh, Star, StarFilled, VideoPause } from '@element-plus/icons-vue'
import { qaApi, documentApi, feedbackApi, favoriteApi, kpApi } from '../api'
import { streamAsk } from '../api/sse'
import { useAuthStore } from '../stores/auth'
import { useKbStore } from '../stores/kb'
import { parseAnswer } from '../utils/answerText'
import type {
  Citation,
  DocFulltext,
  FeedbackReason,
  PdfPageView,
  PdfRect,
  QaDoneEvent,
  QaMetaEvent,
  RetrieveMode,
  SessionSummary,
} from '../types'

const kbStore = useKbStore()
const auth = useAuthStore()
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
  suggestionsLoading?: boolean
  retrieved?: boolean
  favorited?: boolean
  feedbackRating?: number | null
  createdAt?: string
  startedAt?: number
}

// ---------------------------------------------------------------- 状态
const sessions = ref<SessionSummary[]>([])
const currentSessionNo = ref<string | null>(null)
const currentSessionOwnerId = ref<number | null>(null)
const currentSessionOwnerName = ref('')
const messages = ref<ChatItem[]>([])
const question = ref('')
const sending = ref(false)
const loadingSession = ref(false)
const sessionsLoading = ref(false)
// 管理员从“问答历史”进入其他用户的会话时只读回看，不能续问或反馈。
const readonlyHistory = computed(
  () =>
    auth.isAdmin &&
    currentSessionOwnerId.value !== null &&
    currentSessionOwnerId.value !== auth.user?.id,
)

const settings = reactive({
  kbIds: [] as number[],
  mode: 'hybrid' as RetrieveMode,
  topK: 5,
  useHistory: true,
})

let controller: AbortController | null = null
const messagesEl = ref<HTMLElement | null>(null)

// 右侧证据面板（docs/07 §4.1）：宽 380px，可折叠。
// 展示一条回答的全部参考条文；默认跟随最后一条回答，点击旧回答的角标可切换。
const evidenceOpen = ref(true)
const selectedCite = ref<{ msgId: number | string; citeIndex: number } | null>(null)
const selectedMsg = computed<ChatItem | null>(() =>
  messages.value.find((m) => m.id === selectedCite.value?.msgId) || null,
)
const latestAssistantMsg = computed<ChatItem | null>(() => {
  for (let i = messages.value.length - 1; i >= 0; i -= 1) {
    if (messages.value[i].role === 'assistant') return messages.value[i]
  }
  return null
})
const evidenceMsg = computed<ChatItem | null>(() => selectedMsg.value || latestAssistantMsg.value)
const evidenceCitations = computed<Citation[]>(() => evidenceMsg.value?.citations || [])
const selectedCitation = computed<Citation | null>(() => {
  const sel = selectedCite.value
  if (!sel || !evidenceMsg.value || evidenceMsg.value.id !== sel.msgId) return null
  return evidenceMsg.value.citations.find((c) => c.cite_index === sel.citeIndex) || null
})

// 文档整篇全文：按 document_id 缓存，供右侧“显示原文”弹窗定位使用
const docCache = reactive<Record<number, DocFulltext | null>>({})
const activeDocId = ref<number | null>(null)
const docLoading = ref(false)
const docFulltext = computed(() => {
  const id = activeDocId.value
  return id != null ? docCache[id] ?? null : null
})
const sourceDlg = ref(false)
const sourceCite = ref<{ msgId: number | string; citeIndex: number } | null>(null)
const sourceMsg = computed<ChatItem | null>(() =>
  messages.value.find((m) => m.id === sourceCite.value?.msgId) || null,
)
const sourceCitation = computed<Citation | null>(() => {
  const sel = sourceCite.value
  if (!sel) return null
  return sourceMsg.value?.citations.find((c) => c.cite_index === sel.citeIndex) || null
})
const sourceHitIndex = ref(-1)
const sourceListEl = ref<HTMLElement | null>(null)
let sourceRequestId = 0

// 原文弹窗支持「纯文本 / PDF 原页」两种模式。PDF 页由后端按需渲染，
// 与检索页共用同一份定位结果（命中矩形、条号回退与遮罩）。
const sourceViewMode = ref<'text' | 'pdf'>('text')
const isSourcePdf = computed(() => (docFulltext.value?.file_ext || '').toLowerCase() === '.pdf')
const sourcePdfData = ref<PdfPageView | null>(null)
const sourcePdfLoading = ref(false)
const sourcePdfError = ref('')
const sourcePdfPage = ref(1)
const sourcePdfPageCount = ref(0)
const sourcePdfScrollEl = ref<HTMLElement | null>(null)
const sourcePdfPageEl = ref<HTMLElement | null>(null)
const sourcePdfTarget = ref<{
  page: number
  box: PdfRect | null
  matchType: PdfPageView['match_type']
  matchScore: number
} | null>(null)
let sourcePdfRequestSeq = 0

const sourcePdfBox = computed<PdfRect | null>(() => {
  const target = sourcePdfTarget.value
  if (!target || !target.box || target.page !== sourcePdfPage.value) return null
  return target.box
})

const sourcePdfMatchLabel = computed(() => {
  const target = sourcePdfTarget.value
  if (!target) return ''
  if (target.matchType === 'exact') return '已定位并高亮'
  if (target.matchType === 'fuzzy') return '已高亮最相近的条文区域'
  if (target.matchType === 'article') return '已定位到条号所在位置'
  return '未找到对应文本，可翻页查看'
})

function resetSourcePdfView() {
  sourcePdfRequestSeq += 1
  sourceViewMode.value = 'text'
  sourcePdfData.value = null
  sourcePdfLoading.value = false
  sourcePdfError.value = ''
  sourcePdfPage.value = 1
  sourcePdfPageCount.value = 0
  sourcePdfTarget.value = null
}

function scrollToSourcePdfBox() {
  const container = sourcePdfScrollEl.value
  const page = sourcePdfPageEl.value
  const data = sourcePdfData.value
  if (!container || !page || !data) return
  const box = sourcePdfBox.value
  if (!box) {
    container.scrollTop = 0
    return
  }
  const scale = page.clientWidth / data.width
  const cRect = container.getBoundingClientRect()
  const pRect = page.getBoundingClientRect()
  const boxTop = pRect.top - cRect.top + container.scrollTop + box.y * scale
  const targetTop = boxTop + (box.height * scale) / 2 - container.clientHeight / 2
  container.scrollTop = Math.max(0, targetTop)
}

async function loadSourcePdfPage(page: number, locate = false) {
  const docId = docFulltext.value?.document_id || activeDocId.value
  const citation = sourceCitation.value
  if (!docId || !citation) return
  const seq = ++sourcePdfRequestSeq
  sourcePdfLoading.value = true
  sourcePdfError.value = ''
  sourcePdfData.value = null
  try {
    const payload: { page: number; text?: string; article_no?: string } = { page }
    if (locate) {
      payload.text = citation.snippet || ''
      if (citation.article_no) payload.article_no = citation.article_no
    }
    const data = await documentApi.pdfPage(docId, payload)
    if (seq !== sourcePdfRequestSeq) return
    sourcePdfData.value = data
    sourcePdfPage.value = data.page_no
    sourcePdfPageCount.value = data.page_count
    if (locate) {
      sourcePdfTarget.value = {
        page: data.page_no,
        box: data.box,
        matchType: data.match_type,
        matchScore: data.match_score,
      }
    }
    await nextTick()
    if (seq === sourcePdfRequestSeq) scrollToSourcePdfBox()
  } catch (e: any) {
    if (seq === sourcePdfRequestSeq) sourcePdfError.value = e?.message || 'PDF 原文加载失败'
  } finally {
    if (seq === sourcePdfRequestSeq) sourcePdfLoading.value = false
  }
}

async function sourcePdfGo(delta: number) {
  if (sourcePdfLoading.value) return
  const target = sourcePdfPage.value + delta
  if (target < 1 || target > sourcePdfPageCount.value) return
  await loadSourcePdfPage(target)
}

function retrySourcePdf() {
  loadSourcePdfPage(sourcePdfPage.value || 1, true)
}

async function showSourceText() {
  ++sourcePdfRequestSeq
  sourceViewMode.value = 'text'
  sourcePdfLoading.value = false
  await nextTick()
  if (sourceHitIndex.value >= 0) await scrollToCitedParagraph(sourceHitIndex.value)
}

/** 从纯文本切到 PDF 原页；首次进入时按当前引用重新定位（后端会选中最合适的一页）。 */
async function showSourcePdf() {
  if (!isSourcePdf.value) return
  sourceViewMode.value = 'pdf'
  if (!sourcePdfData.value) {
    await loadSourcePdfPage(sourcePdfPage.value || 1, true)
    return
  }
  await nextTick()
  scrollToSourcePdfBox()
}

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

/** 全文渲染完成后把弹窗正文滚到选中条文的位置 */
async function scrollToCitedParagraph(idx: number) {
  const container = sourceListEl.value
  const el = document.getElementById(`source-para-${idx}`)
  if (!container || !el) return
  const top = el.getBoundingClientRect().top - container.getBoundingClientRect().top
  container.scrollTo({ top: Math.max(0, container.scrollTop + top - 24), behavior: 'smooth' })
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

/** 点击答案角标：切到对应回答，并让右侧条文列表滚动到这一条 */
function selectCitation(msg: ChatItem, c: Citation) {
  evidenceOpen.value = true
  selectedCite.value = { msgId: msg.id, citeIndex: c.cite_index }
  nextTick(() => {
    document
      .getElementById(`cite-${msg.id}-${c.cite_index}`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

function resetSourceView() {
  sourceRequestId += 1
  resetSourcePdfView()
  sourceDlg.value = false
  sourceCite.value = null
  activeDocId.value = null
  docLoading.value = false
  sourceHitIndex.value = -1
}

function onSourceClosed() {
  resetSourceView()
}

/** 右侧“显示原文”：按引用加载整篇原文，滚动并高亮对应条文 */
async function openSource(msg: ChatItem, c: Citation) {
  evidenceOpen.value = true
  selectedCite.value = { msgId: msg.id, citeIndex: c.cite_index }
  sourceCite.value = { msgId: msg.id, citeIndex: c.cite_index }
  resetSourcePdfView()
  sourceHitIndex.value = -1
  activeDocId.value = null
  docLoading.value = false
  sourceDlg.value = true
  const req = ++sourceRequestId

  const docId = await resolveDocId(c)
  if (req !== sourceRequestId) return
  if (docId == null) return
  activeDocId.value = docId

  let cached = docCache[docId]
  if (cached == null) {
    docLoading.value = true
    try {
      const data = await documentApi.fulltext(docId)
      docCache[docId] = data
      cached = data
    } catch {
      docCache[docId] = null
      cached = null
    } finally {
      if (req === sourceRequestId) docLoading.value = false
    }
    if (req !== sourceRequestId) return
  }

  const paragraphs = cached?.paragraphs || []
  const hit = paragraphs.length ? findParagraphIndex(paragraphs, c) : -1
  sourceHitIndex.value = hit
  await nextTick()
  if (req !== sourceRequestId) return
  if (hit >= 0) {
    // 等 dialog 挂载/动画首帧完成后再量段落位置
    await new Promise((resolve) => setTimeout(resolve, 80))
    if (req !== sourceRequestId) return
    await scrollToCitedParagraph(hit)
  }
}

function openSourceFor(c: Citation) {
  const msg = evidenceMsg.value
  if (msg) openSource(msg, c)
}

const FALLBACK_EXAMPLES: string[] = [
  '商业银行资本管理办法中核心一级资本充足率的最低要求是多少？',
  '商业银行流动性覆盖率（LCR）的最低监管标准是什么？',
  '商业银行理财产品销售有哪些禁止性规定？',
  '银行开展互联网贷款业务对合作机构管理有哪些核心要求？',
  '金融机构反洗钱客户尽职调查在什么情形下需要重新识别？',
  '商业银行金融资产风险分类为不良资产的判定标准是什么？',
  '证券公司投资者适当性管理中普通投资者享有哪些特别保护？',
  '证券法对内幕信息知情人和内幕交易行为如何认定？',
  '上市公司重大事件临时信息披露的时间和内容要求是什么？',
  '私募投资基金募集过程中对合格投资者的认定标准是什么？',
  '保险公司偿付能力监管规则对核心偿付能力充足率的最低标准是多少？',
  '保险销售行为管理办法对保险产品适当性评估提出了哪些要求？',
  '互联网保险业务监管办法对第三方网络平台有哪些展业限制？',
  '保险理赔核定与赔付的法定时限是如何规定的？',
]

function pickLocalExamples(count = 3, exclude: string[] = []): string[] {
  const blocked = new Set(exclude)
  const candidates = FALLBACK_EXAMPLES.filter((q) => !blocked.has(q))
  const pool = candidates.length >= count ? [...candidates] : [...FALLBACK_EXAMPLES]
  for (let i = pool.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[pool[i], pool[j]] = [pool[j], pool[i]]
  }
  return pool.slice(0, count)
}

const examples = ref<string[]>(pickLocalExamples(3))
const examplesLoading = ref(false)
let examplesSeq = 0

async function loadExamples(avoidCurrent = false) {
  const seq = ++examplesSeq
  examplesLoading.value = true
  const exclude = avoidCurrent ? examples.value : []
  try {
    const data = await qaApi.examples({
      count: 3,
      kbIds: settings.kbIds.length ? settings.kbIds : undefined,
      exclude,
    })
    if (seq !== examplesSeq) return
    if (Array.isArray(data?.items) && data.items.length) {
      examples.value = data.items
    } else {
      examples.value = pickLocalExamples(3, exclude)
    }
  } catch {
    if (seq === examplesSeq) examples.value = pickLocalExamples(3, exclude)
  } finally {
    if (seq === examplesSeq) examplesLoading.value = false
  }
}

// 空欢迎页切换知识库时同步刷新对应知识库的随机示例
watch(
  () => settings.kbIds.join(','),
  () => {
    if (!messages.value.length) loadExamples(false)
  },
)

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

/** 计时口径 tooltip：区分「完整回答」「首字耗时」「生成耗时」「热点/语义缓存命中」 */
function latencyTitle(done: any): string {
  const d = done?.latency_detail || {}
  const parts: string[] = []
  if (d.cache === 'hit') {
    parts.push('命中热点精确缓存（同键直接回放，未调用模型）')
  } else if (d.cache === 'semantic') {
    const scoreText = d.cache_score != null ? `，相似度 ${(Number(d.cache_score) * 100).toFixed(1)}%` : ''
    parts.push(`命中热点语义缓存（相似热点问题直接回放${scoreText}）`)
  } else if (d.cache_admitted) {
    parts.push(`累计提问 ${d.cache_ask_count || ''}/${d.cache_min_hits || ''} 次，已晋升热点缓存`)
  }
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
    // 管理员历史页可看全站会话，但侧栏只列自己的，避免聊天工作区混入他人会话。
    const data = await qaApi.sessions(1, 50, auth.user?.id ? { user_id: auth.user.id } : undefined)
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
  currentSessionOwnerId.value = null
  currentSessionOwnerName.value = ''
  messages.value = []
  selectedCite.value = null
  resetSourceView()
  loadExamples(true)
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
    currentSessionOwnerId.value = typeof data.user_id === 'number' ? data.user_id : null
    currentSessionOwnerName.value = data.username || ''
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
    resetSourceView()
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

/** 回答完成后异步向后端请求基于上下文的「猜你想问」，不拖慢主回答完成态 */
async function fetchFollowups(msg: ChatItem) {
  if (readonlyHistory.value || typeof msg.id !== 'number') return
  msg.suggestionsLoading = true
  try {
    const data = await qaApi.suggestions(msg.id, 3)
    if (Array.isArray(data?.suggestions) && data.suggestions.length && msg.done) {
      msg.done = { ...msg.done, suggestions: data.suggestions }
      if (messages.value.includes(msg)) scrollBottom()
    }
  } catch {
    /* 异步预测失败时回退保留 done 事件中已有的随机兜底建议 */
  } finally {
    msg.suggestionsLoading = false
  }
}

async function send(text?: string) {
  if (readonlyHistory.value) {
    ElMessage.info('正在查看他人历史，仅可回看，不能继续提问')
    return
  }
  const q = (text ?? question.value).trim()
  if (!q || sending.value) return
  if (q.length > 500) {
    ElMessage.warning('问题最多 500 字')
    return
  }

  question.value = ''
  selectedCite.value = null
  resetSourceView()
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
        // 异步生成贴合本轮问答上下文且去重的「猜你想问」
        void fetchFollowups(assistant)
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
  if (msg.feedbackRating === rating) {
    await clearFeedback(msg)
    return
  }
  try {
    await feedbackApi.submit(msg.id, { rating })
    msg.feedbackRating = rating
  } catch (e: any) {
    ElMessage.error(e?.message || '反馈失败')
  }
}

async function clearFeedback(msg: ChatItem) {
  try {
    await feedbackApi.remove(msg.id)
    msg.feedbackRating = null
    ElMessage.success('已取消反馈')
  } catch (e: any) {
    ElMessage.error(e?.message || '取消反馈失败')
  }
}

async function openFeedbackDlg(msg: ChatItem) {
  // 已点踩时再次点击即撤回；点赞后点击点踩则进入纠错弹窗并覆盖为点踩。
  if (msg.feedbackRating === -1) {
    await clearFeedback(msg)
    return
  }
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
  const prefill = typeof route.query.q === 'string' ? route.query.q.trim() : ''
  if (route.params.sessionNo) {
    loadSessionNo(route.params.sessionNo as string)
  } else if (prefill) {
    // 承接从金融资讯页一键带入的问题：先清理 URL query 防止刷新重复提问，再直接发送
    const restQuery = { ...route.query }
    delete restQuery.q
    router.replace({ name: 'chat', query: restQuery })
    void send(prefill)
  } else {
    loadExamples(false)
  }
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
          <div class="welcome-logo" aria-hidden="true">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
              <path d="M5 4.5C5 3.67 5.67 3 6.5 3H19v15.5H6.5A1.5 1.5 0 0 0 5 20V4.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
              <path d="M5 18.5A1.5 1.5 0 0 1 6.5 17H19v4H6.5A1.5 1.5 0 0 1 5 19.5v-1Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
              <path d="M9 8.5h6M9 12h4.2" stroke="#bfdbfe" stroke-width="1.8" stroke-linecap="round" />
            </svg>
          </div>
          <h2>金融制度知识问答</h2>
          <p>基于混合检索与角标溯源，每条答案均可回溯至具体条文与页码</p>
          <div class="examples">
            <div class="examples-head">
              <span class="examples-tip">你可以试试这样问</span>
              <el-button
                link
                size="small"
                :icon="Refresh"
                :loading="examplesLoading"
                class="examples-refresh"
                @click="loadExamples(true)"
              >换一换</el-button>
            </div>
            <button
              v-for="ex in examples"
              :key="ex"
              type="button"
              class="example-card"
              @click="send(ex)"
            >
              <span class="example-text">{{ ex }}</span>
              <span class="example-arrow" aria-hidden="true">→</span>
            </button>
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
                <template v-for="(seg, i) in parseAnswer(msg.content)" :key="i">
                  <sup
                    v-if="seg.badge !== undefined"
                    class="cite-badge"
                    :class="{ on: msg.citations.some((c) => c.cite_index === seg.badge) }"
                    @click="onBadgeClick(msg, seg.badge)"
                  >{{ seg.badge }}</sup>
                  <strong v-else-if="seg.strong" class="pre-wrap">{{ seg.text }}</strong>
                  <span v-else class="pre-wrap">{{ seg.text }}</span>
                </template>
              </div>

              <!-- 错误 -->
              <div v-if="msg.error" class="answer-error">⚠ {{ msg.error }}</div>

              <!-- 完成态指标（耗时明细、检索耗时、快速检索、模型名等技术细节仅对管理员展示） -->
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
                  :title="auth.isAdmin ? `寒暄类问题走快速通道，未检索条文、未调用模型（${msg.done.latency_ms}ms）` : undefined"
                >即时响应</span>
                <template v-if="auth.isAdmin && msg.done.answer_type !== 'smalltalk'">
                  <span
                    v-if="msg.done.latency_detail?.gen_ms != null"
                    class="metric-item"
                    :title="latencyTitle(msg.done)"
                  >
                    <template v-if="msg.done.latency_detail.cache === 'hit'">热点缓存 · {{ ((msg.done.latency_ms ?? 0) / 1000).toFixed(1) }}s · {{ msg.done.latency_detail.streamed_chars || 0 }} 字</template>
                    <template v-else-if="msg.done.latency_detail.cache === 'semantic'">语义缓存 · {{ ((msg.done.latency_ms ?? 0) / 1000).toFixed(1) }}s · {{ msg.done.latency_detail.streamed_chars || 0 }} 字</template>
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
                </template>
              </div>

              <!-- 耗时明细：仅管理员可见；首字之前/之后分组，组内按耗时降序 -->
              <div v-if="auth.isAdmin && latOpenId === msg.id && msg.done" class="lat-panel">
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

              <!-- 猜你想问 / 拒答建议 -->
              <div v-if="msg.suggestionsLoading && !readonlyHistory" class="suggestions suggestions-loading">
                <span class="sug-label">正在猜你想问…</span>
              </div>
              <div v-else-if="msg.done?.suggestions?.length && !readonlyHistory" class="suggestions">
                <span class="sug-label">{{ msg.done.answer_type === 'refused' ? '建议尝试：' : '猜你想问：' }}</span>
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
              <div
                v-if="msg.done && !msg.streaming && typeof msg.id === 'number' && !readonlyHistory"
                class="msg-actions"
              >
                <el-button
                  size="small"
                  :type="msg.feedbackRating === 1 ? 'primary' : 'default'"
                  :title="msg.feedbackRating === 1 ? '取消点赞' : '点赞'"
                  @click="submitFeedback(msg, 1)"
                >👍</el-button>
                <el-button
                  size="small"
                  :type="msg.feedbackRating === -1 ? 'primary' : 'default'"
                  :title="msg.feedbackRating === -1 ? '取消点踩' : '点踩/纠错'"
                  @click="openFeedbackDlg(msg)"
                >👎</el-button>
                <el-button
                  size="small"
                  :type="msg.favorited ? 'warning' : 'default'"
                  :icon="msg.favorited ? StarFilled : Star"
                  title="收藏答案"
                  @click="toggleFavorite(msg)"
                />
                <span v-if="msg.feedbackRating === 1" class="act-tip">已点赞 · 可取消</span>
                <span v-else-if="msg.feedbackRating === -1" class="act-tip">已反馈 · 可取消</span>
                <span v-if="msg.favorited" class="act-tip">已收藏</span>
              </div>
            </div>
          </div>
        </template>

        <div v-if="loadingSession" class="empty-tip">加载会话中…</div>
      </div>

      <!-- ============ 输入区 ============ -->
      <div v-if="readonlyHistory" class="readonly-history">
        <span class="readonly-badge">只读回看</span>
        <span>
          正在查看用户 #{{ currentSessionOwnerId }}<template v-if="currentSessionOwnerName">（{{ currentSessionOwnerName }}）</template>的历史会话，不能继续提问或反馈。
        </span>
      </div>
      <div v-else class="composer">
        <div class="composer-box">
          <div class="composer-settings">
            <div class="kb-picker">
              <span class="picker-label">知识库</span>
              <el-select
                v-model="settings.kbIds"
                class="kb-select"
                multiple
                clearable
                :multiple-limit="5"
                placeholder="全部知识库（可多选，最多 5 个）"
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
            <el-button v-if="sending" type="danger" plain class="stop-btn" :icon="VideoPause" @click="stopStream">
              停止
            </el-button>
            <el-button v-else type="primary" class="send-btn" :icon="Promotion" :disabled="!question.trim()" @click="send()">
              发送
            </el-button>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 右侧证据面板 ============ -->
    <aside v-if="evidenceOpen" class="evidence-panel">
      <div class="evidence-head">
        <span>本次回答参考条文</span>
        <el-tag size="small" type="info">{{ evidenceCitations.length }}</el-tag>
      </div>
      <div v-if="evidenceCitations.length" class="evidence-list">
        <p class="evidence-hint">点击「显示原文」查看整篇原文，并自动定位、高亮对应条文。</p>
        <div
          v-for="c in evidenceCitations"
          :id="`cite-${evidenceMsg?.id}-${c.cite_index}`"
          :key="c.cite_index"
          class="cite-card evidence-card"
          :class="{
            hl: selectedCite?.msgId === evidenceMsg?.id && selectedCite?.citeIndex === c.cite_index,
          }"
        >
          <div class="cite-top">
            <span class="cite-idx">[{{ c.cite_index }}]</span>
            <span class="cite-doc" :title="c.doc_title">{{ citationDoc(c) }}</span>
            <el-tag
              v-if="evidenceMsg?.done?.used_citations?.includes(c.cite_index)"
              size="small"
              type="success"
            >已采用</el-tag>
          </div>
          <div class="evidence-tags">
            <span v-if="c.article_no" class="cite-article">{{ c.article_no }}</span>
            <el-tag
              v-if="c.timeliness"
              size="small"
              :type="TIMELINESS_MAP[c.timeliness]?.type || 'info'"
            >{{ TIMELINESS_MAP[c.timeliness]?.label || c.timeliness }}</el-tag>
          </div>
          <div class="cite-snippet evidence-snippet">{{ c.snippet }}</div>
          <div class="evidence-foot">
            <span class="evidence-page">{{ c.page_no != null ? `第 ${c.page_no} 页` : '' }}</span>
            <el-button
              type="primary"
              plain
              size="small"
              class="source-btn"
              @click.stop="openSourceFor(c)"
            >显示原文</el-button>
          </div>
        </div>
      </div>
      <div v-else class="evidence-empty">
        <div class="evidence-empty-title">{{ evidenceMsg?.streaming ? '正在检索参考条文…' : '暂无参考条文' }}</div>
        <p v-if="evidenceMsg?.streaming">检索完成后，答案引用的条文会展示在这里。</p>
        <p v-else-if="evidenceMsg">本次回答没有引用具体条文。</p>
        <p v-else>提问后，答案引用的参考条文会集中显示在这里。</p>
      </div>
    </aside>

    <!-- ============ 原文定位弹窗 ============ -->
    <el-dialog
      v-model="sourceDlg"
      width="min(1080px, 94vw)"
      top="4vh"
      class="source-dialog"
      @closed="onSourceClosed"
    >
      <template #header>
        <div class="source-dialog-title">
          <span class="source-dialog-title-main">原文定位</span>
          <span v-if="sourceCitation" class="source-dialog-title-sub">
            [{{ sourceCitation.cite_index }}] {{ citationDoc(sourceCitation) }}
          </span>
          <el-button
            v-if="isSourcePdf && docFulltext && sourceViewMode === 'text'"
            link
            type="primary"
            class="source-mode-toggle"
            @click="showSourcePdf"
          >查看 PDF 原页</el-button>
        </div>
      </template>
      <template v-if="sourceCitation">
        <template v-if="sourceViewMode === 'pdf'">
          <div class="pdf-toolbar">
            <div class="pdf-nav">
              <el-button size="small" :disabled="sourcePdfLoading || sourcePdfPage <= 1" @click="sourcePdfGo(-1)">上一页</el-button>
              <span v-if="sourcePdfPageCount">第 {{ sourcePdfPage }} / {{ sourcePdfPageCount }} 页</span>
              <el-button size="small" :disabled="sourcePdfLoading || sourcePdfPage >= sourcePdfPageCount" @click="sourcePdfGo(1)">下一页</el-button>
            </div>
            <span v-if="sourcePdfMatchLabel" class="pdf-match">{{ sourcePdfMatchLabel }}</span>
            <el-button link type="primary" @click="showSourceText">纯文本模式</el-button>
          </div>
          <div v-if="sourcePdfLoading" class="pdf-placeholder">正在加载 PDF 原始页面…</div>
          <div v-else-if="sourcePdfError" class="pdf-error">
            <p>{{ sourcePdfError }}</p>
            <div class="pdf-error-actions">
              <el-button size="small" @click="retrySourcePdf">重试</el-button>
              <el-button size="small" type="primary" @click="showSourceText">查看纯文本全文</el-button>
            </div>
          </div>
          <div v-else-if="sourcePdfData" ref="sourcePdfScrollEl" class="pdf-scroll">
            <div
              ref="sourcePdfPageEl"
              class="pdf-page"
              :style="{ aspectRatio: `${sourcePdfData.width} / ${sourcePdfData.height}` }"
            >
              <img
                :src="sourcePdfData.image"
                :alt="`${sourcePdfData.title} 第 ${sourcePdfPage} 页原文`"
                draggable="false"
                @load="scrollToSourcePdfBox"
              />
              <svg
                v-if="sourcePdfBox"
                class="pdf-mark"
                :viewBox="`0 0 ${sourcePdfData.width} ${sourcePdfData.height}`"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <defs>
                  <mask
                    id="source-pdf-focus-mask"
                    maskUnits="userSpaceOnUse"
                    x="0"
                    y="0"
                    :width="sourcePdfData.width"
                    :height="sourcePdfData.height"
                  >
                    <rect x="0" y="0" :width="sourcePdfData.width" :height="sourcePdfData.height" fill="white" />
                    <rect
                      :x="sourcePdfBox.x"
                      :y="sourcePdfBox.y"
                      :width="sourcePdfBox.width"
                      :height="sourcePdfBox.height"
                      fill="black"
                    />
                  </mask>
                </defs>
                <rect
                  x="0"
                  y="0"
                  :width="sourcePdfData.width"
                  :height="sourcePdfData.height"
                  fill="rgba(15, 23, 42, 0.55)"
                  mask="url(#source-pdf-focus-mask)"
                />
                <rect
                  :x="sourcePdfBox.x"
                  :y="sourcePdfBox.y"
                  :width="sourcePdfBox.width"
                  :height="sourcePdfBox.height"
                  fill="none"
                  stroke="#f59e0b"
                  stroke-width="2.5"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
            </div>
          </div>
        </template>
        <template v-else>
          <div class="source-summary">
            <div class="source-summary-label">引用摘要</div>
            <div class="source-summary-text">{{ sourceCitation.snippet }}</div>
          </div>
          <div class="source-position">
            <span v-if="sourceCitation.article_no" class="source-position-article">{{ sourceCitation.article_no }}</span>
            <span v-if="sourceCitation.page_no != null">引用页码：第 {{ sourceCitation.page_no }} 页</span>
            <span v-if="sourceHitIndex >= 0" class="source-found">✓ 已在原文中定位并高亮</span>
            <span v-else-if="docFulltext && !docLoading" class="source-not-found">未精确匹配到段落，已展示原文全文</span>
          </div>
          <div v-if="docLoading" class="source-loading">正在加载原文…</div>
          <template v-else-if="docFulltext">
            <div class="article-meta source-meta">
              <span>{{ docFulltext.title }}</span>
              <span v-if="docFulltext.doc_no"> · {{ docFulltext.doc_no }}</span>
              <span v-if="docFulltext.page_count"> · 共 {{ docFulltext.page_count }} 页</span>
              <span v-if="docFulltext.chunk_count"> · {{ docFulltext.chunk_count }} 段</span>
            </div>
            <div v-if="docFulltext.paragraphs?.length" ref="sourceListEl" class="doc-paragraphs source-paragraphs">
              <p
                v-for="(p, i) in docFulltext.paragraphs"
                :id="`source-para-${i}`"
                :key="i"
                :class="{ 'source-hit': i === sourceHitIndex }"
              >
                <span v-if="i === sourceHitIndex" class="source-hit-tag">对应条文</span>{{ p }}
              </p>
            </div>
            <div v-else class="cite-snippet doc-fulltext source-plain">{{ docFulltext.content }}</div>
          </template>
          <div v-else class="source-fallback">
            未能加载原文文档，以下为该引用的摘要：{{ sourceCitation.snippet }}
          </div>
        </template>
      </template>
      <template #footer>
        <div class="source-footer">
          <span v-if="sourceCitation?.page_no != null" class="source-footer-loc">
            引用位置：第 {{ sourceCitation.page_no }} 页{{ sourceCitation.article_no ? ` · ${sourceCitation.article_no}` : '' }}
          </span>
          <span v-else class="source-footer-loc" />
          <div class="source-footer-actions">
            <el-button v-if="sourceCitation?.page_no != null" @click="downloadCitation(sourceCitation)">下载原文档</el-button>
            <el-button type="primary" @click="sourceDlg = false">关闭</el-button>
          </div>
        </div>
      </template>
    </el-dialog>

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
  width: 248px;
  flex-shrink: 0;
  border-right: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  padding: 16px 12px 14px;
  min-height: 0;
}

.new-chat {
  width: 100%;
  height: 38px;
  border-radius: 10px;
  font-weight: 600;
  margin-bottom: 14px;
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
  padding: 10px 28px 10px 12px;
  border-radius: 9px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: background-color 0.16s var(--ease-out), border-color 0.16s var(--ease-out);
}

.session-item:hover {
  background: var(--surface-2);
}

.session-item.active {
  background: var(--primary-soft);
  border-color: #d4e3fc;
}

.session-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--primary);
}

.session-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.session-item.active .session-title {
  color: var(--primary);
  font-weight: 600;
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
  background:
    radial-gradient(880px 320px at 50% 0%, rgba(219, 234, 254, 0.38) 0%, transparent 70%),
    var(--bg);
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 28px 7% 16px;
  min-height: 0;
}

.welcome {
  text-align: center;
  padding-top: 8vh;
  max-width: 580px;
  margin: 0 auto;
}

.welcome-logo {
  width: 56px;
  height: 56px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--primary);
  box-shadow: var(--shadow-md);
  color: var(--primary);
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0 auto 18px;
}

.welcome h2 {
  margin: 0 0 8px;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: var(--text-1);
}

.welcome p {
  margin: 0 0 30px;
  color: var(--text-2);
  font-size: 13.5px;
}

.examples {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 540px;
  margin: 0 auto;
}

.examples-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 4px 2px;
}

.examples-tip {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-2);
}

.examples-refresh {
  font-size: 12.5px;
  color: var(--primary);
}

.example-card {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 13px 16px;
  text-align: left;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--text-1);
  cursor: pointer;
  transition: background-color 0.16s var(--ease-out), border-color 0.16s var(--ease-out),
    color 0.16s var(--ease-out);
}

.example-card:hover {
  background: var(--surface-2);
  border-color: var(--primary);
  color: var(--text-1);
}

.example-text {
  flex: 1;
}

.example-arrow {
  flex-shrink: 0;
  font-size: 14px;
  color: var(--text-3);
  transition: transform 0.18s var(--ease-out), color 0.18s var(--ease-out);
}

.example-card:hover .example-arrow {
  color: var(--primary);
  transform: translateX(3px);
}

.row {
  display: flex;
  margin-bottom: 22px;
  gap: 12px;
  max-width: 920px;
  margin-left: auto;
  margin-right: auto;
}

.row.user {
  justify-content: flex-end;
}

.bubble.user-bubble {
  max-width: 72%;
  background: var(--surface-3);
  border: 1px solid var(--border-strong);
  border-top-color: var(--border-highlight);
  color: var(--text-1);
  padding: 11px 16px;
  border-radius: 8px 8px 4px 8px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  box-shadow: var(--shadow);
}

.assistant-avatar {
  width: 34px;
  height: 34px;
  border-radius: 6px;
  background: var(--surface-2);
  border: 1px solid var(--primary);
  color: var(--primary);
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.03em;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}

.assistant-body {
  flex: 1;
  min-width: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 4px 8px 8px 8px;
  padding: 16px 20px 14px;
}

.status-line {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
  font-size: 13px;
  padding: 2px 0;
}

.dot-stream {
  color: var(--primary);
  animation: blink 1s infinite;
  font-size: 20px;
  line-height: 14px;
}

.answer-text {
  font-size: 14.5px;
  line-height: 1.85;
  color: var(--text-1);
  word-break: break-word;
}

.pre-wrap {
  white-space: pre-wrap;
}

/* 模型偶尔用 ** 加粗：渲染成强调而不是露出星号，字重比浏览器默认的 700 轻一点 */
.answer-text strong {
  font-weight: 600;
}

.cite-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  margin: 0 2px;
  border-radius: 4px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  color: var(--primary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
  vertical-align: super;
  transition: background-color 0.14s var(--ease-out), color 0.14s var(--ease-out),
    border-color 0.14s var(--ease-out);
}

.cite-badge.on:hover {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-ink);
}

.answer-error {
  margin-top: 8px;
  padding: 10px 14px;
  background: var(--danger-soft);
  color: var(--danger);
  border-radius: var(--radius-sm);
  font-size: 13px;
}

/* ---------------- 引用角标与右侧参考条文卡片 ---------------- */
.cite-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-bottom: 8px;
  background: var(--surface);
  transition: border-color 0.2s, box-shadow 0.2s, opacity 0.2s;
}

.cite-card.hl {
  border-color: var(--primary);
  border-top-color: var(--border-highlight);
  box-shadow: 0 8px 16px rgba(0, 0, 0, 0.34);
  background: var(--surface-3);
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
  flex: 1;
  min-width: 0;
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

/* 右侧列表中的摘要保持紧凑，点击“显示原文”查看完整原文 */
.evidence-snippet {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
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
.readonly-history {
  display: flex;
  align-items: center;
  gap: 10px;
  border-top: 1px solid var(--border);
  background: var(--surface);
  padding: 16px 8%;
  color: var(--text-2);
  font-size: 13px;
}

.readonly-badge {
  flex-shrink: 0;
  padding: 3px 10px;
  border-radius: 4px;
  background: var(--primary-soft);
  border: 1px solid rgba(216, 174, 98, 0.32);
  color: var(--primary);
  font-weight: 600;
}

.composer {
  padding: 10px 7% 18px;
  background: transparent;
}

.composer-box {
  max-width: 920px;
  margin: 0 auto;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 10px 14px 12px;
  transition: border-color 0.18s var(--ease-out), box-shadow 0.18s var(--ease-out);
}

.composer-box:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px var(--primary-ring);
}

.composer-settings {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.kb-picker {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.picker-label {
  font-size: 12px;
  color: var(--text-2);
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.picker-empty {
  font-size: 12px;
  color: var(--text-3);
}

.kb-picker .el-select {
  max-width: 300px;
}

.settings-right {
  display: flex;
  align-items: center;
  gap: 14px;
}

.mini-select {
  width: 84px;
}

.composer-input {
  display: flex;
  align-items: flex-end;
  gap: 10px;
}

.composer-input :deep(.el-textarea) {
  flex: 1;
}

.composer-input :deep(.el-textarea__inner) {
  box-shadow: none !important;
  border: none !important;
  background: transparent;
  padding: 4px 2px;
  font-size: 14px;
  line-height: 1.65;
}

.send-btn,
.stop-btn {
  height: 44px;
  min-width: 86px;
  border-radius: 11px;
  font-size: 14px;
}

/* ---------------- 建议词 ---------------- */
.suggestions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--border);
  flex-wrap: wrap;
}

.sug-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-2);
}

.suggestions-loading .sug-label {
  opacity: 0.75;
}

.sug-chip {
  max-width: 100%;
  white-space: normal;
  height: auto;
  text-align: left;
  line-height: 1.45;
  padding: 6px 13px;
  background: var(--surface-2);
  border-color: var(--border);
  color: var(--text-1);
}

.sug-chip:hover {
  background: var(--surface-3);
  border-color: var(--primary);
  color: var(--primary);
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
  width: 396px;
  flex-shrink: 0;
  border-left: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.evidence-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 15px 16px 13px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}

.evidence-list {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
  scroll-behavior: smooth;
}

.evidence-hint {
  margin: 0 2px 12px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-2);
}

.evidence-empty {
  padding: 40px 20px;
  text-align: center;
  color: var(--text-3);
}

.evidence-empty-title {
  margin-bottom: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-2);
}

.evidence-empty p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.8;
}

.evidence-card {
  position: relative;
  background: var(--bg);
  transition: border-color 0.16s var(--ease-out), box-shadow 0.16s var(--ease-out),
    background-color 0.16s var(--ease-out);
}

.evidence-card:hover {
  background: var(--surface-2);
  border-color: var(--border-strong);
}

.evidence-card.hl {
  background: var(--surface-3);
  border-color: var(--border-strong);
  border-top-color: var(--border-highlight);
  box-shadow: 0 8px 14px rgba(0, 0, 0, 0.34);
}

.evidence-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.evidence-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}

.evidence-page {
  font-size: 11.5px;
  color: var(--text-3);
}

.source-btn {
  flex-shrink: 0;
}

/* 右侧列表展示引用摘要，完整原文在弹窗中查看 */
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
  padding: 4px 8px;
  border-left: 3px solid transparent;
  border-radius: 6px;
  text-align: justify;
  word-break: break-word;
  transition: background 0.2s, border-color 0.2s;
}

.article-meta {
  font-size: 11.5px;
  color: var(--text-3);
  margin-bottom: 4px;
}

/* ---------------- 原文定位弹窗 ---------------- */
.source-dialog-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  flex: 1;
  min-width: 0;
  padding-right: 24px;
}

.source-dialog-title-main {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
}

.source-dialog-title-sub {
  font-size: 13px;
  color: var(--text-2);
}

.source-mode-toggle {
  margin-left: auto;
  align-self: center;
  padding: 0;
}

.source-summary {
  margin-bottom: 12px;
  padding: 10px 12px;
  border-left: 3px solid var(--primary);
  border-radius: 6px;
  background: var(--primary-soft);
}

.source-summary-label {
  margin-bottom: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--primary);
}

.source-summary-text {
  font-size: 13px;
  line-height: 1.7;
  color: var(--text-1);
  white-space: pre-wrap;
  word-break: break-word;
}

.source-position {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--text-2);
}

.source-position-article {
  padding: 2px 8px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.source-found {
  color: var(--success);
  font-weight: 500;
}

.source-not-found {
  color: var(--text-3);
}

.source-loading,
.source-fallback {
  padding: 24px 12px;
  text-align: center;
  font-size: 13px;
  line-height: 1.8;
  color: var(--text-3);
}

.source-meta {
  margin-bottom: 8px;
}

.source-paragraphs {
  max-height: 56vh;
  overflow-y: auto;
  margin-top: 4px;
  padding: 4px 8px 4px 2px;
  scroll-behavior: smooth;
}

.doc-paragraphs p.source-hit {
  border-left-color: var(--primary);
  background: var(--highlight-bg);
  color: var(--text-1);
  box-shadow: inset 0 0 0 1px rgba(216, 174, 98, 0.28);
}

.source-hit-tag {
  display: inline-block;
  margin-right: 8px;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--primary);
  color: var(--primary-ink);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.7;
  user-select: none;
}

.source-plain {
  max-height: 56vh;
  overflow-y: auto;
  padding-right: 6px;
}

.source-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  width: 100%;
}

.source-footer-loc {
  font-size: 12px;
  color: var(--text-3);
  text-align: left;
}

.source-footer-actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.source-footer-actions .el-button + .el-button {
  margin-left: 0;
}

/* ---------------- PDF 原页模式（与检索页保持一致） ---------------- */
.pdf-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 10px;
  margin-bottom: 10px;
  background: var(--surface-2, #f5f7fa);
  border-radius: 6px;
}

.pdf-nav {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-2);
}

.pdf-nav .el-button + .el-button {
  margin-left: 0;
}

.pdf-match {
  font-size: 12px;
  color: var(--primary);
}

.pdf-match:has(+ .el-button) {
  margin-right: auto;
}

.pdf-placeholder {
  height: 300px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
  font-size: 13px;
}

.pdf-error {
  min-height: 240px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--text-2);
  font-size: 13px;
}

.pdf-error p {
  margin: 0;
}

.pdf-error-actions {
  display: flex;
  gap: 8px;
}

.pdf-scroll {
  height: 68vh;
  max-height: 720px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--sidebar-bg);
  padding: 14px;
  box-sizing: border-box;
}

.pdf-page {
  position: relative;
  width: 100%;
  max-width: 900px;
  margin: 0 auto;
  line-height: 0;
  background: #fff;
  box-shadow: 0 2px 10px rgba(15, 23, 42, .12);
}

.pdf-page img {
  display: block;
  width: 100%;
  height: 100%;
  user-select: none;
}

.pdf-mark {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.pdf-mark rect {
  pointer-events: none;
}
</style>
