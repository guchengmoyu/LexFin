<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { retrieveApi, feedbackApi, documentApi } from '../api'
import type { RetrievalDiagnosis } from '../api'
import type { OcrScanResult } from '../types'

/**
 * 测评（原「人工校验」页改造）：
 * 选择评测题文件（.jsonl / .json，字段 question/doc_title/article_no）→ 逐题调用 /retrieve
 * → 右侧实时返回结果，含 hit@1/3/5/10 柱状图、MRR、空召回率与逐题明细。
 * 命中判定口径与后端 scripts/eval_retrieval.py 一致：同一制度(doc_title) + 条号匹配（含合并区间）。
 */
interface EvalRow {
  id?: string
  question: string
  doc_title: string
  article_no: string
  kb_id?: number
}

interface RowResult {
  row: EvalRow
  diagnosis?: RetrievalDiagnosis
  checking?: boolean
  rank: number // 首个命中名次（1 起），0=未命中，-1=请求失败
  docRank: number
  latency: number
  empty: boolean
  top1?: { doc_title?: string; article_no?: string }
  error?: string
}

const tab = ref<'run' | 'report' | 'scan'>('run')

// ---------------------------------------------------------------- 文件选择与解析
const fileName = ref('')
const rows = ref<EvalRow[]>([])
const invalidRows = ref(0)
const parseError = ref('')

function examples() {
  resetRun()
  fileName.value = '基础回归与双侧证据检查.json'
  parseRows(JSON.stringify([
  {
    "question": "根据存款保险条例，存款保险的最高偿付限额是多少？",
    "doc_title": "存款保险条例",
    "article_no": "第五条"
  },
  {
    "question": "存款保险最多能赔多少钱？",
    "doc_title": "存款保险条例",
    "article_no": "第五条"
  },
  {
    "question": "商业银行流动性覆盖率的最低监管标准是多少？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第三十八条"
  },
  {
    "question": "基金份额持有人有哪些权利？",
    "doc_title": "中华人民共和国证券投资基金法",
    "article_no": "第四十六条"
  },
  {
    "question": "证券投资基金由谁管理和托管？",
    "doc_title": "中华人民共和国证券投资基金法",
    "article_no": "第二条"
  },
  {
    "question": "保险理赔情形复杂时，保险人应当多久作出核定？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第二十三条"
  },
  {
    "question": "基金和股票有什么区别？",
    "doc_title": "中华人民共和国证券投资基金法",
    "article_no": "第四十六条"
  },
  {
    "question": "基金和股票有什么区别？",
    "doc_title": "中华人民共和国公司法",
    "article_no": "第四条"
  }
]), fileName.value)
}

async function checkResult(result: RowResult) {
  result.checking = true
  const { question, doc_title, article_no, kb_id } = result.row
  try {
    result.diagnosis = await retrieveApi.diagnose({ query: question, doc_title, article_no, kb_id })
  } catch (e: any) {
    ElMessage.error(e?.message || '诊断请求失败，请检查服务及编辑权限')
  } finally {
    result.checking = false
  }
}

function rankText(rank: number | null) {
  return rank === null ? '异常' : rank ? '#' + rank : '未进前十'
}

function normArticle(v?: string): string {
  return (v || '').replace(/\s+/g, '')
}

function collect(r: any, out: EvalRow[]) {
  if (r && r.question && r.doc_title && r.article_no) {
    out.push({
      id: r.id == null ? undefined : String(r.id),
      question: String(r.question),
      doc_title: String(r.doc_title),
      article_no: String(r.article_no),
      kb_id: r.kb_id == null ? undefined : Number(r.kb_id),
    })
  } else {
    invalidRows.value++
  }
}

function parseRows(text: string, name: string) {
  parseError.value = ''
  invalidRows.value = 0
  const out: EvalRow[] = []
  try {
    if (name.toLowerCase().endsWith('.json')) {
      const arr = JSON.parse(text)
      if (!Array.isArray(arr)) throw new Error('JSON 文件须为题目数组')
      arr.forEach((r: any) => collect(r, out))
    } else {
      text.split(/\r?\n/).forEach((line) => {
        const s = line.trim()
        if (!s) return
        try {
          collect(JSON.parse(s), out)
        } catch {
          invalidRows.value++
        }
      })
    }
  } catch (e: any) {
    parseError.value = e?.message || '文件解析失败'
    rows.value = []
    return
  }
  rows.value = out
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  fileName.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    parseRows(String(reader.result || ''), file.name)
    resetRun()
  }
  reader.onerror = () => {
    parseError.value = '文件读取失败'
  }
  reader.readAsText(file, 'utf-8')
}

const previewRows = computed(() => rows.value.slice(0, 3))

// ---------------------------------------------------------------- 测评执行
const running = ref(false)
const aborted = ref(false)
const doneCount = ref(0)
const results = ref<RowResult[]>([])
const mode = ref<'hybrid' | 'keyword' | 'vector'>('hybrid')
const TOP_K = 10

function resetRun() {
  results.value = []
  doneCount.value = 0
  aborted.value = false
}

const progressPct = computed(() =>
  rows.value.length ? Math.round((doneCount.value / rows.value.length) * 100) : 0,
)

