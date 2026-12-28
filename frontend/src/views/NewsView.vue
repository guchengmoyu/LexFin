<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ChatDotRound,
  DocumentAdd,
  MagicStick,
  Refresh,
  Star,
  StarFilled,
  Warning,
} from '@element-plus/icons-vue'
import { newsApi, newsFavoriteApi } from '../api'
import { useAuthStore } from '../stores/auth'
import type {
  NewsAnalysis,
  NewsBriefing,
  NewsFeed,
  NewsItem,
  NewsRelatedArticle,
} from '../types'

const router = useRouter()
const auth = useAuthStore()

const feed = ref<NewsFeed | null>(null)
const briefing = ref<NewsBriefing | null>(null)
const briefingLoading = ref(false)
const briefingExpanded = ref(true)

const loading = ref(false)
const refreshing = ref(false)
const activeCategory = ref('all')
const activeRegion = ref('all')
const activeSector = ref('all')
const activeSignal = ref('all')
const activeDate = ref('')
const keyword = ref('')
const nowTick = ref(Date.now())
const currentPage = ref(1)
const pageSize = ref(10)
const favoriteBusy = ref<Record<string, boolean>>({})
const draftBusy = ref<Record<string, boolean>>({})

// 站内「30秒速读 & 现行条文对照」抽屉
const drawerOpen = ref(false)
const analyzing = ref(false)
const currentNews = ref<NewsItem | null>(null)
const analysis = ref<NewsAnalysis | null>(null)
const analysisError = ref('')
let analyzeSeq = 0

let pollTimer: number | undefined
let clockTimer: number | undefined

const categories = computed(() => {
  const src = feed.value?.categories
  if (src?.length) return src
  return [
    { key: 'all', label: '全部', count: 0 },
    { key: 'policy', label: '制度 / 监管', count: 0 },
    { key: 'market', label: '市场资讯', count: 0 },
  ]
})

const regions = computed(() => {
  const src = feed.value?.regions
  if (src?.length) return src
  return [
    { key: 'all', label: '全部地区', count: 0 },
    { key: 'domestic', label: '国内', count: 0 },
    { key: 'overseas', label: '海外', count: 0 },
  ]
})

const sectors = computed(() => {
  const src = feed.value?.sectors
  if (src?.length) return src
  return [
    { key: 'all', label: '全部条线', count: 0 },
    { key: 'banking', label: '银行', count: 0 },
    { key: 'securities', label: '证券', count: 0 },
    { key: 'insurance', label: '保险', count: 0 },
    { key: 'macro', label: '综合宏观', count: 0 },
  ]
})

const signals = computed(() => {
  const src = feed.value?.signals
  if (src?.length) return src
  return [
    { key: 'all', label: '全部信号', count: 0 },
    { key: 'change', label: '制度变动 / 罚单', count: 0 },
    { key: 'revision', label: '制度变动', count: 0 },
    { key: 'penalty', label: '行政处罚', count: 0 },
  ]
})

const TIMELINESS_MAP: Record<string, { label: string; type: 'success' | 'warning' | 'info' | 'danger' }> = {
  effective: { label: '现行有效', type: 'success' },
  amended: { label: '已修订', type: 'warning' },
  unknown: { label: '时效未知', type: 'info' },
  repealed: { label: '已废止', type: 'danger' },
}

const hasFilters = computed(
  () =>
    activeCategory.value !== 'all' ||
    activeRegion.value !== 'all' ||
    activeSector.value !== 'all' ||
    activeSignal.value !== 'all' ||
    !!activeDate.value ||
    !!keyword.value.trim(),
)

const totalItems = computed(() => feed.value?.items?.length ?? 0)

const pagedItems = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return (feed.value?.items ?? []).slice(start, start + pageSize.value)
})

const displayRange = computed(() => {
  const total = totalItems.value
  if (!total) return '0 条'
  const start = (currentPage.value - 1) * pageSize.value + 1
  const end = Math.min(currentPage.value * pageSize.value, total)
  return `${start}–${end} / ${total} 条`
})

const countdown = computed(() => {
  const value = feed.value?.next_refresh_at
  if (!value) return ''
  const target = new Date(value.replace(' ', 'T')).getTime()
  if (!Number.isFinite(target)) return ''
  const remain = Math.max(0, Math.ceil((target - nowTick.value) / 1000))
  if (remain <= 0) return '即将刷新'
  const minutes = Math.floor(remain / 60)
  const seconds = String(remain % 60).padStart(2, '0')
  return `${minutes} 分 ${seconds} 秒后`
})

