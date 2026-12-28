<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Refresh } from '@element-plus/icons-vue'
import { statsApi } from '../api'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()
// 数据概览的全站版仅 admin 可见；editor 与 viewer 一样展示个人学习动态。
const canManage = computed(() => auth.isAdmin)
const loading = ref(true)
const error = ref('')
const data = ref<any>(null)

const CATEGORY_LABEL: Record<string, string> = { banking: '银行监管', securities: '证券行业', insurance: '保险制度' }
const STATUS_MAP: Record<string, { label: string; type: 'info' | 'primary' | 'success' | 'danger' }> = {
  pending: { label: '待解析', type: 'info' },
  parsing: { label: '解析中', type: 'primary' },
  embedding: { label: '向量化中', type: 'primary' },
  ready: { label: '就绪', type: 'success' },
  error: { label: '失败', type: 'danger' },
  archived: { label: '已归档', type: 'info' },
}

interface DailyPoint {
  date: string
  questions: number
  favorites: number
}

type TrendSeries = 'questions' | 'favorites'

const trend = computed<DailyPoint[]>(() => {
  const raw = data.value?.daily_trend
  if (!Array.isArray(raw)) return []
  return raw.map((p: any) => ({
    date: String(p.date || ''),
    questions: Math.max(0, Number(p.questions) || 0),
    favorites: Math.max(0, Number(p.favorites) || 0),
  }))
})

// 图表使用固定宽高比的 SVG 坐标系，随容器宽度自适应缩放。
const CHART = { width: 1000, height: 270, left: 46, right: 18, top: 16, bottom: 38 }
const plotWidth = CHART.width - CHART.left - CHART.right
const plotHeight = CHART.height - CHART.top - CHART.bottom
const plotBottom = CHART.top + plotHeight

function niceStep(raw: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const normalized = raw / magnitude
  const nice = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10
  return nice * magnitude
}

/** 纵轴：小计数逐整数展示，大计数取整齐刻度，保证两条折线共用一个直观的刻度。 */
const trendScale = computed(() => {
  let max = 0
  for (const p of trend.value) max = Math.max(max, p.questions, p.favorites)
  if (max <= 4) {
    const maxValue = Math.max(1, max)
    return {
      maxValue,
      ticks: Array.from({ length: maxValue + 1 }, (_, i) => i),
    }
  }
  const step = niceStep(max / 4)
  const maxValue = Math.ceil(max / step) * step
  const ticks: number[] = []
  for (let v = 0; v <= maxValue + 1e-9; v += step) ticks.push(Number(v.toFixed(10)))
  return { maxValue, ticks }
})

function xAt(i: number): number {
  const n = trend.value.length
  if (n <= 1) return CHART.left + plotWidth / 2
  return CHART.left + (i / (n - 1)) * plotWidth
}

function yAt(v: number): number {
  return CHART.top + plotHeight - (v / trendScale.value.maxValue) * plotHeight
}

function pointsFor(key: TrendSeries): { x: number; y: number }[] {
  return trend.value.map((p, i) => ({ x: xAt(i), y: yAt(p[key]) }))
}

