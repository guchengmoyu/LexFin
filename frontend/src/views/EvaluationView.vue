<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { retrieveApi, feedbackApi, documentApi, kpApi } from '../api'
import type { RetrievalDiagnosis } from '../api'
import type { OcrScanResult } from '../types'
import { useKbStore } from '../stores/kb'
import {
  STANDARD_REGRESSION_QUESTIONS,
  COLLOQUIAL_60_QUESTIONS,
  type EvalPresetRow,
} from '../data/evalPresets'

/**
 * 测评页：
 * 1) 检索测评：支持上传题集、内置在库回归集/60题口语集、从当前知识库实时抽题，支持管理员自定义评测题数；
 * 2) 测评报告：每次测评完成自动持久化生成结构化报告（含达标判定、按制度命中分布、未命中复盘、导出 MD/JSON）+ 人工复核准确率查询；
 * 3) PDF 扫描识别：独立 OCR 试跑，不落库。
 */
type EvalRow = EvalPresetRow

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

interface EvalDocStat {
  doc_title: string
  total: number
  hit1: number
  hit5: number
}

interface EvalReport {
  id: string
  createdAt: string
  fileName: string
  mode: 'hybrid' | 'keyword' | 'vector'
  requestedCount: number
  total: number
  errCount: number
  hit1: number
  hit3: number
  hit5: number
  hit10: number
  mrr: number
  docHit5: number
  emptyRate: number
  avgMs: number
  pass: boolean
  threshold: number
  byDoc: EvalDocStat[]
  missed: Array<{
    question: string
    doc_title: string
    article_no: string
    top1?: string
    latency: number
  }>
}

const REPORT_STORAGE_KEY = 'lexfin_eval_reports_v1'
const kbStore = useKbStore()
const tab = ref<'run' | 'report' | 'scan'>('run')

// ---------------------------------------------------------------- 文件选择、内置题库与实时从知识库抽题
const fileName = ref('')
const rows = ref<EvalRow[]>([])
const invalidRows = ref(0)
const parseError = ref('')

// 管理员自定义本次测评题数与抽样方式
const runLimit = ref<number>(12)
const sampleStrategy = ref<'sequential' | 'random'>('sequential')

// 从当前知识库实时抽题配置（100% 锚定真实已发布知识点）
const dynamicKbId = ref<number | ''>('')
const dynamicCount = ref<number>(12)
const dynamicLoading = ref(false)

function loadPreset(preset: EvalRow[], label: string) {
  resetRun()
  parseError.value = ''
  invalidRows.value = 0
  fileName.value = label
  rows.value = preset.map((r) => ({ ...r }))
  runLimit.value = Math.min(rows.value.length, Math.max(1, runLimit.value || rows.value.length))
  // 载入 12 题默认全跑；载入 60 题默认先给 20 题（管理员可一键切 60/全部）
  if (rows.value.length <= 15) runLimit.value = rows.value.length
  else if (runLimit.value > rows.value.length) runLimit.value = 20
}

function loadStandard12() {
  loadPreset(STANDARD_REGRESSION_QUESTIONS, '标准回归题集（全在库 · 12 题）')
  runLimit.value = STANDARD_REGRESSION_QUESTIONS.length
}

function loadColloquial60() {
  loadPreset(COLLOQUIAL_60_QUESTIONS, '60 题口语评测集（全在库）')
  runLimit.value = Math.min(20, COLLOQUIAL_60_QUESTIONS.length)
}