async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    feed.value = await newsApi.feed({
      category: activeCategory.value,
      region: activeRegion.value,
      sector: activeSector.value,
      signal: activeSignal.value,
      date: activeDate.value,
      q: keyword.value.trim(),
    })
    const maxPage = Math.max(1, Math.ceil((feed.value?.items?.length ?? 0) / pageSize.value))
    if (currentPage.value > maxPage) currentPage.value = maxPage
  } catch (e: any) {
    if (!silent) ElMessage.error(e?.message || '金融资讯加载失败')
  } finally {
    loading.value = false
  }
}

async function loadBriefing(force = false) {
  if (briefingLoading.value) return
  briefingLoading.value = true
  try {
    briefing.value = await newsApi.briefing(force)
  } catch {
    /* 简报加载失败不影响资讯列表主链路 */
  } finally {
    briefingLoading.value = false
  }
}

async function manualRefresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await newsApi.refresh()
    await load(true)
    void loadBriefing(true)
    ElMessage.success('金融资讯已刷新')
  } catch (e: any) {
    ElMessage.error(e?.message || '刷新失败，请稍后重试')
  } finally {
    refreshing.value = false
  }
}

function pickCategory(key: string) {
  activeCategory.value = key
  currentPage.value = 1
  load()
}

function pickRegion(key: string) {
  activeRegion.value = key
  currentPage.value = 1
  load()
}

function pickSector(key: string) {
  activeSector.value = key
  currentPage.value = 1
  load()
}

function pickSignal(key: string) {
  activeSignal.value = key
  currentPage.value = 1
  load()
}

function pickHotWord(word: string) {
  keyword.value = keyword.value === word ? '' : word
  currentPage.value = 1
  load()
}

function clearSearch() {
  keyword.value = ''
  currentPage.value = 1
  load()
}

function resetFilters() {
  activeCategory.value = 'all'
  activeRegion.value = 'all'
  activeSector.value = 'all'
  activeSignal.value = 'all'
  activeDate.value = ''
  keyword.value = ''
  currentPage.value = 1
  load()
}

function searchNews() {
  currentPage.value = 1
  load()
}

function onDateChange() {
  currentPage.value = 1
  load()
}

function onPageSizeChange() {
  currentPage.value = 1
}

function onPageChange() {
  document.querySelector('.news-list')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function toggleFavorite(item: NewsItem) {
  if (favoriteBusy.value[item.id]) return
  favoriteBusy.value[item.id] = true
  try {
    if (item.is_favorited) {
      await newsFavoriteApi.remove(item.id)
      item.is_favorited = false
      ElMessage.success('已取消收藏该资讯')
    } else {
      await newsFavoriteApi.add(item)
      item.is_favorited = true
      ElMessage.success('已收藏，可在「我的收藏 → 资讯收藏」查看')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || (item.is_favorited ? '取消收藏失败' : '收藏失败'))
  } finally {
    favoriteBusy.value[item.id] = false
  }
}

// ---------------- 站内 30 秒速读 + RAG 现行条文对照 ----------------
async function openAnalyze(item: NewsItem, force = false) {
  currentNews.value = item
  drawerOpen.value = true
  analysisError.value = ''
  if (!force && analysis.value?.news_id === item.id) return
  const seq = ++analyzeSeq
  analyzing.value = true
  if (force || analysis.value?.news_id !== item.id) analysis.value = null
  try {
    const res = await newsApi.analyze(item.id, force)
    if (seq !== analyzeSeq) return
    analysis.value = res
  } catch (e: any) {
    if (seq === analyzeSeq) analysisError.value = e?.message || '合规速读生成失败，请稍后重试'
  } finally {
    if (seq === analyzeSeq) analyzing.value = false
  }
}

function openHighlightAnalyze(newsId: string) {
  const found = (feed.value?.items || []).find((x) => x.id === newsId)
  if (found) {
    void openAnalyze(found)
    return
  }
  // 当前列表被筛选隐藏时，直接以 newsId 拉取分析
  const seq = ++analyzeSeq
  currentNews.value = null
  analysis.value = null
  analysisError.value = ''
  drawerOpen.value = true
  analyzing.value = true
  newsApi
    .analyze(newsId, false)
    .then((res) => {
      if (seq !== analyzeSeq) return
      currentNews.value = res.item
      analysis.value = res
    })
    .catch((e: any) => {
      if (seq === analyzeSeq) analysisError.value = e?.message || '加载失败'
    })
    .finally(() => {
      if (seq === analyzeSeq) analyzing.value = false
    })
}

function askInChat(questionText: string) {
  drawerOpen.value = false
  router.push({ name: 'chat', query: { q: questionText } })
}

function askWithNews(item: NewsItem) {
  const prompt = `请结合现行金融监管制度，解读「${item.title}」涉及的合规要求与相关规定。`
  askInChat(prompt)
}

function goDocument(docId: number) {
  drawerOpen.value = false
  router.push({ name: 'document-detail', params: { id: docId } })
}

function goArticleTarget(art: NewsRelatedArticle) {
  drawerOpen.value = false
  if (art.knowledge_point_id) {
    router.push({ name: 'knowledge-point-detail', params: { id: art.knowledge_point_id } })
  } else if (art.document_id) {
    router.push({ name: 'document-detail', params: { id: art.document_id } })
  }
}

async function createDraftKp(item: NewsItem) {
  if (!auth.canManage || draftBusy.value[item.id]) return
  draftBusy.value[item.id] = true
  try {
    const res = await newsApi.draftKp(item.id)
    ElMessage.success(`已创建知识点草稿 ${res.code || ''}（归属：${res.kb_name || '知识库'}）`)
    drawerOpen.value = false
    router.push({ name: 'knowledge-point-detail', params: { id: res.knowledge_point_id } })
  } catch (e: any) {
    ElMessage.error(e?.message || '转为知识点草稿失败')
  } finally {
    draftBusy.value[item.id] = false
  }
}

function disableFutureDate(value: Date) {
  return value.getTime() > Date.now()
}

onMounted(() => {
  load()
  loadBriefing(false)
  pollTimer = window.setInterval(() => load(true), 30_000)
  clockTimer = window.setInterval(() => {
    nowTick.value = Date.now()
  }, 1000)
})

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer)
  if (clockTimer) window.clearInterval(clockTimer)
})
</script>