/** 单调三次曲线：接近示例的平滑走势，同时避免折线在 0 附近上下过冲。 */
function smoothPath(points: { x: number; y: number }[]): string {
  const n = points.length
  if (!n) return ''
  if (n === 1) return `M${points[0].x},${points[0].y}`
  const dx: number[] = []
  const slope: number[] = []
  for (let i = 0; i < n - 1; i++) {
    dx[i] = points[i + 1].x - points[i].x
    slope[i] = (points[i + 1].y - points[i].y) / dx[i]
  }
  const tangent: number[] = new Array(n).fill(0)
  tangent[0] = slope[0]
  tangent[n - 1] = slope[n - 2]
  for (let i = 1; i < n - 1; i++) {
    if (slope[i - 1] * slope[i] <= 0) {
      tangent[i] = 0
    } else {
      const w1 = 2 * dx[i] + dx[i - 1]
      const w2 = dx[i] + 2 * dx[i - 1]
      tangent[i] = (w1 + w2) / (w1 / slope[i - 1] + w2 / slope[i])
    }
  }
  if (slope[0] === 0) tangent[0] = 0
  if (slope[n - 2] === 0) tangent[n - 1] = 0
  let d = `M${points[0].x.toFixed(2)},${points[0].y.toFixed(2)}`
  for (let i = 0; i < n - 1; i++) {
    const third = dx[i] / 3
    const c1x = points[i].x + third
    const c1y = points[i].y + tangent[i] * third
    const c2x = points[i + 1].x - third
    const c2y = points[i + 1].y - tangent[i + 1] * third
    d += ` C${c1x.toFixed(2)},${c1y.toFixed(2)} ${c2x.toFixed(2)},${c2y.toFixed(2)} ${points[i + 1].x.toFixed(2)},${points[i + 1].y.toFixed(2)}`
  }
  return d
}

function areaPathOf(points: { x: number; y: number }[]): string {
  if (!points.length) return ''
  return `${smoothPath(points)} L${points[points.length - 1].x.toFixed(2)},${plotBottom} L${points[0].x.toFixed(2)},${plotBottom} Z`
}

const chartPaths = computed(() => {
  const qaPoints = pointsFor('questions')
  const favPoints = pointsFor('favorites')
  return {
    qaLine: smoothPath(qaPoints),
    favLine: smoothPath(favPoints),
    qaArea: areaPathOf(qaPoints),
    favArea: areaPathOf(favPoints),
  }
})

const xLabelIdx = computed(() => {
  const n = trend.value.length
  if (n <= 7) return trend.value.map((_, i) => i)
  const out: number[] = []
  for (let i = 0; i < 6; i++) {
    const idx = Math.round((i * (n - 1)) / 5)
    if (!out.includes(idx)) out.push(idx)
  }
  return out
})

const trendTotals = computed(() => {
  const totals = { questions: 0, favorites: 0 }
  for (const p of trend.value) {
    totals.questions += p.questions
    totals.favorites += p.favorites
  }
  return totals
})

const hoverIdx = ref<number | null>(null)
const hoverPoint = computed<DailyPoint | null>(() =>
  hoverIdx.value == null ? null : trend.value[hoverIdx.value] || null,
)
const hoverX = computed(() => (hoverIdx.value == null ? 0 : xAt(hoverIdx.value)))
const tooltipPosition = computed(() => {
  const p = hoverPoint.value
  if (!p) return { x: 0, y: 0 }
  const tipWidth = 178
  const tipHeight = 80
  const x = Math.min(Math.max(hoverX.value + 12, CHART.left), CHART.width - CHART.right - tipWidth)
  const topY = Math.min(yAt(p.questions), yAt(p.favorites))
  const y = Math.max(CHART.top, Math.min(topY - tipHeight - 8, plotBottom - tipHeight))
  return { x, y }
})

function onTrendMove(e: MouseEvent): void {
  const rect = (e.currentTarget as SVGRectElement).getBoundingClientRect()
  const n = trend.value.length
  if (!n || !rect.width) return
  const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width))
  hoverIdx.value = Math.round(ratio * (n - 1))
}

function dateLabel(iso: string): string {
  return iso.slice(5)
}

const maxCategory = computed(() => {
  const rows: any[] = data.value?.category_distribution || []
  return Math.max(1, ...rows.map((r: any) => Math.max(Number(r.docs) || 0, Number(r.kps) || 0)))
})

