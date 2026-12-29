<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowLeft,
  ArrowRight,
  Compass,
  InfoFilled,
  Search,
  Top,
  TopRight,
  WarningFilled,
} from '@element-plus/icons-vue'
import ManualDiagram from '../components/manual/ManualDiagram.vue'
import { MANUAL_DOCS, MANUAL_GROUPS, type ManualAudience, type ManualDoc } from '../data/manualDocs'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const keyword = ref('')
// 普通查看者默认只看全员文档，可手动开启查看全角色手册；编辑/管理员默认看全量
const showAllRoles = ref(auth.canManage)
const contentEl = ref<HTMLElement | null>(null)
const activeAnchor = ref('sec-overview')

function canUserAccessAudience(audience: ManualAudience): boolean {
  if (audience === 'all') return true
  if (audience === 'editor') return auth.canManage
  return auth.isAdmin
}

const visibleDocs = computed<ManualDoc[]>(() => {
  const q = keyword.value.trim().toLowerCase()
  return MANUAL_DOCS.filter((doc) => {
    if (!showAllRoles.value && !canUserAccessAudience(doc.audience)) return false
    if (!q) return true
    const haystack = [
      doc.title,
      doc.shortTitle,
      doc.subtitle,
      doc.whatIsIt,
      ...doc.keywords,
      ...doc.scenarios,
      ...(doc.steps || []).flatMap((s) => [s.title, s.action, s.result]),
      ...(doc.actions || []).flatMap((a) => [a.control, a.location, a.outcome, a.note || '']),
      ...(doc.faqs || []).flatMap((f) => [f.q, f.a, f.tag]),
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(q)
  })
})

const groupedNav = computed(() =>
  MANUAL_GROUPS.map((g) => ({
    ...g,
    docs: visibleDocs.value.filter((d) => d.group === g.key),
  })).filter((g) => g.docs.length > 0),
)

const currentDoc = computed<ManualDoc>(() => {
  const sec = String(route.params.section || '').trim()
  if (sec) {
    const exact = MANUAL_DOCS.find((d) => d.id === sec)
    if (exact) return exact
  }
  return visibleDocs.value[0] || MANUAL_DOCS[0]
})

const currentGroupMeta = computed(
  () => MANUAL_GROUPS.find((g) => g.key === currentDoc.value.group) || MANUAL_GROUPS[0],
)

// 上一篇 / 下一篇（在当前可见列表中翻页）
const navSequence = computed(() => (visibleDocs.value.length ? visibleDocs.value : MANUAL_DOCS))
const currentIndex = computed(() => navSequence.value.findIndex((d) => d.id === currentDoc.value.id))
const prevDoc = computed(() => (currentIndex.value > 0 ? navSequence.value[currentIndex.value - 1] : null))
const nextDoc = computed(() =>
  currentIndex.value >= 0 && currentIndex.value < navSequence.value.length - 1
    ? navSequence.value[currentIndex.value + 1]
    : null,
)

interface TocItem {
  id: string
  label: string
}

const tocItems = computed<TocItem[]>(() => {
  const d = currentDoc.value
  const list: TocItem[] = [{ id: 'sec-overview', label: '模块概述与场景' }]
  if (d.visuals?.length) list.push({ id: 'sec-visuals', label: '界面与原理图解' })
  if (d.steps?.length) list.push({ id: 'sec-steps', label: '操作步骤与结果' })
  if (d.actions?.length) list.push({ id: 'sec-actions', label: '操作速查表' })
  if (d.faqs?.length) list.push({ id: 'sec-faq', label: '高频问题 FAQ' })
  if (d.callouts?.length) list.push({ id: 'sec-tips', label: '实用提示与注意' })
  return list
})

const canJumpTarget = computed(() => {
  const d = currentDoc.value
  if (!d.targetRoute) return false
  return canUserAccessAudience(d.audience)
})

function audienceBadge(audience: ManualAudience): { label: string; cls: string } {
  if (audience === 'admin') return { label: '仅管理员', cls: 'is-admin' }
  if (audience === 'editor') return { label: '编辑 / 管理员', cls: 'is-editor' }
  return { label: '全员可用', cls: 'is-all' }
}

function selectDoc(id: string) {
  if (route.params.section === id) {
    scrollToTop()
    return
  }
  router.push({ name: 'manual-section', params: { section: id } })
}

function goTargetModule() {
  if (!currentDoc.value.targetRoute || !canJumpTarget.value) return
  router.push({ name: currentDoc.value.targetRoute })
}

function scrollToAnchor(id: string) {
  activeAnchor.value = id
  const container = contentEl.value
  const target = document.getElementById(id)
  if (!container || !target) return
  const top = target.offsetTop - 20
  container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
}

function scrollToTop() {
  contentEl.value?.scrollTo({ top: 0, behavior: 'smooth' })
  activeAnchor.value = tocItems.value[0]?.id || 'sec-overview'
}

function onContentScroll() {
  const container = contentEl.value
  if (!container) return
  const scrollTop = container.scrollTop + 90
  let current = tocItems.value[0]?.id || 'sec-overview'
  for (const item of tocItems.value) {
    const el = document.getElementById(item.id)
    if (el && el.offsetTop <= scrollTop) {
      current = item.id
    }
  }
  activeAnchor.value = current
}

// 切换章节时自动回到正文顶部；若 URL 指向管理文档，自动开启全角色视图以免目录缺项
watch(
  () => route.params.section,
  async () => {
    const sec = String(route.params.section || '')
    const hit = MANUAL_DOCS.find((d) => d.id === sec)
    if (hit && !canUserAccessAudience(hit.audience)) {
      showAllRoles.value = true
    }
    await nextTick()
    if (contentEl.value) contentEl.value.scrollTop = 0
    activeAnchor.value = tocItems.value[0]?.id || 'sec-overview'
  },
)

onMounted(() => {
  const sec = String(route.params.section || '')
  const hit = MANUAL_DOCS.find((d) => d.id === sec)
  if (hit && !canUserAccessAudience(hit.audience)) {
    showAllRoles.value = true
  }
})
</script>

<template>
  <div class="manual-layout">
    <!-- ==================== 左栏：手册目录树 + 站内搜索 ==================== -->
    <aside class="manual-sidebar">
      <div class="ms-header">
        <div class="ms-title-row">
          <div class="ms-title">
            <el-icon><Compass /></el-icon>
            <span>用户手册</span>
          </div>
          <span class="ms-ver">图文指南</span>
        </div>
        <div class="ms-search">
          <el-input
            v-model="keyword"
            size="small"
            clearable
            placeholder="搜模块、按钮或关键词（如 角标 / PDF）"
            :prefix-icon="Search"
          />
        </div>
        <label v-if="!auth.canManage" class="ms-role-toggle">
          <input v-model="showAllRoles" type="checkbox" />
          <span>同时查看编辑 / 管理员章节</span>
        </label>
      </div>

      <div class="ms-tree">
        <template v-if="groupedNav.length">
          <div v-for="group in groupedNav" :key="group.key" class="ms-group">
            <div class="ms-group-title">{{ group.label }}</div>
            <button
              v-for="doc in group.docs"
              :key="doc.id"
              type="button"
              class="ms-item"
              :class="{ active: currentDoc.id === doc.id }"
              @click="selectDoc(doc.id)"
            >
              <span class="ms-item-label">{{ doc.shortTitle }}</span>
              <span
                v-if="doc.audience !== 'all'"
                class="ms-item-role"
                :class="audienceBadge(doc.audience).cls"
              >
                {{ doc.audience === 'admin' ? '管理' : '编辑' }}
              </span>
            </button>
          </div>
        </template>
        <div v-else class="ms-empty">
          <p>未找到包含「{{ keyword }}」的章节</p>
          <el-button size="small" @click="keyword = ''">清空搜索</el-button>
        </div>
      </div>
    </aside>

    <!-- ==================== 中栏：图文并茂主文档区 ==================== -->
    <article ref="contentEl" class="manual-article" @scroll.passive="onContentScroll">
      <div class="ma-inner">
        <!-- 面包屑与头部 -->
        <header class="ma-hero">
          <div class="ma-crumb-row">
            <div class="ma-crumb">
              <span>用户手册</span>
              <span class="sep">/</span>
              <span>{{ currentGroupMeta.label }}</span>
              <span class="sep">/</span>
              <span class="cur">{{ currentDoc.shortTitle }}</span>
            </div>
            <div class="ma-hero-actions">
              <span class="ma-audience" :class="audienceBadge(currentDoc.audience).cls">
                {{ audienceBadge(currentDoc.audience).label }}
              </span>
              <button
                v-if="currentDoc.targetRoute"
                type="button"
                class="ma-go-btn"
                :disabled="!canJumpTarget"
                :title="canJumpTarget ? `跳转到${currentDoc.shortTitle}实际操作` : '当前角色无权进入该管理页面'"
                @click="goTargetModule"
              >
                <span>{{ currentDoc.targetLabel || '前往体验' }}</span>
                <el-icon><TopRight /></el-icon>
              </button>
            </div>
          </div>

          <h1 class="ma-h1">{{ currentDoc.title }}</h1>
          <p class="ma-subtitle">{{ currentDoc.subtitle }}</p>
        </header>

        <!-- 一、模块是什么 & 适用场景 -->
        <section id="sec-overview" class="ma-section">
          <h2 class="ma-h2">一、模块是什么 · 核心用途</h2>
          <div class="ma-define-box">
            <div class="ma-define-label">模块定位</div>
            <p class="ma-define-text">{{ currentDoc.whatIsIt }}</p>
          </div>

          <div v-if="currentDoc.scenarios.length" class="ma-scenarios">
            <div class="ma-sub-label">典型使用场景</div>
            <div class="ma-scenario-grid">
              <div v-for="(sc, i) in currentDoc.scenarios" :key="i" class="ma-scenario-card">
                <span class="ma-scenario-idx">0{{ i + 1 }}</span>
                <p>{{ sc }}</p>
              </div>
            </div>
          </div>
        </section>

        <!-- 二、图文图解（矢量流程图 + 真实界面标注截图） -->
        <section v-if="currentDoc.visuals?.length" id="sec-visuals" class="ma-section">
          <h2 class="ma-h2">二、界面结构与原理图解</h2>
          <p class="ma-hint">
            将鼠标悬停或点击截图上的金色数字圆点，即可联动高亮对应区域的功能说明；点击图片可打开全屏高清预览。
          </p>
          <ManualDiagram v-for="(vis, idx) in currentDoc.visuals" :key="`${currentDoc.id}-${idx}`" :visual="vis" />
        </section>

        <!-- 三、分步操作与预期结果 -->
        <section v-if="currentDoc.steps?.length" id="sec-steps" class="ma-section">
          <h2 class="ma-h2">三、怎么操作 · 会得到什么结果</h2>
          <div class="ma-steps">
            <div v-for="(st, idx) in currentDoc.steps" :key="idx" class="ma-step-card">
              <div class="ma-step-head">
                <span class="ma-step-badge">STEP {{ idx + 1 }}</span>
                <h3>{{ st.title }}</h3>
              </div>
              <div class="ma-step-grid">
                <div class="ma-step-col is-act">
                  <div class="ma-step-col-tag">操作步骤（做什么）</div>
                  <p>{{ st.action }}</p>
                </div>
                <div class="ma-step-arrow" aria-hidden="true">→</div>
                <div class="ma-step-col is-res">
                  <div class="ma-step-col-tag">预期结果（得到什么）</div>
                  <p>{{ st.result }}</p>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 四、全按钮与筛选项速查表 -->
        <section v-if="currentDoc.actions?.length" id="sec-actions" class="ma-section">
          <h2 class="ma-h2">四、页面功能与操作结果速查表</h2>
          <div class="ma-table-wrap">
            <table class="ma-table">
              <thead>
                <tr>
                  <th style="width: 24%">操作项 / 按钮</th>
                  <th style="width: 20%">界面位置</th>
                  <th>执行效果与产出结果</th>
                  <th style="width: 19%">补充说明</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, i) in currentDoc.actions" :key="i">
                  <td><code class="ma-code">{{ row.control }}</code></td>
                  <td class="muted">{{ row.location }}</td>
                  <td>{{ row.outcome }}</td>
                  <td class="muted">{{ row.note || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 五、高频问题 FAQ（FAQ 专属章节） -->
        <section v-if="currentDoc.faqs?.length" id="sec-faq" class="ma-section">
          <h2 class="ma-h2">高频问题与解答（FAQ）</h2>
          <div class="ma-faq-list">
            <div v-for="(item, idx) in currentDoc.faqs" :key="idx" class="ma-faq-card">
              <div class="ma-faq-q">
                <span class="ma-faq-tag">{{ item.tag }}</span>
                <h3>Q{{ idx + 1 }}：{{ item.q }}</h3>
              </div>
              <p class="ma-faq-a">{{ item.a }}</p>
            </div>
          </div>
        </section>

        <!-- 六、实用提示与注意事项 -->
        <section v-if="currentDoc.callouts?.length" id="sec-tips" class="ma-section">
          <h2 class="ma-h2">实用提示与注意事项</h2>
          <div class="ma-callouts">
            <div
              v-for="(c, i) in currentDoc.callouts"
              :key="i"
              class="ma-callout"
              :class="`is-${c.type}`"
            >
              <el-icon class="ma-callout-icon">
                <WarningFilled v-if="c.type === 'warning'" />
                <InfoFilled v-else />
              </el-icon>
              <div class="ma-callout-body">
                <div class="ma-callout-title">{{ c.title }}</div>
                <p>{{ c.content }}</p>
              </div>
            </div>
          </div>
        </section>

        <!-- 底部上下章切换 -->
        <footer class="ma-pager">
          <button v-if="prevDoc" type="button" class="ma-pager-btn prev" @click="selectDoc(prevDoc.id)">
            <span class="ma-pager-dir"><el-icon><ArrowLeft /></el-icon> 上一篇</span>
            <strong>{{ prevDoc.title }}</strong>
          </button>
          <div v-else class="ma-pager-spacer" />

          <button v-if="nextDoc" type="button" class="ma-pager-btn next" @click="selectDoc(nextDoc.id)">
            <span class="ma-pager-dir">下一篇 <el-icon><ArrowRight /></el-icon></span>
            <strong>{{ nextDoc.title }}</strong>
          </button>
        </footer>
      </div>
    </article>

    <!-- ==================== 右栏：页内大纲 TOC ==================== -->
    <aside class="manual-toc">
      <div class="mt-box">
        <div class="mt-title">本页大纲</div>
        <nav class="mt-list">
          <button
            v-for="item in tocItems"
            :key="item.id"
            type="button"
            class="mt-link"
            :class="{ active: activeAnchor === item.id }"
            @click="scrollToAnchor(item.id)"
          >
            {{ item.label }}
          </button>
        </nav>

        <div class="mt-divider" />

        <div class="mt-actions">
          <button
            v-if="currentDoc.targetRoute && canJumpTarget"
            type="button"
            class="mt-action-btn primary"
            @click="goTargetModule"
          >
            <span>{{ currentDoc.targetLabel || '去模块试试' }}</span>
            <el-icon><TopRight /></el-icon>
          </button>
          <button type="button" class="mt-action-btn" @click="scrollToTop">
            <el-icon><Top /></el-icon>
            <span>回到顶部</span>
          </button>
        </div>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.manual-layout {
  display: flex;
  height: 100%;
  min-height: 0;
  background: var(--bg);
  color: var(--text-1);
}

/* ---------------- 左栏目录树 ---------------- */
.manual-sidebar {
  width: 256px;
  flex-shrink: 0;
  border-right: 1px solid var(--border);
  background: #121a17;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.ms-header {
  padding: 16px 14px 12px;
  border-bottom: 1px solid var(--border);
}

.ms-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.ms-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 15px;
  font-weight: 700;
  color: var(--text-1);
}

.ms-title .el-icon {
  color: var(--primary);
}

.ms-ver {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  border: 1px solid rgba(216, 174, 98, 0.3);
}

.ms-role-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 9px;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  user-select: none;
}