<template>
  <section class="doc-page news-page">
    <div class="doc-header">
      <div>
        <h1>金融监管情报中心</h1>
        <p>聚合公开金融监管与市场动态，联动本地知识库提供现行条文对照、制度变动预警与 AI 合规速读</p>
      </div>
      <el-button type="primary" :icon="Refresh" :loading="refreshing" @click="manualRefresh">立即刷新</el-button>
    </div>

    <!-- ============ 主体双栏工作台（大屏左列表 + 右常驻情报侧栏，消除右侧留白） ============ -->
    <div class="news-workspace">
      <div class="news-main-col">
        <!-- 筛选工具条 -->
        <div class="panel news-toolbar">
          <div class="news-filter-row">
            <span class="filter-label">条线</span>
            <div class="news-tabs">
              <button
                v-for="sec in sectors"
                :key="sec.key"
                class="news-tab"
                :class="{ active: activeSector === sec.key }"
                @click="pickSector(sec.key)"
              >
                {{ sec.label }}<span class="news-tab-count">{{ sec.count }}</span>
              </button>
            </div>
            <span class="spacer"></span>
            <el-input
              v-model="keyword"
              class="news-search"
              clearable
              placeholder="筛选标题、摘要或来源"
              @keyup.enter="searchNews"
              @clear="clearSearch"
            />
            <el-button @click="searchNews">筛选</el-button>
            <el-button v-if="hasFilters" text @click="resetFilters">重置</el-button>
          </div>

          <div class="news-filter-row">
            <span class="filter-label">信号</span>
            <div class="news-tabs">
              <button
                v-for="sig in signals"
                :key="sig.key"
                class="news-tab"
                :class="{ active: activeSignal === sig.key, warn: sig.key === 'change' && activeSignal !== sig.key }"
                @click="pickSignal(sig.key)"
              >
                {{ sig.label }}<span class="news-tab-count">{{ sig.count }}</span>
              </button>
            </div>
            <span class="spacer"></span>
            <span class="filter-label">领域</span>
            <div class="news-tabs">
              <button
                v-for="cat in categories"
                :key="cat.key"
                class="news-tab"
                :class="{ active: activeCategory === cat.key }"
                @click="pickCategory(cat.key)"
              >
                {{ cat.label }}<span class="news-tab-count">{{ cat.count }}</span>
              </button>
            </div>
          </div>

          <div class="news-filter-row">
            <span class="filter-label">地区</span>
            <div class="news-tabs">
              <button
                v-for="reg in regions"
                :key="reg.key"
                class="news-tab"
                :class="{ active: activeRegion === reg.key }"
                @click="pickRegion(reg.key)"
              >
                {{ reg.label }}<span class="news-tab-count">{{ reg.count }}</span>
              </button>
            </div>
            <span class="spacer"></span>
            <span class="date-label">发布日期</span>
            <el-date-picker
              v-model="activeDate"
              class="news-date"
              type="date"
              value-format="YYYY-MM-DD"
              format="YYYY-MM-DD"
              placeholder="全部日期"
              clearable
              :disabled-date="disableFutureDate"
              @change="onDateChange"
            />
          </div>
        </div>

        <div class="news-status panel">
          <div class="status-item">
            <span class="status-label">最近抓取</span>
            <span>{{ feed?.updated_at || '首次抓取中…' }}</span>
          </div>
          <div class="status-item">
            <span class="status-label">下次自动刷新</span>
            <span>{{ countdown || '—' }}</span>
          </div>
          <div class="status-item">
            <span class="status-label">当前显示</span>
            <span>{{ displayRange }}</span>
          </div>
          <div class="status-item status-right">
            <el-button text type="primary" :loading="refreshing" @click="manualRefresh">刷新资讯</el-button>
          </div>
        </div>

        <el-alert
          v-if="feed?.last_error"
          class="news-alert"
          type="warning"
          :closable="false"
          show-icon
          :title="feed.last_error"
        />

        <div v-if="loading && !feed" class="news-empty panel">
          <el-skeleton :rows="6" animated />
        </div>
        <div v-else-if="!feed?.items?.length" class="panel news-empty-box">
          <el-empty :description="hasFilters ? '没有符合当前筛选条件的资讯，试试更换条线、信号、日期或关键词' : '暂未获取到资讯，点击右上角立即刷新'" />
        </div>

        <!-- 资讯列表 -->
        <div v-else class="news-list">
          <div
            v-for="item in pagedItems"
            :key="item.id"
            class="panel news-card"
            :class="{ 'is-change': item.is_regulation_change }"
          >
            <div class="news-meta">
              <span v-if="item.sector_label" class="news-sector" :class="item.sector">{{ item.sector_label }}</span>
              <span
                v-if="item.signal_type === 'revision' || item.signal_type === 'penalty'"
                class="news-signal"
                :class="item.signal_type"
              >{{ item.signal_label }}</span>
              <span class="news-region" :class="item.region">{{ item.region_label || (item.region === 'overseas' ? '海外' : '国内') }}</span>
              <span class="news-badge" :class="item.category">{{ item.category_label || (item.category === 'policy' ? '制度 / 监管' : '市场资讯') }}</span>
              <span class="news-source">{{ item.publisher || item.source_name }}</span>
              <span class="news-dot">·</span>
              <span>{{ item.published_at }}</span>
              <span v-if="item.is_official" class="official-chip">官方来源</span>
            </div>

            <a class="news-title" :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.title }} ↗</a>
            <p v-if="item.summary" class="news-summary">{{ item.summary }}</p>

            <!-- 制度变动雷达：命中库内已收录法规 -->
            <div v-if="item.matched_docs?.length" class="matched-docs-bar">
              <el-icon class="matched-icon"><Warning /></el-icon>
              <span>制度变更雷达 · 可能关联库内文档：</span>
              <button
                v-for="doc in item.matched_docs"
                :key="doc.document_id"
                type="button"
                class="matched-doc-link"
                @click="goDocument(doc.document_id)"
              >
                《{{ doc.title }}》
              </button>
            </div>

            <div class="news-foot">
              <el-button
                size="small"
                type="primary"
                plain
                :icon="MagicStick"
                @click="openAnalyze(item)"
              >AI 速读 & 关联条文</el-button>
              <el-button
                size="small"
                :icon="ChatDotRound"
                @click="askWithNews(item)"
              >带此资讯提问</el-button>
              <el-button
                v-if="auth.canManage && (item.category === 'policy' || item.is_regulation_change)"
                size="small"
                plain
                :icon="DocumentAdd"
                :loading="!!draftBusy[item.id]"
                @click="createDraftKp(item)"
              >转知识点草稿</el-button>

              <span class="spacer"></span>
              <span class="news-origin">来源：{{ item.source_name }}</span>
              <el-button
                class="news-fav-btn"
                link
                :type="item.is_favorited ? 'warning' : 'primary'"
                :icon="item.is_favorited ? StarFilled : Star"
                :loading="!!favoriteBusy[item.id]"
                @click="toggleFavorite(item)"
              >{{ item.is_favorited ? '已收藏' : '收藏' }}</el-button>
              <a class="news-link" :href="item.url" target="_blank" rel="noopener noreferrer">查看原文</a>
            </div>
          </div>
        </div>

        <div v-if="feed && totalItems > 0" class="pager-row news-pager">
          <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="totalItems"
            :page-sizes="[10, 20, 50]"
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            @current-change="onPageChange"
            @size-change="onPageSizeChange"
          />
        </div>
      </div>

      <!-- ============ 右侧常驻情报侧栏：AI 速览 + 热词雷达 + 信源监控 ============ -->
      <aside class="news-side-col">
        <!-- AI 今日监管速览 -->
        <div class="panel briefing-panel">
          <div class="briefing-head">
            <div class="briefing-title">
              <el-icon class="briefing-icon"><MagicStick /></el-icon>
              <span>AI 今日监管速览</span>
            </div>
            <div class="briefing-actions">
              <el-button
                link
                size="small"
                :loading="briefingLoading"
                @click="loadBriefing(true)"
              >重新提炼</el-button>
              <el-button
                link
                size="small"
                @click="briefingExpanded = !briefingExpanded"
              >{{ briefingExpanded ? '收起' : '展开' }}</el-button>
            </div>
          </div>

          <div v-if="briefing?.change_count" class="briefing-alert-row">
            <span class="briefing-alert-pill">变动 / 罚单强信号 {{ briefing.change_count }} 条</span>
            <button
              type="button"
              class="briefing-filter-link"
              @click="pickSignal(activeSignal === 'change' ? 'all' : 'change')"
            >{{ activeSignal === 'change' ? '查看全部' : '只看变动信号 →' }}</button>
          </div>

          <div v-if="briefingExpanded" class="briefing-body">
            <el-skeleton v-if="briefingLoading && !briefing" :rows="4" animated />
            <template v-else-if="briefing">
              <p class="briefing-summary">{{ briefing.summary }}</p>

              <div v-if="briefing.highlights?.length" class="briefing-highlights">
                <button
                  v-for="h in briefing.highlights"
                  :key="h.news_id"
                  type="button"
                  class="highlight-card"
                  @click="openHighlightAnalyze(h.news_id)"
                >
                  <div class="hl-top">
                    <span class="hl-tag">{{ h.tag }}</span>
                    <span v-if="h.sector_label" class="hl-sector">{{ h.sector_label }}</span>
                  </div>
                  <div class="hl-title">{{ h.headline }}</div>
                  <div class="hl-takeaway">{{ h.takeaway }}</div>
                </button>
              </div>
            </template>
          </div>
        </div>

        <!-- 近期热点词云 -->
        <div v-if="briefing?.hot_keywords?.length" class="panel side-card">
          <div class="side-card-head">
            <span>近期热词雷达</span>
            <button v-if="keyword" type="button" class="side-clear-btn" @click="clearSearch">清除筛选</button>
          </div>
          <div class="hot-words">
            <button
              v-for="hw in briefing.hot_keywords"
              :key="hw.word"
              type="button"
              class="hot-chip"
              :class="{ active: keyword === hw.word }"
              @click="pickHotWord(hw.word)"
            >
              {{ hw.word }} <span class="hot-cnt">{{ hw.count }}</span>
            </button>
          </div>
        </div>

        <!-- 采集源实时健康监控与说明 -->
        <div v-if="feed" class="panel side-card">
          <div class="side-card-head">
            <span>公开采集源状态</span>
            <span class="side-sub">{{ feed.total }} 条有效</span>
          </div>
          <div class="side-sources-list">
            <div
              v-for="s in feed.sources"
              :key="s.key"
              class="side-source-row"
              :title="s.ok ? `${s.name}：${s.count} 条` : `${s.name}：${s.error || '暂不可用'}`"
            >
              <span class="source-dot" :class="{ failed: !s.ok }" />
              <span class="source-row-name">{{ s.name }}</span>
              <span class="source-row-val" :class="{ failed: !s.ok }">
                {{ s.ok ? `${s.count} 条` : '暂不可用' }}
              </span>
            </div>
          </div>
          <div class="news-notice">{{ feed.notice }}</div>
        </div>
      </aside>
    </div>

    <!-- ============ 右侧抽屉：站内 30 秒速读 + RAG 现行条文对照 ============ -->
    <el-drawer
      v-model="drawerOpen"
      title="站内合规速读 & 现行条文对照"
      size="540px"
      destroy-on-close
    >
      <div v-if="currentNews || analysis?.item" class="drawer-news-head">
        <div class="drawer-news-title">{{ (currentNews || analysis?.item)?.title }}</div>
        <div class="drawer-news-meta">
          <span>{{ (currentNews || analysis?.item)?.sector_label || '综合宏观' }}</span>
          <span>·</span>
          <span>{{ (currentNews || analysis?.item)?.publisher || (currentNews || analysis?.item)?.source_name }}</span>
          <span>·</span>
          <span>{{ (currentNews || analysis?.item)?.published_at }}</span>
          <a
            v-if="(currentNews || analysis?.item)?.url"
            class="drawer-ext-link"
            :href="(currentNews || analysis?.item)?.url"
            target="_blank"
            rel="noopener noreferrer"
          >打开原文 ↗</a>
        </div>
      </div>

      <el-skeleton v-if="analyzing" :rows="8" animated class="drawer-skeleton" />
      <el-alert v-else-if="analysisError" type="error" :title="analysisError" show-icon :closable="false" />

      <div v-else-if="analysis" class="drawer-body">
        <!-- 30秒核心要点 -->
        <div class="drawer-section">
          <div class="drawer-sec-head">
            <span>30 秒核心要点</span>
            <el-button link size="small" @click="currentNews && openAnalyze(currentNews, true)">重新解读</el-button>
          </div>
          <ul class="key-points">
            <li v-for="(pt, idx) in analysis.key_points" :key="idx">{{ pt }}</li>
          </ul>
        </div>

        <!-- 合规影响与现行制度对照 -->
        <div class="drawer-section">
          <div class="drawer-sec-head"><span>合规影响与现行口径对照</span></div>
          <div class="impact-box">{{ analysis.compliance_impact }}</div>
        </div>

        <!-- 库内受影响文档 -->
        <div v-if="analysis.matched_docs?.length" class="drawer-section">
          <div class="drawer-sec-head"><span>可能受影响的库内文档</span></div>
          <div class="drawer-doc-list">
            <button
              v-for="doc in analysis.matched_docs"
              :key="doc.document_id"
              type="button"
              class="drawer-doc-item"
              @click="goDocument(doc.document_id)"
            >
              <span>《{{ doc.title }}》</span>
              <span class="drawer-doc-go">去核对时效 →</span>
            </button>
          </div>
        </div>

        <!-- RAG 关联现行条文 -->
        <div class="drawer-section">
          <div class="drawer-sec-head">
            <span>本地知识库关联现行条文（{{ analysis.related_articles.length }}）</span>
          </div>
          <div v-if="!analysis.related_articles.length" class="drawer-empty">
            知识库暂未检索到高度相关的现行条文，可结合原文评估是否补充入库。
          </div>
          <div v-else class="drawer-articles">
            <div
              v-for="(art, idx) in analysis.related_articles"
              :key="`${art.source_type}-${art.source_id}-${idx}`"
              class="cite-card drawer-art-card"
            >
              <div class="cite-top">
                <span class="cite-idx">[{{ idx + 1 }}]</span>
                <span class="cite-doc">《{{ art.doc_title }}》</span>
                <span v-if="art.article_no" class="cite-article">{{ art.article_no }}</span>
                <el-tag
                  size="small"
                  :type="TIMELINESS_MAP[art.timeliness]?.type || 'info'"
                >{{ TIMELINESS_MAP[art.timeliness]?.label || '时效未知' }}</el-tag>
              </div>
              <div class="cite-snippet">{{ art.snippet }}</div>
              <div class="cite-foot">
                <span v-if="art.page_no">第 {{ art.page_no }} 页</span>
                <button
                  v-if="art.document_id || art.knowledge_point_id"
                  type="button"
                  class="art-jump-btn"
                  @click="goArticleTarget(art)"
                >查看详情 →</button>
              </div>
            </div>
          </div>
        </div>

        <!-- 推荐带去问答的追问 -->
        <div v-if="analysis.suggested_questions?.length" class="drawer-section">
          <div class="drawer-sec-head"><span>一键带入「智能问答」深问</span></div>
          <div class="drawer-q-list">
            <button
              v-for="q in analysis.suggested_questions"
              :key="q"
              type="button"
              class="drawer-q-chip"
              @click="askInChat(q)"
            >
              <span>{{ q }}</span>
              <span class="q-arrow">→</span>
            </button>
          </div>
        </div>

        <!-- 抽屉底部操作 -->
        <div class="drawer-actions">
          <el-button
            type="primary"
            :icon="ChatDotRound"
            @click="askWithNews(analysis.item)"
          >带此资讯去提问</el-button>
          <el-button
            v-if="auth.canManage"
            plain
            :icon="DocumentAdd"
            :loading="!!draftBusy[analysis.news_id]"
            @click="createDraftKp(analysis.item)"
          >一键转知识点草稿</el-button>
        </div>
      </div>
    </el-drawer>
  </section>
