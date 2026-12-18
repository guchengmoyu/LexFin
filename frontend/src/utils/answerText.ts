/**
 * 答案正文的轻量排版（渲染前统一处理，纯文本，不引入 Markdown 依赖）。
 *
 * 背景：模型偶尔会在答案里带 Markdown 强调标记（如 `**结论：**`、`### 标题`、
 * `- 要点`），而聊天区按纯文本渲染，这些符号会原样显示成 `*`、`#`。
 * 后端与缓存保留原文（导出、评测要用），展示层在渲染前统一转成片段：
 *   - `**加粗**` / `__加粗__`  → strong 片段（不再显示 `*`）
 *   - 标题 `#`、引用 `>`、列表 `-`/`*`/`+`、分隔线 → 去掉标记、保留文字
 *   - 引用角标 `[n]` → badge 片段（由各页面决定是否可点击）
 * 流式输出末尾可能只有半个 `**`，这里一并隐藏，避免打字过程里闪出星号。
 */

export interface AnswerSegment {
  /** 文本内容（badge 片段为空串） */
  text: string
  /** 是否加粗（来自 **...** 或 __...__） */
  strong?: boolean
  /** 引用角标编号（来自 [n]） */
  badge?: number
}

/** 引用角标：与后端 citation.resolve 的 `[n]` 约定一致（n 最多两位） */
const CITATION_RE = /(\[\d{1,2}\])/g
/** 成对的加粗标记；正文允许换行，所以用 [\s\S] */
const BOLD_RE = /\*\*([\s\S]+?)\*\*|__([\s\S]+?)__/g

/**
 * 去掉块级标记：代码围栏、分隔线、标题、引用、列表符号。
 * 只处理行首，避免误伤正文里的 `*`（如数值或脚注）。
 */
function stripBlockMarks(text: string): string {
  return text
    .replace(/^[ \t]*```[^\n]*$/gm, '') // ``` 代码围栏
    .replace(/^[ \t]*([-*_])[ \t]*\1[ \t]*\1[ \t]*$/gm, '') // --- / *** / ___
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '') // ### 标题
    .replace(/^[ \t]*>[ \t]?/gm, '') // > 引用
    .replace(/^([ \t]*)[-*+][ \t]+/gm, '$1• ') // - / * / + 列表 → 圆点
}

/** 去掉行内剩余的标记符号（已配对的加粗在 inlineSegments 里单独处理） */
function cleanInline(text: string): string {
  return text
    .replace(/`+/g, '') // 行内代码反引号
    .replace(/\*\*/g, '') // 落单的 **
    .replace(/~~/g, '') // 删除线
}

/** 加粗片段内部：`***重点***` 这类粗斜体，去掉紧贴边界的单星号 */
function cleanStrong(text: string): string {
  return cleanInline(text)
    .replace(/^\*+/, '')
    .replace(/\*+$/, '')
}

function inlineSegments(text: string): AnswerSegment[] {
  const out: AnswerSegment[] = []
  let last = 0
  BOLD_RE.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = BOLD_RE.exec(text))) {
    if (m.index > last) out.push({ text: cleanInline(text.slice(last, m.index)) })
    const body = m[1] !== undefined ? m[1] : m[2] || ''
    out.push({ text: cleanStrong(body), strong: true })
    last = m.index + m[0].length
  }
  if (last < text.length) out.push({ text: cleanInline(text.slice(last)) })
  return out
}

/** 合并相邻同类片段，并隐藏流式输出末尾的半截标记 */
function tidy(segments: AnswerSegment[]): AnswerSegment[] {
  const out: AnswerSegment[] = []
  for (const seg of segments) {
    const prev = out[out.length - 1]
    if (
      seg.badge === undefined &&
      prev &&
      prev.badge === undefined &&
      Boolean(prev.strong) === Boolean(seg.strong)
    ) {
      prev.text += seg.text
      continue
    }
    out.push({ ...seg })
  }
  const last = out[out.length - 1]
  if (last && last.badge === undefined) {
    // 末尾可能只收到 `**` / `__` 的前半截，先不显示
    last.text = last.text.replace(/\*+$/, '').replace(/_{1,2}$/, '')
  }
  return out.filter((s) => s.badge !== undefined || s.text !== '')
}

/**
 * 把答案原文切成可直接渲染的片段：文本 / 加粗 / 引用角标。
 * 对 `null`、空串返回空数组，调用方无需额外判断。
 */
export function parseAnswer(content: string | null | undefined): AnswerSegment[] {
  const raw = stripBlockMarks(String(content ?? ''))
  if (!raw) return []
  const segments: AnswerSegment[] = []
  for (const piece of raw.split(CITATION_RE)) {
    if (!piece) continue
    const cite = /^\[(\d{1,2})\]$/.exec(piece)
    if (cite) {
      segments.push({ text: '', badge: Number(cite[1]) })
      continue
    }
    segments.push(...inlineSegments(piece))
  }
  return tidy(segments)
}

/** 纯文本版本（用于摘要、列表预览等不能分段渲染的地方） */
export function plainAnswer(content: string | null | undefined): string {
  return parseAnswer(content)
    .map((seg) => (seg.badge !== undefined ? `[${seg.badge}]` : seg.text))
    .join('')
}