.ms-role-toggle input {
  accent-color: var(--primary);
}

.ms-tree {
  flex: 1;
  overflow-y: auto;
  padding: 10px 10px 24px;
}

.ms-group {
  margin-bottom: 14px;
}

.ms-group-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-3);
  padding: 4px 10px 6px;
  letter-spacing: 0.04em;
}

.ms-item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--text-2);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: all 0.14s ease;
  margin-bottom: 2px;
  position: relative;
}

.ms-item:hover {
  background: var(--surface);
  color: var(--text-1);
}

.ms-item.active {
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
  border-color: rgba(216, 174, 98, 0.3);
}

.ms-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 6px;
  bottom: 6px;
  width: 3px;
  border-radius: 2px;
  background: var(--primary);
}

.ms-item-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ms-item-role {
  flex-shrink: 0;
  font-size: 10.5px;
  padding: 1px 5px;
  border-radius: 4px;
  font-weight: 500;
}

.ms-item-role.is-editor {
  background: var(--success-soft);
  color: var(--success);
}

.ms-item-role.is-admin {
  background: var(--primary-soft);
  color: var(--primary);
}

.ms-empty {
  padding: 28px 12px;
  text-align: center;
  color: var(--text-3);
  font-size: 12.5px;
}

/* ---------------- 中栏主正文 ---------------- */
.manual-article {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 28px 36px 56px;
}