</template>

<style scoped>
.news-page {
  width: 100%;
  max-width: 100%;
}

/* 宽屏双栏工作台：左主列表自适应铺满，右常驻 360px 情报侧栏 */
.news-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 18px;
  align-items: start;
}

.news-main-col {
  min-width: 0;
}

.news-side-col {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

@media (max-width: 1260px) {
  .news-workspace {
    grid-template-columns: 1fr;
  }

  .news-side-col {
    position: static;
    order: -1;
  }
}

.news-empty-box {
  margin-top: 12px;
}

/* ---------------- 右侧 AI 今日监管速览 ---------------- */
.briefing-panel {
  padding: 15px 16px;
  background: var(--surface);
  border-color: var(--border-strong);
  border-top-color: var(--primary);
}

.briefing-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.briefing-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--text-1);
}

.briefing-icon {
  color: var(--primary);
  font-size: 16px;
}

.briefing-alert-row {
  margin-top: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.briefing-alert-pill {
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 4px;
  background: var(--danger-soft);
  color: var(--danger);
  border: 1px solid rgba(224, 122, 122, 0.35);
}

.briefing-filter-link {
  border: none;
  background: none;
  padding: 0;
  color: var(--primary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.briefing-filter-link:hover {
  text-decoration: underline;
}

.briefing-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.briefing-body {
  margin-top: 10px;
}

.briefing-summary {
  margin: 0 0 12px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--text-2);
}

.briefing-highlights {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.side-card {
  padding: 14px 16px;
}

.side-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  font-size: 13.5px;
  font-weight: 650;
  color: var(--text-1);
}

.side-sub {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-3);
}

.side-clear-btn {
  border: none;
  background: none;
  color: var(--primary);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.side-sources-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-bottom: 12px;
}

.side-source-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  padding: 5px 8px;
  border-radius: 7px;
  background: var(--surface-2);
}