function pct(v: any): string {
  return v == null ? '—' : `${(Number(v) * 100).toFixed(1)}%`
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  hoverIdx.value = null
  try {
    data.value = await statsApi.overview()
  } catch (e: any) {
    error.value = e.message || '统计加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>数据概览</h1>
        <p>{{ canManage ? '知识库、文档、知识点与问答运行指标' : '我最近的学习动态' }}</p>
      </div>
      <el-button :icon="Refresh" plain @click="load">刷新</el-button>
    </div>

    <div v-if="loading" class="empty-state">加载中…</div>
    <div v-else-if="error" class="empty-state error-text">{{ error }}</div>

    <template v-else-if="data">
      <div class="metric-grid">
        <div v-if="canManage" class="metric-card"><div class="metric-num">{{ data.kb_count }}</div><div class="metric-label">知识库</div></div>
        <div v-if="canManage" class="metric-card"><div class="metric-num">{{ data.document_count }}</div><div class="metric-label">文档</div></div>
        <div v-if="canManage" class="metric-card"><div class="metric-num">{{ data.chunk_count }}</div><div class="metric-label">切片</div></div>
        <div v-if="canManage" class="metric-card highlight"><div class="metric-num">{{ data.knowledge_point_count }}</div><div class="metric-label">知识点总数</div></div>
        <template v-if="canManage">
          <div class="metric-card"><div class="metric-num">{{ data.published_kp_count }}</div><div class="metric-label">已发布知识点</div></div>
          <div class="metric-card"><div class="metric-num">{{ data.verified_kp_count }}</div><div class="metric-label">已校验通过</div></div>
          <div class="metric-card"><div class="metric-num">{{ pct(data.verify_pass_rate) }}</div><div class="metric-label">校验通过率</div></div>
          <div class="metric-card"><div class="metric-num">{{ data.qa_total }}</div><div class="metric-label">问答总数（今日 {{ data.qa_today }}）</div></div>
          <div class="metric-card"><div class="metric-num">{{ data.avg_latency_ms == null ? '—' : `${data.avg_latency_ms}ms` }}</div><div class="metric-label">平均时延</div></div>
          <div class="metric-card"><div class="metric-num">{{ data.avg_confidence == null ? '—' : data.avg_confidence.toFixed(2) }}</div><div class="metric-label">平均可信度</div></div>
        </template>
        <template v-else>
          <div class="metric-card clickable" title="查看问答历史" @click="router.push({ name: 'history' })">
            <div class="metric-num">{{ data.my_question_count }}</div>
            <div class="metric-label">我的提问（今日 {{ data.my_question_today }} · {{ data.my_session_count ?? 0 }} 会话）</div>
          </div>
          <div class="metric-card clickable highlight" title="查看我的收藏" @click="router.push({ name: 'favorites' })">
            <div class="metric-num">{{ data.my_favorite_count }}</div>
            <div class="metric-label">
              我的收藏（问答 {{ data.my_favorite_qa_count ?? 0 }} · 条文 {{ data.my_favorite_article_count ?? 0 }} · 资讯 {{ data.my_favorite_news_count ?? 0 }}）
            </div>
          </div>
          <div class="metric-card clickable" title="查看反馈处理进度" @click="router.push({ name: 'my-feedback' })">
            <div class="metric-num">{{ data.my_feedback_handled ?? 0 }}</div>
            <div class="metric-label">已回复反馈（待处理 {{ data.my_feedback_open ?? 0 }}）</div>
          </div>
          <div class="metric-card clickable" title="前往检索条文" @click="router.push({ name: 'search' })">
            <div class="metric-num">{{ data.document_count ?? 0 }}</div>
            <div class="metric-label">可查制度文档（{{ data.knowledge_point_count ?? 0 }} 知识点）</div>
          </div>
        </template>
      </div>

      <!-- 每日问答 / 收藏趋势：仅 admin 看全站，viewer/editor 看自己的互动 -->
      <div class="panel trend-panel">
        <div class="trend-head">
          <div>
            <h3 class="panel-title trend-title">每日问答与收藏趋势</h3>
            <p class="trend-sub">
              {{ canManage ? '全站近 30 天每日问答与收藏数量' : '近 30 天我的每日提问与收藏数量' }}
            </p>
          </div>
          <div class="trend-legend">
            <span class="trend-legend-item">
              <i class="trend-legend-dot qa"></i>问答数量
              <b>{{ trendTotals.questions }}</b>
            </span>
            <span class="trend-legend-item">
              <i class="trend-legend-dot fav"></i>收藏数量
              <b>{{ trendTotals.favorites }}</b>
            </span>
          </div>
        </div>

        <div v-if="trend.length" class="trend-chart" @mouseleave="hoverIdx = null">
          <svg
            class="trend-svg"
            :viewBox="`0 0 ${CHART.width} ${CHART.height}`"
            role="img"
            aria-label="近30天每日问答数量与收藏数量趋势图"
          >
            <defs>
              <linearGradient id="trendQaFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#d8ae62" stop-opacity="0.28" />
                <stop offset="100%" stop-color="#d8ae62" stop-opacity="0.02" />
              </linearGradient>
              <linearGradient id="trendFavFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#83bfa0" stop-opacity="0.24" />
                <stop offset="100%" stop-color="#83bfa0" stop-opacity="0.02" />
              </linearGradient>
            </defs>

            <!-- 纵轴刻度与横向网格 -->
            <g>
              <template v-for="(tick, ti) in trendScale.ticks" :key="ti">
                <line
                  :x1="CHART.left"
                  :x2="CHART.width - CHART.right"
                  :y1="yAt(tick)"
                  :y2="yAt(tick)"
                  stroke="#31403a"
                  :stroke-dasharray="tick === 0 ? undefined : '3 5'"
                />
                <text
                  :x="CHART.left - 10"
                  :y="yAt(tick) + 4"
                  text-anchor="end"
                  class="trend-axis-label"
                >{{ tick }}</text>
              </template>
            </g>

            <!-- 横轴只显示部分日期，避免 30 个标签挤在一起 -->
            <g>
              <text
                v-for="i in xLabelIdx"
                :key="i"
                :x="xAt(i)"
                :y="CHART.height - 12"
                text-anchor="middle"
                class="trend-axis-label"
              >{{ dateLabel(trend[i].date) }}</text>
            </g>

            <!-- 面积与平滑折线（问答为蓝色实心线，收藏为橙色线） -->
            <path :d="chartPaths.qaArea" fill="url(#trendQaFill)" />
            <path :d="chartPaths.favArea" fill="url(#trendFavFill)" />
            <path
              :d="chartPaths.favLine"
              fill="none"
              stroke="#83bfa0"
              stroke-width="2.4"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
            <path
              :d="chartPaths.qaLine"
              fill="none"
              stroke="#d8ae62"
              stroke-width="2.6"
              stroke-linecap="round"
              stroke-linejoin="round"
            />

            <!-- 透明悬停层：按鼠标位置取最近一天的数值 -->
            <rect
              :x="CHART.left"
              :y="CHART.top"
              :width="plotWidth"
              :height="plotHeight"
              fill="transparent"
              pointer-events="all"
              @mousemove="onTrendMove"
            />

            <!-- 悬停提示：日期、问答数、收藏数 -->
            <g v-if="hoverPoint" pointer-events="none">
              <line
                :x1="hoverX"
                :x2="hoverX"
                :y1="CHART.top"
                :y2="plotBottom"
                stroke="#5a7566"
                stroke-width="1"
                stroke-dasharray="4 4"
              />
              <circle
                :cx="hoverX"
                :cy="yAt(hoverPoint.favorites)"
                r="6.5"
                fill="#111816"
                stroke="#83bfa0"
                stroke-width="2.2"
              />
              <circle
                :cx="hoverX"
                :cy="yAt(hoverPoint.questions)"
                r="4.5"
                fill="#d8ae62"
                stroke="#111816"
                stroke-width="1.8"
              />
              <g :transform="`translate(${tooltipPosition.x}, ${tooltipPosition.y})`">
                <rect width="178" height="80" rx="6" fill="#22302b" stroke="#42564e" class="trend-tip-box" />
                <text x="14" y="22" class="trend-tip-date">{{ hoverPoint.date }}</text>
                <circle cx="17" cy="42" r="4" fill="#d8ae62" />
                <text x="28" y="46" class="trend-tip-text">问答数量</text>
                <text x="164" y="46" text-anchor="end" class="trend-tip-value">{{ hoverPoint.questions }} 次</text>
                <circle cx="17" cy="63" r="4" fill="#83bfa0" />
                <text x="28" y="67" class="trend-tip-text">收藏数量</text>
                <text x="164" y="67" text-anchor="end" class="trend-tip-value">{{ hoverPoint.favorites }} 次</text>
              </g>
            </g>
          </svg>
        </div>
        <div v-else class="trend-empty">暂无趋势数据</div>
      </div>

      <div v-if="canManage" class="split-layout">
        <div class="panel">
          <h3 class="panel-title">分类分布</h3>
          <el-empty v-if="!data.category_distribution?.length" description="暂无数据" :image-size="60" />
          <div v-for="c in data.category_distribution" :key="c.category" class="category-row">
            <div class="category-head">
              <span class="bar-label">{{ CATEGORY_LABEL[c.category] || c.category }}</span>
              <span class="doc-no">文档 {{ c.docs }} · 知识点 {{ c.kps }}</span>
            </div>
            <div class="bar-row">
              <span class="bar-label" style="width: 46px">文档</span>
              <span class="bar-track"><span class="bar-fill" :style="{ width: `${(c.docs / maxCategory) * 100}%` }"></span></span>
              <span>{{ c.docs }}</span>
            </div>
            <div class="bar-row">
              <span class="bar-label" style="width: 46px">知识点</span>
              <span class="bar-track">
                <span class="bar-fill alt" :style="{ width: `${(c.kps / maxCategory) * 100}%` }"></span>
              </span>
              <span>{{ c.kps }}</span>
            </div>
          </div>
        </div>

        <div class="panel">
          <h3 class="panel-title">最近入库</h3>
          <el-empty v-if="!data.recent_documents?.length" description="暂无文档" :image-size="60" />
          <div v-for="d in data.recent_documents" :key="d.id" class="recent-item">
            <div class="recent-main">
              <div class="recent-title">{{ d.title }}</div>
              <div class="recent-meta">
                <el-tag size="small" :type="STATUS_MAP[d.status]?.type || 'info'">{{ STATUS_MAP[d.status]?.label || d.status }}</el-tag>
                <span>{{ d.created_at || '—' }}</span>
              </div>
            </div>
            <el-button size="small" plain @click="router.push({ name: 'document-detail', params: { id: d.id } })">详情</el-button>
          </div>
        </div>
      </div>

      <!-- 非管理员：个人学习动态双栏（最近问答 + 最近收藏与制度领域入口） -->
      <div v-else class="split-layout">
        <div class="panel">
          <div class="panel-head-row">
            <h3 class="panel-title" style="margin: 0">我的最近问答</h3>
            <el-button link type="primary" size="small" @click="router.push({ name: 'history' })">全部历史 →</el-button>
          </div>
          <el-empty v-if="!data.recent_sessions?.length" description="还没有问答记录，去提一个问题吧" :image-size="60">
            <el-button type="primary" size="small" @click="router.push({ name: 'chat' })">发起提问</el-button>
          </el-empty>
          <div v-for="s in data.recent_sessions" :key="s.session_no" class="recent-item">
            <div class="recent-main">
              <div class="recent-title">{{ s.title || '未命名会话' }}</div>
              <div class="recent-meta">
                <span>{{ s.last_active_at || '—' }}</span>
                <span>{{ s.message_count }} 条消息</span>
              </div>
            </div>
            <el-button
              size="small"
              plain
              @click="router.push({ name: 'chat-session', params: { sessionNo: s.session_no } })"
            >续聊</el-button>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head-row">
            <h3 class="panel-title" style="margin: 0">最近收藏与制度检索</h3>
            <el-button link type="primary" size="small" @click="router.push({ name: 'favorites' })">我的收藏 →</el-button>
          </div>
          <el-empty v-if="!data.recent_favorites?.length" description="还没有收藏内容，可收藏高价值问答、条文或资讯" :image-size="56" />
          <div v-for="(fav, idx) in data.recent_favorites" :key="idx" class="recent-item clickable" @click="router.push({ name: 'favorites' })">
            <div class="recent-main">
              <div class="recent-title">
                <el-tag size="small" :type="fav.kind === 'qa' ? 'primary' : fav.kind === 'article' ? 'success' : 'warning'" style="margin-right: 6px">
                  {{ fav.kind === 'qa' ? '问答' : fav.kind === 'article' ? '条文' : '资讯' }}
                </el-tag>
                {{ fav.title }}
              </div>
              <div class="recent-meta">
                <span>{{ fav.created_at || '—' }}</span>
              </div>
            </div>
          </div>

          <div v-if="data.category_distribution?.length" class="user-cat-box">
            <div class="user-cat-label">按监管条线检索条文</div>
            <div class="user-cat-pills">
              <button
                v-for="c in data.category_distribution"
                :key="c.category"
                type="button"
                class="user-cat-pill"
                @click="router.push({ name: 'search', query: { category: c.category } })"
              >
                <span>{{ CATEGORY_LABEL[c.category] || c.category }}</span>
                <b>{{ c.kps }}</b>
              </button>
            </div>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.category-row {
  margin-bottom: 14px;
}

.clickable {
  cursor: pointer;
  transition: border-color .15s, box-shadow .15s;
}

.clickable:hover {
  border-color: var(--primary);
}

.metric-card.clickable:hover {
  box-shadow: 0 2px 10px rgba(0, 0, 0, .06);
}

.category-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}

.bar-fill.alt {
  background: linear-gradient(90deg, #7c5cff, #b39dff);
}

.recent-item {
  display: flex;
  align-items: center;
  gap: 10px;
  border-bottom: 1px dashed var(--border);
  padding: 10px 0;
}

.recent-item:last-child {
  border-bottom: none;
}

.recent-main {
  flex: 1;
  min-width: 0;
}

.recent-title {
  font-size: 13px;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.recent-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--text-3);
}

/* ---------------- 每日问答与收藏趋势图 ---------------- */
.trend-panel {
  margin-bottom: 16px;
}

.trend-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 20px;
  flex-wrap: wrap;
}