const metrics = computed(() => {
  const rs = results.value.filter((r) => r.rank !== -1)
  const total = rs.length
  if (!total) return null
  const at = (k: number) => rs.filter((r) => r.rank > 0 && r.rank <= k).length / total
  return {
    total,
    errCount: results.value.length - total,
    hit1: at(1),
    hit3: at(3),
    hit5: at(5),
    hit10: at(10),
    mrr: rs.reduce((s, r) => s + (r.rank > 0 ? 1 / r.rank : 0), 0) / total,
    docHit5: rs.filter((r) => r.docRank > 0 && r.docRank <= 5).length / total,
    emptyRate: rs.filter((r) => r.empty).length / total,
    avgMs: rs.reduce((s, r) => s + r.latency, 0) / total,
  }
})

const hitBars = computed(() => {
  const m = metrics.value
  if (!m) return []
  return [
    { label: 'hit@1', value: m.hit1 },
    { label: 'hit@3', value: m.hit3 },
    { label: 'hit@5', value: m.hit5 },
    { label: 'hit@10', value: m.hit10 },
  ]
})

function pct(v: number): string {
  return `${(v * 100).toFixed(1)}%`
}

async function start() {
  if (!rows.value.length) {
    ElMessage.warning('请先选择有效的测评文件')
    return
  }
  running.value = true
  resetRun()
  for (const row of rows.value) {
    if (aborted.value) break
    try {
      const res: any = await retrieveApi.retrieve({
        query: row.question,
        target: { doc_title: row.doc_title, article_no: row.article_no },
        mode: mode.value,
        top_k: TOP_K,
        ...(row.kb_id ? { kb_ids: [row.kb_id] } : {}),
      })
      const items: any[] = res.items || []
      const rank = res.target_rank ?? (
        items.findIndex(
          (it) =>
            (it.doc_title || '') === row.doc_title &&
            normArticle(it.article_no) === normArticle(row.article_no),
        ) + 1)
      const docRank = items.findIndex((it) => (it.doc_title || '') === row.doc_title) + 1
      results.value.push({
        row,
        rank,
        docRank,
        latency: Number(res.latency_ms) || 0,
        empty: items.length === 0,
        top1: items[0]
          ? { doc_title: items[0].doc_title, article_no: items[0].article_no }
          : undefined,
      })
    } catch (e: any) {
      results.value.push({ row, rank: -1, docRank: 0, latency: 0, empty: false, error: e?.message || '请求失败' })
    }
    doneCount.value++
  }
  running.value = false
  if (aborted.value) ElMessage.info(`已中止，完成 ${doneCount.value}/${rows.value.length} 题`)
  else ElMessage.success('测评完成')
}

function stop() {
  aborted.value = true
}

function downloadResults() {
  const blob = new Blob(
    [
      JSON.stringify(
        { file: fileName.value, mode: mode.value, top_k: TOP_K, metrics: metrics.value, results: results.value },
        null,
        2,
      ),
    ],
    { type: 'application/json' },
  )
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `eval_results_${Date.now()}.json`
  a.click()
  URL.revokeObjectURL(a.href)
}

// ---------------------------------------------------------------- Tab2：准确率报告（沿用原人工校验统计，对照 85% 验收阈值）
const statQuery = reactive({ batch_no: 'EVAL-20250601', target_type: 'answer' })
const stats = ref<any>(null)
const statsLoading = ref(false)

const ERROR_TYPES: Record<string, string> = {
  retrieval_miss: '检索未命中',
  hallucination: '内容编造',
  citation_wrong: '引用错误',
  outdated: '条文过时',
  incomplete: '答案不完整',
}
const TARGET_TYPES: Record<string, string> = { answer: '答案', knowledge_point: '知识点' }

const accuracyPct = computed(() =>
  stats.value ? `${(Number(stats.value.accuracy) * 100).toFixed(1)}%` : '—',
)
const maxErrorCount = computed(() => {
  const list = stats.value?.error_type_distribution || []
  return Math.max(1, ...list.map((e: any) => Number(e.count) || 0))
})

async function loadStats() {
  if (!statQuery.batch_no.trim()) {
    ElMessage.warning('请填写评测批次号')
    return
  }
  statsLoading.value = true
  try {
    stats.value = await feedbackApi.reviewStats(statQuery.batch_no.trim(), statQuery.target_type)
  } catch (e: any) {
    ElMessage.error(e?.message || '统计加载失败')
  } finally {
    statsLoading.value = false
  }
}

// ---------------------------------------------------------------- Tab3：PDF 扫描识别（OCR 试跑，不落库）
const SCAN_ACCEPT_EXTS = ['.pdf', '.png', '.jpg', '.jpeg', '.tiff']
const PARSE_METHOD_LABELS: Record<string, string> = {
  ocr: '全页 OCR',
  text: '文本层提取',
  mixed: '文本层 + OCR',
  blank: '空白页 · 已跳过 OCR',
}
const SCAN_MODE_LABELS: Record<string, string> = {
  text: '文本层',
  ocr: 'OCR 识别',
  mixed: '文本层+图片OCR',
  blank: '空白页',
}
function scanModeLabel(mode?: string): string {
  return SCAN_MODE_LABELS[mode || 'text'] || mode || '未知'
}
function scanModeTagType(mode?: string): 'success' | 'warning' | 'info' {
  if (mode === 'text') return 'success'
  if (mode === 'blank') return 'info'
  return 'warning'
}