.source-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
  flex-shrink: 0;
}

.source-dot.failed {
  background: var(--danger);
}

.source-row-name {
  color: var(--text-1);
  flex: 1;
}

.source-row-val {
  font-size: 12px;
  color: var(--success);
  font-weight: 500;
}

.source-row-val.failed {
  color: var(--danger);
}

.highlight-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  text-align: left;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 10px 12px;
  cursor: pointer;
  font-family: inherit;
  transition: border-color 0.16s, background-color 0.16s;
}

.highlight-card:hover {
  background: var(--surface-2);
  border-color: var(--primary);
}

.hl-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}

.hl-tag {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.hl-sector {
  color: var(--text-3);
}

.hl-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hl-takeaway {
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hot-words {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.hot-label {
  font-size: 12px;
  color: var(--text-3);
}

.hot-chip {
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  border-radius: 4px;
  padding: 3px 10px;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s, background-color 0.15s;
}

.hot-chip:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.hot-chip.active {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-ink);
  font-weight: 600;
}

.hot-cnt {
  opacity: 0.72;
  font-size: 11px;
  margin-left: 2px;
}

/* ---------------- 筛选栏 ---------------- */
.news-toolbar {
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.news-filter-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  min-height: 32px;
}

.news-filter-row + .news-filter-row {
  padding-top: 10px;
  border-top: 1px dashed var(--border);
}

.filter-label,
.date-label {
  flex: 0 0 auto;
  color: var(--text-3);
  font-size: 12.5px;
}

.news-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.news-tab {
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  border-radius: 4px;
  padding: 5px 12px;
  font-size: 12.5px;
  cursor: pointer;
  transition: background-color 0.15s, color 0.15s, border-color 0.15s;
}

.news-tab:hover {
  color: var(--primary);
  border-color: var(--primary);
}

.news-tab.warn {
  border-color: rgba(224, 122, 122, 0.35);
  color: var(--danger);
  background: var(--danger-soft);
}

.news-tab.active {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-ink);
  font-weight: 600;
}

.news-tab-count {
  margin-left: 5px;
  font-size: 11px;
  opacity: 0.78;
}

.news-search {
  width: 240px;
}

.news-date {
  width: 158px;
}

.news-date:deep(.el-input__wrapper) {
  width: 158px;
}

.spacer {
  flex: 1;
}

.news-status {
  margin-top: 12px;
  padding: 10px 16px;
  display: flex;
  align-items: center;
  gap: 26px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--text-2);
}

