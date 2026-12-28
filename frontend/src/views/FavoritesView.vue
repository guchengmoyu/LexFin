<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowLeft,
  ChatDotRound,
  CopyDocument,
  Delete,
  Download,
  EditPen,
  Link,
  MagicStick,
  Search,
} from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { articleFavoriteApi, favoriteApi, newsApi, newsFavoriteApi, qaApi } from '../api'
import { useAuthStore } from '../stores/auth'
import { parseAnswer, plainAnswer } from '../utils/answerText'
import type { ArticleFavoriteItem, FavoriteItem, NewsAnalysis, NewsItem } from '../types'

const router = useRouter()
const auth = useAuthStore()

const tab = ref<'fav' | 'news' | 'article'>('fav')

// ================================================================ 问答收藏
const list = ref<FavoriteItem[]>([])
const total = ref(0)
const qaTotalAll = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)

const qaKeyword = ref('')
const qaOnlyNoted = ref(false)

const isQaFiltering = computed(() => Boolean(qaKeyword.value.trim()) || qaOnlyNoted.value)

// 右侧详情
const selected = ref<FavoriteItem | null>(null)
const detail = ref<any>(null)
const detailLoading = ref(false)

// 合规笔记内联编辑
const noteEditing = ref(false)
const noteDraft = ref('')
const noteSaving = ref(false)

async function load(autoSelectFirst = true): Promise<void> {
  loading.value = true
  try {
    const data: any = await favoriteApi.list(page.value, size.value, {
      q: qaKeyword.value,
      only_noted: qaOnlyNoted.value,
    })
    list.value = data.items || []
    total.value = data.total || 0
    if (!isQaFiltering.value) {
      qaTotalAll.value = total.value
    }

    if (!list.value.length) {
      selected.value = null
      detail.value = null
      noteEditing.value = false
      return
    }

    // 保留当前选中项（若仍在当前页），否则自动选中首条避免右侧大块空白
    const existing = selected.value
      ? list.value.find((item) => item.message_id === selected.value?.message_id)
      : null
    if (existing) {
      selected.value = existing
    } else if (autoSelectFirst) {
      await openDetail(list.value[0])
    }
  } catch (e: any) {
    ElMessage.error(e.message || '加载问答收藏失败')
  } finally {
    loading.value = false
  }
}

function searchQa(): void {
  page.value = 1
  load(true)
}

function resetQaFilter(): void {
  qaKeyword.value = ''
  qaOnlyNoted.value = false
  page.value = 1
  load(true)
}

async function openDetail(f: FavoriteItem): Promise<void> {
  selected.value = f
  detail.value = null
  noteEditing.value = false
  noteDraft.value = f.note || ''
  detailLoading.value = true
  try {
    const data: any = await qaApi.messageDetail(f.message_id)
    if (selected.value?.message_id !== f.message_id) return
    detail.value = {
      ...data,
      question: data?.question || f.question || '',
      answer: data?.content ?? data?.answer ?? f.answer_digest ?? '',
    }
  } catch (e: any) {
    if (selected.value?.message_id !== f.message_id) return
    detail.value = {
      question: f.question || '',
      answer: f.answer_digest || '',
      error: e.message || '加载问答详情失败',
    }
  } finally {
    if (selected.value?.message_id === f.message_id) detailLoading.value = false
  }
}

function startEditNote(): void {
  if (!selected.value) return
  noteDraft.value = selected.value.note || ''
  noteEditing.value = true
}

function cancelEditNote(): void {
  noteEditing.value = false
  noteDraft.value = selected.value?.note || ''
}

async function saveNote(): Promise<void> {
  if (!selected.value) return
  noteSaving.value = true
  try {
    const updated: any = await favoriteApi.updateNote(selected.value.message_id, noteDraft.value)
    const savedNote = updated?.note ?? (noteDraft.value.trim() || '')
    selected.value.note = savedNote
    const target = list.value.find((item) => item.message_id === selected.value?.message_id)
    if (target) target.note = savedNote
    noteEditing.value = false
    ElMessage.success(savedNote ? '笔记已保存' : '笔记已清空')
    if (qaOnlyNoted.value && !savedNote) {
      await load(true)
    }
  } catch (e: any) {
    ElMessage.error(e.message || '保存笔记失败')
  } finally {
    noteSaving.value = false
  }
}

function displayQuestion(item: FavoriteItem): string {
  const q = (item.question || '').trim()
  if (!q) return `问答 #${item.message_id}`
  return q.length > 32 ? `${q.slice(0, 32)}…` : q
}