const scanFile = ref<File | null>(null)
const scanOriginalUrl = ref('')
const scanPageStart = ref<number | undefined>(1)
const scanPageEnd = ref<number | undefined>(undefined)
const scanForceOcr = ref(false)
const scanRunning = ref(false)
const scanResult = ref<OcrScanResult | null>(null)
const scanError = ref('')
const scanActivePage = ref(1)
const scanIsPdf = computed(() => !!scanFile.value && scanFile.value.name.toLowerCase().endsWith('.pdf'))
const scanOriginalPage = computed(() => {
  if (scanResult.value) return scanActivePage.value
  const start = Number(scanPageStart.value)
  return Number.isInteger(start) && start > 0 ? start : 1
})
const scanPdfPreviewSrc = computed(() => {
  if (!scanOriginalUrl.value || !scanIsPdf.value) return ''
  return `${scanOriginalUrl.value}#page=${scanOriginalPage.value}&zoom=page-fit&toolbar=0&navpanes=0&scrollbar=0`
})
const scanActive = computed(
  () =>
    scanResult.value?.pages.find((p) => p.page_no === scanActivePage.value) ||
    scanResult.value?.pages[0] ||
    null,
)

const SCAN_ORIGINAL_MIMES: Record<string, string> = {
  '.pdf': 'application/pdf',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.tiff': 'image/tiff',
}

watch(scanFile, (file) => {
  if (scanOriginalUrl.value) URL.revokeObjectURL(scanOriginalUrl.value)
  scanOriginalUrl.value = ''
  if (!file) return
  const lowerName = file.name.toLowerCase()
  const mime = Object.keys(SCAN_ORIGINAL_MIMES).find((ext) => lowerName.endsWith(ext))
  const blob = mime ? new Blob([file], { type: SCAN_ORIGINAL_MIMES[mime] }) : file
  scanOriginalUrl.value = URL.createObjectURL(blob)
})

function openScanOriginal() {
  if (!scanOriginalUrl.value) return
  window.open(scanPdfPreviewSrc.value || scanOriginalUrl.value, '_blank', 'noopener')
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

function onScanFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  scanError.value = ''
  scanResult.value = null
  scanActivePage.value = 1
  if (!file) {
    scanFile.value = null
    return
  }
  const lowerName = file.name.toLowerCase()
  if (!SCAN_ACCEPT_EXTS.some((ext) => lowerName.endsWith(ext))) {
    scanFile.value = null
    input.value = ''
    ElMessage.warning('扫描识别仅支持 PDF 或常见图片格式（PNG/JPG/TIFF）')
    return
  }
  scanFile.value = file
  scanPageStart.value = 1
  scanPageEnd.value = undefined
  scanForceOcr.value = false
}

function resetScan() {
  scanResult.value = null
  scanError.value = ''
  scanActivePage.value = 1
}

async function runScan() {
  if (!scanFile.value || scanRunning.value) return
  const form = new FormData()
  form.append('file', scanFile.value)

  if (scanIsPdf.value) {
    const start = Number(scanPageStart.value)
    if (!Number.isInteger(start) || start < 1) {
      ElMessage.warning('起始页须为大于等于 1 的整数')
      return
    }
    form.append('page_start', String(start))
    if (scanPageEnd.value !== undefined && scanPageEnd.value !== null) {
      const end = Number(scanPageEnd.value)
      if (!Number.isInteger(end) || end < start) {
        ElMessage.warning('结束页须为整数且不能小于起始页')
        return
      }
      if (end - start + 1 > 100) {
        ElMessage.warning('单次最多测试 100 页，请缩小页码范围')
        return
      }
      form.append('page_end', String(end))
    }
  }
  form.append('force_ocr', scanForceOcr.value ? 'true' : 'false')

  scanRunning.value = true
  scanError.value = ''
  scanResult.value = null
  try {
    const res = await documentApi.ocrScanPreview(form)
    scanResult.value = res
    scanActivePage.value = res.pages[0]?.page_no ?? res.start_page
    ElMessage.success(`识别完成：处理 ${res.pages.length} 页，共 ${res.total_chars} 字`)
  } catch (e: any) {
    scanError.value = e?.message || '扫描识别失败，请稍后重试'
    ElMessage.error(scanError.value)
  } finally {
    scanRunning.value = false
  }
}

async function copyScanText() {
  const text = scanActive.value?.text
  if (!text) {
    ElMessage.warning('本页没有可复制的识别文本')
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制本页识别文本')
  } catch {
    ElMessage.warning('复制失败，请手动选择文本复制')
  }
}

onBeforeUnmount(() => {
  aborted.value = true
  if (scanOriginalUrl.value) URL.revokeObjectURL(scanOriginalUrl.value)
})
</script>