.status-label {
  color: var(--text-3);
  margin-right: 6px;
}

.status-right {
  margin-left: auto;
}

.news-alert {
  margin-top: 12px;
}

.news-list {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.news-pager {
  margin-top: 12px;
  padding: 12px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

.news-card {
  padding: 16px 18px;
  transition: background-color 0.16s, border-color 0.16s;
}

.news-card.is-change {
  border-left: 3px solid var(--danger);
}

.news-card:hover {
  background: var(--surface-2);
  border-color: var(--border-strong);
}

.news-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  color: var(--text-3);
  font-size: 12px;
}

.news-sector,
.news-signal,
.news-badge,
.news-region {
  display: inline-block;
  border-radius: 4px;
  padding: 2px 8px;
  font-size: 11.5px;
  font-weight: 600;
}

.news-sector.banking {
  background: rgba(216, 174, 98, 0.14);
  color: var(--primary);
}

.news-sector.securities {
  background: rgba(147, 184, 167, 0.16);
  color: #a9d1be;
}

.news-sector.insurance {
  background: var(--success-soft);
  color: var(--success);
}

.news-sector.macro {
  background: var(--surface-2);
  color: var(--text-2);
}

.news-signal.revision {
  background: var(--warning-soft);
  color: var(--warning);
}

.news-signal.penalty {
  background: var(--danger-soft);
  color: var(--danger);
}

.news-region.domestic {
  background: var(--success-soft);
  color: var(--success);
}

.news-region.overseas {
  background: rgba(163, 176, 168, 0.14);
  color: var(--text-2);
}

.news-badge.policy {
  background: var(--highlight-bg);
  color: var(--primary);
}

.news-badge.market {
  background: var(--surface-2);
  color: var(--text-2);
}

.news-source {
  color: var(--text-2);
  font-weight: 500;
}

.news-dot {
  color: var(--text-3);
}

.official-chip {
  border: 1px solid rgba(216, 174, 98, 0.45);
  color: var(--primary);
  border-radius: 4px;
  padding: 1px 6px;
  font-size: 11px;
}

.news-title {
  display: inline-block;
  margin-top: 8px;
  color: var(--text-1);
  font-size: 16.5px;
  line-height: 1.55;
  font-weight: 650;
  text-decoration: none;
}

.news-title:hover {
  color: var(--primary);
  text-decoration: underline;
}

.news-summary {
  margin: 7px 0 0;
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.75;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.matched-docs-bar {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: var(--radius);
  background: var(--highlight-bg);
  border: 1px solid rgba(216, 174, 98, 0.35);
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-1);
}

.matched-icon {
  color: var(--primary);
}

.matched-doc-link {
  border: 1px solid rgba(216, 174, 98, 0.32);
  background: var(--surface);
  color: var(--primary);
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.matched-doc-link:hover {
  background: var(--surface-2);
  text-decoration: underline;
}

.news-foot {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--border);
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-3);
}

