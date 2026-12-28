/**
 * 集中类型定义（契约见 docs/06-后端接口设计.md，与 apifox/FinRAG-collection.json 一一对应）。
 */

// ---------------- 通用 ----------------
export type UserRole = 'admin' | 'editor' | 'viewer'

export interface UserInfo {
  id: number
  username: string
  real_name: string
  role: UserRole
  [key: string]: any
}

export interface LoginResult {
  access_token: string
  token_type: string
  expires_in: number
  user: UserInfo
}

export interface RegisterPayload {
  username: string
  password: string
  real_name: string
  invite_code?: string
  [key: string]: any
}

export interface EditorInviteCodeInfo {
  valid: boolean
  status: 'active' | 'expired' | 'none'
  code: string | null
  created_at: string | null
  expires_at: string | null
  remaining_seconds: number
}

export interface Paginated<T> {
  items: T[]
  total: number
  page: number
  size: number
}

// ---------------- 知识库 ----------------
export interface KbInfo {
  id: number
  code: string
  name: string
  category?: string
  description?: string | null
  status?: string | number
  document_count?: number
  chunk_count?: number
  kp_count?: number
  created_at?: string
  [key: string]: any
}

// ---------------- 文档 ----------------
export type DocStatus = 'pending' | 'parsing' | 'embedding' | 'ready' | 'error' | 'archived'
export type ParseMode = 'text' | 'ocr' | 'mixed'
export type Timeliness = 'current' | 'revised' | 'repealed'

export interface DocItem {
  id: number
  title: string
  doc_no?: string
  kb_id?: number
  category?: string
  timeliness?: Timeliness
  status: DocStatus
  parse_mode?: ParseMode
  page_count?: number
  chunk_count?: number
  remark?: string
  created_at?: string
  updated_at?: string
  [key: string]: any
}

export interface DocChunk {
  id: number
  doc_id?: number
  seq?: number
  article_no?: string
  page_start?: number
  page_end?: number
  raw_content?: string
  char_count?: number
  [key: string]: any
}

/** 文档整篇全文（问答证据面板用） */
export interface DocFulltext {
  document_id: number
  title: string
  doc_no?: string | null
  file_name?: string
  file_ext?: string
  page_count?: number
  chunk_count?: number
  /** 已按「第X条/章/节」切好的自然段 */
  paragraphs?: string[]
  content: string
}

export interface PdfRect {
  x: number
  y: number
  width: number
  height: number
}

/** 原始 PDF 指定页的渲染结果及命中区域（坐标单位为 PDF pt） */
export interface PdfPageView {
  document_id: number
  title: string
  file_name?: string
  requested_page: number
  page_no: number
  page_count: number
  width: number
  height: number
  /** data:image/png;base64,... */
  image: string
  rects: PdfRect[]
  box: PdfRect | null
  match_type: 'exact' | 'fuzzy' | 'article' | 'none'
  match_score: number
}

/** 测评页「PDF 扫描识别」单页结果（OCR 试跑，不落库） */
export interface OcrScanPage {
  page_no: number
  mode: 'text' | 'ocr' | 'mixed' | 'blank'
  used_ocr: boolean
  text: string
  paragraphs: string[]
  text_layer_text: string
  ocr_text: string
  grid?: { clockwise: number; columns: number; rows: { text: string; rowspan: number }[][] } | null
  text_layer_chars: number
  ocr_chars: number
  image_count: number
  image_coverage: number
  char_count: number
  avg_confidence: number | null
  elapsed_ms: number
  warning: string | null
}

export interface OcrScanResult {
  file_name: string
  file_type: 'pdf' | 'image'
  file_size: number
  page_count: number
  start_page: number
  end_page: number
  force_ocr: boolean
  parse_method: ParseMode | 'blank'
  ocr_page_count: number
  text_layer_pages: number
  blank_page_count: number
  image_region_count: number
  total_chars: number
  avg_confidence: number | null
  elapsed_ms: number
  warnings: string[]
  pages: OcrScanPage[]
  engine: string
  ocr_lang: string
  ocr_dpi: number
}

// ---------------- 入库任务 ----------------
export type TaskStatus =
  | 'queued'
  | 'parsing'
  | 'cleaning'
  | 'chunking'
  | 'embedding'
  | 'indexing'
  | 'success'
  | 'failed'

export interface TaskItem {
  task_no: string
  doc_id?: number
  doc_title?: string
  kb_id?: number
  status: TaskStatus
  error_message?: string
  created_at?: string
  updated_at?: string
  [key: string]: any
}

