<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Star, StarFilled } from '@element-plus/icons-vue'
import { newsApi, newsFavoriteApi } from '../api'
import type { NewsFeed, NewsItem } from '../types'

const feed = ref<NewsFeed | null>(null)
const loading = ref(false)
const refreshing = ref(false)
const activeCategory = ref('all')
const activeRegion = ref('all')
const activeDate = ref('')
const keyword = ref('')
const nowTick = ref(Date.now())
const currentPage = ref(1)
const pageSize = ref(10)
const favoriteBusy = ref<Record<string, boolean>>({})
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

const hasFilters = computed(
  () =>
    activeCategory.value !== 'all' ||
    activeRegion.value !== 'all' ||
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

async function manualRefresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await newsApi.refresh()
    await load(true)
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

function clearSearch() {
  keyword.value = ''
  currentPage.value = 1
  load()
}

function resetFilters() {
  activeCategory.value = 'all'
  activeRegion.value = 'all'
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

function disableFutureDate(value: Date) {
  return value.getTime() > Date.now()
}

onMounted(() => {
  load()
  // 后端每 15 分钟自动刷新一次；页面每 30 秒轻量检查一次快照，并在刷新完成后自动更新。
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
        <h1>近期金融资讯</h1>
        <p>自动检索公开网络中的近期金融消息、金融制度变更与监管动态，每 {{ feed?.refresh_interval_minutes || 15 }} 分钟自动刷新</p>
      </div>
      <el-button type="primary" :loading="refreshing" @click="manualRefresh">立即刷新</el-button>
    </div>

    <div class="panel news-toolbar">
      <div class="news-filter-row">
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
    <div v-else-if="!feed?.items?.length" class="panel">
      <el-empty :description="hasFilters ? '没有符合当前筛选条件的资讯，试试更换日期、地区或关键词' : '暂未获取到资讯，点击右上角立即刷新'" />
    </div>

    <div v-else class="news-list">
      <div v-for="item in pagedItems" :key="item.id" class="panel news-card">
        <div class="news-meta">
          <span class="news-region" :class="item.region">{{ item.region_label || (item.region === 'overseas' ? '海外' : '国内') }}</span>
          <span class="news-badge" :class="item.category">{{ item.category_label || (item.category === 'policy' ? '制度 / 监管' : '市场资讯') }}</span>
          <span class="news-source">{{ item.publisher || item.source_name }}</span>
          <span class="news-dot">·</span>
          <span>{{ item.published_at }}</span>
          <span v-if="item.is_official" class="official-chip">官方来源</span>
        </div>
        <a class="news-title" :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.title }} ↗</a>
        <p v-if="item.summary" class="news-summary">{{ item.summary }}</p>
        <div class="news-foot">
          <span class="news-origin">来自 {{ item.source_name }}</span>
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

    <div v-if="feed" class="news-footer">
      <div class="news-notice">{{ feed.notice }}</div>
      <div class="news-sources">
        <span>采集源状态：</span>
        <span
          v-for="s in feed.sources"
          :key="s.key"
          class="source-chip"
          :class="{ failed: !s.ok }"
          :title="s.ok ? `${s.name}：${s.count} 条` : `${s.name}：${s.error || '暂不可用'}`"
        >{{ s.ok ? '✓' : '!' }} {{ s.name }}</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.news-page {
  max-width: 1120px;
}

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
  border-top: 1px dashed #e8edf5;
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
  background: #fff;
  color: var(--text-2);
  border-radius: 999px;
  padding: 6px 13px;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}

.news-tab:hover {
  color: var(--primary);
  border-color: var(--primary);
}

.news-tab.active {
  background: var(--primary);
  border-color: var(--primary);
  color: #fff;
}

.news-tab-count {
  margin-left: 5px;
  font-size: 11px;
  opacity: 0.78;
}

.news-search {
  width: 250px;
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
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
}

.news-card {
  padding: 16px 18px;
  transition: box-shadow 0.16s, border-color 0.16s;
}

.news-card:hover {
  border-color: #b9d2ff;
  box-shadow: 0 4px 16px rgba(30, 91, 220, 0.08);
}

.news-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--text-3);
  font-size: 12px;
}

.news-badge {
  display: inline-block;
  border-radius: 5px;
  padding: 2px 8px;
  font-size: 11.5px;
  font-weight: 600;
}

.news-region {
  display: inline-block;
  border-radius: 5px;
  padding: 2px 8px;
  font-size: 11.5px;
  font-weight: 600;
}

.news-region.domestic {
  background: #eaf7ef;
  color: #1f7a43;
}

.news-region.overseas {
  background: #f1efff;
  color: #6546bd;
}

.news-badge.policy {
  background: #fff0e8;
  color: #c25211;
}

.news-badge.market {
  background: #eef4ff;
  color: #2b5fc7;
}

.news-source {
  color: var(--text-2);
  font-weight: 500;
}

.news-dot {
  color: var(--text-3);
}

.official-chip {
  border: 1px solid #ffd7a3;
  color: #b86b00;
  border-radius: 4px;
  padding: 1px 6px;
  font-size: 11px;
}

.news-title {
  display: inline-block;
  margin-top: 8px;
  color: var(--text-1);
  font-size: 17px;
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

.news-foot {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 12px;
  color: var(--text-3);
}

.news-link {
  margin-left: auto;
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
  border-radius: 8px;
  background: #f5f8ff;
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
  background: #f0f9f1;
  color: #21813a;
  border-radius: 4px;
  padding: 1px 7px;
}

.source-chip.failed {
  background: #fff3f0;
  color: #b44a37;
}
</style>