<template>
  <section class="doc-page">
    <div class="doc-header">
      <div>
        <h1>测评</h1>
        <p>选择评测题文件开始检索测评，右侧实时返回 hit@k 等指标；准确率报告对照 ≥ 85% 验收阈值；PDF 扫描识别用于 OCR 解析与多模态输入测试</p>
      </div>
    </div>

    <div class="tabs">
      <button class="tab" :class="{ active: tab === 'run' }" @click="tab = 'run'">检索测评</button>
      <button class="tab" :class="{ active: tab === 'report' }" @click="tab = 'report'">准确率报告</button>
      <button class="tab" :class="{ active: tab === 'scan' }" @click="tab = 'scan'">PDF 扫描识别</button>
    </div>

    <!-- ==================== 检索测评 ==================== -->
    <div v-if="tab === 'run'" class="split-layout">
      <!-- 左：文件与配置 -->
      <div class="panel">
        <h3 class="panel-title">测评文件</h3>
        <input
          type="file"
          accept=".jsonl,.json,application/json"
          class="file-input"
          :disabled="running"
          @change="onFileChange"
        />
        <p class="hint">
          支持 .jsonl（每行一题）或 .json（数组），字段：
          <code>question</code>、<code>doc_title</code>、<code>article_no</code>（可选 <code>id</code>、<code>kb_id</code>）。
        </p>

        <el-button plain size="small" :disabled="running" @click="examples">载入 8 条示例</el-button>
        <p class="hint">最后两条分别检查基金、股票的权利依据。缺少对应制度会计为未命中。</p>
        <el-alert v-if="parseError" :title="parseError" type="error" :closable="false" show-icon />
        <template v-else-if="rows.length">
          <div class="file-summary">
            <el-tag type="success">{{ fileName }}</el-tag>
            <span>有效 {{ rows.length }} 题</span>
            <span v-if="invalidRows" class="warn-text">，跳过无效 {{ invalidRows }} 行</span>
          </div>
          <div class="preview-box">
            <div v-for="(r, i) in previewRows" :key="i" class="preview-row">
              <div class="preview-q">{{ r.id || `#${i + 1}` }} · {{ r.question }}</div>
              <div class="doc-no">{{ r.doc_title }} · {{ r.article_no }}</div>
            </div>
            <div v-if="rows.length > 3" class="doc-no" style="text-align:center">… 共 {{ rows.length }} 题</div>
          </div>
        </template>

        <h3 class="panel-title" style="margin-top: 18px">测评配置</h3>
        <label class="form-label">检索模式</label>
        <el-select v-model="mode" style="width: 100%" :disabled="running">
          <el-option value="hybrid" label="混合检索（默认）" />
          <el-option value="keyword" label="关键词检索" />
          <el-option value="vector" label="语义检索" />
        </el-select>
        <label class="form-label">截断深度</label>
        <el-input :model-value="`Top-${TOP_K}（报告 hit@1/3/5/10）`" disabled />

        <div style="margin-top: 18px; display: flex; gap: 10px">
          <el-button
            type="primary"
            :loading="running"
            :disabled="!rows.length"
            @click="start"
          >
            {{ running ? '测评中…' : '开始测评' }}
          </el-button>
          <el-button v-if="running" type="danger" plain @click="stop">中止</el-button>
        </div>
      </div>

      <!-- 右：结果 -->
      <div class="panel">
        <h3 class="panel-title">
          <span>测评结果</span>
          <el-button v-if="metrics && !running" link type="primary" @click="downloadResults">下载 JSON</el-button>
        </h3>

        <el-empty v-if="!results.length && !running" description="选择文件并点击「开始测评」后，此处返回结果" />

        <template v-else>
          <div class="run-status">
            <div class="progress-track" style="flex: 1">
              <div class="progress-bar" :class="{ done: !running && !aborted }" :style="{ width: `${progressPct}%` }"></div>
            </div>
            <span class="doc-no">{{ doneCount }}/{{ rows.length }} 题{{ running ? '，测评中…' : aborted ? '，已中止' : '，已完成' }}</span>
          </div>

          <template v-if="metrics">
            <div class="metric-grid" style="margin-top: 14px">
              <div class="metric-card highlight"><div class="metric-num">{{ pct(metrics.hit1) }}</div><div class="metric-label">首位命中率 hit@1</div></div>
              <div class="metric-card"><div class="metric-num">{{ pct(metrics.hit5) }}</div><div class="metric-label">前五命中率 hit@5</div></div>
              <div class="metric-card"><div class="metric-num">{{ metrics.mrr.toFixed(3) }}</div><div class="metric-label">MRR</div></div>
              <div class="metric-card"><div class="metric-num">{{ metrics.avgMs.toFixed(0) }}ms</div><div class="metric-label">平均耗时</div></div>
            </div>

            <p class="hint">首位命中 {{ results.filter(r => r.rank === 1).length }}/{{ metrics.total }} 条，前五命中 {{ results.filter(r => r.rank > 0 && r.rank <= 5).length }}/{{ metrics.total }} 条。同一问题的不同目标条文分别计数。命中率不代表答案正确率。</p>
            <h3 class="panel-title" style="margin-top: 18px">hit@k 命中率</h3>
            <div class="hit-chart">
              <div v-for="b in hitBars" :key="b.label" class="bar-row">
                <span class="bar-label">{{ b.label }}</span>
                <span class="bar-track">
                  <span class="bar-fill hit-fill" :style="{ width: `${b.value * 100}%` }"></span>
                </span>
                <span class="hit-val">{{ pct(b.value) }}</span>
              </div>
            </div>

            <div class="sub-metrics">
              <span>doc hit@5：{{ pct(metrics.docHit5) }}</span>
              <span>空召回率：{{ pct(metrics.emptyRate) }}</span>
              <span>已测评：{{ metrics.total }} 题</span>
              <span v-if="metrics.errCount" class="warn-text">失败 {{ metrics.errCount }} 题</span>
            </div>

            <h3 class="panel-title" style="margin-top: 18px">逐题明细</h3>
            <p class="hint">诊断会重新检查目标条文和三路前十排名。仅评估检索，不能判定最终答案是否正确。</p>
            <el-table :data="results" max-height="380" size="small">
              <el-table-column label="#" width="56">
                <template #default="{ $index }">{{ $index + 1 }}</template>
              </el-table-column>
              <el-table-column label="问题" min-width="220">
                <template #default="{ row }">
                  <div class="q-cell">{{ row.row.question }}</div>
                  <div class="doc-no">{{ row.row.doc_title }} · {{ row.row.article_no }}</div>
                  <el-button link type="primary" size="small" :disabled="running" :loading="row.checking" @click="checkResult(row)">
                    {{ row.diagnosis ? '重新诊断' : '检索诊断' }}
                  </el-button>
                  <div v-if="row.diagnosis" style="white-space: normal; line-height: 1.6">
                    {{ row.diagnosis.advice }}
                    <div v-if="row.diagnosis.ranks" class="doc-no">
                      向量核验 {{ row.diagnosis.vectors ?? '未知' }}/{{ row.diagnosis.expected }} ·
                      关键词 {{ rankText(row.diagnosis.ranks.keyword) }} ·
                      向量 {{ rankText(row.diagnosis.ranks.vector) }} ·
                      混合 {{ rankText(row.diagnosis.ranks.hybrid) }}
                    </div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="命中" width="80">
                <template #default="{ row }">
                  <el-tag v-if="row.rank === -1" size="small" type="info">失败</el-tag>
                  <el-tag v-else-if="row.rank === 0" size="small" type="danger">未命中</el-tag>
                  <el-tag v-else size="small" :type="row.rank <= 3 ? 'success' : 'warning'">#{{ row.rank }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="Top-1 结果" min-width="180">
                <template #default="{ row }">
                  <div v-if="row.top1" class="doc-no">{{ row.top1.doc_title }} · {{ row.top1.article_no }}</div>
                  <div v-else class="doc-no">{{ row.error || '（空召回）' }}</div>
                </template>
              </el-table-column>
              <el-table-column label="耗时" width="80">
                <template #default="{ row }">{{ row.latency ? `${row.latency}ms` : '—' }}</template>
              </el-table-column>
            </el-table>
          </template>
        </template>
      </div>
    </div>

    <!-- ==================== 准确率报告 ==================== -->
    <template v-else-if="tab === 'report'">
      <div class="page-toolbar">
        <el-input v-model="statQuery.batch_no" class="filter-item" style="width:200px" placeholder="评测批次号" />
        <el-select v-model="statQuery.target_type" class="filter-item" style="width:140px">
          <el-option v-for="(label, k) in TARGET_TYPES" :key="k" :value="k" :label="label" />
        </el-select>
        <el-button type="primary" :loading="statsLoading" @click="loadStats">
          {{ statsLoading ? '查询中…' : '查询报告' }}
        </el-button>
      </div>

      <el-empty v-if="!stats" description="填写批次号后查询准确率报告" />

      <template v-else>
        <div class="report-hero panel">
          <div>
            <div class="metric-label">答案准确率</div>
            <div class="big-accuracy" :class="stats.pass ? 'pass' : 'fail'">{{ accuracyPct }}</div>
            <div class="metric-label">
              阈值 {{ (stats.threshold * 100).toFixed(0) }}% ·
              <span :class="stats.pass ? 'pass-text' : 'fail-text'">{{ stats.pass ? '通过 ✅' : '未通过 ❌' }}</span>
            </div>
          </div>
          <div class="metric-grid" style="margin: 0; flex: 1; max-width: 620px">
            <div class="metric-card"><div class="metric-num">{{ stats.total }}</div><div class="metric-label">评测总数</div></div>
            <div class="metric-card"><div class="metric-num">{{ stats.correct }}</div><div class="metric-label">正确</div></div>
            <div class="metric-card"><div class="metric-num">{{ stats.incorrect }}</div><div class="metric-label">错误</div></div>
            <div class="metric-card"><div class="metric-num">{{ stats.reviewer_count }}</div><div class="metric-label">评测人数</div></div>
            <div class="metric-card highlight">
              <div class="metric-num">{{ stats.cohen_kappa == null ? '—' : stats.cohen_kappa }}</div>
              <div class="metric-label">Cohen's Kappa</div>
            </div>
          </div>
        </div>

        <div class="panel" style="margin-top: 16px">
          <h3 class="panel-title">错误类型分布</h3>
          <el-empty v-if="!stats.error_type_distribution?.length" description="本批次无错误记录" :image-size="60" />
          <div v-for="e in stats.error_type_distribution" :key="e.error_type" class="bar-row">
            <span class="bar-label">{{ ERROR_TYPES[e.error_type] || e.error_type }}</span>
            <span class="bar-track">
              <span class="bar-fill" :style="{ width: `${(e.count / maxErrorCount) * 100}%` }"></span>
            </span>
            <span>{{ e.count }}</span>
          </div>
        </div>
      </template>
    </template>

    <!-- ==================== PDF 扫描识别（OCR 试跑） ==================== -->
    <div v-else class="split-layout scan-layout" :class="{ 'with-result': !!scanResult }">
      <div class="scan-left-stack">
      <!-- 左：扫描件与识别配置 -->
      <div class="panel">
        <h3 class="panel-title">
          <span>扫描件上传</span>
          <el-tag size="small" type="warning" effect="plain">OCR 试跑 · 不写入知识库</el-tag>
        </h3>
        <input
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.tiff"
          class="file-input"
          @change="onScanFileChange"
        />
        <p class="hint">
          支持图片型 PDF（扫描件）及 PNG / JPG / TIFF 图片。单次最多测试 100 页、文件不超过 50MB；逐页判断文本层、有效图片与空白页，只做识别质量展示，不会写入知识库。
        </p>
        <div v-if="scanFile" class="file-summary">
          <el-tag type="info" effect="plain">{{ scanFile.name }}</el-tag>
          <span>{{ formatBytes(scanFile.size) }}</span>
        </div>

        <template v-if="scanIsPdf">
          <span class="form-label">测试页码范围</span>
          <div class="scan-range">
            <div class="scan-field">
              <span>起始页</span>
              <el-input-number
                v-model="scanPageStart"
                :min="1"
                :step="1"
                step-strictly
                controls-position="right"
                style="width: 130px"
              />
            </div>
            <div class="scan-field">
              <span>结束页</span>
              <el-input-number
                v-model="scanPageEnd"
                :min="1"
                :step="1"
                step-strictly
                controls-position="right"
                placeholder="全部剩余页"
                style="width: 170px"
              />
            </div>
          </div>
          <p class="hint">
            结束页留空则默认识别起始页到末页；单次最多 100 页，超过总页数会自动截断到末页，超过 100 页时请手动填写页码范围。
          </p>
        </template>

        <el-checkbox v-model="scanForceOcr" style="margin: 4px 0 10px">
          强制 OCR（忽略 PDF 文本层）
        </el-checkbox>
        <p class="hint">
          默认逐页自动判断：有文本层的页面保留原文，检测到较大图片时再对图片补做 OCR；无文本层的扫描页走整页 OCR；无文本层且无有效图片的空白页跳过 OCR。强制 OCR 则忽略文本层、整页重新识别。需要正式入库时仍请前往「文档管理」上传。
        </p>
        <div class="run-status">
          <el-button type="primary" :loading="scanRunning" :disabled="!scanFile" @click="runScan">
            {{ scanRunning ? '识别中…' : '开始扫描识别' }}
          </el-button>
          <el-button v-if="scanResult" :disabled="scanRunning" @click="resetScan">清空结果</el-button>
        </div>
      </div>

      <!-- 左下：扫描原件预览，方便与右侧逐页识别结果对照 -->
      <div v-if="scanFile && scanOriginalUrl" class="panel scan-original-panel">
        <h3 class="panel-title">
          <span>扫描原件</span>
          <span class="scan-original-tools">
            <el-tag v-if="scanIsPdf" size="small" effect="plain">
              第 {{ scanOriginalPage }} 页{{ scanResult ? ` / 共 ${scanResult.page_count} 页` : '' }}
            </el-tag>
            <el-tag v-else size="small" effect="plain">图片原件</el-tag>
            <el-button link type="primary" size="small" @click="openScanOriginal">新窗口查看</el-button>
          </span>
        </h3>
        <p class="hint scan-original-hint">
          {{ scanIsPdf ? '原件预览跟随右侧所选页；点击「新窗口查看」可放大或自由翻页。' : '查看所选图片的原始内容，与右侧识别结果对照。' }}
        </p>
        <div class="scan-original-stage">
          <iframe
            v-if="scanIsPdf"
            :key="`${scanOriginalUrl}-${scanOriginalPage}`"
            :src="scanPdfPreviewSrc"
            class="scan-original-frame"
            title="扫描原件 PDF 预览"
          ></iframe>
          <img
            v-else
            :src="scanOriginalUrl"
            class="scan-original-image"
            alt="扫描原件图片预览"
          />
        </div>
      </div>
      </div>

      <!-- 右：逐页识别结果与质量信息 -->
      <div class="scan-result-cell">
      <div class="panel scan-result-panel">
        <h3 class="panel-title">
          <span>识别结果</span>
          <el-tag v-if="scanResult" size="small" effect="plain">
            {{ PARSE_METHOD_LABELS[scanResult.parse_method] || scanResult.parse_method }}
          </el-tag>
        </h3>

        <el-alert v-if="scanError" :title="scanError" type="error" :closable="false" show-icon />
        <el-empty
          v-else-if="!scanResult && !scanRunning"
          description="选择扫描 PDF 或图片后点击「开始扫描识别」，这里会展示逐页 OCR 文本与质量信息"
          :image-size="78"
        />
        <template v-else-if="scanRunning">
          <el-skeleton :rows="6" animated />
          <p class="hint">正在对所选页面进行 OCR 识别并计算文本质量，页数较多时需要稍等片刻…</p>
        </template>
        <template v-else-if="scanResult">
          <div class="scan-summary">
            <b>{{ scanResult.file_name }}</b>
            <span>{{ formatBytes(scanResult.file_size) }}</span>
            <span>共 {{ scanResult.page_count }} 页</span>
            <span>
              本次第 {{ scanResult.start_page }}{{ scanResult.end_page !== scanResult.start_page ? `–${scanResult.end_page}` : '' }} 页
            </span>
            <span>引擎 {{ scanResult.engine }} · {{ scanResult.ocr_lang }} · {{ scanResult.ocr_dpi }} DPI</span>
            <span>耗时 {{ scanResult.elapsed_ms >= 1000 ? `${(scanResult.elapsed_ms / 1000).toFixed(1)} s` : `${scanResult.elapsed_ms} ms` }}</span>
          </div>

          <div class="metric-grid scan-metrics">
            <div class="metric-card">
              <div class="metric-num">{{ scanResult.pages.length }}</div>
              <div class="metric-label">本次处理页数</div>
            </div>
            <div class="metric-card">
              <div class="metric-num">{{ scanResult.ocr_page_count }}</div>
              <div class="metric-label">OCR 参与页数</div>
            </div>
            <div class="metric-card">
              <div class="metric-num">{{ scanResult.total_chars }}</div>
              <div class="metric-label">识别总字数</div>
            </div>
            <div class="metric-card">
              <div class="metric-num">{{ scanResult.avg_confidence == null ? '—' : `${scanResult.avg_confidence.toFixed(1)}%` }}</div>
              <div class="metric-label">OCR 平均置信度</div>
            </div>
          </div>
          <div class="scan-breakdown">
            <span>含文本层 {{ scanResult.text_layer_pages }} 页</span>
            <span>有效图片 {{ scanResult.image_region_count }} 处</span>
            <span>OCR 参与 {{ scanResult.ocr_page_count }} 页</span>
            <span v-if="scanResult.blank_page_count">空白跳过 {{ scanResult.blank_page_count }} 页</span>
          </div>

          <el-alert
            v-for="(warning, index) in scanResult.warnings"
            :key="index"
            :title="warning"
            type="warning"
            :closable="false"
            show-icon
            style="margin-bottom: 8px"
          />

          <template v-if="scanResult.pages.length">
            <div class="scan-pages">
              <span class="form-label" style="margin: 0">逐页结果</span>
              <div class="scan-page-tabs">
                <button
                  v-for="p in scanResult.pages"
                  :key="p.page_no"
                  type="button"
                  class="scan-page-tab"
                  :class="{ active: scanActive && scanActive.page_no === p.page_no }"
                  @click="scanActivePage = p.page_no"
                >
                  第 {{ p.page_no }} 页
                  <span
                    class="scan-page-tag"
                    :class="{ ocr: p.used_ocr, mixed: p.mode === 'mixed', blank: p.mode === 'blank' }"
                  >{{ scanModeLabel(p.mode) }}</span>
                </button>
              </div>
            </div>

            <div v-if="scanActive" class="scan-active">
              <div class="scan-active-head">
                <div>
                  <b>第 {{ scanActive.page_no }} 页</b>
                  <el-tag
                    size="small"
                    :type="scanModeTagType(scanActive.mode)"
                    effect="plain"
                    style="margin-left: 8px"
                  >
                    {{ scanModeLabel(scanActive.mode) }}
                  </el-tag>
                  <span v-if="scanActive.used_ocr" class="scan-meta">
                    置信度 {{ scanActive.avg_confidence == null ? '—' : `${scanActive.avg_confidence.toFixed(1)}%` }}
                  </span>
                  <span class="scan-meta">{{ scanActive.char_count }} 字</span>
                  <span class="scan-meta">耗时 {{ scanActive.elapsed_ms }} ms</span>
                </div>
                <el-button link type="primary" size="small" :disabled="!scanActive.text" @click="copyScanText">
                  复制本页文本
                </el-button>
              </div>
              <el-alert
                v-if="scanActive.warning"
                :title="scanActive.warning"
                type="warning"
                :closable="false"
                show-icon
                style="margin: 10px 0 0"
              />
              <el-empty
                v-if="scanActive.mode === 'blank'"
                description="本页为空白页：未检测到文本层或有效图片，已跳过 OCR"
                :image-size="56"
              />
              <template v-else>
                <template v-if="scanActive.text_layer_chars > 0">
                  <div class="scan-source-label">
                    <span>文本层提取</span>
                    <small>{{ scanActive.text_layer_chars }} 字</small>
                  </div>
                  <pre class="scan-text">{{ scanActive.text_layer_text }}</pre>
                </template>
                <div v-if="scanActive.grid" class="grid-preview">
                  <strong>表格预览 · {{ scanActive.grid.rows.length }} 行 × {{ scanActive.grid.columns }} 列</strong>
                  <span v-if="scanActive.grid.clockwise"> · 已顺时针旋转 {{ scanActive.grid.clockwise }}°</span>
                  <p class="hint">请对照原件核对合并单元格、数字和空白栏。下方保留原始识别文本。</p>
                  <div style="overflow: auto; max-height: 520px">
                    <table aria-label="扫描表格识别结果">
                      <tr v-for="(row, i) in scanActive.grid.rows" :key="i">
                        <td v-for="(cell, j) in row" :key="j" :rowspan="cell.rowspan">{{ cell.text }}</td>
                      </tr>
                    </table>
                  </div>
                </div>
                <template v-if="scanActive.used_ocr">
                  <div class="scan-source-label">
                    <span>{{ scanActive.mode === 'mixed' ? `图片 OCR · ${scanActive.image_count} 处有效图片` : 'OCR 识别' }}</span>
                    <small>
                      置信度 {{ scanActive.avg_confidence == null ? '—' : `${scanActive.avg_confidence.toFixed(1)}%` }} · {{ scanActive.ocr_chars }} 字
                    </small>
                  </div>
                  <pre v-if="scanActive.ocr_text" class="scan-text">{{ scanActive.ocr_text }}</pre>
                  <el-empty v-else description="本页 OCR 未识别到有效文本，请检查扫描清晰度或提高 OCR DPI" :image-size="56" />
                </template>
              </template>
            </div>
          </template>
          <el-empty v-else description="所选范围内没有可展示的页面" :image-size="56" />
        </template>
      </div>
      </div>

    </div>
  </section>
