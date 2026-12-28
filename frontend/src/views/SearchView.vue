<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search, Download, Document, ChatDotRound, Star, StarFilled } from '@element-plus/icons-vue'
import { retrieveApi, documentApi, articleFavoriteApi } from '../api'
import { useKbStore } from '../stores/kb'
import type { DocFulltext, PdfPageView, PdfRect, SearchHit } from '../types'

type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

const route = useRoute()
const router = useRouter()
const kbStore = useKbStore()
const q = ref('')
const mode = ref<'keyword' | 'vector' | 'hybrid'>('hybrid')
const kbId = ref<string | number>('')
const category = ref('')
const timeliness = ref('')
const topK = ref(10)
const searching = ref(false)
const items = ref<SearchHit[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(10)
const latency = ref<number | null>(null)

const TIMELINESS: Record<string, { label: string; type: TagType }> = {
  effective: { label: '现行有效', type: 'success' },
  amended: { label: '已修订', type: 'warning' },
  repealed: { label: '已废止', type: 'danger' },
  unknown: { label: '未知', type: 'info' },
}

// ---------------------------------------------------------------- 摘要展开
// 后端 snippet 固定截断到 220 字（防响应过大），完整正文放在 content / content_html；
// 长条文默认折叠，点「展开全文」原地渲染全文，再点收起。
const EXPAND_CHUNK_PAGE_SIZE = 20 // 与 DocumentDetailView 默认每页切片数保持一致
const expanded = reactive<Record<string, boolean>>({})
const favKeys = ref<Set<string>>(new Set())

function articleFavKey(it: SearchHit): string {
  return `${it.source_type}:${it.source_id}`
}

function isArticleFavorited(it: SearchHit): boolean {
  return favKeys.value.has(articleFavKey(it))
}

async function loadArticleFavKeys() {
  try {
    const res = await articleFavoriteApi.keys()
    favKeys.value = new Set(res.keys || [])
  } catch {
    /* 忽略收藏态加载失败 */
  }
}

async function toggleArticleFavorite(it: SearchHit) {
  const key = articleFavKey(it)
  try {
    if (favKeys.value.has(key)) {
      await articleFavoriteApi.remove(it.source_type, it.source_id)
      const next = new Set(favKeys.value)
      next.delete(key)
      favKeys.value = next
      ElMessage.success('已取消条文收藏')
    } else {
      await articleFavoriteApi.add({
        source_type: it.source_type,
        source_id: it.source_id,
        document_id: it.document_id ?? null,
        doc_title: it.doc_title || it.title || `条目 #${it.source_id}`,
        doc_no: it.doc_no ?? null,
        article_no: it.article_no ?? null,
        page_no: it.page_no ?? null,
        category: it.category ?? null,
        timeliness: it.timeliness ?? null,
        snippet: (it.content || it.snippet || '').slice(0, 900),
      })
      const next = new Set(favKeys.value)
      next.add(key)
      favKeys.value = next
      ElMessage.success('已加入「我的收藏 → 条文收藏」')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  }
}

function askWithArticle(it: SearchHit) {
  const title = it.doc_title || it.title || '该金融制度'
  const art = it.article_no ? ` ${it.article_no}` : ''
  const excerpt = (it.snippet || '').replace(/\s+/g, ' ').trim().slice(0, 140)
  const prompt = excerpt
    ? `请结合现行金融监管要求，详细解读《${title}》${art}的核心规定与合规要点（条文摘录：${excerpt}）`
    : `请结合现行金融监管要求，详细解读《${title}》${art}的核心规定与合规要点。`
  docDlg.value = false
  router.push({ name: 'chat', query: { q: prompt } })
}

function hitKey(it: SearchHit) {
  return `${it.source_type}-${it.source_id}`
}
function isExpanded(it: SearchHit) {
  return !!expanded[hitKey(it)]
}
function canExpand(it: SearchHit) {
  return (
    !!it.truncated ||
    (!!it.content && it.content.length > String(it.snippet || '').length + 2)
  )
}
function toggleExpand(it: SearchHit) {
  const key = hitKey(it)
  expanded[key] = !expanded[key]
}

// 追到原文：chunk 定位到文档切片的对应页，知识点打开详情页（含完整正文与关联条文）
function openSource(it: SearchHit) {
  if (it.source_type === 'knowledge_point') {
    router.push({ name: 'knowledge-point-detail', params: { id: String(it.source_id) } })
    return
  }
  if (!it.document_id) return
  const query: Record<string, string> = { chunk: String(it.source_id) }
  if (typeof it.chunk_index === 'number' && it.chunk_index >= 0) {
    query.page = String(Math.floor(it.chunk_index / EXPAND_CHUNK_PAGE_SIZE) + 1)
  }
  router.push({ name: 'document-detail', params: { id: String(it.document_id) }, query })
}

async function doSearch(p = 1) {
  if (!q.value.trim()) { ElMessage.warning('请输入检索词'); return }
  searching.value = true
  page.value = p
  // 换检索词/翻页后收起全部展开项，避免同一卡片残留上一次的展开状态
  for (const key of Object.keys(expanded)) delete expanded[key]
  // URL ?q= 同步
  router.replace({ query: { ...route.query, q: q.value.trim() } })
  try {
    const data: any = await retrieveApi.search({
      q: q.value.trim(), mode: mode.value, kb_id: kbId.value || undefined,
      category: category.value || undefined, timeliness: timeliness.value || undefined,
      page: page.value, size: size.value, highlight: true,
    })
    items.value = data.items || []
    total.value = data.total || 0
    latency.value = data.latency_ms
  } catch (e: any) {
    ElMessage.error(e?.message || '检索失败')
  } finally {
    searching.value = false
  }
}

function goPage(p: number) { doSearch(p) }

async function download(item: any) {
  if (!item.document_id) return
  try { await documentApi.download(item.document_id, `${item.doc_title || 'document'}.pdf`) }
  catch (e: any) { ElMessage.error(e?.message || '下载失败') }
}

// ---------------------------------------------------------------- 全文弹窗
const docDlg = ref(false)
const docLoading = ref(false)
const docData = ref<DocFulltext | null>(null)
const docBodyEl = ref<HTMLElement | null>(null)
const docCache: Record<number, DocFulltext> = {}
const docHit = ref<SearchHit | null>(null)
let openSeq = 0
const isPdfDocument = computed(() => (docData.value?.file_ext || '').toLowerCase() === '.pdf')

// PDF 原文预览：页面图片由后端按需渲染；点击结果时翻译原文定位，
// 翻页后仍保留目标页坐标，这样回看目标页时可以恢复遮罩与画框。
const docViewMode = ref<'text' | 'pdf'>('text')
const pdfData = ref<PdfPageView | null>(null)
const pdfLoading = ref(false)
const pdfError = ref('')
const pdfPage = ref(1)
const pdfPageCount = ref(0)
const pdfScrollEl = ref<HTMLElement | null>(null)
const pdfPageEl = ref<HTMLElement | null>(null)
const pdfTarget = ref<{
  page: number
  box: PdfRect | null
  matchType: PdfPageView['match_type']
  matchScore: number
} | null>(null)
const textMatchIndex = ref(-1)
let pdfRequestSeq = 0

const sourceDocHeading = computed(() => {
  const it = docHit.value
  if (!it) return docData.value?.title || '未知文档'
  if (it.source_type === 'knowledge_point') return `知识点 KP-${it.source_id}`
  return it.doc_title || it.title || docData.value?.title || '未知文档'
})

const pdfBox = computed<PdfRect | null>(() => {
  const target = pdfTarget.value
  if (!target || !target.box || target.page !== pdfPage.value) return null
  return target.box
})

const pdfMatchLabel = computed(() => {
  const target = pdfTarget.value
  if (!target) return ''
  if (target.matchType === 'exact') return '已定位并高亮'
  if (target.matchType === 'fuzzy') return '已高亮最相近的条文区域'
  if (target.matchType === 'article') return '已定位到条号所在位置'
  return '未找到对应文本，可翻页查看'
})

function compact(s: unknown): string {
  return String(s || '').replace(/\s+/g, '')
}

/** 在全文段落中定位该检索结果对应的条文（优先条号，其次摘要文本） */
function findParaIndex(paragraphs: string[], it: any): number {
  const articleNo = compact(it.article_no)
  if (articleNo) {
    const idx = paragraphs.findIndex((p) => compact(p).startsWith(articleNo))
    if (idx >= 0) return idx
  }
  const probe = compact(String(it.snippet || '').slice(0, 40))
  if (probe) {
    const idx = paragraphs.findIndex((p) => compact(p).includes(probe))
    if (idx >= 0) return idx
  }
  return -1
}

/** 纯文本全文内定位并滚动到对应条文 */
async function locateTextParagraph(it: any) {
  const idx = findParaIndex(docData.value?.paragraphs || [], it)
  textMatchIndex.value = idx
  if (idx < 0) return
  await nextTick()
  const container = docBodyEl.value
  const el = document.getElementById(`dlg-para-${idx}`)
  if (!container || !el) return
  const top = el.getBoundingClientRect().top - container.getBoundingClientRect().top
  container.scrollTop += top - 8
}

function scrollToPdfBox() {
  const container = pdfScrollEl.value
  const page = pdfPageEl.value
  const data = pdfData.value
  if (!container || !page || !data) return
  const box = pdfBox.value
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

async function loadPdfPage(page: number, locate = false, it?: SearchHit | null) {
  const docId = docData.value?.document_id
  if (!docId) return
  const seq = ++pdfRequestSeq
  pdfLoading.value = true
  pdfError.value = ''
  pdfData.value = null
  try {
    const payload: { page: number; text?: string; article_no?: string } = { page }
    if (locate && it) {
      payload.text = it.content || it.snippet || ''
      if (it.article_no) payload.article_no = it.article_no
    }
    const data = await documentApi.pdfPage(docId, payload)
    if (seq !== pdfRequestSeq) return
    pdfData.value = data
    pdfPage.value = data.page_no
    pdfPageCount.value = data.page_count
    if (locate) {
      pdfTarget.value = {
        page: data.page_no,
        box: data.box,
        matchType: data.match_type,
        matchScore: data.match_score,
      }
    }
    await nextTick()
    if (seq === pdfRequestSeq) scrollToPdfBox()
  } catch (e: any) {
    if (seq === pdfRequestSeq) pdfError.value = e?.message || 'PDF 原文加载失败'
  } finally {
    if (seq === pdfRequestSeq) pdfLoading.value = false
  }
}

async function pdfGo(delta: number) {
  if (pdfLoading.value) return
  const target = pdfPage.value + delta
  if (target < 1 || target > pdfPageCount.value) return
  await loadPdfPage(target)
}

function retryPdf() {
  loadPdfPage(pdfPage.value || 1, true, docHit.value)
}

async function showTextFulltext(it: SearchHit | null = docHit.value) {
  ++pdfRequestSeq
  docViewMode.value = 'text'
  pdfLoading.value = false
  await locateTextParagraph(it)
}

/** 从纯文本切回已经加载的 PDF 页；若首次加载被取消/失败，则按目标条文重新加载 */
async function showPdfView() {
  if (!isPdfDocument.value) return
  docViewMode.value = 'pdf'
  if (!pdfData.value) {
    await loadPdfPage(pdfPage.value || 1, true, docHit.value)
    return
  }
  await nextTick()
  scrollToPdfBox()
}

async function openDocumentView(it: SearchHit) {
  if (isPdfDocument.value) {
    docViewMode.value = 'pdf'
    await loadPdfPage(Number(it.page_no) || 1, true, it)
  } else {
    docViewMode.value = 'text'
    await locateTextParagraph(it)
  }
}

/** 点击检索结果：PDF 展示原页并高亮条文；非 PDF 仍展示纯文本全文 */
async function openFulltext(it: SearchHit) {
  if (!it.document_id) {
    ElMessage.warning('该结果没有关联文档')
    return
  }
  const seq = ++openSeq
  ++pdfRequestSeq
  docDlg.value = true
  docHit.value = it
  docViewMode.value = 'text'
  pdfData.value = null
  pdfLoading.value = false
  pdfError.value = ''
  pdfPage.value = 1
  pdfPageCount.value = 0
  pdfTarget.value = null
  textMatchIndex.value = -1
  docData.value = docCache[it.document_id] || null
  if (!docData.value) {
    docLoading.value = true
    try {
      const data = await documentApi.fulltext(it.document_id)
      if (seq !== openSeq) return
      docData.value = data
      docCache[it.document_id] = data
    } catch (e: any) {
      if (seq !== openSeq) return
      ElMessage.error(e?.message || '加载文档全文失败')
      docDlg.value = false
      return
    } finally {
      if (seq === openSeq) docLoading.value = false
    }
  }
  if (seq !== openSeq || !docData.value) return
  await openDocumentView(it)
}

kbStore.ensureLoaded()

onMounted(() => {
  void loadArticleFavKeys()
  // 支持 ?q= 直达检索；?category= 用于从概览的分类分布跳转
  const qs = (route.query.q as string) || ''
  const cat = (route.query.category as string) || ''
  if (cat) category.value = cat
  if (qs.trim()) { q.value = qs; doSearch(1) }
})
</script>

<template>
  <div class="doc-page">
    <header class="doc-header">
      <div><h1>检索中心</h1><p>纯检索（无 LLM），支持关键词 / 向量 / 混合三种模式，结果含条文与页码定位</p></div>
    </header>

    <div class="search-bar">
      <el-input v-model="q" class="grow" style="flex:1; min-width:220px" clearable placeholder="输入检索词，Enter 检索" :prefix-icon="Search" @keyup.enter="doSearch(1)" />
      <el-radio-group v-model="mode">
        <el-radio-button value="hybrid">混合</el-radio-button>
        <el-radio-button value="vector">向量</el-radio-button>
        <el-radio-button value="keyword">关键词</el-radio-button>
      </el-radio-group>
      <el-select v-model="kbId" style="width:160px" clearable placeholder="全部知识库">
        <el-option v-for="kb in kbStore.list" :key="kb.id" :value="kb.id" :label="kb.name" />
      </el-select>
      <el-select v-model="category" style="width:120px" clearable placeholder="全部分类">
        <el-option value="banking" label="银行监管" />
        <el-option value="securities" label="证券行业" />
        <el-option value="insurance" label="保险制度" />
      </el-select>
      <el-select v-model="timeliness" style="width:120px" clearable placeholder="全部时效">
        <el-option value="effective" label="现行有效" />
        <el-option value="amended" label="已修订" />
        <el-option value="repealed" label="已废止" />
      </el-select>
      <el-select v-model="size" style="width:100px" @change="doSearch(1)">
        <el-option :value="10" label="10 条/页" />
        <el-option :value="20" label="20 条/页" />
        <el-option :value="50" label="50 条/页" />
      </el-select>
      <el-button type="primary" :icon="Search" :loading="searching" @click="doSearch(1)">检索</el-button>
    </div>

    <div v-if="latency != null" class="latency-line">耗时 {{ latency }} ms · 共 {{ total }} 条结果</div>

    <div v-if="searching" class="empty-tip">检索中…</div>
    <el-empty v-else-if="!items.length && q" description="未命中任何切片，建议更换关键词或扩大知识库范围" />
    <el-empty v-else-if="!items.length" description="输入检索词，Enter 或点击「检索」开始" />
    <div v-else class="result-list">
      <div v-for="it in items" :key="`${it.source_type}-${it.source_id}`" class="result-card" @click="openFulltext(it)">
        <div class="result-top">
          <span class="cite-idx">#{{ it.rank }}</span>
          <el-tag v-if="it.source_type === 'knowledge_point'" size="small">知识点</el-tag>
          <span class="cite-doc" :title="it.doc_title || it.title || ''">{{ it.doc_title || it.title }}</span>
          <span v-if="it.article_no" class="cite-article">{{ it.article_no }}</span>
          <el-tag v-if="it.timeliness" size="small" :type="TIMELINESS[it.timeliness]?.type || 'info'">{{ TIMELINESS[it.timeliness]?.label || it.timeliness }}</el-tag>
          <el-tag v-if="it.page_no != null" size="small" type="info">第 {{ it.page_no }} 页</el-tag>
        </div>
        <div class="result-snippet">
          <template v-if="isExpanded(it)">
            <span v-if="it.content_html" v-html="it.content_html"></span>
            <span v-else class="expanded-plain">{{ it.content || it.snippet }}</span>
          </template>
          <template v-else>
            <span v-if="it.highlight" v-html="it.highlight"></span>
            <span v-else>{{ it.snippet }}</span>
          </template>
        </div>
        <div class="result-foot">
          <el-button
            v-if="canExpand(it)"
            link
            type="primary"
            class="expand-btn"
            @click.stop="toggleExpand(it)"
          >{{ isExpanded(it) ? '收起' : '展开全文' }}</el-button>
          <span v-if="it.doc_no">{{ it.doc_no }}</span>
          <span v-if="it.vector_rank != null">向量 #{{ it.vector_rank }}</span>
          <span v-if="it.keyword_rank != null">关键词 #{{ it.keyword_rank }}</span>
          <span>得分 {{ it.score }}</span>
          <el-button link type="primary" :icon="ChatDotRound" @click.stop="askWithArticle(it)">针对此条文提问</el-button>
          <el-button
            link
            :type="isArticleFavorited(it) ? 'warning' : 'primary'"
            :icon="isArticleFavorited(it) ? StarFilled : Star"
            @click.stop="toggleArticleFavorite(it)"
          >{{ isArticleFavorited(it) ? '已收藏' : '收藏条文' }}</el-button>
          <el-button v-if="it.document_id" link type="primary" :icon="Document" @click.stop="openFulltext(it)">查看全文</el-button>
          <el-button v-if="it.document_id" link type="primary" :icon="Download" @click.stop="download(it)">下载原文</el-button>
        </div>
      </div>
    </div>

    <div v-if="total > size" class="pagination" style="margin-top:14px">
      <el-pagination
        background
        layout="total, prev, pager, next, sizes"
        :total="total"
        :page-sizes="[10, 20, 50]"
        v-model:current-page="page"
        v-model:page-size="size"
        @current-change="goPage"
        @size-change="() => doSearch(1)"
      />
    </div>

    <!-- 文档预览弹窗：PDF 展示原页并高亮命中条文，其他格式回退纯文本 -->
    <el-dialog v-model="docDlg" width="min(1080px, 94vw)" top="4vh">
      <template #header>
        <div class="source-dialog-head">
          <div class="source-dialog-title">
            <span class="source-dialog-title-main">原文定位</span>
            <span v-if="docHit" class="source-dialog-title-sub">[{{ docHit.rank }}] {{ sourceDocHeading }}</span>
          </div>
          <div class="source-dialog-actions">
            <el-button
              v-if="docHit"
              size="small"
              type="primary"
              plain
              :icon="ChatDotRound"
              @click="askWithArticle(docHit)"
            >针对此条文提问</el-button>
            <el-button
              v-if="docHit"
              size="small"
              :type="isArticleFavorited(docHit) ? 'warning' : 'default'"
              plain
              :icon="isArticleFavorited(docHit) ? StarFilled : Star"
              @click="toggleArticleFavorite(docHit)"
            >{{ isArticleFavorited(docHit) ? '已收藏' : '收藏' }}</el-button>
            <el-button
              v-if="isPdfDocument && docViewMode === 'text'"
              link
              type="primary"
              class="source-mode-toggle"
              @click="showPdfView"
            >查看 PDF 原页</el-button>
          </div>
        </div>
      </template>
      <div v-if="docLoading" class="empty-tip">正在加载文档…</div>
      <template v-else-if="docData">
        <div v-if="docViewMode === 'pdf'" class="doc-dialog-meta">
          <span v-if="docData.doc_no">{{ docData.doc_no }}</span>
          <span v-if="docData.page_count">共 {{ docData.page_count }} 页</span>
          <span v-if="docData.chunk_count">{{ docData.chunk_count }} 段</span>
          <span>原始 PDF · 条文位置已标注</span>
        </div>
        <template v-if="docViewMode === 'pdf'">
          <div class="pdf-toolbar">
            <div class="pdf-nav">
              <el-button size="small" :disabled="pdfLoading || pdfPage <= 1" @click="pdfGo(-1)">上一页</el-button>
              <span v-if="pdfPageCount">第 {{ pdfPage }} / {{ pdfPageCount }} 页</span>
              <el-button size="small" :disabled="pdfLoading || pdfPage >= pdfPageCount" @click="pdfGo(1)">下一页</el-button>
            </div>
            <span v-if="pdfMatchLabel" class="pdf-match">{{ pdfMatchLabel }}</span>
            <el-button link type="primary" @click="showTextFulltext(docHit)">纯文本模式</el-button>
          </div>
          <div v-if="pdfLoading" class="empty-tip pdf-placeholder">正在加载 PDF 原始页面…</div>
          <div v-else-if="pdfError" class="pdf-error">
            <p>{{ pdfError }}</p>
            <div class="pdf-error-actions">
              <el-button size="small" @click="retryPdf">重试</el-button>
              <el-button size="small" type="primary" @click="showTextFulltext(docHit)">查看纯文本全文</el-button>
            </div>
          </div>
          <div v-else-if="pdfData" ref="pdfScrollEl" class="pdf-scroll">
            <div
              ref="pdfPageEl"
              class="pdf-page"
              :style="{ aspectRatio: `${pdfData.width} / ${pdfData.height}` }"
            >
              <img
                :src="pdfData.image"
                :alt="`${docData.title} 第 ${pdfPage} 页原文`"
                draggable="false"
                @load="scrollToPdfBox"
              />
              <svg
                v-if="pdfBox"
                class="pdf-mark"
                :viewBox="`0 0 ${pdfData.width} ${pdfData.height}`"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <defs>
                  <mask
                    id="pdf-focus-mask"
                    maskUnits="userSpaceOnUse"
                    x="0"
                    y="0"
                    :width="pdfData.width"
                    :height="pdfData.height"
                  >
                    <rect x="0" y="0" :width="pdfData.width" :height="pdfData.height" fill="white" />
                    <rect
                      :x="pdfBox.x"
                      :y="pdfBox.y"
                      :width="pdfBox.width"
                      :height="pdfBox.height"
                      fill="black"
                    />
                  </mask>
                </defs>
                <rect
                  x="0"
                  y="0"
                  :width="pdfData.width"
                  :height="pdfData.height"
                  fill="rgba(15, 23, 42, 0.55)"
                  mask="url(#pdf-focus-mask)"
                />
                <rect
                  :x="pdfBox.x"
                  :y="pdfBox.y"
                  :width="pdfBox.width"
                  :height="pdfBox.height"
                  fill="none"
                  stroke="#f59e0b"
                  stroke-width="2.5"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
            </div>
          </div>
        </template>
        <div v-else class="doc-text-view source-text-view">
          <div v-if="docHit" class="source-summary">
            <div class="source-summary-label">引用摘要</div>
            <div class="source-summary-text">{{ docHit.snippet }}</div>
          </div>
          <div v-if="docHit" class="source-position">
            <span v-if="docHit.article_no" class="source-position-article">{{ docHit.article_no }}</span>
            <span v-if="docHit.page_no != null">引用页码：第 {{ docHit.page_no }} 页</span>
            <span v-if="textMatchIndex >= 0" class="source-found">✓ 已在原文中定位并高亮</span>
            <span v-else class="source-not-found">未精确匹配到段落，已展示原文全文</span>
          </div>
          <div class="source-meta">
            <span>{{ docData.title }}</span>
            <span v-if="docData.doc_no"> · {{ docData.doc_no }}</span>
            <span v-if="docData.page_count"> · 共 {{ docData.page_count }} 页</span>
            <span v-if="docData.chunk_count"> · {{ docData.chunk_count }} 段</span>
          </div>
          <div ref="docBodyEl" class="doc-dialog-body source-paragraphs">
            <template v-if="docData.paragraphs?.length">
              <p
                v-for="(p, i) in docData.paragraphs"
                :id="`dlg-para-${i}`"
                :key="i"
                :class="{ 'source-hit': i === textMatchIndex }"
              >
                <span v-if="i === textMatchIndex" class="source-hit-tag">对应条文</span>{{ p }}
              </p>
            </template>
            <p v-else>{{ docData.content }}</p>
          </div>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.search-bar { display:flex; gap:10px; margin-bottom:12px; align-items:center; flex-wrap:wrap; }
.search-bar .grow { flex:1; min-width:220px; }
.latency-line { font-size:12px; color:var(--text-3); margin-bottom:12px; }
.result-list { display:flex; flex-direction:column; gap:10px; }
.result-card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:14px; cursor:pointer; transition:border-color .15s; }
.result-card:hover { border-color:var(--primary); }
.result-top { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:8px; }
.result-snippet { font-size:13.5px; line-height:1.7; color:var(--text-2); white-space:pre-wrap; word-break:break-word; }
/* 后端返回的 <em> 高亮：只改颜色/底色，不用斜体 */
.result-snippet :deep(em) { font-style:normal; color:var(--primary); background:var(--primary-soft); padding:0 1px; border-radius:2px; }
.result-foot { display:flex; gap:12px; margin-top:8px; font-size:11.5px; color:var(--text-3); flex-wrap:wrap; align-items:center; }
.doc-dialog-meta { display:flex; gap:12px; font-size:12px; color:var(--text-3); margin-bottom:8px; }
.doc-dialog-body { max-height:68vh; overflow-y:auto; padding-right:4px; }
.doc-dialog-body p { margin:0 0 10px; font-size:13.5px; line-height:1.75; color:var(--text-2); text-align:justify; word-break:break-word; }
.doc-dialog-body p.text-match { color:var(--danger); font-weight:600; }

/* 纯文本模式：与智能问答「原文定位」保持一致（摘要、定位提示与对应条文高亮） */
.source-dialog-head { display:flex; align-items:center; gap:12px; width:100%; padding-right:24px; }
.source-dialog-title { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; flex:1; min-width:0; }
.source-dialog-title-main { font-size:16px; font-weight:600; color:var(--text-1); }
.source-dialog-title-sub { font-size:13px; color:var(--text-2); }
.source-dialog-actions { display:flex; align-items:center; gap:8px; flex-shrink:0; }
.source-mode-toggle { flex:none; padding:0; }
.source-summary { margin-bottom:12px; padding:10px 12px; border-left:3px solid var(--primary); border-radius:6px; background:var(--primary-soft); }
.source-summary-label { margin-bottom:4px; font-size:11.5px; font-weight:600; color:var(--primary); }
.source-summary-text { font-size:13px; line-height:1.7; color:var(--text-1); white-space:pre-wrap; word-break:break-word; }
.source-position { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:10px; font-size:12px; color:var(--text-2); }
.source-position-article { padding:2px 8px; border-radius:4px; background:var(--primary-soft); color:var(--primary); font-weight:600; }
.source-found { color:var(--success); font-weight:500; }
.source-not-found { color:var(--text-3); }
.source-meta { margin-bottom:8px; font-size:11.5px; color:var(--text-3); }
.doc-dialog-body.source-paragraphs { max-height:56vh; margin-top:4px; padding:4px 8px 4px 2px; font-size:12.5px; line-height:1.7; color:var(--text-2); scroll-behavior:smooth; }
.source-paragraphs p { margin:0 0 8px; padding:4px 8px; border-left:3px solid transparent; border-radius:6px; font-size:12.5px; line-height:1.7; color:var(--text-2); text-align:justify; word-break:break-word; transition:background .2s, border-color .2s; }
.source-paragraphs p.source-hit { border-left-color:var(--primary); background:var(--highlight-bg); color:var(--text-1); box-shadow:inset 0 0 0 1px rgba(216, 174, 98, .28); }
.source-hit-tag { display:inline-block; margin-right:8px; padding:0 6px; border-radius:4px; background:var(--primary); color:var(--primary-ink); font-size:11px; font-weight:600; line-height:1.7; user-select:none; }

.pdf-toolbar { display:flex; align-items:center; gap:12px; flex-wrap:wrap; padding:8px 10px; margin-bottom:10px; background:var(--surface-2, #f5f7fa); border-radius:6px; }
.pdf-nav { display:flex; align-items:center; gap:8px; font-size:12.5px; color:var(--text-2); }
.pdf-nav .el-button + .el-button { margin-left:0; }
.pdf-match { font-size:12px; color:var(--primary); }
.pdf-match:has(+ .el-button) { margin-right:auto; }
.pdf-placeholder { height:300px; display:flex; align-items:center; justify-content:center; }
.pdf-error { min-height:240px; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:10px; color:var(--text-2); font-size:13px; }
.pdf-error p { margin:0; }
.pdf-error-actions { display:flex; gap:8px; }
.pdf-scroll { height:68vh; max-height:720px; overflow:auto; border:1px solid var(--border); border-radius:var(--radius); background:var(--sidebar-bg); padding:14px; box-sizing:border-box; }
.pdf-page { position:relative; width:100%; max-width:900px; margin:0 auto; line-height:0; background:#fff; box-shadow:0 2px 10px rgba(15, 23, 42, .12); }
.pdf-page img { display:block; width:100%; height:100%; user-select:none; }
.pdf-mark { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }
.pdf-mark rect { pointer-events:none; }
.result-foot .el-button { margin-left:0; padding:0; font-size:11.5px; }
</style>