async function remove(item: FavoriteItem): Promise<void> {
  const ok = await ElMessageBox.confirm(`取消收藏「${displayQuestion(item)}」？`, '提示', {
    type: 'warning',
  })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await favoriteApi.remove(item.message_id)
    if (selected.value?.message_id === item.message_id) {
      selected.value = null
      detail.value = null
    }
    if (list.value.length === 1 && page.value > 1) page.value -= 1
    if (qaTotalAll.value > 0) qaTotalAll.value -= 1
    ElMessage.success('已取消收藏')
    await load(true)
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

function goOriginalSession(): void {
  if (!selected.value?.session_no) return
  router.push({ name: 'chat-session', params: { sessionNo: selected.value.session_no } })
}

function askFollowUp(): void {
  const q = (detail.value?.question || selected.value?.question || '').trim()
  if (!q) {
    router.push({ name: 'chat' })
    return
  }
  router.push({ name: 'chat', query: { q } })
}

function buildExportMarkdown(): string {
  const q = detail.value?.question || selected.value?.question || '未命名问答'
  const a = detail.value?.answer || selected.value?.answer_digest || ''
  const note = selected.value?.note?.trim()
  const lines: string[] = [`# ${q}`, '']
  if (selected.value?.created_at) {
    lines.push(`> 收藏时间：${selected.value.created_at}`, '')
  }
  if (note) {
    lines.push('## 个人合规笔记', '', note, '')
  }
  lines.push('## 问答内容', '', a, '')
  const cites = detail.value?.citations || []
  if (cites.length) {
    lines.push('## 参考依据', '')
    for (const c of cites) {
      const title = c.doc_title || (c.knowledge_point_id ? `知识点 KP-${c.knowledge_point_id}` : '参考条文')
      const loc = [c.article_no, c.page_no != null ? `第 ${c.page_no} 页` : ''].filter(Boolean).join(' · ')
      lines.push(`- [${c.cite_index}] **${title}**${loc ? `（${loc}）` : ''}：${(c.snippet || '').trim()}`)
    }
    lines.push('')
  }
  return lines.join('\n')
}

async function copyQa(): Promise<void> {
  if (!selected.value) return
  const text = buildExportMarkdown()
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制完整问答与参考依据')
  } catch {
    ElMessage.error('复制失败，请检查浏览器剪贴板权限')
  }
}

