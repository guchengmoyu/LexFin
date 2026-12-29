<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ZoomIn, Close } from '@element-plus/icons-vue'
import type { ManualVisual } from '../../data/manualDocs'

const props = defineProps<{
  visual: ManualVisual
}>()

const activePin = ref<number | null>(null)
const lightboxOpen = ref(false)

const circled = ['①', '②', '③', '④', '⑤', '⑥', '⑦', '⑧']
function badgeText(idx: number): string {
  return circled[idx] || String(idx + 1)
}

const activeAnnotation = computed(() => {
  if (activePin.value === null || !props.visual.pins) return null
  return props.visual.pins[activePin.value] || null
})

function togglePin(idx: number) {
  activePin.value = activePin.value === idx ? null : idx
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && lightboxOpen.value) {
    lightboxOpen.value = false
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <figure class="mv-card">
    <div class="mv-head">
      <div class="mv-head-left">
        <span class="mv-tag" :class="visual.kind === 'diagram' ? 'is-svg' : 'is-shot'">
          {{ visual.kind === 'diagram' ? '原理 / 结构图解' : '真实界面图解' }}
        </span>
        <span class="mv-title">{{ visual.title }}</span>
      </div>
      <div class="mv-head-right">
        <span v-if="visual.routeHint" class="mv-route">{{ visual.routeHint }}</span>
        <button
          v-if="visual.kind === 'screenshot'"
          type="button"
          class="mv-zoom-btn"
          title="放大查看高清原图"
          @click="lightboxOpen = true"
        >
          <el-icon><ZoomIn /></el-icon>
          <span>大图预览</span>
        </button>
      </div>
    </div>

    <!-- ===================== 模式 1：真实系统截图 + 交互式标注圆点 ===================== -->
    <div v-if="visual.kind === 'screenshot'" class="mv-shot-wrap">
      <div class="mv-shot-stage" @click.self="activePin = null">
        <img
          :src="visual.image"
          :alt="visual.title"
          class="mv-shot-img"
          loading="lazy"
          @click="lightboxOpen = true"
        />
        <button
          v-for="(pin, idx) in visual.pins || []"
          :key="idx"
          type="button"
          class="mv-pin"
          :class="{ active: activePin === idx }"
          :style="{ left: `${pin.x}%`, top: `${pin.y}%` }"
          :title="`${badgeText(idx)} ${pin.label}`"
          @mouseenter="activePin = idx"
          @focus="activePin = idx"
          @click.stop="togglePin(idx)"
        >
          <span class="mv-pin-num">{{ idx + 1 }}</span>
          <span
            v-if="activePin === idx"
            class="mv-pin-pop"
            :class="{
              'align-right': pin.x > 62,
              'align-top': pin.y < 24,
              'align-bottom': pin.y > 76,
            }"
          >
            <strong>{{ badgeText(idx) }} {{ pin.label }}</strong>
            <span>{{ pin.desc }}</span>
          </span>
        </button>
      </div>

      <div v-if="visual.pins?.length" class="mv-pin-legend">
        <div
          v-for="(pin, idx) in visual.pins"
          :key="idx"
          class="mv-legend-item"
          :class="{ active: activePin === idx }"
          @mouseenter="activePin = idx"
          @mouseleave="activePin = null"
          @click="togglePin(idx)"
        >
          <span class="mv-legend-num">{{ idx + 1 }}</span>
          <div class="mv-legend-body">
            <div class="mv-legend-title">{{ pin.label }}</div>
            <div class="mv-legend-desc">{{ pin.desc }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- ===================== 模式 2：定制深林暗金矢量结构图 / 流程图 ===================== -->
    <div v-else class="mv-svg-wrap">
      <!-- 图 1：平台全景能力地图 -->
      <svg
        v-if="visual.diagramId === 'overview'"
        viewBox="0 0 920 380"
        class="mv-svg"
        role="img"
        aria-label="LexFin 平台模块全景与协作架构图"
      >
        <defs>
          <linearGradient id="goldGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#D8AE62" stop-opacity="0.28" />
            <stop offset="100%" stop-color="#D8AE62" stop-opacity="0.06" />
          </linearGradient>
          <linearGradient id="jadeGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#83BFA0" stop-opacity="0.24" />
            <stop offset="100%" stop-color="#83BFA0" stop-opacity="0.05" />
          </linearGradient>
          <marker id="arrowGold" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="#D8AE62" />
          </marker>
          <marker id="arrowJade" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="#83BFA0" />
          </marker>
        </defs>

        <!-- 背景网格 -->
        <rect x="0" y="0" width="920" height="380" rx="10" fill="#101815" />

        <!-- 上层：全员日常工作区 -->
        <rect x="24" y="22" width="872" height="156" rx="8" fill="#16211D" stroke="#31403A" />
        <text x="42" y="48" fill="#D8AE62" font-size="13" font-weight="700">一、日常业务工作台（全员可用：查看者 / 编辑者 / 管理员）</text>

        <!-- 三个核心业务块 -->
        <rect x="42" y="64" width="252" height="96" rx="7" fill="url(#goldGrad)" stroke="#D8AE62" stroke-opacity="0.7" />
        <text x="58" y="88" fill="#EEF1EA" font-size="14" font-weight="700">① 智能问答 &amp; 检索条文</text>
        <text x="58" y="110" fill="#A3B0A8" font-size="12">• 多轮问答 · 角标溯源 · 原文 PDF 定位</text>
        <text x="58" y="129" fill="#A3B0A8" font-size="12">• 混合 / 向量 / 关键词直查原始条文</text>
        <text x="58" y="148" fill="#D8AE62" font-size="11.5">输出：可验证合规结论 + 精准条文依据</text>

        <rect x="334" y="64" width="252" height="96" rx="7" fill="url(#jadeGrad)" stroke="#83BFA0" stroke-opacity="0.7" />
        <text x="350" y="88" fill="#EEF1EA" font-size="14" font-weight="700">② 金融监管情报中心</text>
        <text x="350" y="110" fill="#A3B0A8" font-size="12">• AI 今日监管速览 · 变动 / 罚单预警</text>
        <text x="350" y="129" fill="#A3B0A8" font-size="12">• 30 秒 AI 速读 &amp; 对照本地现行制度</text>
        <text x="350" y="148" fill="#83BFA0" font-size="11.5">联动：一键「带此资讯提问」跳智能问答</text>

        <rect x="626" y="64" width="252" height="96" rx="7" fill="#1D2A25" stroke="#42564E" />
        <text x="642" y="88" fill="#EEF1EA" font-size="14" font-weight="700">③ 个人沉淀与双向反馈</text>
        <text x="642" y="110" fill="#A3B0A8" font-size="12">• 我的收藏（问答 / 条文 / 资讯 + 笔记）</text>
        <text x="642" y="129" fill="#A3B0A8" font-size="12">• 问答历史回溯续聊 · 数据概览</text>
        <text x="642" y="148" fill="#D8AE62" font-size="11.5">闭环：意见反馈直达管理员并实时同步回复</text>

        <!-- 业务块内部连线 -->
        <line x1="294" y1="112" x2="330" y2="112" stroke="#D8AE62" stroke-width="1.6" marker-end="url(#arrowGold)" />
        <line x1="586" y1="112" x2="622" y2="112" stroke="#83BFA0" stroke-width="1.6" marker-end="url(#arrowJade)" />

        <!-- 双向数据流箭头 -->
        <line x1="230" y1="216" x2="230" y2="184" stroke="#83BFA0" stroke-width="2" marker-end="url(#arrowJade)" />
        <text x="242" y="204" fill="#83BFA0" font-size="11.5">提供 30+ 制度原件、切片向量与结构化知识点</text>
        <line x1="690" y1="180" x2="690" y2="212" stroke="#D8AE62" stroke-width="2" marker-end="url(#arrowGold)" />
        <text x="702" y="204" fill="#D8AE62" font-size="11.5">点踩纠错与意见反哺治理</text>

        <!-- 下层：知识库治理与运维中台 -->
        <rect x="24" y="218" width="872" height="140" rx="8" fill="#151E1B" stroke="#31403A" stroke-dasharray="5 4" />
        <text x="42" y="244" fill="#83BFA0" font-size="13" font-weight="700">二、知识治理与运维中台（编辑者 / 管理员专属）</text>

        <rect x="42" y="258" width="265" height="84" rx="6" fill="#1B2622" stroke="#31403A" />
        <text x="56" y="280" fill="#EEF1EA" font-size="13" font-weight="600">④ 文档管理 &amp; 知识库</text>
        <text x="56" y="300" fill="#A3B0A8" font-size="11.5">上传 PDF/Word → 自动切片与 OCR</text>
        <text x="56" y="318" fill="#A3B0A8" font-size="11.5">实时追踪入库任务 · 知识库增删统计</text>
        <text x="56" y="334" fill="#83BFA0" font-size="11">变更后自动失效旧问答缓存</text>

        <rect x="328" y="258" width="265" height="84" rx="6" fill="#1B2622" stroke="#31403A" />
        <text x="342" y="280" fill="#EEF1EA" font-size="13" font-weight="600">⑤ 知识点库 &amp; 质量测评</text>
        <text x="342" y="300" fill="#A3B0A8" font-size="11.5">条文拆解为结构化考点 · 人工校验发布</text>
        <text x="342" y="318" fill="#A3B0A8" font-size="11.5">批量导入导出 · hit@k 检索准确率评测</text>
        <text x="342" y="334" fill="#83BFA0" font-size="11">OCR 扫描件独立试跑验证</text>

        <rect x="614" y="258" width="264" height="84" rx="6" fill="#1B2622" stroke="#31403A" />
        <text x="628" y="280" fill="#EEF1EA" font-size="13" font-weight="600">⑥ 反馈处理 &amp; 管理员界面</text>
        <text x="628" y="300" fill="#A3B0A8" font-size="11.5">侧边栏待处理徽标 · 处理回复同步用户</text>
        <text x="628" y="318" fill="#A3B0A8" font-size="11.5">系统健康监测 · 编辑邀请码（1 天有效）</text>
        <text x="628" y="334" fill="#D8AE62" font-size="11">热点问答缓存监控与一键失效</text>
      </svg>

      <!-- 图 2：RAG 智能问答全链路流程图 -->
      <svg
        v-else-if="visual.diagramId === 'rag-pipeline'"
        viewBox="0 0 920 320"
        class="mv-svg"
        role="img"
        aria-label="智能问答 RAG 检索与溯源流程图"
      >
        <defs>
          <marker id="arrG" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="#D8AE62" />
          </marker>
          <marker id="arrJ" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="#83BFA0" />
          </marker>
        </defs>
        <rect x="0" y="0" width="920" height="320" rx="10" fill="#101815" />

        <!-- 快车道标注 -->
        <rect x="210" y="18" width="510" height="58" rx="7" fill="#1B2A23" stroke="#83BFA0" stroke-dasharray="4 3" />
        <text x="228" y="40" fill="#83BFA0" font-size="12.5" font-weight="700">⚡ 高频热点缓存快车道（命中时约 90ms 首字返回）</text>
        <text x="228" y="60" fill="#A3B0A8" font-size="11.5">同一合规问题累计达到阈值自动晋升缓存；知识库文档变更时自动失效，绝不返回过期法条</text>

        <!-- 主链路 5 节点 -->
        <g transform="translate(24, 118)">
          <rect width="150" height="106" rx="8" fill="#1A2421" stroke="#D8AE62" />
          <text x="14" y="26" fill="#D8AE62" font-size="12" font-weight="700">STEP 1 · 提问输入</text>
          <text x="14" y="48" fill="#EEF1EA" font-size="12.5" font-weight="600">多轮上下文理解</text>
          <text x="14" y="68" fill="#A3B0A8" font-size="11">指代消解与口语补全</text>
          <text x="14" y="86" fill="#A3B0A8" font-size="11">支持限定 1~5 个知识库</text>
        </g>

        <g transform="translate(204, 118)">
          <rect width="156" height="106" rx="8" fill="#1A2421" stroke="#42564E" />
          <text x="14" y="26" fill="#83BFA0" font-size="12" font-weight="700">STEP 2 · 双路召回</text>
          <text x="14" y="48" fill="#EEF1EA" font-size="12.5" font-weight="600">向量 + 关键词并发</text>
          <text x="14" y="68" fill="#A3B0A8" font-size="11">Milvus 语义 + BM25</text>
          <text x="14" y="86" fill="#A3B0A8" font-size="11">同步覆盖切片与知识点</text>
        </g>

        <g transform="translate(390, 118)">
          <rect width="156" height="106" rx="8" fill="#1A2421" stroke="#42564E" />
          <text x="14" y="26" fill="#83BFA0" font-size="12" font-weight="700">STEP 3 · 竞速重排</text>
          <text x="14" y="48" fill="#EEF1EA" font-size="12.5" font-weight="600">精排与相关性门槛</text>
          <text x="14" y="68" fill="#A3B0A8" font-size="11">本地 BGE 与云端竞速</text>
          <text x="14" y="86" fill="#A3B0A8" font-size="11">不相关问题前置拒答</text>
        </g>

        <g transform="translate(576, 118)">
          <rect width="156" height="106" rx="8" fill="#1A2421" stroke="#D8AE62" />
          <text x="14" y="26" fill="#D8AE62" font-size="12" font-weight="700">STEP 4 · 流式生成</text>
          <text x="14" y="48" fill="#EEF1EA" font-size="12.5" font-weight="600">强制绑定引用角标</text>
          <text x="14" y="68" fill="#A3B0A8" font-size="11">SSE 实时打字机输出</text>
          <text x="14" y="86" fill="#A3B0A8" font-size="11">每句结论标 [1][2] 依据</text>
        </g>

        <g transform="translate(762, 118)">
          <rect width="134" height="106" rx="8" fill="#1E2B24" stroke="#83BFA0" />
          <text x="14" y="26" fill="#83BFA0" font-size="12" font-weight="700">STEP 5 · 交付结果</text>
          <text x="14" y="48" fill="#EEF1EA" font-size="12.5" font-weight="600">溯源 + 追问闭环</text>
          <text x="14" y="68" fill="#A3B0A8" font-size="11">可信度评分 + 原文定位</text>
          <text x="14" y="86" fill="#A3B0A8" font-size="11">猜你想问 + 收藏/反馈</text>
        </g>

        <!-- 连线 -->
        <line x1="174" y1="171" x2="200" y2="171" stroke="#D8AE62" stroke-width="1.8" marker-end="url(#arrG)" />
        <line x1="360" y1="171" x2="386" y2="171" stroke="#83BFA0" stroke-width="1.8" marker-end="url(#arrJ)" />
        <line x1="546" y1="171" x2="572" y2="171" stroke="#83BFA0" stroke-width="1.8" marker-end="url(#arrJ)" />
        <line x1="732" y1="171" x2="758" y2="171" stroke="#D8AE62" stroke-width="1.8" marker-end="url(#arrG)" />

        <!-- 快车道连接线 -->
        <path d="M 99 118 L 99 47 L 204 47" fill="none" stroke="#83BFA0" stroke-width="1.6" stroke-dasharray="4 3" marker-end="url(#arrJ)" />
        <path d="M 720 47 L 829 47 L 829 112" fill="none" stroke="#83BFA0" stroke-width="1.6" stroke-dasharray="4 3" marker-end="url(#arrJ)" />

        <!-- 底部拒答分支提示 -->
        <rect x="24" y="250" width="872" height="48" rx="6" fill="#18201D" stroke="#31403A" />
        <text x="42" y="271" fill="#D8AE62" font-size="12" font-weight="600">安全护栏说明：</text>
        <text x="132" y="271" fill="#A3B0A8" font-size="12">若知识库无相关依据，系统会主动提示“根据现有知识库，暂未检索到相关规定”而非编造条文，避免合规误导。</text>
        <text x="42" y="289" fill="#7A8A80" font-size="11.5">小提示：普通用户界面隐藏底层检索耗时与模型名；管理员界面会额外展开「耗时明细」用于性能诊断。</text>
      </svg>

      <!-- 图 3：角色与权限边界矩阵图 -->
      <svg
        v-else-if="visual.diagramId === 'roles'"
        viewBox="0 0 920 330"
        class="mv-svg"
        role="img"
        aria-label="LexFin 三级角色与模块访问权限图"
      >
        <rect x="0" y="0" width="920" height="330" rx="10" fill="#101815" />

        <!-- 查看者 -->
        <g transform="translate(24, 24)">
          <rect width="276" height="282" rx="8" fill="#17221E" stroke="#42564E" />
          <rect width="276" height="46" rx="8" fill="#20302A" />
          <text x="18" y="29" fill="#EEF1EA" font-size="14.5" font-weight="700">① 查看者（viewer）</text>
          <text x="18" y="68" fill="#83BFA0" font-size="12">注册即默认获得 · 日常合规查询</text>
          <text x="18" y="96" fill="#D4DCD5" font-size="12">✓ 智能问答（含角标溯源与原文查看）</text>
          <text x="18" y="120" fill="#D4DCD5" font-size="12">✓ 检索条文（含条文收藏与一键追问）</text>
          <text x="18" y="144" fill="#D4DCD5" font-size="12">✓ 金融资讯（AI 速览 / 速读 / 收藏）</text>
          <text x="18" y="168" fill="#D4DCD5" font-size="12">✓ 我的收藏 / 个人问答历史</text>
          <text x="18" y="192" fill="#D4DCD5" font-size="12">✓ 个人数据概览 / 意见反馈与进度追踪</text>
          <line x1="18" y1="212" x2="258" y2="212" stroke="#31403A" />
          <text x="18" y="236" fill="#7A8A80" font-size="11.5">✕ 不可修改文档、知识库与知识点</text>
          <text x="18" y="258" fill="#7A8A80" font-size="11.5">✕ 隐藏问答耗时明细与底层模型信息</text>
        </g>

        <!-- 编辑者 -->
        <g transform="translate(322, 24)">
          <rect width="276" height="282" rx="8" fill="#172420" stroke="#83BFA0" />
          <rect width="276" height="46" rx="8" fill="#1F362C" />
          <text x="18" y="29" fill="#83BFA0" font-size="14.5" font-weight="700">② 编辑者（editor）</text>
          <text x="18" y="68" fill="#D8AE62" font-size="12">凭编辑邀请码注册 · 知识库运营</text>
          <text x="18" y="96" fill="#83BFA0" font-size="12" font-weight="600">包含查看者全部能力，并新增：</text>
          <text x="18" y="122" fill="#EEF1EA" font-size="12">✓ 文档管理（上传 / 重解析 / 删除）</text>
          <text x="18" y="146" fill="#EEF1EA" font-size="12">✓ 知识库管理 &amp; 入库任务监控</text>
          <text x="18" y="170" fill="#EEF1EA" font-size="12">✓ 知识点库（增删改 / 导入导出 / 校验）</text>
          <text x="18" y="194" fill="#EEF1EA" font-size="12">✓ 资讯「一键转知识点草稿」</text>
          <text x="18" y="218" fill="#EEF1EA" font-size="12">✓ 质量测评（检索 / OCR）与反馈处理</text>
          <line x1="18" y1="236" x2="258" y2="236" stroke="#31403A" />
          <text x="18" y="260" fill="#7A8A80" font-size="11.5">✕ 不可进入「管理员界面」或清缓存</text>
        </g>

        <!-- 管理员 -->
        <g transform="translate(620, 24)">
          <rect width="276" height="282" rx="8" fill="#1D231C" stroke="#D8AE62" />
          <rect width="276" height="46" rx="8" fill="#352D1E" />
          <text x="18" y="29" fill="#D8AE62" font-size="14.5" font-weight="700">③ 管理员（admin）</text>
          <text x="18" y="68" fill="#D8AE62" font-size="12">系统最高权限 · 全局监控与配置</text>
          <text x="18" y="96" fill="#D8AE62" font-size="12" font-weight="600">包含编辑者全部能力，并新增：</text>
          <text x="18" y="122" fill="#EEF1EA" font-size="12">✓ 管理员界面（系统健康 / 运行配置）</text>
          <text x="18" y="146" fill="#EEF1EA" font-size="12">✓ 生成与重置「编辑邀请码」（1 天有效）</text>
          <text x="18" y="170" fill="#EEF1EA" font-size="12">✓ 热点问答缓存监控与按条/全量失效</text>
          <text x="18" y="194" fill="#EEF1EA" font-size="12">✓ 全站数据概览 &amp; 跨用户历史只读回看</text>
          <text x="18" y="218" fill="#EEF1EA" font-size="12">✓ 问答页展开「耗时明细 / 模型名称」</text>
          <line x1="18" y1="236" x2="258" y2="236" stroke="#4A3F28" />
          <text x="18" y="260" fill="#D8AE62" font-size="11.5">★ 负责全站质量兜底与性能巡检</text>
        </g>
      </svg>

      <!-- 图 4：高质量提问公式图解 -->
      <svg
        v-else-if="visual.diagramId === 'prompt-formula'"
        viewBox="0 0 920 260"
        class="mv-svg"
        role="img"
        aria-label="金融制度高质量提问公式"
      >
        <rect x="0" y="0" width="920" height="260" rx="10" fill="#101815" />
        <text x="28" y="38" fill="#D8AE62" font-size="14" font-weight="700">黄金提问公式：业务主体 + 监管指标 / 条文主题 + 具体问题（口径 / 阈值 / 条件）</text>

        <g transform="translate(28, 58)">
          <rect width="268" height="74" rx="7" fill="#1B2823" stroke="#83BFA0" />
          <text x="16" y="26" fill="#83BFA0" font-size="12" font-weight="700">① 业务主体 / 制度范围</text>
          <text x="16" y="50" fill="#EEF1EA" font-size="13">商业银行 / 证券公司 / 保险机构</text>
          <text x="16" y="66" fill="#7A8A80" font-size="11">例：资产规模 2000 亿元以下的商业银行</text>
        </g>

        <text x="307" y="102" fill="#D8AE62" font-size="22" font-weight="700">+</text>

        <g transform="translate(330, 58)">
          <rect width="268" height="74" rx="7" fill="#1B2823" stroke="#D8AE62" />
          <text x="16" y="26" fill="#D8AE62" font-size="12" font-weight="700">② 核心指标或法规名称</text>
          <text x="16" y="50" fill="#EEF1EA" font-size="13">优质流动性资产充足率 / 强制搭售</text>
          <text x="16" y="66" fill="#7A8A80" font-size="11">例：《保险销售行为管理办法》</text>
        </g>

        <text x="609" y="102" fill="#D8AE62" font-size="22" font-weight="700">+</text>

        <g transform="translate(632, 58)">
          <rect width="260" height="74" rx="7" fill="#1B2823" stroke="#83BFA0" />
          <text x="16" y="26" fill="#83BFA0" font-size="12" font-weight="700">③ 想要明确的结果维度</text>
          <text x="16" y="50" fill="#EEF1EA" font-size="13">最低要求 / 计算公式 / 例外情形</text>
          <text x="16" y="66" fill="#7A8A80" font-size="11">例：最低监管标准与报送频率是什么？</text>
        </g>

        <!-- 对比卡片 -->
        <rect x="28" y="156" width="420" height="82" rx="7" fill="#231919" stroke="#E07A7A" stroke-opacity="0.55" />
        <text x="44" y="180" fill="#E07A7A" font-size="12.5" font-weight="700">✕ 模糊问法（容易范围过宽或触发拒答）</text>
        <text x="44" y="203" fill="#D4DCD5" font-size="12.5">“资本要求是多少？” / “怎么合规？” / “帮我推荐一只股票”</text>
        <text x="44" y="224" fill="#A3B0A8" font-size="11.5">缺少机构类型与具体指标，或超出金融监管制度范围</text>

        <rect x="472" y="156" width="420" height="82" rx="7" fill="#182721" stroke="#83BFA0" stroke-opacity="0.65" />
        <text x="488" y="180" fill="#83BFA0" font-size="12.5" font-weight="700">✓ 精准问法（高可信度命中 + 完整角标溯源）</text>
        <text x="488" y="203" fill="#EEF1EA" font-size="12.5">“《商业银行资本管理办法》核心一级资本充足率最低要求？”</text>
        <text x="488" y="224" fill="#A3B0A8" font-size="11.5">一次定位核心条文，并支持顺着「猜你想问」追问适用例外</text>
      </svg>
    </div>

    <figcaption v-if="visual.caption" class="mv-caption">
      {{ visual.caption }}
    </figcaption>
  </figure>

  <!-- 全屏高清灯箱 -->
  <Teleport to="body">
    <div v-if="lightboxOpen && visual.kind === 'screenshot'" class="mv-lightbox" @click.self="lightboxOpen = false">
      <div class="mv-lightbox-panel">
        <div class="mv-lightbox-bar">
          <div>
            <strong>{{ visual.title }}</strong>
            <span v-if="visual.routeHint" class="mv-route" style="margin-left: 10px">{{ visual.routeHint }}</span>
          </div>
          <button type="button" class="mv-lightbox-close" @click="lightboxOpen = false">
            <el-icon><Close /></el-icon>
            <span>关闭 (Esc)</span>
          </button>
        </div>
        <div class="mv-lightbox-body">
          <div class="mv-shot-stage">
            <img :src="visual.image" :alt="visual.title" class="mv-shot-img" />
            <button
              v-for="(pin, idx) in visual.pins || []"
              :key="idx"
              type="button"
              class="mv-pin"
              :class="{ active: activePin === idx }"
              :style="{ left: `${pin.x}%`, top: `${pin.y}%` }"
              @mouseenter="activePin = idx"
              @click.stop="togglePin(idx)"
            >
              <span class="mv-pin-num">{{ idx + 1 }}</span>
            </button>
          </div>
          <div v-if="activeAnnotation" class="mv-lightbox-tip">
            <strong>{{ activeAnnotation.label }}：</strong>{{ activeAnnotation.desc }}
          </div>
          <div v-if="visual.pins?.length" class="mv-pin-legend compact">
            <div
              v-for="(pin, idx) in visual.pins"
              :key="idx"
              class="mv-legend-item"
              :class="{ active: activePin === idx }"
              @mouseenter="activePin = idx"
              @click="togglePin(idx)"
            >
              <span class="mv-legend-num">{{ idx + 1 }}</span>
              <div class="mv-legend-body">
                <div class="mv-legend-title">{{ pin.label }}</div>
                <div class="mv-legend-desc">{{ pin.desc }}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.mv-card {
  margin: 16px 0 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
  overflow: hidden;
  box-shadow: var(--shadow);
}

.mv-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}