function cleanKpQuestion(kpTitle: string, docTitle: string): string {
  // 去掉「制度名（第X条）：」前缀，保留核心条款陈述转自然提问
  let core = (kpTitle || '').trim()
  core = core.replace(/^《?[^《》：:（(]{2,40}》?[（(]第[一二三四五六七八九十百千万0-9]+条[)）][：:\s]*/, '')
  core = core.replace(/^第[一二三四五六七八九十百千万0-9]+条[\s、：:]*/, '')
  core = core.replace(/[。；;，,]+$/, '').trim()
  if (core.length > 46) core = core.slice(0, 46)
  if (!core) return `《${docTitle}》中的相关核心监管规定是什么？`
  return `关于「${core}」，现行金融制度有哪些具体规定？`
}

async function generateFromKb() {
  const want = Math.max(1, Math.min(100, Math.floor(Number(dynamicCount.value) || 10)))
  dynamicLoading.value = true
  parseError.value = ''
  try {
    // 1) 获取当前已就绪文档映射 document_id -> title（确保 100% 在库；后端分页上限 le=100）
    const docRes: any = await documentApi.list({
      status: 'ready',
      page: 1,
      size: 100,
      ...(dynamicKbId.value ? { kb_id: dynamicKbId.value } : {}),
    })
    const docMap = new Map<number, string>()
    for (const d of docRes?.items || []) {
      if (d?.id && d?.title) docMap.set(Number(d.id), String(d.title))
    }
    if (!docMap.size) {
      ElMessage.warning('当前所选知识库暂无已就绪制度文档')
      return
    }

    // 2) 拉取多页已发布知识点用于高覆盖随机抽样
    const pool: EvalRow[] = []
    const seen = new Set<string>()
    const probe: any = await kpApi.list({
      status: 'published',
      page: 1,
      size: 100,
      ...(dynamicKbId.value ? { kb_id: dynamicKbId.value } : {}),
    })
    const totalKps = Number(probe?.total || 0)
    const maxPages = Math.max(1, Math.ceil(totalKps / 100))
    const pagesToFetch = new Set<number>([1])
    while (pagesToFetch.size < Math.min(4, maxPages)) {
      pagesToFetch.add(1 + Math.floor(Math.random() * maxPages))
    }

    const allItems: any[] = [...(probe?.items || [])]
    for (const pg of pagesToFetch) {
      if (pg === 1) continue
      const r: any = await kpApi.list({
        status: 'published',
        page: pg,
        size: 100,
        ...(dynamicKbId.value ? { kb_id: dynamicKbId.value } : {}),
      })
      allItems.push(...(r?.items || []))
    }

    // Fisher-Yates 洗牌，确保均匀覆盖不同制度与条款
    for (let i = allItems.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1))
      ;[allItems[i], allItems[j]] = [allItems[j], allItems[i]]
    }

    for (const kp of allItems) {
      const docTitle = docMap.get(Number(kp.primary_document_id))
      const art = String(kp.article_no || '').trim()
      if (!docTitle || !art) continue
      const key = `${docTitle}::${art}`
      if (seen.has(key)) continue
      seen.add(key)
      pool.push({
        id: kp.code || `KP-${kp.id}`,
        kb_id: kp.kb_id ? Number(kp.kb_id) : undefined,
        question: cleanKpQuestion(String(kp.title || kp.content || ''), docTitle),
        doc_title: docTitle,
        article_no: art,
      })
      if (pool.length >= want) break
    }

    if (!pool.length) {
      ElMessage.warning('未能从当前知识库抽取到带条号出处的可评测知识点')
      return
    }
    const kbName = dynamicKbId.value
      ? kbStore.list.find((k) => k.id === dynamicKbId.value)?.name || '指定知识库'
      : '全知识库'
    resetRun()
    invalidRows.value = 0
    fileName.value = `知识库实时抽题（${kbName} · ${pool.length} 题）`
    rows.value = pool
    runLimit.value = pool.length
    ElMessage.success(`已从${kbName}实时抽取 ${pool.length} 道在库评测题`)
  } catch (e: any) {
    ElMessage.error(e?.message || '从知识库抽题失败')
  } finally {
    dynamicLoading.value = false
  }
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
  if (out.length) {
    runLimit.value = out.length
  }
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

// ---------------------------------------------------------------- 测评执行 & 自动生成测评报告
const running = ref(false)
const aborted = ref(false)
const doneCount = ref(0)
const plannedTotal = ref(0)
const results = ref<RowResult[]>([])
const mode = ref<'hybrid' | 'keyword' | 'vector'>('hybrid')
const TOP_K = 10