.trend-title {
  margin: 0;
  justify-content: flex-start;
}

.trend-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-3);
}

.trend-legend {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  padding-top: 1px;
  font-size: 12px;
  color: var(--text-2);
}

.trend-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.trend-legend-item b {
  margin-left: 2px;
  font-size: 14px;
  color: var(--text-1);
}

.trend-legend-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  display: inline-block;
}

.trend-legend-dot.qa {
  background: #d8ae62;
}

.trend-legend-dot.fav {
  background: #83bfa0;
}

.trend-chart {
  margin-top: 8px;
}

.trend-svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
  user-select: none;
}

.trend-axis-label {
  font-size: 12px;
  fill: #7a8a80;
}

.trend-tip-box {
  filter: drop-shadow(0 8px 16px rgba(0, 0, 0, 0.45));
}

.trend-tip-date {
  font-size: 12px;
  font-weight: 600;
  fill: #eef1ea;
}

.trend-tip-text {
  font-size: 12px;
  fill: #a3b0a8;
}

.trend-tip-value {
  font-size: 12px;
  font-weight: 600;
  fill: #d8ae62;
}

.trend-empty {
  padding: 34px 0 26px;
  text-align: center;
  font-size: 12.5px;
  color: var(--text-3);
}

.panel-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.user-cat-box {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--border);
}

.user-cat-label {
  font-size: 12px;
  color: var(--text-3);
  margin-bottom: 8px;
}

.user-cat-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.user-cat-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s;
}

.user-cat-pill:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.user-cat-pill b {
  color: var(--primary);
}
</style>