.mv-head-left,
.mv-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mv-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 4px;
}

.mv-tag.is-shot {
  background: var(--primary-soft);
  color: var(--primary);
  border: 1px solid rgba(216, 174, 98, 0.35);
}

.mv-tag.is-svg {
  background: var(--success-soft);
  color: var(--success);
  border: 1px solid rgba(131, 191, 160, 0.35);
}

.mv-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}

.mv-route {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  color: var(--text-3);
  background: var(--bg);
  padding: 2px 7px;
  border-radius: 4px;
  border: 1px solid var(--border);
}

.mv-zoom-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 4px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.16s ease;
}

.mv-zoom-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.mv-shot-wrap {
  padding: 14px;
  background: #0e1512;
}

.mv-shot-stage {
  position: relative;
  border-radius: 6px;
  overflow: visible;
  border: 1px solid var(--border);
  background: #0c1210;
}

.mv-shot-img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 6px;
  cursor: zoom-in;
}

.mv-pin {
  position: absolute;
  transform: translate(-50%, -50%);
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 2px solid #0c1210;
  background: var(--primary);
  color: var(--primary-ink);
  font-weight: 700;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  box-shadow: 0 0 0 3px rgba(216, 174, 98, 0.35), 0 4px 12px rgba(0, 0, 0, 0.6);
  transition: transform 0.18s ease, box-shadow 0.18s ease, background 0.18s ease;
  z-index: 4;
  padding: 0;
}