.ma-inner {
  max-width: 880px;
  margin: 0 auto;
}

.ma-hero {
  padding-bottom: 20px;
  margin-bottom: 26px;
  border-bottom: 1px solid var(--border);
}

.ma-crumb-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.ma-crumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--text-3);
}

.ma-crumb .cur {
  color: var(--primary);
  font-weight: 500;
}

.ma-hero-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ma-audience {
  font-size: 11.5px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
}

.ma-audience.is-all {
  background: var(--info-soft);
  color: var(--info);
}

.ma-audience.is-editor {
  background: var(--success-soft);
  color: var(--success);
}

.ma-audience.is-admin {
  background: var(--primary-soft);
  color: var(--primary);
}

.ma-go-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 12px;
  border-radius: 6px;
  border: 1px solid var(--primary);
  background: var(--primary);
  color: var(--primary-ink);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.16s ease;
}

.ma-go-btn:hover:not(:disabled) {
  background: var(--primary-hover);
}

.ma-go-btn:disabled {
  background: var(--surface-2);
  border-color: var(--border);
  color: var(--text-3);
  cursor: not-allowed;
}

.ma-h1 {
  margin: 0 0 8px;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-1);
}

.ma-subtitle {
  margin: 0;
  font-size: 14.5px;
  color: var(--text-2);
  line-height: 1.6;
}

