<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft, Delete, Plus, Check } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { favoriteApi, kpApi, documentApi, qaApi, newsFavoriteApi } from '../api'
import { useAuthStore } from '../stores/auth'
import { parseAnswer, plainAnswer } from '../utils/answerText'
import type { FavoriteItem, NewsItem } from '../types'

const router = useRouter()
const auth = useAuthStore()

const tab = ref<'fav' | 'news' | 'study' | 'recommend'>('fav')

// ---------------------------------------------------------------- 我的收藏（原有功能）
const list = ref<FavoriteItem[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)

async function load(): Promise<void> {
  loading.value = true
  try {
    const data: any = await favoriteApi.list(page.value, size.value)
    list.value = data.items || []
    total.value = data.total || 0
  } catch (e: any) {
    ElMessage.error(e.message || '加载失败')
  } finally {
    loading.value = false
  }
}

async function remove(item: FavoriteItem): Promise<void> {
  const ok = await ElMessageBox.confirm(`取消收藏「${item.title || item.message_id}」？`, '提示', {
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
    load()
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

// ---------------------------------------------------------------- 资讯收藏（独立于问答收藏）
const newsList = ref<NewsItem[]>([])
const newsTotal = ref(0)
const newsPage = ref(1)
const newsSize = ref(10)
const newsLoading = ref(false)

async function loadNewsFavorites(): Promise<void> {
  newsLoading.value = true
  try {
    const data: any = await newsFavoriteApi.list(newsPage.value, newsSize.value)
    newsList.value = data.items || []
    newsTotal.value = data.total || 0
  } catch (e: any) {
    ElMessage.error(e.message || '加载资讯收藏失败')
  } finally {
    newsLoading.value = false
  }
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
    await loadNewsFavorites()
    ElMessage.success('已取消收藏')
  } catch (e: any) {
    ElMessage.error(e.message || '取消收藏失败')
  }
}

// ---------------------------------------------------------------- 右侧问答详情
const selected = ref<FavoriteItem | null>(null)
const detail = ref<any>(null)
const detailLoading = ref(false)

async function openDetail(f: FavoriteItem): Promise<void> {
  selected.value = f
  detail.value = null
  detailLoading.value = true
  try {
    const data: any = await qaApi.messageDetail(f.message_id)
    if (selected.value?.message_id !== f.message_id) return
    // 消息被清理/无权限时兜底展示收藏里已有的摘要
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

/** 收藏列表只存 200 字摘要：去掉 Markdown 标记后作为卡片预览 */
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

// ---------------------------------------------------------------- 学习清单（本地持久化，按用户隔离）
interface StudyItem {
  id: number
  title: string
  note: string
  done: boolean
  createdAt: string
}

const storageKey = computed(() => `lexfin_study_list_${auth.user?.id || 'anon'}`)
const studyList = ref<StudyItem[]>([])
const studyForm = reactive({ title: '', note: '' })

function loadStudy() {
  try {
    studyList.value = JSON.parse(localStorage.getItem(storageKey.value) || '[]')
  } catch {
    studyList.value = []
  }
}

function saveStudy() {
  localStorage.setItem(storageKey.value, JSON.stringify(studyList.value))
}

const studyDone = computed(() => studyList.value.filter((s) => s.done).length)

function addStudy() {
  if (!studyForm.title.trim()) {
    ElMessage.warning('请填写学习内容')
    return
  }
  studyList.value.unshift({
    id: Date.now(),
    title: studyForm.title.trim(),
    note: studyForm.note.trim(),
    done: false,
    createdAt: new Date().toLocaleString('zh-CN', { hour12: false }),
  })
  studyForm.title = ''
  studyForm.note = ''
  saveStudy()
}

function toggleStudy(item: StudyItem) {
  item.done = !item.done
  saveStudy()
}

function removeStudy(item: StudyItem) {
  studyList.value = studyList.value.filter((s) => s.id !== item.id)
  saveStudy()
}

function clearDone() {
  studyList.value = studyList.value.filter((s) => !s.done)
  saveStudy()
}

// ---------------------------------------------------------------- 推荐阅读（来自知识库的公开内容）
const recKps = ref<any[]>([])
const recDocs = ref<any[]>([])
const recLoading = ref(false)

async function loadRecommend() {
  recLoading.value = true
  try {
    const [kpData, docData]: any[] = await Promise.allSettled([
      kpApi.list({ size: 6, status: 'published' }),
      documentApi.list({ size: 4 }),
    ])
    recKps.value = kpData.status === 'fulfilled' ? kpData.value?.items || [] : []
    recDocs.value = docData.status === 'fulfilled' ? docData.value?.items || [] : []
  } finally {
    recLoading.value = false
  }
}

function openKp(id: number) {
  router.push({ name: 'knowledge-point-detail', params: { id } })
}

function openDoc(id: number) {
  router.push({ name: 'document-detail', params: { id } })
}

onMounted(() => {
  load()
  loadNewsFavorites()
  loadStudy()
  loadRecommend()
})
</script>

<template>
  <div class="doc-page">
    <header class="doc-header">
      <div>
        <h1>我的收藏</h1>
        <p>问答收藏与金融资讯收藏分开管理，另含个人学习清单与推荐阅读</p>
      </div>
    </header>

    <div class="tabs">
      <button class="tab" :class="{ active: tab === 'fav' }" @click="tab = 'fav'">问答收藏</button>
      <button class="tab" :class="{ active: tab === 'news' }" @click="tab = 'news'">资讯收藏</button>
      <button class="tab" :class="{ active: tab === 'study' }" @click="tab = 'study'">学习清单</button>
      <button class="tab" :class="{ active: tab === 'recommend' }" @click="tab = 'recommend'">推荐阅读</button>
    </div>

    <!-- ==================== 我的收藏 ==================== -->
    <template v-if="tab === 'fav'">
      <div v-if="loading" class="empty-tip">加载中…</div>
      <el-empty v-else-if="!list.length" description="暂无收藏，去问答页点击「⭐ 收藏」" />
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
                  <span v-if="f.created_at" class="fav-time">{{ f.created_at }}</span>
                </div>
                <div class="fav-answer" :title="digestOf(f)">{{ digestOf(f) || '（暂无回答摘要）' }}</div>
                <div v-if="f.note" class="fav-note">📝 {{ f.note }}</div>
                <div class="fav-foot">
                  <el-button size="small" type="danger" plain :icon="Delete" @click.stop="remove(f)">取消收藏</el-button>
                </div>
              </div>
            </div>

            <!-- 右侧：选中收藏对应的问答记录 -->
            <aside class="fav-detail">
              <el-button
                class="detail-back"
                size="small"
                text
                :icon="ArrowLeft"
                @click="selected = null; detail = null"
              >返回列表</el-button>
              <div v-if="!selected" class="empty-tip" style="padding: 24px 0">点击左侧收藏查看问答记录</div>
              <div v-else-if="detailLoading" class="empty-tip" style="padding: 24px 0">加载中…</div>
              <template v-else-if="detail">
                <div class="detail-q">Q&nbsp;{{ detail.question || selected.question || '（无问题）' }}</div>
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
                  <span v-if="detail.latency_ms != null" class="detail-muted">
                    {{ (detail.latency_ms / 1000).toFixed(1) }}s
                  </span>
                  <span v-if="detail.model_name" class="detail-muted">{{ detail.model_name }}</span>
                  <span v-if="detail.created_at" class="detail-muted">{{ detail.created_at }}</span>
                </div>
                <div v-if="detail.error" class="detail-error">⚠ {{ detail.error }}</div>
                <div v-if="detail.citations?.length" class="detail-cites">
                  <div class="detail-cites-head">参考依据（{{ detail.citations.length }}）</div>
                  <div v-for="c in detail.citations" :key="c.cite_index" class="detail-cite">
                    <div class="detail-cite-top">
                      <span class="cite-idx">[{{ c.cite_index }}]</span>
                      <span class="detail-cite-doc">{{ c.doc_title || ('知识点 KP-' + c.knowledge_point_id) }}</span>
                      <span v-if="c.article_no" class="cite-article">{{ c.article_no }}</span>
                    </div>
                    <div class="detail-cite-text">{{ c.snippet }}</div>
                    <div v-if="c.page_no != null" class="detail-cite-page">第 {{ c.page_no }} 页</div>
                  </div>
                </div>
              </template>
              <div v-else class="empty-tip" style="padding: 24px 0">问答记录加载失败</div>
            </aside>
          </div>

          <!-- 收藏分页（此前接口已分页，但列表页未渲染分页器） -->
          <div v-if="total > size" class="pagination">
            <el-pagination
              background
              layout="total, prev, pager, next"
              :total="total"
              :page-size="size"
              v-model:current-page="page"
              @current-change="load"
            />
          </div>
        </template>
    </template>

    <!-- ==================== 资讯收藏 ==================== -->
    <template v-else-if="tab === 'news'">
      <div v-if="newsLoading" class="empty-tip">加载中…</div>
      <el-empty v-else-if="!newsList.length" description="暂无资讯收藏，去「金融资讯」点击「收藏」" />
      <template v-else>
        <div class="news-fav-list">
          <article v-for="n in newsList" :key="n.id" class="panel news-fav-card">
            <div class="news-fav-meta">
              <el-tag size="small" :type="n.region === 'overseas' ? 'warning' : 'success'">
                {{ n.region_label || (n.region === 'overseas' ? '海外' : '国内') }}
              </el-tag>
              <el-tag size="small" :type="n.category === 'policy' ? 'danger' : 'primary'">
                {{ n.category_label || (n.category === 'policy' ? '制度 / 监管' : '市场资讯') }}
              </el-tag>
              <span class="news-fav-source">{{ n.publisher || n.source_name }}</span>
              <span class="news-fav-dot">·</span>
              <span>{{ n.published_at }}</span>
              <el-tag v-if="n.is_official" size="small" type="warning" effect="plain">官方来源</el-tag>
            </div>
            <a class="news-fav-title" :href="n.url" target="_blank" rel="noopener noreferrer">
              {{ n.title }} ↗
            </a>
            <p v-if="n.summary" class="news-fav-summary">{{ n.summary }}</p>
            <div class="news-fav-foot">
              <span>来自 {{ n.source_name }}</span>
              <span v-if="n.favorited_at" class="news-fav-saved">收藏于 {{ n.favorited_at }}</span>
              <a class="news-fav-origin" :href="n.url" target="_blank" rel="noopener noreferrer">查看原文</a>
              <el-button size="small" type="danger" plain :icon="Delete" @click="removeNewsFavorite(n)">
                取消收藏
              </el-button>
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

    <!-- ==================== 学习清单 ==================== -->
    <template v-else-if="tab === 'study'">
      <div class="panel study-add">
        <el-input v-model="studyForm.title" placeholder="要学习的内容，如：流动性覆盖率监管要求" style="flex: 2" @keyup.enter="addStudy" />
        <el-input v-model="studyForm.note" placeholder="备注（可选）" style="flex: 1.4" @keyup.enter="addStudy" />
        <el-button type="primary" :icon="Plus" @click="addStudy">添加</el-button>
      </div>

      <div class="study-meta">
        <el-progress
          :percentage="studyList.length ? Math.round((studyDone / studyList.length) * 100) : 0"
          :stroke-width="8"
          style="max-width: 320px"
        />
        <span class="doc-no">已完成 {{ studyDone }}/{{ studyList.length }}</span>
        <el-button v-if="studyDone" link type="danger" size="small" @click="clearDone">清除已完成</el-button>
      </div>

      <el-empty v-if="!studyList.length" description="暂无学习项，添加一条开始吧" />
      <div v-else class="study-list">
        <div v-for="s in studyList" :key="s.id" class="panel study-item" :class="{ done: s.done }">
          <el-checkbox :model-value="s.done" @change="toggleStudy(s)" />
          <div class="study-body">
            <div class="study-title">{{ s.title }}</div>
            <div v-if="s.note" class="study-note">{{ s.note }}</div>
            <div class="study-time">{{ s.createdAt }}</div>
          </div>
          <el-tag v-if="s.done" size="small" type="success" :icon="Check">已完成</el-tag>
          <el-button link type="danger" size="small" :icon="Delete" @click="removeStudy(s)" />
        </div>
      </div>
    </template>

    <!-- ==================== 推荐阅读 ==================== -->
    <template v-else>
      <div v-if="recLoading" class="empty-tip">加载中…</div>
      <template v-else>
        <h3 class="panel-title" style="margin-bottom: 10px">精选知识点</h3>
        <el-empty v-if="!recKps.length" description="暂无推荐知识点" :image-size="60" />
        <div v-else class="rec-grid">
          <div v-for="kp in recKps" :key="kp.id" class="panel rec-card" @click="openKp(kp.id)">
            <div class="rec-title">{{ kp.title }}</div>
            <div class="rec-desc">{{ (kp.content || '').slice(0, 80) }}…</div>
            <div class="rec-meta">
              <el-tag size="small" type="success">{{ kp.category || '知识点' }}</el-tag>
              <span v-if="kp.doc_no" class="doc-no">{{ kp.doc_no }}</span>
            </div>
          </div>
        </div>

        <h3 class="panel-title" style="margin: 18px 0 10px">最新制度文档</h3>
        <el-empty v-if="!recDocs.length" description="暂无文档" :image-size="60" />
        <div v-else class="rec-grid">
          <div v-for="d in recDocs" :key="d.id" class="panel rec-card" @click="openDoc(d.id)">
            <div class="rec-title">{{ d.title }}</div>
            <div class="rec-meta">
              <el-tag size="small">{{ d.category || '文档' }}</el-tag>
              <span class="doc-no">{{ d.created_at || '' }}</span>
            </div>
          </div>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
/* 左右两栏：左侧收藏列表固定宽度，右侧问答记录占满剩余空间 */
.fav-layout { display:grid; grid-template-columns:minmax(240px, 320px) minmax(0, 1fr); gap:16px; width:100%; align-items:start; }
.fav-list { display:flex; flex-direction:column; gap:10px; min-width:0; }
.fav-card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:14px; cursor:pointer; transition:border-color .15s, box-shadow .15s; }
.fav-card:hover { border-color:var(--primary); }
.fav-card.active { border-color:var(--primary); box-shadow:0 0 0 2px var(--primary-soft); }
.fav-head { display:flex; align-items:center; gap:8px; }
.fav-q-tag { flex-shrink:0; }
.fav-q { font-weight:500; flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.fav-time { font-size:11px; color:var(--text-3); flex-shrink:0; }
.fav-answer {
  margin-top:8px; font-size:12.5px; line-height:1.65; color:var(--text-2);
  display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; overflow:hidden;
}
.fav-note { font-size:12px; color:var(--text-2); margin-top:6px; }
.fav-foot { margin-top:8px; }
.pagination { display:flex; justify-content:flex-end; margin-top:14px; }

/* 右侧问答记录 */
.fav-detail { min-width:0; position:sticky; top:8px; max-height:calc(100vh - 120px); overflow-y:auto; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:18px 20px; }
.detail-back { display: none; }

@media (max-width: 1100px) {
  .fav-layout { grid-template-columns: 1fr; }
  .fav-layout:not(.has-selection) .fav-detail { display: none; }
  .fav-layout.has-selection .fav-list { display: none; }
  .fav-detail { position: static; max-height: none; }
  .detail-back { display: inline-flex; margin-bottom: 8px; margin-left: -8px; }
}
.detail-q { font-size:13.5px; font-weight:600; color:var(--text-1); line-height:1.6; }
.detail-a { margin-top:10px; font-size:13px; line-height:1.75; color:var(--text-2); white-space:pre-wrap; word-break:break-word; }
.detail-a strong { font-weight:600; color:var(--text-1); }
.detail-cite-mark { color:var(--primary); font-size:10px; margin:0 1px; vertical-align:super; line-height:0; }
.detail-meta { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-top:10px; font-size:11.5px; color:var(--text-3); }
.detail-muted { font-size:11px; color:var(--text-3); }
.detail-error { margin-top:8px; font-size:12px; color:#e6a23c; }
.detail-cites { margin-top:12px; border-top:1px dashed var(--border); padding-top:10px; }
.detail-cites-head { font-size:12px; color:var(--text-3); margin-bottom:8px; }
.detail-cite { border:1px solid var(--border); border-radius:var(--radius-sm); background:var(--surface-2); padding:8px 10px; margin-bottom:8px; }
.detail-cite-top { display:flex; align-items:center; gap:6px; flex-wrap:wrap; margin-bottom:4px; }
.detail-cite-doc { font-size:12.5px; font-weight:600; color:var(--text-1); }
.detail-cite-text { font-size:12px; line-height:1.6; color:var(--text-2); }
.detail-cite-page { margin-top:4px; font-size:11px; color:var(--text-3); }

.study-add {
  display: flex;
  gap: 10px;
  align-items: center;
  max-width: 900px;
}

.study-meta {
  display: flex;
  align-items: center;
  gap: 14px;
  margin: 12px 0;
}

.study-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 900px;
}

.study-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
}

.study-item.done .study-title {
  text-decoration: line-through;
  color: var(--text-3);
}

.study-body {
  flex: 1;
  min-width: 0;
}

.study-title {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text-1);
}

.study-note {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-2);
}

.study-time {
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-3);
}