.news-foot .el-button + .el-button {
  margin-left: 0;
}

.news-link {
  color: var(--primary);
  text-decoration: none;
}

.news-fav-btn {
  padding: 0;
  height: auto;
  font-size: 12px;
}

.news-link:hover {
  text-decoration: underline;
}

.news-footer {
  margin-top: 16px;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.8;
}

.news-notice {
  padding: 10px 14px;
  border-radius: var(--radius);
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--text-2);
}

.news-sources {
  margin-top: 8px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.source-chip {
  background: var(--success-soft);
  color: var(--success);
  border-radius: 4px;
  padding: 1px 7px;
}

.source-chip.failed {
  background: var(--danger-soft);
  color: var(--danger);
}

/* ---------------- 右侧合规速读抽屉 ---------------- */
.drawer-news-head {
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border);
}

.drawer-news-title {
  font-size: 16px;
  font-weight: 650;
  color: var(--text-1);
  line-height: 1.5;
}

.drawer-news-meta {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-3);
}

.drawer-ext-link {
  margin-left: auto;
  color: var(--primary);
  text-decoration: none;
}

.drawer-ext-link:hover {
  text-decoration: underline;
}

.drawer-skeleton {
  margin-top: 12px;
}

.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.drawer-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.drawer-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13.5px;
  font-weight: 650;
  color: var(--text-1);
}