.ma-section {
  margin-bottom: 34px;
}

.ma-h2 {
  margin: 0 0 14px;
  font-size: 17px;
  font-weight: 700;
  color: var(--text-1);
  display: flex;
  align-items: center;
  gap: 8px;
}

.ma-h2::before {
  content: '';
  width: 4px;
  height: 16px;
  border-radius: 2px;
  background: var(--primary);
  display: inline-block;
}

.ma-define-box {
  padding: 15px 18px;
  border-radius: 8px;
  background: linear-gradient(135deg, rgba(216, 174, 98, 0.1), rgba(26, 36, 33, 0.95));
  border: 1px solid rgba(216, 174, 98, 0.35);
  border-left: 4px solid var(--primary);
  margin-bottom: 16px;
}

.ma-define-label {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--primary);
  letter-spacing: 0.05em;
  margin-bottom: 6px;
}

.ma-define-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.75;
  color: var(--text-1);
}

.ma-sub-label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 10px;
}

.ma-scenario-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}

.ma-scenario-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.ma-scenario-idx {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  font-weight: 700;
  color: var(--success);
  background: var(--success-soft);
  padding: 2px 6px;
  border-radius: 4px;
  flex-shrink: 0;
  margin-top: 1px;
}

.ma-scenario-card p {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-2);
}

