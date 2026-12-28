<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { authApi, qaApi, systemApi, statsApi } from '../api'
import type { EditorInviteCodeInfo } from '../types'

/**
 * 管理员界面（仅 admin）：系统健康、全局统计、运行配置与管理入口。
 */
const router = useRouter()

const health = ref<any>(null)
const healthError = ref('')
const overview = ref<any>(null)
const config = ref<any>(null)
const cacheStats = ref<any>(null)
const cacheLoading = ref(false)
const cacheBusy = ref(false)
const invite = ref<EditorInviteCodeInfo | null>(null)
const inviteError = ref('')
const inviteLoading = ref(false)
const inviteGenerating = ref(false)
const inviteRemaining = ref(0)
let inviteClock: number | undefined

const DEP_LABEL: Record<string, string> = {
  mysql: 'MySQL',
  milvus: 'Milvus 向量库',
  llm: '大模型',
  ocr: 'OCR 引擎',
  embedding: 'Embedding 模型',
}

const SHORTCUTS = [
  { name: 'knowledge-base', label: '知识库管理', desc: '知识库统计与入库任务', icon: '📚' },
  { name: 'documents', label: '文档管理', desc: '制度文档上传与解析', icon: '📄' },
  { name: 'feedback', label: '反馈处理', desc: '用户反馈定位答案问题', icon: '🗣' },
  { name: 'evaluation', label: '测评', desc: '检索 hit@k 与准确率', icon: '📈' },
  { name: 'dashboard', label: '数据概览', desc: '核心指标看板', icon: '📊' },
]

function uptimeText(sec?: number): string {
  if (!sec && sec !== 0) return '—'
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  return h ? `${h} 小时 ${m} 分` : `${m} 分`
}

function stopInviteClock(): void {
  if (inviteClock !== undefined) {
    window.clearInterval(inviteClock)
    inviteClock = undefined
  }
}

function startInviteClock(seconds: number): void {
  stopInviteClock()
  if (seconds <= 0) return
  inviteClock = window.setInterval(() => {
    inviteRemaining.value = Math.max(0, inviteRemaining.value - 1)
    if (inviteRemaining.value === 0) {
      stopInviteClock()
      void loadInviteCode(true)
    }
  }, 1000)
}

function applyInvite(data: EditorInviteCodeInfo): void {
  invite.value = data
  inviteRemaining.value = data.remaining_seconds
  startInviteClock(data.valid ? data.remaining_seconds : 0)
}

async function loadInviteCode(silent = false): Promise<void> {
  if (!silent) inviteLoading.value = true
  inviteError.value = ''
  try {
    applyInvite(await authApi.getEditorInviteCode())
  } catch (e: any) {
    stopInviteClock()
    inviteError.value = e?.message || '编辑邀请码加载失败'
  } finally {
    if (!silent) inviteLoading.value = false
  }
}

function formatCountdown(seconds: number): string {
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = seconds % 60
  return h ? `${h} 小时 ${m} 分 ${s} 秒` : m ? `${m} 分 ${s} 秒` : `${s} 秒`
}

async function copyInviteCode(): Promise<void> {
  if (!invite.value?.valid || !invite.value.code) return
  try {
    await navigator.clipboard.writeText(invite.value.code)
    ElMessage.success('编辑码已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选择编辑码复制')
  }
}