// ---------------- 知识点 ----------------
export type KpStatus = 'draft' | 'published' | 'archived'
export type VerifyStatus = 'unverified' | 'pending' | 'passed' | 'rejected'
export type KpDifficulty = 1 | 2 | 3

export interface KpSource {
  id?: number
  doc_id?: number
  doc_title?: string
  doc_no?: string
  chunk_id?: number
  article_no?: string
  page_start?: number
  page_end?: number
  snippet?: string
  [key: string]: any
}

export interface KnowledgePoint {
  id: number
  code?: string
  title: string
  content: string
  category?: string
  subcategory?: string
  difficulty?: number
  timeliness?: string
  status?: string
  verify_status?: string
  confidence?: number
  kb_id?: number
  keywords?: string[] | string | null
  doc_no?: string | null
  org?: string | null
  article_no?: string | null
  issue_date?: string | null
  sources?: KpSource[]
  updated_at?: string
  [key: string]: any
}

// ---------------- 检索 ----------------
export type RetrieveMode = 'keyword' | 'vector' | 'hybrid'

export interface SearchHit {
  rank: number
  source_type: 'chunk' | 'knowledge_point'
  source_id: number
  title?: string | null
  snippet: string
  /** 命中词高亮后的片段（先转义再插 <em>，可直接 v-html） */
  highlight?: string | null
  /** 完整正文（不截断），供结果卡片「展开全文」使用 */
  content?: string
  /** 完整正文的高亮版；highlight=false 时为 null */
  content_html?: string | null
  /** snippet 是否被 220 字上限截断 */
  truncated?: boolean
  /** chunk 在文档内的序号，用于「查看原文」翻到对应切片页；知识点为 -1 */
  chunk_index?: number
  document_id?: number | null
  doc_title?: string | null
  doc_no?: string | null
  issuing_authority?: string | null
  article_no?: string | null
  page_no?: number | null
  timeliness?: Timeliness | null
  category?: string | null
  score: number
  vector_rank?: number | null
  keyword_rank?: number | null
  [key: string]: any
}

// ---------------- 问答 ----------------
export interface Citation {
  index?: number
  chunk_id?: number
  doc_id?: number
  doc_title?: string
  doc_no?: string
  article_no?: string
  page_start?: number
  page_end?: number
  snippet?: string
  timeliness?: Timeliness
  score?: number
  kb_id?: number
  [key: string]: any
}

export interface RelatedKp {
  id: number
  title?: string
  category?: string
  [key: string]: any
}

// ---------------- 知识点所在条文全文（问答证据面板） ----------------
export interface KpArticleItem {
  chunk_id?: number
  document_id?: number
  doc_title?: string | null
  doc_no?: string | null
  article_no?: string | null
  page_no?: number | null
  content: string
}

export interface KpArticle {
  kp_id: number
  code?: string | null
  title?: string
  article_no?: string | null
  items: KpArticleItem[]
}

export interface QaAskPayload {
  question: string
  session_no?: string
  kb_ids?: number[]
  mode?: RetrieveMode
  top_k?: number
  use_history?: boolean
}

export interface QaMetaEvent {
  session_no?: string
  message_id?: number
  answer_id?: number
  citations?: Citation[]
  related_kps?: RelatedKp[]
  [key: string]: any
}

export interface QaDoneEvent {
  answer?: string
  used_citations?: number[]
  confidence?: number
  latency_ms?: number
  latency_detail?: {
    llm_ttft?: number
    retrieve?: number
    cache?: string
    [key: string]: any
  }
  followup_questions?: string[]
  [key: string]: any
}

export interface ChatMessage {
  id?: number
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
  used_citations?: number[]
  related_kps?: RelatedKp[]
  confidence?: number
  latency_ms?: number
  feedback?: string
  favorited?: boolean
  streaming?: boolean
  stopped?: boolean
  error?: boolean
  [key: string]: any
}

export interface SessionSummary {
  session_no: string
  title?: string
  user_id?: number
  username?: string
  message_count?: number
  last_preview?: string | null
  matched_snippet?: string | null
  last_answer_type?: string | null
  last_active_at?: string | null
  created_at?: string
  updated_at?: string
  [key: string]: any
}

// ---------------- 收藏 / 反馈 ----------------
export interface FavoriteItem {
  id?: number
  message_id: number
  question?: string
  answer?: string
  note?: string
  session_no?: string
  created_at?: string
  [key: string]: any
}