</template>

<style scoped>
.form-label {
  display: block;
  font-size: 13px;
  color: var(--text-2);
  margin: 12px 0 6px;
}

.hint {
  margin: 10px 0 14px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 1.7;
}

.hint code {
  background: var(--surface-2, #f3f4f6);
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 11.5px;
}

.file-input {
  width: 100%;
  font-size: 13px;
  color: var(--text-2);
}

.file-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 12px 0;
  font-size: 13px;
  color: var(--text-2);
}

.warn-text {
  color: #b45309;
}

.preview-box {
  border: 1px dashed var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.preview-q {
  font-size: 12.5px;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.run-status {
  display: flex;
  align-items: center;
  gap: 12px;
}

.hit-chart {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.hit-fill {
  background: linear-gradient(90deg, #4f7cff, #21a366);
}

.hit-val {
  min-width: 52px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.sub-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 12px;
  font-size: 12.5px;
  color: var(--text-2);
}

.q-cell {
  font-size: 12.5px;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.report-hero {
  display: flex;
  align-items: center;
  gap: 32px;
  flex-wrap: wrap;
}

.pass-text {
  color: #21a366;
}

.fail-text {
  color: #e5484d;
}

.scan-layout {
  align-items: start;
}

.scan-layout.with-result {
  align-items: stretch;
}

.scan-left-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.scan-range {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}

.scan-field {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-2);
}

.scan-result-panel {
  min-width: 0;
}

.scan-result-cell {
  min-width: 0;
}

.scan-layout.with-result .scan-result-cell {
  position: relative;
  min-height: 0;
}

.scan-layout.with-result .scan-result-cell > .scan-result-panel {
  position: absolute;
  inset: 0;
  overflow: hidden;
}

.scan-layout.with-result .scan-result-panel {
  display: flex;
  flex-direction: column;
  padding-bottom: 0;
}

.scan-layout.with-result .scan-active {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  padding-bottom: 0;
  border-bottom: 0;
  border-bottom-left-radius: 0;
  border-bottom-right-radius: 0;
}

.scan-layout.with-result .scan-active > .el-empty {
  flex: 1 1 auto;
  justify-content: center;
}

.scan-layout.with-result .scan-active .scan-text {
  flex: 1 1 auto;
  min-height: 0;
  max-height: none;
}

.scan-layout.with-result .scan-active .scan-text:last-child {
  border-bottom-left-radius: 0;
  border-bottom-right-radius: 0;
}

.scan-original-panel {
  min-width: 0;
}

.scan-original-tools {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.scan-original-hint {
  margin-top: 0;
  margin-bottom: 10px;
}

.scan-original-stage {
  display: flex;
  align-items: center;
  justify-content: center;
  height: clamp(400px, 62vh, 640px);
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--sidebar-bg);
}

.scan-original-frame {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: var(--sidebar-bg);
}

.scan-original-image {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.scan-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 14px;
  margin: 4px 0 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.7;
}

.scan-summary b {
  color: var(--text-1);
  font-weight: 600;
}

.scan-metrics {
  margin: 12px 0;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.scan-breakdown {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: -2px 0 12px;
}

.scan-breakdown span {
  padding: 2px 8px;
  border-radius: 4px;
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 12px;
}

.scan-pages {
  margin-top: 14px;
}

.scan-page-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 8px 0 12px;
}

.scan-page-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2, #f6f7f9);
  color: var(--text-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s, background 0.15s;
}

.scan-page-tab:hover {
  border-color: var(--primary);
}

.scan-page-tab.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.scan-page-tag {
  padding: 0 4px;
  border-radius: 4px;
  background: var(--success-soft);
  color: var(--success);
  font-size: 11px;
  font-weight: 500;
}

.scan-page-tag.ocr {
  background: var(--warning-soft);
  color: var(--warning);
}

.scan-page-tag.mixed {
  background: var(--info-soft);
  color: var(--info);
}

.scan-page-tag.blank {
  background: var(--surface-3);
  color: var(--text-3);
}

.scan-active {
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface, #fff);
}

.scan-active-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  font-size: 12.5px;
  color: var(--text-1);
}

.scan-meta {
  display: inline-block;
  margin-left: 10px;
  color: var(--text-3);
  font-size: 12px;
}

.scan-source-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 14px;
  color: var(--text-1);
  font-size: 13px;
  font-weight: 600;
}

.scan-source-label small {
  color: var(--text-3);
  font-size: 12px;
  font-weight: 400;
}

.scan-text {
  max-height: 360px;
  margin: 10px 0 0;
  padding: 12px;
  overflow: auto;
  border-radius: 8px;
  background: var(--surface-2, #f7f8fa);
  color: var(--text-1);
  font-family: ui-monospace, SFMono-Regular, Consolas, "Microsoft YaHei", monospace;
  font-size: 12.5px;
  line-height: 1.85;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>

<style scoped>
.grid-preview { margin: 14px 0; font-size: 14px; min-width: 0; }
.grid-preview table { border-collapse: collapse; width: 100%; }
.grid-preview td { padding: 8px; border: 1px solid var(--el-border-color); line-height: 1.6; min-width: 3em; overflow-wrap: anywhere; }
.grid-preview td:has(+ td) { max-width: 38em; }
</style>