.ma-hint {
  margin: 0 0 12px;
  font-size: 13px;
  color: var(--text-3);
}

/* 步骤卡 */
.ma-steps {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.ma-step-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 14px 16px;
}

.ma-step-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.ma-step-badge {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
  border: 1px solid rgba(216, 174, 98, 0.35);
}

.ma-step-head h3 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--text-1);
}

.ma-step-grid {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  gap: 12px;
  align-items: stretch;
}

.ma-step-col {
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--bg);
  border: 1px solid var(--border);
}

.ma-step-col.is-res {
  border-color: rgba(131, 191, 160, 0.38);
  background: rgba(131, 191, 160, 0.05);
}

.ma-step-col-tag {
  font-size: 11.5px;
  font-weight: 700;
  margin-bottom: 5px;
}

.ma-step-col.is-act .ma-step-col-tag {
  color: var(--primary);
}

.ma-step-col.is-res .ma-step-col-tag {
  color: var(--success);
}

.ma-step-col p {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-2);
}

.ma-step-arrow {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  font-weight: 700;
  color: var(--primary);
}

/* 速查表 */
.ma-table-wrap {
  border: 1px solid var(--border);
  border-radius: 8px;
  overflow-x: auto;
  background: var(--surface);
}

.ma-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.ma-table th {
  text-align: left;
  padding: 10px 12px;
  background: var(--surface-2);
  color: var(--text-2);
  font-weight: 600;
  border-bottom: 1px solid var(--border);
}