export interface ArticleFavoriteItem {
  id: number
  key: string
  source_type: 'chunk' | 'knowledge_point'
  source_id: number
  document_id?: number | null
  doc_title: string
  doc_no?: string | null
  article_no?: string | null
  page_no?: number | null
  category?: string | null
  timeliness?: string | null
  snippet: string
  note?: string | null
  created_at?: string | null
}

export interface NavBadges {
  my_handled_total: number
  my_latest_reply_at?: string | null
  pending_qa_feedback: number
  pending_suggestions: number
  pending_feedback_total: number
}

export type FeedbackReason = 'inaccurate' | 'incomplete' | 'outdated' | 'wrong_citation' | 'other'
export type FeedbackStatus = 'open' | 'handled' | 'ignored'

export interface FeedbackItem {
  id?: number
  message_id?: number
  session_no?: string | null
  user_id?: number
  username?: string | null
  rating?: number
  type?: 'like' | 'dislike'
  reason?: FeedbackReason
  comment?: string
  question?: string | null
  answer_digest?: string | null
  answer_content?: string | null
  status?: FeedbackStatus
  handled_by?: number | null
  handled_at?: string | null
  handle_note?: string | null
  created_at?: string
  [key: string]: any
}

// ---------------- 近期金融资讯 ----------------
export interface NewsMatchedDoc {
  document_id: number
  title: string
  kb_id: number
  timeliness: string
  category?: string
}

export interface NewsItem {
  id: string
  title: string
  summary: string
  url: string
  source_key: string
  source_name: string
  publisher?: string
  is_official: boolean
  published_at: string
  published_ts: number
  category: 'policy' | 'market'
  category_label: string
  region: 'domestic' | 'overseas'
  region_label: string
  sector?: 'banking' | 'securities' | 'insurance' | 'macro'
  sector_label?: string
  signal_type?: 'revision' | 'penalty' | 'policy' | 'market'
  signal_label?: string
  is_regulation_change?: boolean
  matched_docs?: NewsMatchedDoc[]
  is_favorited?: boolean
  favorited_at?: string | null
}

export interface NewsSourceStatus {
  key: string
  name: string
  ok: boolean
  count: number
  error?: string | null
}

export interface NewsFeed {
  items: NewsItem[]
  total: number
  filtered_total?: number
  updated_at?: string | null
  last_attempt_at?: string | null
  next_refresh_at?: string | null
  refresh_interval_minutes: number
  last_error?: string | null
  sources: NewsSourceStatus[]
  categories: Array<{ key: string; label: string; count: number }>
  regions: Array<{ key: string; label: string; count: number }>
  sectors?: Array<{ key: string; label: string; count: number }>
  signals?: Array<{ key: string; label: string; count: number }>
  notice: string
}

export interface NewsBriefingHighlight {
  news_id: string
  headline: string
  tag: string
  sector_label?: string
  takeaway: string
}

export interface NewsBriefing {
  summary: string
  highlights: NewsBriefingHighlight[]
  hot_keywords: Array<{ word: string; count: number }>
  change_count: number
  generated_at: string
  source: 'llm' | 'rule' | 'empty'
}

export interface NewsRelatedArticle {
  source_type: 'chunk' | 'knowledge_point'
  source_id: number
  document_id?: number | null
  knowledge_point_id?: number | null
  doc_title: string
  doc_no?: string | null
  article_no?: string | null
  page_no?: number | null
  timeliness: string
  category?: string | null
  snippet: string
}

export interface NewsAnalysis {
  news_id: string
  item: NewsItem
  matched_docs: NewsMatchedDoc[]
  related_articles: NewsRelatedArticle[]
  key_points: string[]
  compliance_impact: string
  suggested_questions: string[]
  source: 'llm' | 'rule'
  generated_at: string
}

export interface NewsDraftKpResult {
  knowledge_point_id: number
  code?: string | null
  title: string
  kb_id: number
  kb_name?: string
  status?: string
}

// ---------------- 用户直接提交的意见与建议 ----------------
export type SuggestionCategory = 'feature' | 'content' | 'experience' | 'other'
export type SuggestionStatus = 'open' | 'handled' | 'ignored'

export interface UserSuggestion {
  id: number
  user_id: number
  username?: string | null
  real_name?: string | null
  category: SuggestionCategory
  category_label?: string
  content: string
  status: SuggestionStatus
  handled_by?: number | null
  handled_at?: string | null
  reply?: string | null
  created_at?: string
  updated_at?: string
}