.mv-pin:hover,
.mv-pin.active {
  transform: translate(-50%, -50%) scale(1.18);
  background: #f0c97e;
  box-shadow: 0 0 0 5px rgba(216, 174, 98, 0.5), 0 6px 16px rgba(0, 0, 0, 0.72);
  z-index: 12;
}

.mv-pin-pop {
  position: absolute;
  left: 32px;
  top: 50%;
  transform: translateY(-50%);
  min-width: 210px;
  max-width: 280px;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(16, 24, 21, 0.96);
  border: 1px solid var(--primary);
  color: var(--text-1);
  text-align: left;
  box-shadow: var(--shadow-lg);
  pointer-events: none;
  display: flex;
  flex-direction: column;
  gap: 3px;
  line-height: 1.45;
}

.mv-pin-pop.align-right {
  left: auto;
  right: 32px;
}

.mv-pin-pop.align-top {
  top: -2px;
  transform: none;
}

.mv-pin-pop.align-bottom {
  top: auto;
  bottom: -2px;
  transform: none;
}

.mv-pin-pop strong {
  font-size: 12.5px;
  color: var(--primary);
}

.mv-pin-pop span {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--text-2);
}

.mv-pin-legend {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.mv-legend-item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface);
  border: 1px solid var(--border);
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.mv-legend-item:hover,
.mv-legend-item.active {
  border-color: var(--primary);
  background: rgba(216, 174, 98, 0.08);
}