.ma-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  color: var(--text-1);
  line-height: 1.55;
  vertical-align: top;
}

.ma-table tr:last-child td {
  border-bottom: none;
}

.ma-table td.muted {
  color: var(--text-2);
}

.ma-code {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--bg);
  border: 1px solid var(--border-strong);
  color: var(--primary);
  font-family: var(--el-font-family);
  font-size: 12.5px;
  font-weight: 600;
}

/* FAQ */
.ma-faq-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.ma-faq-card {
  padding: 15px 16px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.ma-faq-q {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.ma-faq-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--primary-soft);
  color: var(--primary);
}

.ma-faq-q h3 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--text-1);
}

.ma-faq-a {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--text-2);
}

/* Callout 提示框 */
.ma-callouts {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ma-callout {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
}

.ma-callout.is-tip {
  border-color: rgba(131, 191, 160, 0.4);
  background: rgba(131, 191, 160, 0.08);
}

.ma-callout.is-tip .ma-callout-icon,
.ma-callout.is-tip .ma-callout-title {
  color: var(--success);
}

.ma-callout.is-warning {
  border-color: rgba(216, 174, 98, 0.45);
  background: rgba(216, 174, 98, 0.09);
}

.ma-callout.is-warning .ma-callout-icon,
.ma-callout.is-warning .ma-callout-title {
  color: var(--primary);
}

.ma-callout.is-note .ma-callout-icon,
.ma-callout.is-note .ma-callout-title {
  color: var(--info);
}

.ma-callout-icon {
  font-size: 17px;
  margin-top: 2px;
  flex-shrink: 0;
}

.ma-callout-title {
  font-size: 13.5px;
  font-weight: 700;
  margin-bottom: 4px;
}

.ma-callout-body p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-2);
}

/* 上下篇翻页 */
.ma-pager {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  padding-top: 22px;
  margin-top: 28px;
  border-top: 1px solid var(--border);
}

.ma-pager-btn {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 13px 16px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-1);
  cursor: pointer;
  transition: all 0.16s ease;
}

.ma-pager-btn:hover {
  border-color: var(--primary);
  background: var(--surface-2);
}

.ma-pager-btn.prev {
  text-align: left;
  align-items: flex-start;
}

.ma-pager-btn.next {
  text-align: right;
  align-items: flex-end;
}

.ma-pager-dir {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-3);
}

.ma-pager-btn strong {
  font-size: 14px;
  color: var(--primary);
}

/* ---------------- 右栏 TOC ---------------- */
.manual-toc {
  width: 212px;
  flex-shrink: 0;
  border-left: 1px solid var(--border);
  padding: 24px 16px;
  background: #101714;
}

.mt-box {
  position: sticky;
  top: 20px;
}

.mt-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-3);
  margin-bottom: 10px;
  letter-spacing: 0.05em;
}

.mt-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  border-left: 1px solid var(--border);
  padding-left: 10px;
}

.mt-link {
  background: transparent;
  border: none;
  text-align: left;
  padding: 5px 6px;
  border-radius: 4px;
  font-size: 12.5px;
  color: var(--text-2);
  cursor: pointer;
  transition: all 0.15s ease;
}

.mt-link:hover {
  color: var(--text-1);
}

.mt-link.active {
  color: var(--primary);
  font-weight: 600;
  background: var(--primary-soft);
}

.mt-divider {
  height: 1px;
  background: var(--border);
  margin: 16px 0;
}

.mt-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mt-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.mt-action-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.mt-action-btn.primary {
  background: var(--primary-soft);
  border-color: rgba(216, 174, 98, 0.45);
  color: var(--primary);
  font-weight: 600;
}

@media (max-width: 1240px) {
  .manual-toc {
    display: none;
  }
}

@media (max-width: 860px) {
  .manual-layout {
    flex-direction: column;
  }
  .manual-sidebar {
    width: 100%;
    max-height: 240px;
    border-right: none;
    border-bottom: 1px solid var(--border);
  }
  .manual-article {
    padding: 18px 16px 36px;
  }
  .ma-step-grid {
    grid-template-columns: 1fr;
  }
  .ma-step-arrow {
    transform: rotate(90deg);
  }
  .ma-pager {
    grid-template-columns: 1fr;
  }
}
</style>