.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.rec-card {
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.rec-card:hover {
  border-color: var(--primary);
  box-shadow: 0 2px 10px rgba(79, 124, 255, 0.12);
}

.rec-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.rec-desc {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 1.6;
}

.rec-meta {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 资讯收藏：与问答收藏的两栏详情式布局区分，按资讯卡片纵向排列 */
.news-fav-list { display: flex; flex-direction: column; gap: 10px; }
.news-fav-card { padding: 15px 18px; }
.news-fav-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--text-3); font-size: 12px; }
.news-fav-source { color: var(--text-2); font-weight: 500; }
.news-fav-dot { color: var(--text-3); }
.news-fav-title { display: inline-block; margin-top: 8px; color: var(--text-1); font-size: 16px; line-height: 1.55; font-weight: 600; text-decoration: none; }
.news-fav-title:hover { color: var(--primary); text-decoration: underline; }
.news-fav-summary { margin: 6px 0 0; color: var(--text-2); font-size: 13px; line-height: 1.7; }
.news-fav-foot { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 10px; color: var(--text-3); font-size: 12px; }
.news-fav-saved { color: var(--text-3); }
.news-fav-origin { margin-left: auto; color: var(--primary); text-decoration: none; }
.news-fav-origin:hover { text-decoration: underline; }
</style>