.mv-legend-num {
  flex-shrink: 0;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--primary-soft);
  border: 1px solid rgba(216, 174, 98, 0.5);
  color: var(--primary);
  font-size: 11.5px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}

.mv-legend-item.active .mv-legend-num {
  background: var(--primary);
  color: var(--primary-ink);
}

.mv-legend-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-1);
  margin-bottom: 2px;
}

.mv-legend-desc {
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.45;
}

.mv-svg-wrap {
  padding: 14px;
  background: #0e1512;
}

.mv-svg {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 6px;
  border: 1px solid var(--border);
}

.mv-caption {
  padding: 9px 14px;
  font-size: 12px;
  color: var(--text-3);
  border-top: 1px solid var(--border);
  background: var(--surface);
  line-height: 1.5;
}

/* 灯箱 */
.mv-lightbox {
  position: fixed;
  inset: 0;
  z-index: 2600;
  background: rgba(6, 10, 8, 0.84);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.mv-lightbox-panel {
  width: min(1240px, 96vw);
  max-height: 92vh;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: var(--shadow-lg);
}

.mv-lightbox-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
  color: var(--text-1);
}

.mv-lightbox-close {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 11px;
  border-radius: 5px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-1);
  font-size: 12px;
  cursor: pointer;
}

.mv-lightbox-close:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.mv-lightbox-body {
  padding: 16px;
  overflow: auto;
  background: #0d1411;
}

.mv-lightbox-tip {
  margin-top: 10px;
  padding: 8px 12px;
  border-radius: 6px;
  background: var(--primary-soft);
  border: 1px solid rgba(216, 174, 98, 0.35);
  color: var(--text-1);
  font-size: 12.5px;
}

.mv-pin-legend.compact {
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
}
</style>