// 历史自动生成的检索测评报告（持久化至 localStorage）
const evalReports = ref<EvalReport[]>([])
const activeReportId = ref<string>('')
const latestReportId = ref<string>('')

function loadSavedReports() {
  try {
    const raw = localStorage.getItem(REPORT_STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    if (Array.isArray(parsed)) {
      evalReports.value = parsed
      if (!activeReportId.value && parsed.length) {
        activeReportId.value = parsed[0].id
      }
    }
  } catch {
    evalReports.value = []
  }
}

function persistReports() {
  try {
    localStorage.setItem(REPORT_STORAGE_KEY, JSON.stringify(evalReports.value.slice(0, 20)))
  } catch {
    /* 忽略存储空间满等异常 */
  }
}

const activeReport = computed<EvalReport | null>(
  () => evalReports.value.find((r) => r.id === activeReportId.value) || evalReports.value[0] || null,
)

function buildAndSaveReport(): EvalReport | null {
  const m = metrics.value
  if (!m) return null
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  const id = `EVAL-${stamp}`

  const docAgg = new Map<string, EvalDocStat>()
  const missed: EvalReport['missed'] = []
  for (const r of results.value) {
    if (r.rank === -1) continue
    const dt = r.row.doc_title || '未命名制度'
    const cur = docAgg.get(dt) || { doc_title: dt, total: 0, hit1: 0, hit5: 0 }
    cur.total += 1
    if (r.rank === 1) cur.hit1 += 1
    if (r.rank > 0 && r.rank <= 5) cur.hit5 += 1
    docAgg.set(dt, cur)
    if (r.rank === 0 || r.rank > 5) {
      missed.push({
        question: r.row.question,
        doc_title: dt,
        article_no: r.row.article_no,
        top1: r.top1 ? `${r.top1.doc_title || ''} · ${r.top1.article_no || ''}` : '（空召回）',
        latency: r.latency,
      })
    }
  }

  const threshold = 0.8
  const report: EvalReport = {
    id,
    createdAt: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`,
    fileName: fileName.value || '自定义测评集',
    mode: mode.value,
    requestedCount: plannedTotal.value || m.total,
    total: m.total,
    errCount: m.errCount,
    hit1: m.hit1,
    hit3: m.hit3,
    hit5: m.hit5,
    hit10: m.hit10,
    mrr: m.mrr,
    docHit5: m.docHit5,
    emptyRate: m.emptyRate,
    avgMs: m.avgMs,
    pass: m.hit5 >= threshold,
    threshold,
    byDoc: [...docAgg.values()].sort((a, b) => b.total - a.total),
    missed,
  }

  evalReports.value = [report, ...evalReports.value.filter((x) => x.id !== id)].slice(0, 20)
  activeReportId.value = report.id
  latestReportId.value = report.id
  persistReports()
  return report
}

function openLatestReport() {
  if (latestReportId.value) activeReportId.value = latestReportId.value
  tab.value = 'report'
}

function deleteReport(id: string) {
  evalReports.value = evalReports.value.filter((r) => r.id !== id)
  if (activeReportId.value === id) {
    activeReportId.value = evalReports.value[0]?.id || ''
  }
  persistReports()
}

function exportReportMarkdown(rep: EvalReport) {
  const modeLabel = rep.mode === 'hybrid' ? '混合检索' : rep.mode === 'keyword' ? '关键词检索' : '语义检索'
  const lines = [
    `# LexFin 检索测评报告（${rep.id}）`,
    '',
    `- **生成时间**：${rep.createdAt}`,
    `- **测评题集**：${rep.fileName}`,
    `- **检索模式**：${modeLabel}（Top-${TOP_K}）`,
    `- **实测题数**：${rep.total} / ${rep.requestedCount} 题`,
    `- **验收结论**：${rep.pass ? '达标 ✅' : '未达标 ⚠️'}（hit@5 = ${pct(rep.hit5)}，验收阈值 ≥ ${(rep.threshold * 100).toFixed(0)}%）`,
    '',
    '## 核心指标汇总',
    '',
    '| 指标 | 数值 |',
    '| --- | --- |',
    `| 首位命中率 hit@1 | ${pct(rep.hit1)} |`,
    `| 前三命中率 hit@3 | ${pct(rep.hit3)} |`,
    `| 前五命中率 hit@5 | ${pct(rep.hit5)} |`,
    `| 前十命中率 hit@10 | ${pct(rep.hit10)} |`,
    `| 制度命中率 doc hit@5 | ${pct(rep.docHit5)} |`,
    `| MRR | ${rep.mrr.toFixed(3)} |`,
    `| 空召回率 | ${pct(rep.emptyRate)} |`,
    `| 平均耗时 | ${rep.avgMs.toFixed(0)} ms |`,
    '',
    '## 按制度命中率分布',
    '',
    '| 制度名称 | 题数 | hit@1 | hit@5 |',
    '| --- | ---: | ---: | ---: |',
    ...rep.byDoc.map(
      (d) => `| ${d.doc_title} | ${d.total} | ${pct(d.hit1 / d.total)} | ${pct(d.hit5 / d.total)} |`,
    ),
  ]
  if (rep.missed.length) {
    lines.push('', '## 未进 Top-5 错题复盘', '', '| 问题 | 期望条文 | Top-1 实际返回 |', '| --- | --- | --- |')
    for (const m of rep.missed) {
      lines.push(`| ${m.question} | ${m.doc_title} · ${m.article_no} | ${m.top1 || '—'} |`)
    }
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${rep.id}_测评报告.md`
  a.click()
  URL.revokeObjectURL(a.href)
}

function resetRun() {
  results.value = []
  doneCount.value = 0
  plannedTotal.value = 0
  aborted.value = false
  latestReportId.value = ''
}

const effectiveLimit = computed(() => {
  if (!rows.value.length) return 0
  const n = Math.floor(Number(runLimit.value) || rows.value.length)
  return Math.max(1, Math.min(rows.value.length, n))
})

const progressPct = computed(() => {
  const denom = plannedTotal.value || effectiveLimit.value
  return denom ? Math.round((doneCount.value / denom) * 100) : 0
})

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

function pickRunRows(): EvalRow[] {
  const limit = effectiveLimit.value
  if (sampleStrategy.value === 'sequential' || limit >= rows.value.length) {
    return rows.value.slice(0, limit)
  }
  const copy = [...rows.value]
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[copy[i], copy[j]] = [copy[j], copy[i]]
  }
  return copy.slice(0, limit)
}

async function start() {
  if (!rows.value.length) {
    ElMessage.warning('请先载入或上传有效的测评题集')
    return
  }
  const selectedRows = pickRunRows()
  running.value = true
  resetRun()
  plannedTotal.value = selectedRows.length
  for (const row of selectedRows) {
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
  const report = buildAndSaveReport()
  if (aborted.value) {
    ElMessage.info(
      report
        ? `已中止（完成 ${doneCount.value}/${selectedRows.length} 题），已自动保存本次报告 ${report.id}`
        : `已中止，完成 ${doneCount.value}/${selectedRows.length} 题`,
    )
  } else if (report) {
    ElMessage.success(`测评完成！hit@5 ${pct(report.hit5)}，已自动生成测评报告 ${report.id}`)
  } else {
    ElMessage.success('测评完成')
  }
}

onMounted(() => {
  kbStore.ensureLoaded()
  loadSavedReports()
})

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
      <button class="tab" :class="{ active: tab === 'report' }" @click="tab = 'report'">
        测评与准确率报告
        <span v-if="evalReports.length" class="tab-count">{{ evalReports.length }}</span>
      </button>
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

        <div class="preset-btns">
          <el-button plain size="small" :disabled="running" @click="loadStandard12">
            载入标准回归题（12 题 · 全在库）
          </el-button>
          <el-button plain size="small" :disabled="running" @click="loadColloquial60">
            载入 60 题口语评测集
          </el-button>
        </div>

        <div class="kb-gen-box">
          <div class="kb-gen-title">从当前知识库实时抽题（100% 紧贴在库条文）</div>
          <div class="kb-gen-row">
            <el-select v-model="dynamicKbId" size="small" clearable placeholder="全知识库" style="flex: 1" :disabled="running || dynamicLoading">
              <el-option value="" label="全知识库" />
              <el-option v-for="kb in kbStore.list" :key="kb.id" :value="kb.id" :label="kb.name" />
            </el-select>
            <el-input-number
              v-model="dynamicCount"
              size="small"
              :min="1"
              :max="100"
              :step="1"
              controls-position="right"
              style="width: 96px"
              :disabled="running || dynamicLoading"
            />
            <el-button type="primary" plain size="small" :loading="dynamicLoading" :disabled="running" @click="generateFromKb">
              抽题
            </el-button>
          </div>
          <p class="hint" style="margin: 6px 0 0">直接从当前已发布知识点实时抽取指定题数，知识库新增制度后可立即纳入评测。</p>
        </div>

        <el-alert v-if="parseError" :title="parseError" type="error" :closable="false" show-icon />
        <template v-else-if="rows.length">
          <div class="file-summary">
            <el-tag type="success">{{ fileName }}</el-tag>
            <span>共 {{ rows.length }} 题，本次实测 {{ effectiveLimit }} 题</span>
            <span v-if="invalidRows" class="warn-text">，跳过无效 {{ invalidRows }} 行</span>
          </div>
          <div class="preview-box">
            <div v-for="(r, i) in previewRows" :key="i" class="preview-row">
              <div class="preview-q">{{ r.id || `#${i + 1}` }} · {{ r.question }}</div>
              <div class="doc-no">{{ r.doc_title }} · {{ r.article_no }}</div>
            </div>
            <div v-if="rows.length > 3" class="doc-no" style="text-align:center">… 题库共 {{ rows.length }} 题</div>
          </div>
        </template>

        <h3 class="panel-title" style="margin-top: 18px">测评配置</h3>
        <label class="form-label">本次测评题数（可自定义）</label>
        <div class="limit-row">
          <el-input-number
            v-model="runLimit"
            :min="1"
            :max="Math.max(1, rows.length || 100)"
            :step="1"
            step-strictly
            controls-position="right"
            style="width: 120px"
            :disabled="running || !rows.length"
          />
          <div class="limit-chips">
            <button
              v-for="n in [5, 10, 20, 30]"
              :key="n"
              type="button"
              class="limit-chip"
              :class="{ active: rows.length >= n && runLimit === n }"
              :disabled="running || rows.length < n"
              @click="runLimit = n"
            >
              {{ n }} 题
            </button>
            <button
              type="button"
              class="limit-chip"
              :class="{ active: rows.length > 0 && runLimit === rows.length }"
              :disabled="running || !rows.length"
              @click="runLimit = rows.length"
            >
              全部{{ rows.length ? `(${rows.length})` : '' }}
            </button>
          </div>
        </div>

        <label class="form-label">抽题方式</label>
        <el-select v-model="sampleStrategy" style="width: 100%" :disabled="running">
          <el-option value="sequential" label="顺序取前 N 题（结果可稳定复现）" />
          <el-option value="random" label="随机抽取 N 题（泛化抽检）" />
        </el-select>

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
            {{ running ? '测评中…' : `开始测评（${effectiveLimit || 0} 题）` }}
          </el-button>
          <el-button v-if="running" type="danger" plain @click="stop">中止</el-button>
        </div>
      </div>

      <!-- 右：结果 -->
      <div class="panel">
        <h3 class="panel-title">
          <span>测评结果</span>
          <span v-if="metrics && !running" class="result-head-actions">
            <el-button v-if="latestReportId" size="small" type="primary" plain @click="openLatestReport">
              查看测评报告 →
            </el-button>
            <el-button link type="primary" @click="downloadResults">下载 JSON</el-button>
          </span>
        </h3>

        <el-empty v-if="!results.length && !running" description="选择或实时抽取题集并点击「开始测评」后，此处返回结果并自动生成测评报告" />

        <template v-else>
          <div class="run-status">
            <div class="progress-track" style="flex: 1">
              <div class="progress-bar" :class="{ done: !running && !aborted }" :style="{ width: `${progressPct}%` }"></div>
            </div>
            <span class="doc-no">{{ doneCount }}/{{ plannedTotal || effectiveLimit }} 题{{ running ? '，测评中…' : aborted ? '，已中止' : '，已完成 · 已生成报告' }}</span>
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

    <!-- ==================== 测评与准确率报告 ==================== -->
    <template v-else-if="tab === 'report'">
      <!-- 1) 自动生成的检索测评报告区 -->
      <div class="panel" style="margin-bottom: 18px">
        <h3 class="panel-title">
          <span>自动生成的检索测评报告</span>
          <div v-if="activeReport" class="result-head-actions">
            <el-button size="small" type="primary" plain @click="exportReportMarkdown(activeReport)">
              导出 Markdown 报告
            </el-button>
            <el-button size="small" type="danger" link @click="deleteReport(activeReport.id)">
              删除本报告
            </el-button>
          </div>
        </h3>

        <el-empty
          v-if="!evalReports.length"
          description="完成任意一次「检索测评」后，系统将自动在此生成并保存结构化测评报告"
          :image-size="68"
        >
          <el-button type="primary" size="small" @click="tab = 'run'">去运行一次检索测评</el-button>
        </el-empty>

        <template v-else-if="activeReport">
          <div class="report-picker">
            <el-select v-model="activeReportId" style="width: 360px">
              <el-option
                v-for="rep in evalReports"
                :key="rep.id"
                :value="rep.id"
                :label="`${rep.id} · ${rep.fileName}（hit@5 ${pct(rep.hit5)} · ${rep.total}题）`"
              />
            </el-select>
            <span class="doc-no">生成时间：{{ activeReport.createdAt }}</span>
            <el-tag size="small" effect="plain">
              {{ activeReport.mode === 'hybrid' ? '混合检索' : activeReport.mode === 'keyword' ? '关键词检索' : '语义检索' }}
            </el-tag>
          </div>

          <div class="report-hero inner-hero">
            <div>
              <div class="metric-label">Top-5 命中率（hit@5）</div>
              <div class="big-accuracy" :class="activeReport.pass ? 'pass' : 'fail'">{{ pct(activeReport.hit5) }}</div>
              <div class="metric-label">
                验收阈值 ≥ {{ (activeReport.threshold * 100).toFixed(0) }}% ·
                <span :class="activeReport.pass ? 'pass-text' : 'fail-text'">
                  {{ activeReport.pass ? '达标 ✅' : '待优化 ⚠️' }}
                </span>
              </div>
            </div>
            <div class="metric-grid" style="margin: 0; flex: 1; max-width: 680px">
              <div class="metric-card highlight"><div class="metric-num">{{ pct(activeReport.hit1) }}</div><div class="metric-label">hit@1</div></div>
              <div class="metric-card"><div class="metric-num">{{ pct(activeReport.hit3) }}</div><div class="metric-label">hit@3</div></div>
              <div class="metric-card"><div class="metric-num">{{ pct(activeReport.hit10) }}</div><div class="metric-label">hit@10</div></div>
              <div class="metric-card"><div class="metric-num">{{ activeReport.mrr.toFixed(3) }}</div><div class="metric-label">MRR</div></div>
              <div class="metric-card"><div class="metric-num">{{ activeReport.avgMs.toFixed(0) }}ms</div><div class="metric-label">平均耗时</div></div>
              <div class="metric-card"><div class="metric-num">{{ activeReport.total }}</div><div class="metric-label">实测题数</div></div>
            </div>
          </div>

          <div class="report-grid-2">
            <div class="sub-panel">
              <div class="sub-panel-title">按制度命中率分布（hit@5）</div>
              <div v-for="d in activeReport.byDoc" :key="d.doc_title" class="bar-row">
                <span class="bar-label doc-bar-label" :title="d.doc_title">{{ d.doc_title }}</span>
                <span class="bar-track">
                  <span class="bar-fill hit-fill" :style="{ width: `${(d.hit5 / Math.max(1, d.total)) * 100}%` }"></span>
                </span>
                <span class="hit-val">{{ d.hit5 }}/{{ d.total }}</span>
              </div>
            </div>

            <div class="sub-panel">
              <div class="sub-panel-title">
                <span>未进 Top-5 错题复盘（{{ activeReport.missed.length }} 题）</span>
              </div>
              <el-empty v-if="!activeReport.missed.length" description="本次测评全部命中 Top-5 🎉" :image-size="48" />
              <div v-else class="missed-list">
                <div v-for="(m, idx) in activeReport.missed" :key="idx" class="missed-item">
                  <div class="q-cell">{{ m.question }}</div>
                  <div class="doc-no">期望：{{ m.doc_title }} · {{ m.article_no }}</div>
                  <div class="doc-no warn-text">Top-1：{{ m.top1 }}</div>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>

      <!-- 2) 人工复核答案准确率统计（后端 qa_review 批次） -->
      <div class="panel">
        <h3 class="panel-title">人工复核准确率统计（对标 ≥ 85% 答案准确率验收）</h3>
        <div class="page-toolbar" style="margin-bottom: 12px">
          <el-input v-model="statQuery.batch_no" class="filter-item" style="width:200px" placeholder="评测批次号" />
          <el-select v-model="statQuery.target_type" class="filter-item" style="width:140px">
            <el-option v-for="(label, k) in TARGET_TYPES" :key="k" :value="k" :label="label" />
          </el-select>
          <el-button type="primary" :loading="statsLoading" @click="loadStats">
            {{ statsLoading ? '查询中…' : '查询人工批次' }}
          </el-button>
        </div>

        <el-empty v-if="!stats" description="填写后端人工复核批次号后查询（需先在问答人工抽检写入评测记录）" :image-size="56" />

        <template v-else>
          <div class="report-hero inner-hero">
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

          <div style="margin-top: 14px">
            <h4 class="sub-panel-title">错误类型分布</h4>
            <el-empty v-if="!stats.error_type_distribution?.length" description="本批次无错误记录" :image-size="50" />
            <div v-for="e in stats.error_type_distribution" :key="e.error_type" class="bar-row">
              <span class="bar-label">{{ ERROR_TYPES[e.error_type] || e.error_type }}</span>
              <span class="bar-track">
                <span class="bar-fill" :style="{ width: `${(e.count / maxErrorCount) * 100}%` }"></span>
              </span>
              <span>{{ e.count }}</span>
            </div>
          </div>
        </template>
      </div>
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

/* 自定义题数、知识库实时抽题与自动测评报告样式 */
.tab-count {
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 11px;
  font-weight: 700;
}

.preset-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 8px 0 12px;
}