async function generateInviteCode(): Promise<void> {
  if (invite.value?.valid) {
    try {
      await ElMessageBox.confirm(
        '生成新码后，当前编辑邀请码会立即失效。',
        '重新生成编辑邀请码',
        { type: 'warning', confirmButtonText: '生成新码', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  inviteGenerating.value = true
  try {
    applyInvite(await authApi.generateEditorInviteCode())
    ElMessage.success('编辑邀请码已生成，24 小时内有效')
  } catch (e: any) {
    ElMessage.error(e?.message || '编辑邀请码生成失败')
  } finally {
    inviteGenerating.value = false
  }
}

async function loadCacheStats(): Promise<void> {
  cacheLoading.value = true
  try {
    cacheStats.value = await qaApi.cacheStats(10)
  } catch {
    /* 忽略单项失败 */
  } finally {
    cacheLoading.value = false
  }
}

async function invalidateCacheQuestion(question: string): Promise<void> {
  if (cacheBusy.value) return
  cacheBusy.value = true
  try {
    await qaApi.clearCache({ question })
    ElMessage.success('已失效该问题的热点缓存')
    await loadCacheStats()
  } catch (e: any) {
    ElMessage.error(e?.message || '清理缓存失败')
  } finally {
    cacheBusy.value = false
  }
}

async function clearAllCache(includeFrequency = false): Promise<void> {
  const tip = includeFrequency
    ? '将同时清空 L1/L2 答案缓存并重置所有历史提问频次计数，确认继续？'
    : '将清空 L1 精确缓存与 L2 语义缓存（保留高频问题频次统计），确认继续？'
  const ok = await ElMessageBox.confirm(tip, '清理热点缓存', { type: 'warning' })
    .then(() => true)
    .catch(() => false)
  if (!ok) return
  cacheBusy.value = true
  try {
    await qaApi.clearCache({ include_frequency: includeFrequency })
    ElMessage.success(includeFrequency ? '已清空全部缓存与频次计数' : '已清空答案缓存')
    await loadCacheStats()
  } catch (e: any) {
    ElMessage.error(e?.message || '清理失败')
  } finally {
    cacheBusy.value = false
  }
}

onBeforeUnmount(stopInviteClock)

onMounted(async () => {
  try {
    health.value = await systemApi.health()
  } catch (e: any) {
    healthError.value = e?.message || '健康检查失败'
  }
  try {
    overview.value = await statsApi.overview()
  } catch {
    /* 忽略单项失败 */
  }
  try {
    config.value = await systemApi.config()
  } catch {
    /* 忽略单项失败 */
  }
  await Promise.allSettled([loadInviteCode(), loadCacheStats()])
})
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>管理员界面</h1>
        <p>系统运行状态、全局指标与管理入口（仅管理员可见）</p>
      </div>
    </div>

    <!-- 系统健康 -->
    <div class="panel">
      <h3 class="panel-title">
        <span>系统健康</span>
        <el-tag v-if="health" :type="health.status === 'ok' ? 'success' : 'warning'">
          {{ health.status === 'ok' ? '运行正常' : '部分异常' }}
        </el-tag>
      </h3>
      <el-alert v-if="healthError" :title="healthError" type="error" :closable="false" show-icon />
      <template v-else-if="health">
        <div class="health-meta">
          <span>版本 {{ health.version || '—' }}</span>
          <span>已运行 {{ uptimeText(health.uptime_seconds) }}</span>
        </div>
        <div class="dep-grid">
          <div
            v-for="(dep, key) in health.dependencies || {}"
            :key="key"
            class="dep-card"
            :class="(dep as any).status === 'ok' ? 'ok' : 'err'"
          >
            <div class="dep-name">{{ DEP_LABEL[key as string] || key }}</div>
            <div class="dep-status">
              {{ (dep as any).status === 'ok' ? '✅ 正常' : '❌ 异常' }}
              <span v-if="(dep as any).latency_ms != null" class="dep-extra">{{ (dep as any).latency_ms }}ms</span>
            </div>
            <div class="dep-extra">
              <span v-if="(dep as any).model">模型 {{ (dep as any).model }}</span>
              <span v-else-if="(dep as any).entities != null">向量 {{ (dep as any).entities }} 条</span>
              <span v-else-if="(dep as any).langs">语言 {{ ((dep as any).langs || []).join(' / ') }}</span>
              <span v-else-if="(dep as any).message">{{ (dep as any).message }}</span>
            </div>
          </div>
        </div>
      </template>
      <div v-else class="empty-state">加载中…</div>
    </div>

    <!-- 编辑邀请码 -->
    <div class="panel" style="margin-top: 16px">
      <h3 class="panel-title">
        <span>编辑邀请码</span>
        <el-tag v-if="invite?.valid" type="success">有效期 1 天</el-tag>
        <el-tag v-else type="info">未生成 / 已过期</el-tag>
      </h3>
      <el-alert v-if="inviteError" :title="inviteError" type="error" :closable="false" show-icon />
      <div v-else-if="inviteLoading && !invite" class="empty-state">加载中…</div>
      <template v-else>
        <p class="invite-hint">
          用于注册编辑者账号。生成新码后旧码立即失效；编辑码自生成起 1 天内有效，可在有效期内使用。
        </p>
        <div v-if="invite?.valid" class="invite-box">
          <div class="invite-main">
            <div class="invite-label">当前有效编辑码</div>
            <code class="invite-code">{{ invite.code }}</code>
            <div class="invite-meta">
              <span>生成时间：{{ invite.created_at }}</span>
              <span>有效期至：{{ invite.expires_at }}</span>
              <span class="invite-countdown">剩余 {{ formatCountdown(inviteRemaining) }}</span>
            </div>
          </div>
          <div class="invite-actions">
            <el-button @click="copyInviteCode">复制编辑码</el-button>
            <el-button type="primary" :loading="inviteGenerating" @click="generateInviteCode">
              重新生成
            </el-button>
          </div>
        </div>
        <div v-else class="invite-empty">
          <span>{{ invite?.status === 'expired' ? '上一个编辑码已过期，请重新生成。' : '当前没有可用的编辑码，请生成一个。' }}</span>
          <el-button type="primary" :loading="inviteGenerating" @click="generateInviteCode">
            生成编辑码
          </el-button>
        </div>
      </template>
    </div>

    <!-- 全局统计 -->
    <div class="panel" style="margin-top: 16px">
      <h3 class="panel-title">全局统计</h3>
      <div v-if="!overview" class="empty-state">加载中…</div>
      <div v-else class="metric-grid">
        <div class="metric-card"><div class="metric-num">{{ overview.kb_count }}</div><div class="metric-label">知识库</div></div>
        <div class="metric-card"><div class="metric-num">{{ overview.document_count }}</div><div class="metric-label">文档（目标 ≥ 200）</div></div>
        <div class="metric-card"><div class="metric-num">{{ overview.chunk_count }}</div><div class="metric-label">切片</div></div>
        <div class="metric-card highlight"><div class="metric-num">{{ overview.knowledge_point_count }}</div><div class="metric-label">知识点（目标 ≥ 1000）</div></div>
        <div class="metric-card"><div class="metric-num">{{ overview.verified_kp_count }}</div><div class="metric-label">已校验知识点</div></div>
        <div class="metric-card">
          <div class="metric-num">{{ overview.verify_pass_rate == null ? '—' : `${(overview.verify_pass_rate * 100).toFixed(1)}%` }}</div>
          <div class="metric-label">校验通过率</div>
        </div>
        <div class="metric-card"><div class="metric-num">{{ overview.qa_total }}</div><div class="metric-label">累计问答（今日 {{ overview.qa_today ?? 0 }}）</div></div>
        <div class="metric-card">
          <div class="metric-num">{{ overview.avg_latency_ms == null ? '—' : `${(overview.avg_latency_ms / 1000).toFixed(1)}s` }}</div>
          <div class="metric-label">平均问答耗时</div>
        </div>
      </div>
    </div>

    <!-- 问答热点缓存监控 -->
    <div class="panel" style="margin-top: 16px">
      <div class="cache-head">
        <h3 class="panel-title" style="margin: 0">
          <span>问答热点缓存监控</span>
          <el-tag
            v-if="cacheStats?.exact_and_frequency"
            size="small"
            :type="cacheStats.exact_and_frequency.enabled ? 'success' : 'info'"
          >{{ cacheStats.exact_and_frequency.enabled ? '已启用' : '已关闭' }}</el-tag>
        </h3>
        <div class="cache-actions">
          <el-button size="small" :loading="cacheLoading" @click="loadCacheStats">刷新</el-button>
          <el-button size="small" type="warning" plain :loading="cacheBusy" @click="clearAllCache(false)">
            清空答案缓存
          </el-button>
          <el-button size="small" type="danger" plain :loading="cacheBusy" @click="clearAllCache(true)">
            含频次全清
          </el-button>
        </div>
      </div>

      <div v-if="!cacheStats" class="empty-state">加载中…</div>
      <template v-else>
        <div class="cache-policy">
          准入门槛：{{ cacheStats.exact_and_frequency?.window_days || 30 }} 天内提问 ≥ {{ cacheStats.exact_and_frequency?.min_hits ?? 3 }} 次，且可信度 ≥ {{ Math.round((cacheStats.exact_and_frequency?.min_confidence ?? 0.6) * 100) }}% 自动晋升；负反馈点踩{{ cacheStats.exact_and_frequency?.invalidate_on_dislike ? '自动失效' : '不失效' }}。
        </div>
        <div class="metric-grid" style="margin-top: 10px">
          <div class="metric-card">
            <div class="metric-num">{{ cacheStats.exact_and_frequency?.tracked_questions ?? 0 }}</div>
            <div class="metric-label">L0 频次跟踪问题</div>
          </div>
          <div class="metric-card highlight">
            <div class="metric-num">{{ cacheStats.exact_and_frequency?.promoted_hot_questions ?? 0 }}</div>
            <div class="metric-label">已晋升热点问题</div>
          </div>
          <div class="metric-card">
            <div class="metric-num">{{ cacheStats.exact_and_frequency?.exact_entries ?? 0 }}</div>
            <div class="metric-label">L1 精确缓存（命中 {{ cacheStats.exact_and_frequency?.exact_hits ?? 0 }} 次）</div>
          </div>
          <div class="metric-card">
            <div class="metric-num">{{ cacheStats.semantic?.entries ?? cacheStats.semantic?.count ?? 0 }}</div>
            <div class="metric-label">L2 语义缓存（{{ cacheStats.semantic?.backend || '未启用' }}）</div>
          </div>
        </div>

        <div v-if="(cacheStats.exact_and_frequency?.top_questions || []).length" class="cache-top-wrap">
          <div class="cache-top-title">高频热问 Top 10</div>
          <el-table :data="cacheStats.exact_and_frequency.top_questions" size="small" stripe>
            <el-table-column prop="question" label="规范化问题" min-width="260" show-overflow-tooltip />
            <el-table-column prop="ask_count" label="累计提问" width="90" align="center" />
            <el-table-column label="晋升状态" width="100" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.promoted ? 'success' : 'info'">
                  {{ row.promoted ? '已入缓存' : '观察中' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="last_asked_at" label="最近提问" width="160" />
            <el-table-column label="操作" width="100" align="right">
              <template #default="{ row }">
                <el-button
                  size="small"
                  link
                  type="danger"
                  :disabled="cacheBusy"
                  @click="invalidateCacheQuestion(row.question)"
                >失效缓存</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>
    </div>

    <!-- 运行配置 -->
    <div class="panel" style="margin-top: 16px">
      <h3 class="panel-title">运行配置</h3>
      <div v-if="!config" class="empty-state">加载中…</div>
      <div v-else class="kv-list">
        <span class="kv-key">允许上传格式</span>
        <span class="kv-val">{{ (config.allowed_extensions || []).join('、') || '—' }}</span>
        <span class="kv-key">单文件上限</span>
        <span class="kv-val">{{ config.max_file_size_mb ?? '—' }} MB</span>
        <span class="kv-key">特性开关</span>
        <span class="kv-val">
          <el-tag
            v-for="(v, k) in config.features || {}"
            :key="k"
            size="small"
            :type="v ? 'success' : 'info'"
            style="margin-right: 6px"
          >{{ k }} {{ v ? '开' : '关' }}</el-tag>
        </span>
        <span class="kv-key">知识库分类</span>
        <span class="kv-val">{{ (config.categories || []).map((c: any) => c.label).join('、') || '—' }}</span>
      </div>
    </div>

    <!-- 管理入口 -->
    <h3 class="panel-title" style="margin: 18px 0 10px">管理入口</h3>
    <div class="shortcut-grid">
      <div v-for="s in SHORTCUTS" :key="s.name" class="panel shortcut-card" @click="router.push({ name: s.name })">
        <div class="shortcut-icon">{{ s.icon }}</div>
        <div>
          <div class="shortcut-label">{{ s.label }}</div>
          <div class="shortcut-desc">{{ s.desc }}</div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.health-meta {
  display: flex;
  gap: 20px;
  margin-bottom: 12px;
  font-size: 12.5px;
  color: var(--text-3);
}

.dep-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 10px;
}

.dep-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 12px;
}

.dep-card.ok {
  border-left: 3px solid var(--success);
}

.dep-card.err {
  border-left: 3px solid var(--danger);
}

.dep-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}

.dep-status {
  margin-top: 6px;
  font-size: 12.5px;
  color: var(--text-2);
}

.dep-extra {
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--text-3);
}

.invite-hint {
  margin: 0 0 12px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--text-3);
}

.invite-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 18px;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.invite-label {
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--text-3);
}

.invite-code {
  display: inline-block;
  padding: 6px 14px;
  border: 1px dashed var(--primary);
  border-radius: var(--radius);
  background: var(--bg);
  color: var(--primary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: 1.5px;
}

.invite-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-3);
}

.invite-countdown {
  color: var(--primary);
  font-weight: 600;
}

.invite-actions {
  display: flex;
  align-items: center;
  flex-shrink: 0;
  gap: 4px;
}

.invite-empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  border-radius: var(--radius);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 13px;
}

.shortcut-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.shortcut-card {
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.shortcut-card:hover {
  border-color: var(--primary);
  box-shadow: 0 2px 10px rgba(79, 124, 255, 0.12);
}

.shortcut-icon {
  font-size: 22px;
}

.shortcut-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
}

.shortcut-desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-3);
}

.cache-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.cache-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cache-policy {
  margin-top: 8px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 1.6;
}

.cache-top-wrap {
  margin-top: 14px;
}

.cache-top-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 8px;
}

@media (max-width: 720px) {
  .invite-box {
    align-items: flex-start;
    flex-direction: column;
  }

  .invite-code {
    font-size: 22px;
  }
}
</style>