.key-points {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--text-1);
}

.impact-box {
  padding: 12px 14px;
  border-radius: var(--radius);
  background: var(--surface-2);
  border: 1px solid var(--border-strong);
  border-left: 2px solid var(--primary);
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--text-1);
}

.drawer-doc-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.drawer-doc-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 9px 12px;
  border-radius: var(--radius);
  border: 1px solid rgba(216, 174, 98, 0.35);
  background: var(--highlight-bg);
  color: var(--text-1);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.drawer-doc-item:hover {
  background: var(--surface-3);
  border-color: var(--primary);
}

.drawer-doc-go {
  color: var(--primary);
  font-size: 12px;
}

.drawer-empty {
  font-size: 12.5px;
  color: var(--text-3);
  padding: 10px 0;
}

.drawer-art-card {
  margin-bottom: 8px;
}

.art-jump-btn {
  margin-left: auto;
  border: none;
  background: none;
  color: var(--primary);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.art-jump-btn:hover {
  text-decoration: underline;
}

.drawer-q-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.drawer-q-chip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  text-align: left;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-1);
  font-size: 13px;
  line-height: 1.45;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s, color 0.15s;
}

.drawer-q-chip:hover {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
}

.q-arrow {
  color: var(--text-3);
  flex-shrink: 0;
}

.drawer-q-chip:hover .q-arrow {
  color: var(--primary);
}

.drawer-actions {
  display: flex;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}
</style>