.kb-gen-box {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  margin-bottom: 12px;
}

.kb-gen-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--primary);
  margin-bottom: 8px;
}

.kb-gen-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.limit-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.limit-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.limit-chip {
  padding: 4px 9px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.limit-chip:hover:not(:disabled) {
  border-color: var(--primary);
  color: var(--primary);
}

.limit-chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.limit-chip:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.result-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.report-picker {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  margin-bottom: 14px;
}

.inner-hero {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}

.report-grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px;
}

.sub-panel {
  padding: 14px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
}

.sub-panel-title {
  margin: 0 0 12px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-1);
}

.doc-bar-label {
  width: 170px;
  flex-shrink: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sub-panel .bar-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}

.sub-panel .bar-track {
  flex: 1;
  min-width: 60px;
  height: 8px;
  border-radius: 999px;
  background: var(--surface-3);
  overflow: hidden;
  display: block;
}

.sub-panel .bar-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--success);
}

.missed-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 280px;
  overflow-y: auto;
}

.missed-item {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 3px;
}
</style>

<style scoped>
.grid-preview { margin: 14px 0; font-size: 14px; min-width: 0; }
.grid-preview table { border-collapse: collapse; width: 100%; }
.grid-preview td { padding: 8px; border: 1px solid var(--el-border-color); line-height: 1.6; min-width: 3em; overflow-wrap: anywhere; }
.grid-preview td:has(+ td) { max-width: 38em; }
</style>