function exportQaMarkdown(): void {
  if (!selected.value) return
  const md = buildExportMarkdown()
  const safeName = (detail.value?.question || selected.value.question || `favorite-${selected.value.message_id}`)
    .replace(/[\\/:*?"<>|]/g, '_')
    .slice(0, 36)
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${safeName}.md`
  a.click()
  URL.revokeObjectURL(url)
  ElMessage.success('已导出 Markdown')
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

function digestOf(f: FavoriteItem): string {
  return plainAnswer(f.answer_digest || '').replace(/\s+/g, ' ').trim()
}

const ANSWER_TYPE_LABEL: Record<string, string> = {
  answered: '已作答',
  partial: '部分命中',
  refused: '知识库未命中',
  smalltalk: '寒暄',
  clarify: '需澄清',
  error: '生成失败',
}

// ================================================================ 资讯收藏
const newsList = ref<NewsItem[]>([])
const newsTotal = ref(0)
const newsTotalAll = ref(0)
const newsPage = ref(1)
const newsSize = ref(12)
const newsLoading = ref(false)

const newsKeyword = ref('')
const newsCategory = ref<'all' | 'policy' | 'market'>('all')
const newsRegion = ref<'all' | 'domestic' | 'overseas'>('all')

const isNewsFiltering = computed(
  () => Boolean(newsKeyword.value.trim()) || newsCategory.value !== 'all' || newsRegion.value !== 'all',
)

// 资讯 AI 速读抽屉
const analysisOpen = ref(false)
const analysisLoading = ref(false)
const analysisItem = ref<NewsItem | null>(null)
const analysisData = ref<NewsAnalysis | null>(null)
const analysisError = ref('')

async function loadNewsFavorites(): Promise<void> {
  newsLoading.value = true
  try {
    const data: any = await newsFavoriteApi.list(newsPage.value, newsSize.value, {
      q: newsKeyword.value,
      category: newsCategory.value,
      region: newsRegion.value,
    })
    newsList.value = data.items || []
    newsTotal.value = data.total || 0
    if (!isNewsFiltering.value) {
      newsTotalAll.value = newsTotal.value
    }
  } catch (e: any) {
    ElMessage.error(e.message || '加载资讯收藏失败')
  } finally {
    newsLoading.value = false
  }
}

function searchNews(): void {
  newsPage.value = 1
  loadNewsFavorites()
}

function setNewsCategory(val: 'all' | 'policy' | 'market'): void {
  newsCategory.value = val
  newsPage.value = 1
  loadNewsFavorites()
}

function setNewsRegion(val: 'all' | 'domestic' | 'overseas'): void {
  newsRegion.value = val
  newsPage.value = 1
  loadNewsFavorites()
}

function resetNewsFilter(): void {
  newsKeyword.value = ''
  newsCategory.value = 'all'
  newsRegion.value = 'all'
  newsPage.value = 1
  loadNewsFavorites()
}

function askWithNews(item: NewsItem): void {
  const snippet = (item.summary || '').trim().slice(0, 140)
  const prompt = snippet
    ? `请结合知识库现行金融制度条文，解读以下资讯涉及的监管要求与合规要点：「${item.title}」（摘要：${snippet}）`
    : `请结合知识库现行金融制度条文，解读以下资讯涉及的监管要求与合规要点：「${item.title}」`
  router.push({ name: 'chat', query: { q: prompt } })
}

async function openNewsAnalysis(item: NewsItem): Promise<void> {
  analysisItem.value = item
  analysisData.value = null
  analysisError.value = ''
  analysisOpen.value = true
  analysisLoading.value = true
  try {
    analysisData.value = await newsApi.analyze(item.id, false)
  } catch (e: any) {
    analysisError.value =
      e?.status === 404 || String(e?.message || '').includes('不存在')
        ? '该收藏资讯已滚出近期实时抓取缓存，暂不支持离线速读；可直接点击下方「带此资讯提问」结合知识库分析。'
        : e?.message || 'AI 速读加载失败，请稍后重试'
  } finally {
    analysisLoading.value = false
  }
}

function openDoc(id: number): void {
  router.push({ name: 'document-detail', params: { id } })
}

function openKp(id: number): void {
  router.push({ name: 'knowledge-point-detail', params: { id } })
}

function askQuestion(q: string): void {
  analysisOpen.value = false
  router.push({ name: 'chat', query: { q } })
}

async function removeNewsFavorite(item: NewsItem): Promise<void> {
  const ok = await ElMessageBox.confirm(`取消收藏「${item.title}」？`, '提示', {
    type: 'warning',
  })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await newsFavoriteApi.remove(item.id)
    if (newsList.value.length === 1 && newsPage.value > 1) newsPage.value -= 1
    if (newsTotalAll.value > 0) newsTotalAll.value -= 1
    await loadNewsFavorites()
    ElMessage.success('已取消收藏')
  } catch (e: any) {
    ElMessage.error(e.message || '取消收藏失败')
  }
}

// ================================================================ 条文 / 知识点收藏
const articleList = ref<ArticleFavoriteItem[]>([])
const articleTotal = ref(0)
const articleTotalAll = ref(0)
const articlePage = ref(1)
const articleSize = ref(12)
const articleLoading = ref(false)
const articleKeyword = ref('')
const articleTypeFilter = ref<'all' | 'chunk' | 'knowledge_point'>('all')
const articleEditingKey = ref<string | null>(null)
const articleNoteDraft = ref('')
const articleNoteSaving = ref(false)

const isArticleFiltering = computed(
  () => Boolean(articleKeyword.value.trim()) || articleTypeFilter.value !== 'all',
)

async function loadArticleFavorites(): Promise<void> {
  articleLoading.value = true
  try {
    const data = await articleFavoriteApi.list(articlePage.value, articleSize.value, {
      q: articleKeyword.value,
      source_type: articleTypeFilter.value,
    })
    articleList.value = data.items || []
    articleTotal.value = data.total || 0
    if (!isArticleFiltering.value) {
      articleTotalAll.value = articleTotal.value
    }
  } catch (e: any) {
    ElMessage.error(e.message || '加载条文收藏失败')
  } finally {
    articleLoading.value = false
  }
}

function searchArticles(): void {
  articlePage.value = 1
  loadArticleFavorites()
}

function setArticleType(val: 'all' | 'chunk' | 'knowledge_point'): void {
  articleTypeFilter.value = val
  articlePage.value = 1
  loadArticleFavorites()
}

function resetArticleFilter(): void {
  articleKeyword.value = ''
  articleTypeFilter.value = 'all'
  articlePage.value = 1
  loadArticleFavorites()
}

function openArticleSource(item: ArticleFavoriteItem): void {
  if (item.source_type === 'knowledge_point') {
    router.push({ name: 'knowledge-point-detail', params: { id: item.source_id } })
  } else if (item.document_id) {
    router.push({ name: 'document-detail', params: { id: item.document_id } })
  }
}

function askWithArticleFavorite(item: ArticleFavoriteItem): void {
  const art = item.article_no ? ` ${item.article_no}` : ''
  const excerpt = (item.snippet || '').replace(/\s+/g, ' ').trim().slice(0, 140)
  const prompt = excerpt
    ? `请结合现行金融监管要求，解读《${item.doc_title}》${art}的核心规定与合规要点（摘录：${excerpt}）`
    : `请结合现行金融监管要求，解读《${item.doc_title}》${art}的核心规定与合规要点。`
  router.push({ name: 'chat', query: { q: prompt } })
}

function startEditArticleNote(item: ArticleFavoriteItem): void {
  articleEditingKey.value = item.key
  articleNoteDraft.value = item.note || ''
}

async function saveArticleNote(item: ArticleFavoriteItem): Promise<void> {
  articleNoteSaving.value = true
  try {
    const res = await articleFavoriteApi.updateNote(item.source_type, item.source_id, articleNoteDraft.value)
    item.note = res?.note ?? (articleNoteDraft.value.trim() || null)
    articleEditingKey.value = null
    ElMessage.success(item.note ? '笔记已保存' : '笔记已清空')
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    articleNoteSaving.value = false
  }
}

async function removeArticleFavorite(item: ArticleFavoriteItem): Promise<void> {
  const label = item.article_no ? `${item.doc_title} ${item.article_no}` : item.doc_title
  const ok = await ElMessageBox.confirm(`取消收藏「${label}」？`, '提示', { type: 'warning' })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  try {
    await articleFavoriteApi.remove(item.source_type, item.source_id)
    if (articleList.value.length === 1 && articlePage.value > 1) articlePage.value -= 1
    if (articleTotalAll.value > 0) articleTotalAll.value -= 1
    await loadArticleFavorites()
    ElMessage.success('已取消收藏')
  } catch (e: any) {
    ElMessage.error(e.message || '取消收藏失败')
  }
}

onMounted(() => {
  load(true)
  loadNewsFavorites()
  loadArticleFavorites()
})
</script>

<template>
  <div class="fav-page">
    <header class="doc-header">
      <div>
        <h1>我的收藏</h1>
        <p>集中管理已收藏的合规问答与金融监管资讯，支持关键词检索、合规笔记与原文溯源</p>
      </div>
      <div class="header-actions">
        <el-button v-if="tab === 'fav'" plain @click="router.push({ name: 'chat' })">
          去智能问答
        </el-button>
        <el-button v-else-if="tab === 'news'" plain @click="router.push({ name: 'news' })">
          去金融资讯
        </el-button>
        <el-button v-else plain @click="router.push({ name: 'search' })">
          去检索条文
        </el-button>
      </div>
    </header>

    <div class="tabs">
      <button class="tab" :class="{ active: tab === 'fav' }" @click="tab = 'fav'">
        问答收藏
        <span class="tab-count">{{ qaTotalAll }}</span>
      </button>
      <button class="tab" :class="{ active: tab === 'article' }" @click="tab = 'article'">
        条文收藏
        <span class="tab-count">{{ articleTotalAll }}</span>
      </button>
      <button class="tab" :class="{ active: tab === 'news' }" @click="tab = 'news'">
        资讯收藏
        <span class="tab-count">{{ newsTotalAll }}</span>
      </button>
    </div>

    <!-- ==================== 问答收藏 ==================== -->
    <template v-if="tab === 'fav'">
      <section class="panel filter-bar">
        <el-input
          v-model="qaKeyword"
          clearable
          placeholder="搜索问题、回答摘要或个人笔记…"
          class="filter-search"
          @keyup.enter="searchQa"
          @clear="searchQa"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-checkbox v-model="qaOnlyNoted" @change="searchQa">仅看有笔记</el-checkbox>
        <el-button type="primary" plain @click="searchQa">筛选</el-button>
        <el-button v-if="isQaFiltering" text @click="resetQaFilter">重置</el-button>
        <span class="filter-summary">
          <template v-if="isQaFiltering">匹配 {{ total }} / 共 {{ qaTotalAll }} 条</template>
          <template v-else>共 {{ qaTotalAll }} 条收藏</template>
        </span>
      </section>

      <div v-if="loading" class="empty-tip">加载中…</div>
      <el-empty
        v-else-if="!list.length"
        :description="isQaFiltering ? '没有匹配的收藏，试试调整搜索条件' : '暂无问答收藏，去智能问答点击「收藏」即可沉淀到此处'"
      >
        <el-button v-if="isQaFiltering" @click="resetQaFilter">清空筛选</el-button>
        <el-button v-else type="primary" @click="router.push({ name: 'chat' })">前往智能问答</el-button>
      </el-empty>
      <template v-else>
        <div class="fav-layout" :class="{ 'has-selection': !!selected }">
          <div class="fav-list">
            <div
              v-for="f in list"
              :key="f.message_id"
              class="fav-card"
              :class="{ active: selected?.message_id === f.message_id }"
              @click="openDetail(f)"
            >
              <div class="fav-head">
                <el-tag type="primary" size="small" class="fav-q-tag">Q</el-tag>
                <span class="fav-q" :title="f.question || ''">{{ f.question || '（查看详情）' }}</span>
              </div>
              <div class="fav-answer" :title="digestOf(f)">{{ digestOf(f) || '（暂无回答摘要）' }}</div>
              <div v-if="f.note" class="fav-note-chip" :title="f.note">
                <span class="fav-note-label">笔记</span>
                <span class="fav-note-text">{{ f.note }}</span>
              </div>
              <div class="fav-card-foot">
                <span v-if="f.created_at" class="fav-time">{{ f.created_at }}</span>
                <el-button
                  size="small"
                  link
                  type="danger"
                  :icon="Delete"
                  @click.stop="remove(f)"
                >取消收藏</el-button>
              </div>
            </div>

            <div v-if="total > size" class="list-pagination">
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

          <!-- 右侧：选中收藏对应的问答详情 -->
          <aside class="fav-detail">
            <el-button
              class="detail-back"
              size="small"
              text
              :icon="ArrowLeft"
              @click="selected = null; detail = null"
            >返回列表</el-button>
            <div v-if="!selected" class="empty-tip" style="padding: 36px 0">选择左侧收藏查看详情</div>
            <div v-else-if="detailLoading" class="empty-tip" style="padding: 36px 0">加载中…</div>
            <template v-else-if="detail">
              <div class="detail-toolbar">
                <div class="detail-toolbar-left">
                  <el-button
                    v-if="selected.session_no"
                    size="small"
                    type="primary"
                    plain
                    :icon="Link"
                    @click="goOriginalSession"
                  >回到原对话</el-button>
                  <el-button
                    size="small"
                    plain
                    :icon="ChatDotRound"
                    @click="askFollowUp"
                  >继续追问</el-button>
                  <el-button size="small" plain :icon="CopyDocument" @click="copyQa">复制</el-button>
                  <el-button size="small" plain :icon="Download" @click="exportQaMarkdown">导出 MD</el-button>
                </div>
                <el-button
                  size="small"
                  type="danger"
                  plain
                  :icon="Delete"
                  @click="remove(selected)"
                >取消收藏</el-button>
              </div>

              <!-- 个人合规笔记（接通 PUT /api/v1/favorites/{message_id}） -->
              <div class="note-box">
                <div class="note-box-head">
                  <span class="note-box-title">个人合规笔记</span>
                  <el-button
                    v-if="!noteEditing"
                    size="small"
                    link
                    type="primary"
                    :icon="EditPen"
                    @click="startEditNote"
                  >{{ selected.note ? '编辑笔记' : '添加笔记' }}</el-button>
                </div>
                <template v-if="noteEditing">
                  <el-input
                    v-model="noteDraft"
                    type="textarea"
                    :rows="2"
                    maxlength="500"
                    show-word-limit
                    placeholder="记录适用场景、复核结论或待汇报要点（清空后保存可删除笔记）"
                  />
                  <div class="note-box-actions">
                    <el-button size="small" @click="cancelEditNote">取消</el-button>
                    <el-button size="small" type="primary" :loading="noteSaving" @click="saveNote">
                      保存笔记
                    </el-button>
                  </div>
                </template>
                <div v-else-if="selected.note" class="note-box-content">{{ selected.note }}</div>
                <div v-else class="note-box-empty">暂无笔记，可记录适用条线、汇报要点或复核备注</div>
              </div>

              <div class="detail-q">
                <el-tag type="primary" size="small" style="margin-right: 6px; vertical-align: 1px">Q</el-tag>
                {{ detail.question || selected.question || '（无问题）' }}
              </div>

              <div class="detail-a">
                <template v-for="(seg, i) in parseAnswer(detail.answer)" :key="i">
                  <sup v-if="seg.badge !== undefined" class="detail-cite-mark">{{ seg.badge }}</sup>
                  <strong v-else-if="seg.strong">{{ seg.text }}</strong>
                  <span v-else>{{ seg.text }}</span>
                </template>
                <template v-if="!detail.answer">（内容为空）</template>
              </div>

              <div class="detail-meta">
                <el-tag v-if="detail.answer_type" size="small" type="info">
                  {{ ANSWER_TYPE_LABEL[detail.answer_type] || detail.answer_type }}
                </el-tag>
                <el-tag
                  v-if="detail.confidence != null && detail.answer_type !== 'refused'"
                  size="small"
                  type="info"
                >可信度 {{ (Number(detail.confidence) * 100).toFixed(0) }}分</el-tag>
                <span v-if="auth.isAdmin && detail.latency_ms != null" class="detail-muted">
                  {{ (detail.latency_ms / 1000).toFixed(1) }}s
                </span>
                <span v-if="auth.isAdmin && detail.model_name" class="detail-muted">{{ detail.model_name }}</span>
                <span v-if="detail.created_at" class="detail-muted">回答于 {{ detail.created_at }}</span>
              </div>

              <div v-if="detail.error" class="detail-error">⚠ {{ detail.error }}</div>

              <div v-if="detail.citations?.length" class="detail-cites">
                <div class="detail-cites-head">参考依据（{{ detail.citations.length }}，点击可溯源查看原文）</div>
                <div
                  v-for="c in detail.citations"
                  :key="c.cite_index"
                  class="detail-cite"
                  :class="{ clickable: canOpenCitation(c) }"
                  @click="canOpenCitation(c) && openCitation(c)"
                >
                  <div class="detail-cite-top">
                    <span class="cite-idx">[{{ c.cite_index }}]</span>
                    <span class="detail-cite-doc">{{ c.doc_title || ('知识点 KP-' + c.knowledge_point_id) }}</span>
                    <span v-if="c.article_no" class="cite-article">{{ c.article_no }}</span>
                    <span v-if="canOpenCitation(c)" class="cite-jump">
                      {{ c.document_id ? '查看文档 →' : '查看知识点 →' }}
                    </span>
                  </div>
                  <div class="detail-cite-text">{{ c.snippet }}</div>
                  <div class="detail-cite-foot">
                    <span v-if="c.page_no != null" class="detail-cite-page">第 {{ c.page_no }} 页</span>
                    <el-button
                      v-if="c.document_id && c.knowledge_point_id"
                      size="small"
                      link
                      type="primary"
                      @click.stop="openKp(c.knowledge_point_id)"
                    >关联知识点</el-button>
                  </div>
                </div>
              </div>
            </template>
            <div v-else class="empty-tip" style="padding: 36px 0">问答记录加载失败</div>
          </aside>
        </div>
      </template>
    </template>

    <!-- ==================== 条文 / 知识点收藏 ==================== -->
    <template v-else-if="tab === 'article'">
      <section class="panel filter-bar">
        <el-input
          v-model="articleKeyword"
          clearable
          placeholder="搜索制度名称、条号、正文摘录或笔记…"
          class="filter-search"
          @keyup.enter="searchArticles"
          @clear="searchArticles"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div class="pill-group">
          <span class="pill-label">类型</span>
          <button class="pill" :class="{ active: articleTypeFilter === 'all' }" @click="setArticleType('all')">全部</button>
          <button class="pill" :class="{ active: articleTypeFilter === 'chunk' }" @click="setArticleType('chunk')">法规条文</button>
          <button class="pill" :class="{ active: articleTypeFilter === 'knowledge_point' }" @click="setArticleType('knowledge_point')">知识点</button>
        </div>

        <el-button v-if="isArticleFiltering" text @click="resetArticleFilter">重置</el-button>
        <span class="filter-summary">
          <template v-if="isArticleFiltering">匹配 {{ articleTotal }} / 共 {{ articleTotalAll }} 条</template>
          <template v-else>共 {{ articleTotalAll }} 条收藏</template>
        </span>
      </section>

      <div v-if="articleLoading" class="empty-tip">加载中…</div>
      <el-empty
        v-else-if="!articleList.length"
        :description="isArticleFiltering ? '没有匹配的条文收藏，试试调整筛选条件' : '暂无条文收藏，去「检索条文」点击「收藏条文」即可保存到此处'"
      >
        <el-button v-if="isArticleFiltering" @click="resetArticleFilter">清空筛选</el-button>
        <el-button v-else type="primary" @click="router.push({ name: 'search' })">前往检索条文</el-button>
      </el-empty>
      <template v-else>
        <div class="news-fav-grid">
          <article v-for="a in articleList" :key="a.key" class="panel news-fav-card">
            <div class="news-fav-meta">
              <el-tag size="small" :type="a.source_type === 'knowledge_point' ? 'success' : 'primary'">
                {{ a.source_type === 'knowledge_point' ? '知识点' : '法规条文' }}
              </el-tag>
              <span v-if="a.article_no" class="cite-article">{{ a.article_no }}</span>
              <el-tag v-if="a.page_no != null" size="small" type="info">第 {{ a.page_no }} 页</el-tag>
              <span v-if="a.doc_no" class="news-fav-source">{{ a.doc_no }}</span>
              <span v-if="a.created_at" class="news-fav-time">{{ a.created_at.slice(0, 10) }} 收藏</span>
            </div>

            <div class="article-fav-title" @click="openArticleSource(a)">
              {{ a.doc_title }}
            </div>
            <p v-if="a.snippet" class="news-fav-summary">{{ a.snippet }}</p>

            <div v-if="articleEditingKey === a.key" class="article-note-editor">
              <el-input
                v-model="articleNoteDraft"
                type="textarea"
                :rows="2"
                maxlength="500"
                placeholder="记录适用业务场景或合规备注"
              />
              <div class="note-box-actions">
                <el-button size="small" @click="articleEditingKey = null">取消</el-button>
                <el-button size="small" type="primary" :loading="articleNoteSaving" @click="saveArticleNote(a)">
                  保存
                </el-button>
              </div>
            </div>
            <div v-else-if="a.note" class="fav-note-chip" style="margin-top: 8px">
              <span class="fav-note-label">笔记</span>
              <span class="fav-note-text">{{ a.note }}</span>
            </div>

            <div class="news-fav-foot">
              <div class="news-fav-actions">
                <el-button size="small" type="primary" plain :icon="ChatDotRound" @click="askWithArticleFavorite(a)">
                  针对此条文提问
                </el-button>
                <el-button size="small" plain :icon="Link" @click="openArticleSource(a)">
                  查看原文
                </el-button>
              </div>
              <div class="news-fav-right">
                <el-button size="small" link type="primary" :icon="EditPen" @click="startEditArticleNote(a)">
                  {{ a.note ? '改笔记' : '记笔记' }}
                </el-button>
                <el-button size="small" link type="danger" :icon="Delete" @click="removeArticleFavorite(a)">
                  取消
                </el-button>
              </div>
            </div>
          </article>
        </div>

        <div v-if="articleTotal > articleSize" class="pagination">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :total="articleTotal"
            :page-size="articleSize"
            v-model:current-page="articlePage"
            @current-change="loadArticleFavorites"
          />
        </div>
      </template>
    </template>

    <!-- ==================== 资讯收藏 ==================== -->
    <template v-else>
      <section class="panel filter-bar news-filter-bar">
        <el-input
          v-model="newsKeyword"
          clearable
          placeholder="搜索资讯标题、摘要或来源…"
          class="filter-search"
          @keyup.enter="searchNews"
          @clear="searchNews"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div class="pill-group">
          <span class="pill-label">领域</span>
          <button class="pill" :class="{ active: newsCategory === 'all' }" @click="setNewsCategory('all')">全部</button>
          <button class="pill" :class="{ active: newsCategory === 'policy' }" @click="setNewsCategory('policy')">制度 / 监管</button>
          <button class="pill" :class="{ active: newsCategory === 'market' }" @click="setNewsCategory('market')">市场资讯</button>
        </div>

        <div class="pill-group">
          <span class="pill-label">地区</span>
          <button class="pill" :class="{ active: newsRegion === 'all' }" @click="setNewsRegion('all')">全部</button>
          <button class="pill" :class="{ active: newsRegion === 'domestic' }" @click="setNewsRegion('domestic')">国内</button>
          <button class="pill" :class="{ active: newsRegion === 'overseas' }" @click="setNewsRegion('overseas')">海外</button>
        </div>

        <el-button v-if="isNewsFiltering" text @click="resetNewsFilter">重置</el-button>
        <span class="filter-summary">
          <template v-if="isNewsFiltering">匹配 {{ newsTotal }} / 共 {{ newsTotalAll }} 条</template>
          <template v-else>共 {{ newsTotalAll }} 条收藏</template>
        </span>
      </section>

      <div v-if="newsLoading" class="empty-tip">加载中…</div>
      <el-empty
        v-else-if="!newsList.length"
        :description="isNewsFiltering ? '没有匹配的资讯收藏，试试调整筛选条件' : '暂无资讯收藏，去「金融资讯」点击「收藏」即可保存到此处'"
      >
        <el-button v-if="isNewsFiltering" @click="resetNewsFilter">清空筛选</el-button>
        <el-button v-else type="primary" @click="router.push({ name: 'news' })">前往金融资讯</el-button>
      </el-empty>
      <template v-else>
        <div class="news-fav-grid">
          <article v-for="n in newsList" :key="n.id" class="panel news-fav-card">
            <div class="news-fav-meta">
              <el-tag size="small" :type="n.region === 'overseas' ? 'warning' : 'success'">
                {{ n.region_label || (n.region === 'overseas' ? '海外' : '国内') }}
              </el-tag>
              <el-tag size="small" :type="n.category === 'policy' ? 'danger' : 'primary'">
                {{ n.category_label || (n.category === 'policy' ? '制度 / 监管' : '市场资讯') }}
              </el-tag>
              <el-tag v-if="n.is_official" size="small" type="warning" effect="plain">官方来源</el-tag>
              <span class="news-fav-source">{{ n.publisher || n.source_name }}</span>
              <span class="news-fav-time">{{ n.published_at }}</span>
            </div>

            <a class="news-fav-title" :href="n.url" target="_blank" rel="noopener noreferrer">
              {{ n.title }} ↗
            </a>
            <p v-if="n.summary" class="news-fav-summary">{{ n.summary }}</p>

            <div class="news-fav-foot">
              <div class="news-fav-actions">
                <el-button size="small" type="primary" plain :icon="MagicStick" @click="openNewsAnalysis(n)">
                  AI 速读
                </el-button>
                <el-button size="small" plain :icon="ChatDotRound" @click="askWithNews(n)">
                  带此资讯提问
                </el-button>
              </div>
              <div class="news-fav-right">
                <span v-if="n.favorited_at" class="news-fav-saved" :title="`收藏于 ${n.favorited_at}`">
                  {{ n.favorited_at.slice(0, 10) }} 收藏
                </span>
                <a class="news-fav-origin" :href="n.url" target="_blank" rel="noopener noreferrer">原文</a>
                <el-button size="small" link type="danger" :icon="Delete" @click="removeNewsFavorite(n)">
                  取消
                </el-button>
              </div>
            </div>
          </article>
        </div>

        <div v-if="newsTotal > newsSize" class="pagination">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :total="newsTotal"
            :page-size="newsSize"
            v-model:current-page="newsPage"
            @current-change="loadNewsFavorites"
          />
        </div>
      </template>
    </template>

    <!-- 资讯 AI 速读 & 关联条文抽屉 -->
    <el-drawer
      v-model="analysisOpen"
      title="AI 合规速读 & 关联条文"
      size="520px"
      destroy-on-close
    >
      <div v-if="analysisItem" class="drawer-head">
        <a :href="analysisItem.url" target="_blank" rel="noopener noreferrer" class="drawer-title">
          {{ analysisItem.title }} ↗
        </a>
        <div class="drawer-sub">
          <span>{{ analysisItem.publisher || analysisItem.source_name }}</span>
          <span v-if="analysisItem.published_at">· {{ analysisItem.published_at }}</span>
        </div>
      </div>

      <div v-if="analysisLoading" class="empty-tip" style="padding: 40px 0">正在结合知识库生成速读…</div>
      <div v-else-if="analysisError" class="drawer-fallback">
        <p>{{ analysisError }}</p>
        <el-button
          v-if="analysisItem"
          type="primary"
          :icon="ChatDotRound"
          @click="analysisOpen = false; askWithNews(analysisItem)"
        >带此资讯提问</el-button>
      </div>
      <template v-else-if="analysisData">
        <div v-if="analysisData.key_points?.length" class="drawer-section">
          <div class="drawer-sec-title">核心要点</div>
          <ul class="drawer-list">
            <li v-for="(pt, idx) in analysisData.key_points" :key="idx">{{ pt }}</li>
          </ul>
        </div>

        <div v-if="analysisData.compliance_impact" class="drawer-section">
          <div class="drawer-sec-title">合规影响判断</div>
          <p class="drawer-impact">{{ analysisData.compliance_impact }}</p>
        </div>

        <div v-if="analysisData.related_articles?.length" class="drawer-section">
          <div class="drawer-sec-title">关联现行条文（{{ analysisData.related_articles.length }}）</div>
          <div
            v-for="(art, idx) in analysisData.related_articles"
            :key="idx"
            class="drawer-art"
            @click="art.document_id ? openDoc(art.document_id) : (art.knowledge_point_id && openKp(art.knowledge_point_id))"
          >
            <div class="drawer-art-head">
              <strong>{{ art.doc_title }}</strong>
              <span v-if="art.article_no" class="cite-article">{{ art.article_no }}</span>
            </div>
            <div class="drawer-art-snippet">{{ art.snippet }}</div>
          </div>
        </div>

        <div v-if="analysisData.suggested_questions?.length" class="drawer-section">
          <div class="drawer-sec-title">延伸追问</div>
          <div class="drawer-questions">
            <button
              v-for="(sq, idx) in analysisData.suggested_questions"
              :key="idx"
              class="drawer-q-btn"
              @click="askQuestion(sq)"
            >{{ sq }}</button>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.fav-page {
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

.tab-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  height: 18px;
  padding: 0 6px;
  margin-left: 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: var(--surface-2);
  color: var(--text-2);
}

.tab.active .tab-count {
  background: var(--primary-soft);
  color: var(--primary);
}

/* 顶部筛选条 */
.filter-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
}

.filter-search {
  width: 280px;
  max-width: 100%;
}

.filter-summary {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-3);
}

.pill-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pill-label {
  font-size: 12px;
  color: var(--text-3);
  margin-right: 2px;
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

/* 问答收藏左右两栏 */
.fav-layout {
  display: grid;
  grid-template-columns: minmax(280px, 360px) minmax(0, 1fr);
  gap: 16px;
  width: 100%;
  align-items: start;
}

.fav-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.fav-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 13px 14px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.fav-card:hover {
  border-color: var(--primary);
}

.fav-card.active {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px var(--primary-soft);
}

.fav-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.fav-q-tag {
  flex-shrink: 0;
  margin-top: 1px;
}

.fav-q {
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

.fav-answer {
  margin-top: 7px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.fav-note-chip {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--surface-2);
  font-size: 12px;
  color: var(--text-2);
}

.fav-note-label {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 11px;
  font-weight: 600;
}

.fav-note-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fav-card-foot {
  margin-top: 8px;
  padding-top: 7px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.fav-time {
  font-size: 11px;
  color: var(--text-3);
}

.list-pagination {
  display: flex;
  justify-content: center;
  margin-top: 6px;
}

/* 右侧问答详情 */
.fav-detail {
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

.detail-back {
  display: none;
}

.detail-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}

.detail-toolbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 合规笔记块 */
.note-box {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border);
}

.note-box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}

.note-box-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-2);
}

.note-box-content {
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-1);
  white-space: pre-wrap;
  word-break: break-word;
}

.note-box-empty {
  font-size: 12px;
  color: var(--text-3);
}

.note-box-actions {
  margin-top: 8px;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.detail-q {
  margin-top: 14px;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.6;
}

.detail-a {
  margin-top: 10px;
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--text-2);
  white-space: pre-wrap;
  word-break: break-word;
}

.detail-a strong {
  font-weight: 600;
  color: var(--text-1);
}

.detail-cite-mark {
  color: var(--primary);
  font-size: 10px;
  margin: 0 1px;
  vertical-align: super;
  line-height: 0;
}

.detail-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 14px;
  font-size: 11.5px;
  color: var(--text-3);
}

.detail-muted {
  font-size: 11.5px;
  color: var(--text-3);
}

.detail-error {
  margin-top: 8px;
  font-size: 12px;
  color: #e6a23c;
}

.detail-cites {
  margin-top: 16px;
  border-top: 1px dashed var(--border);
  padding-top: 12px;
}

.detail-cites-head {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-3);
  margin-bottom: 10px;
}

.detail-cite {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  padding: 10px 12px;
  margin-bottom: 8px;
  transition: border-color 0.15s, background-color 0.15s;
}

.detail-cite.clickable {
  cursor: pointer;
}

.detail-cite.clickable:hover {
  border-color: var(--primary);
  background: var(--surface);
}

.detail-cite-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.detail-cite-doc {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-1);
}

.cite-jump {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--primary);
}

.detail-cite-text {
  font-size: 12px;
  line-height: 1.65;
  color: var(--text-2);
}

.detail-cite-foot {
  margin-top: 5px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.detail-cite-page {
  font-size: 11px;
  color: var(--text-3);
}

/* 资讯收藏双列网格 */
.news-fav-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(420px, 1fr));
  gap: 12px;
}

.news-fav-card {
  display: flex;
  flex-direction: column;
  padding: 15px 18px;
}

.news-fav-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--text-3);
  font-size: 12px;
}

.news-fav-source {
  color: var(--text-2);
  font-weight: 500;
}

.news-fav-time {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--text-3);
}

.news-fav-title {
  display: inline-block;
  margin-top: 9px;
  color: var(--text-1);
  font-size: 15.5px;
  line-height: 1.5;
  font-weight: 600;
  text-decoration: none;
}

.news-fav-title:hover {
  color: var(--primary);
  text-decoration: underline;
}

.article-fav-title {
  margin-top: 9px;
  color: var(--text-1);
  font-size: 15px;
  line-height: 1.5;
  font-weight: 600;
  cursor: pointer;
}

.article-fav-title:hover {
  color: var(--primary);
}

.article-note-editor {
  margin-top: 10px;
}

.news-fav-summary {
  margin: 6px 0 0;
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.65;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.news-fav-foot {
  margin-top: auto;
  padding-top: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.news-fav-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.news-fav-right {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--text-3);
}

.news-fav-saved {
  font-size: 11.5px;
}

.news-fav-origin {
  color: var(--primary);
  text-decoration: none;
}

.news-fav-origin:hover {
  text-decoration: underline;
}

.pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 4px;
}

/* AI 速读抽屉 */
.drawer-head {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 14px;
}

.drawer-title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--text-1);
  text-decoration: none;
}

.drawer-title:hover {
  color: var(--primary);
}

.drawer-sub {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-3);
  display: flex;
  gap: 6px;
}

.drawer-fallback {
  padding: 20px 16px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.7;
}

.drawer-fallback p {
  margin: 0 0 12px;
}

.drawer-section {
  margin-bottom: 16px;
}

.drawer-sec-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 8px;
}

.drawer-list {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-1);
}

.drawer-impact {
  margin: 0;
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-2);
  background: var(--surface-2);
  padding: 10px 12px;
  border-radius: var(--radius-sm);
}

.drawer-art {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-bottom: 8px;
  cursor: pointer;
  transition: border-color 0.15s;
}

.drawer-art:hover {
  border-color: var(--primary);
}

.drawer-art-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12.5px;
  margin-bottom: 4px;
}

.drawer-art-snippet {
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-2);
}

.drawer-questions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.drawer-q-btn {
  text-align: left;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-1);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s;
}

.drawer-q-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
}

@media (max-width: 1100px) {
  .fav-layout {
    grid-template-columns: 1fr;
  }
  .fav-layout:not(.has-selection) .fav-detail {
    display: none;
  }
  .fav-layout.has-selection .fav-list {
    display: none;
  }
  .fav-detail {
    position: static;
    max-height: none;
  }
  .detail-back {
    display: inline-flex;
    margin-bottom: 8px;
    margin-left: -8px;
  }
  .news-fav-grid {
    grid-template-columns: 1fr;
  }
}
</style>
