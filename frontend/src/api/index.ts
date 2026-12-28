/**
 * 后端接口封装（契约见 docs/06-后端接口设计.md，与 apifox/FinRAG-collection.json 一一对应）。
 */
import { request, uploadMultipart, downloadFile } from './http'
import type {
  LoginResult,
  RegisterPayload,
  UserInfo,
  KbInfo,
  DocItem,
  DocFulltext,
  PdfPageView,
  OcrScanResult,
  TaskItem,
  KnowledgePoint,
  KpArticle,
  KpSource,
  QaAskPayload,
  EditorInviteCodeInfo,
  NewsAnalysis,
  NewsBriefing,
  NewsDraftKpResult,
  NewsFeed,
  NewsItem,
  ArticleFavoriteItem,
  NavBadges,
  FeedbackItem,
  UserSuggestion,
} from '../types'

const PREFIX = '/api/v1'

/** 拼接查询串（跳过 undefined/null/''） */
function buildQuery(base: string, params?: Record<string, any>): string {
  if (!params) return base
  const qs = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
  })
  const s = qs.toString()
  return s ? `${base}?${s}` : base
}

// ---------------------------------------------------------------- 认证
export const authApi = {
  login: (username: string, password: string) =>
    request<LoginResult>(`${PREFIX}/auth/login`, { method: 'POST', body: { username, password } }),
  register: (payload: RegisterPayload) =>
    request(`${PREFIX}/auth/register`, { method: 'POST', body: payload }),
  me: () => request<UserInfo>(`${PREFIX}/auth/me`),
  changePassword: (old_password: string, new_password: string) =>
    request(`${PREFIX}/auth/password`, {
      method: 'POST',
      body: { old_password, new_password },
    }),
  logout: () => request(`${PREFIX}/auth/logout`, { method: 'POST' }),
  getEditorInviteCode: () =>
    request<EditorInviteCodeInfo>(`${PREFIX}/auth/editor-invite-code`),
  generateEditorInviteCode: () =>
    request<EditorInviteCodeInfo>(`${PREFIX}/auth/editor-invite-code`, { method: 'POST' }),
}

// ---------------------------------------------------------------- 系统与统计（docs/06 §5.2）
export const systemApi = {
  config: () => request<Record<string, any>>(`${PREFIX}/system/config`),
  health: () => request<Record<string, any>>(`${PREFIX}/health`),
}

export const statsApi = {
  overview: () => request<Record<string, any>>(`${PREFIX}/stats/overview`),
  badges: () => request<NavBadges>(`${PREFIX}/stats/badges`),
}

// ---------------------------------------------------------------- 知识库
export const kbApi = {
  list: () => request<KbInfo[]>(`${PREFIX}/kb`),
  detail: (kbId: number | string) => request<KbInfo>(`${PREFIX}/kb/${kbId}`),
  stats: (kbId: number | string) => request<Record<string, any>>(`${PREFIX}/kb/${kbId}/stats`),
  create: (payload: Partial<KbInfo>) => request(`${PREFIX}/kb`, { method: 'POST', body: payload }),
  update: (kbId: number | string, payload: Partial<KbInfo>) =>
    request(`${PREFIX}/kb/${kbId}`, { method: 'PUT', body: payload }),
  remove: (kbId: number | string) => request(`${PREFIX}/kb/${kbId}`, { method: 'DELETE' }),
}

// ---------------------------------------------------------------- 文档
export const documentApi = {
  list: (params?: Record<string, any>) => request(buildQuery(`${PREFIX}/documents`, params)),
  detail: (docId: number | string) => request<DocItem>(`${PREFIX}/documents/${docId}`),
  update: (docId: number | string, payload: Partial<DocItem>) =>
    request(`${PREFIX}/documents/${docId}`, { method: 'PUT', body: payload }),
  remove: (docId: number | string, hard = false) =>
    request(`${PREFIX}/documents/${docId}?hard=${hard}`, { method: 'DELETE' }),
  reparse: (docId: number | string) =>
    request(`${PREFIX}/documents/${docId}/reparse`, { method: 'POST' }),
  chunks: (docId: number | string, page = 1, size = 20) =>
    request(`${PREFIX}/documents/${docId}/chunks?page=${page}&size=${size}`),
  fulltext: (docId: number | string) =>
    request<DocFulltext>(`${PREFIX}/documents/${docId}/fulltext`),
  pdfPage: (docId: number | string, payload: { page: number; text?: string; article_no?: string }) =>
    request<PdfPageView>(`${PREFIX}/documents/${docId}/pdf-page`, { method: 'POST', body: payload }),
  ocrScanPreview: (formData: FormData) =>
    uploadMultipart<OcrScanResult>(`${PREFIX}/documents/ocr-scan-preview`, formData),
  download: (docId: number | string, name?: string) =>
    downloadFile(`${PREFIX}/documents/${docId}/download`, name || 'download'),
  upload: (formData: FormData, onUploadProgress?: (e: any) => void) =>
    uploadMultipart(`${PREFIX}/documents/upload`, formData, onUploadProgress),
}

// ---------------------------------------------------------------- 入库任务
export const taskApi = {
  detail: (taskNo: string) => request<TaskItem>(`${PREFIX}/tasks/${taskNo}`),
  list: (params: Record<string, any> = {}) => request(buildQuery(`${PREFIX}/tasks`, params)),
}

// ---------------------------------------------------------------- 问答与会话
export const qaApi = {
  ask: (payload: QaAskPayload) => request(`${PREFIX}/qa/ask`, { method: 'POST', body: payload }),
  examples: (params?: { count?: number; kbIds?: number[]; exclude?: string[] }) => {
    const qs = new URLSearchParams()
    if (params?.count) qs.set('count', String(params.count))
    if (params?.kbIds?.length) qs.set('kb_ids', params.kbIds.join(','))
    for (const ex of params?.exclude || []) {
      if (ex) qs.append('exclude', ex)
    }
    const query = qs.toString()
    return request<{ items: string[] }>(`${PREFIX}/qa/examples${query ? `?${query}` : ''}`)
  },
  suggestions: (messageId: number | string, count = 3) =>
    request<{ message_id: number; suggestions: string[]; source?: string }>(
      `${PREFIX}/qa/messages/${messageId}/suggestions?count=${count}`,
      { method: 'POST' },
    ),
  sessions: (page = 1, size = 50, filters?: Record<string, any>) =>
    request(buildQuery(`${PREFIX}/qa/sessions`, { page, size, ...(filters || {}) })),
  sessionDetail: (sessionNo: string) => request(`${PREFIX}/qa/sessions/${sessionNo}`),
  renameSession: (sessionNo: string, title: string) =>
    request<{ session_no: string; title: string }>(`${PREFIX}/qa/sessions/${sessionNo}`, {
      method: 'PATCH',
      body: { title },
    }),
  deleteSession: (sessionNo: string) =>
    request(`${PREFIX}/qa/sessions/${sessionNo}`, { method: 'DELETE' }),
  batchDeleteSessions: (sessionNos: string[]) =>
    request<{ deleted_count: number; deleted_session_nos: string[] }>(
      `${PREFIX}/qa/sessions/batch-delete`,
      { method: 'POST', body: { session_nos: sessionNos } },
    ),
  cacheStats: (topN = 10) => request<any>(`${PREFIX}/qa/cache/stats?top_n=${topN}`),
  clearCache: (params?: { question?: string; include_frequency?: boolean }) =>
    request<any>(
      buildQuery(`${PREFIX}/qa/cache`, {
        question: params?.question || undefined,
        include_frequency: params?.include_frequency ? 'true' : undefined,
      }),
      { method: 'DELETE' },
    ),
  messageDetail: (messageId: number | string) => request(`${PREFIX}/qa/messages/${messageId}`),
}

// ---------------------------------------------------------------- 检索（docs/06 §5.7）
export const retrieveApi = {
  diagnose: (payload: Record<string, unknown>) =>
    request<RetrievalDiagnosis>(`${PREFIX}/retrieve/diagnose`, { method: 'POST', body: payload }),
  retrieve: (payload: Record<string, any>) =>
    request(`${PREFIX}/retrieve`, { method: 'POST', body: payload }),
  search: (params: Record<string, any>) => request(buildQuery(`${PREFIX}/search`, params)),
}

export interface RetrievalDiagnosis {
  code: string
  advice: string
  ranks?: Record<'keyword' | 'vector' | 'hybrid', number | null>
  vectors?: number | null
  expected?: number
}

// ---------------------------------------------------------------- 知识点（docs/06 §5.6）
export const kpApi = {
  list: (params?: Record<string, any>) =>
    request(buildQuery(`${PREFIX}/knowledge-points`, params)),
  create: (payload: Partial<KnowledgePoint>) =>
    request(`${PREFIX}/knowledge-points`, { method: 'POST', body: payload }),
  detail: (id: number | string) => request<KnowledgePoint>(`${PREFIX}/knowledge-points/${id}`),
  update: (id: number | string, payload: Partial<KnowledgePoint>) =>
    request(`${PREFIX}/knowledge-points/${id}`, { method: 'PUT', body: payload }),
  remove: (id: number | string) =>
    request(`${PREFIX}/knowledge-points/${id}`, { method: 'DELETE' }),
  verify: (id: number | string, payload: Record<string, any>) =>
    request(`${PREFIX}/knowledge-points/${id}/verify`, { method: 'POST', body: payload }),
  stats: () => request(`${PREFIX}/knowledge-points/stats`),
  related: (id: number | string) => request(`${PREFIX}/knowledge-points/${id}/related`),
  article: (id: number | string) => request<KpArticle>(`${PREFIX}/knowledge-points/${id}/article`),
  sources: (id: number | string) => request<KpSource[]>(`${PREFIX}/knowledge-points/${id}/sources`),
  importFile: (formData: FormData) => uploadMultipart(`${PREFIX}/knowledge-points/import`, formData),
  exportCsv: (kbId?: number | string) =>
    downloadFile(
      `${PREFIX}/knowledge-points/export${kbId ? `?kb_id=${kbId}` : ''}`,
      'knowledge_points.csv',
    ),
}

// ---------------------------------------------------------------- 收藏（docs/06 §5.10）
export const favoriteApi = {
  list: (page = 1, size = 20, params: { q?: string; only_noted?: boolean } = {}) =>
    request(
      buildQuery(`${PREFIX}/favorites`, {
        page,
        size,
        q: params.q?.trim() || undefined,
        only_noted: params.only_noted ? 'true' : undefined,
      }),
    ),
  add: (messageId: number | string, note?: string) =>
    request(`${PREFIX}/favorites`, { method: 'POST', body: { message_id: messageId, note } }),
  updateNote: (messageId: number | string, note: string) =>
    request(`${PREFIX}/favorites/${messageId}`, { method: 'PUT', body: { note } }),
  remove: (messageId: number | string) =>
    request(`${PREFIX}/favorites/${messageId}`, { method: 'DELETE' }),
}

// ---------------------------------------------------------------- 反馈与人工校验（docs/06 §5.11）
export const feedbackApi = {
  submit: (messageId: number | string, payload: Record<string, any>) =>
    request(`${PREFIX}/qa/messages/${messageId}/feedback`, { method: 'POST', body: payload }),
  remove: (messageId: number | string) =>
    request(`${PREFIX}/qa/messages/${messageId}/feedback`, { method: 'DELETE' }),
  mine: (page = 1, size = 5, status?: string) =>
    request<{
      total: number
      page: number
      size: number
      items: FeedbackItem[]
      status_counts?: Record<string, number>
    }>(buildQuery(`${PREFIX}/qa/feedback/mine`, { page, size, status: status || undefined })),
  list: (params: Record<string, any> = {}) => request(buildQuery(`${PREFIX}/qa/feedback`, params)),
  updateStatus: (feedbackId: number, payload: Record<string, any>) =>
    request(`${PREFIX}/qa/feedback/${feedbackId}`, { method: 'PUT', body: payload }),
  review: (payload: Record<string, any>) =>
    request(`${PREFIX}/qa/reviews`, { method: 'POST', body: payload }),
  reviewStats: (batchNo: string, targetType = 'answer') =>
    request(
      `${PREFIX}/qa/reviews/stats?batch_no=${encodeURIComponent(batchNo)}&target_type=${targetType}`,
  ),
}

// ---------------------------------------------------------------- 近期金融资讯
export const newsApi = {
  feed: (params: {
    category?: string
    q?: string
    region?: string
    sector?: string
    signal?: string
    date?: string
  } = {}) => request<NewsFeed>(buildQuery(`${PREFIX}/news`, params)),
  refresh: () => request<NewsFeed>(`${PREFIX}/news/refresh`, { method: 'POST' }),
  briefing: (force = false) =>
    request<NewsBriefing>(`${PREFIX}/news/briefing${force ? '?force=true' : ''}`),
  analyze: (newsId: string, force = false) =>
    request<NewsAnalysis>(
      `${PREFIX}/news/${encodeURIComponent(newsId)}/analyze${force ? '?force=true' : ''}`,
      { method: 'POST' },
    ),
  draftKp: (newsId: string) =>
    request<NewsDraftKpResult>(`${PREFIX}/news/${encodeURIComponent(newsId)}/draft-kp`, {
      method: 'POST',
    }),
}

export const newsFavoriteApi = {
  list: (
    page = 1,
    size = 10,
    params: { q?: string; category?: string; region?: string } = {},
  ) =>
    request(
      buildQuery(`${PREFIX}/favorites/news`, {
        page,
        size,
        q: params.q?.trim() || undefined,
        category: params.category && params.category !== 'all' ? params.category : undefined,
        region: params.region && params.region !== 'all' ? params.region : undefined,
      }),
    ),
  add: (item: NewsItem) =>
    request(`${PREFIX}/favorites/news`, {
      method: 'POST',
      body: {
        news_id: item.id,
        title: item.title,
        summary: item.summary || '',
        url: item.url,
        source_key: item.source_key || '',
        source_name: item.source_name || '',
        publisher: item.publisher || null,
        is_official: !!item.is_official,
        category: item.category || 'market',
        category_label: item.category_label || '市场资讯',
        region: item.region || 'domestic',
        region_label: item.region_label || '国内',
        published_at: item.published_at || '',
        published_ts: item.published_ts || 0,
      },
    }),
  remove: (newsId: string) =>
    request(`${PREFIX}/favorites/news/${encodeURIComponent(newsId)}`, { method: 'DELETE' }),
}

export const articleFavoriteApi = {
  keys: () => request<{ keys: string[] }>(`${PREFIX}/favorites/articles/keys`),
  list: (
    page = 1,
    size = 12,
    params: { q?: string; source_type?: string } = {},
  ) =>
    request<{ total: number; page: number; size: number; items: ArticleFavoriteItem[] }>(
      buildQuery(`${PREFIX}/favorites/articles`, {
        page,
        size,
        q: params.q?.trim() || undefined,
        source_type:
          params.source_type && params.source_type !== 'all' ? params.source_type : undefined,
      }),
    ),
  add: (payload: {
    source_type: 'chunk' | 'knowledge_point'
    source_id: number
    document_id?: number | null
    doc_title: string
    doc_no?: string | null
    article_no?: string | null
    page_no?: number | null
    category?: string | null
    timeliness?: string | null
    snippet?: string
    note?: string
  }) => request<ArticleFavoriteItem>(`${PREFIX}/favorites/articles`, { method: 'POST', body: payload }),
  updateNote: (sourceType: string, sourceId: number, note: string) =>
    request<ArticleFavoriteItem>(
      `${PREFIX}/favorites/articles/${encodeURIComponent(sourceType)}/${sourceId}`,
      { method: 'PUT', body: { note } },
    ),
  remove: (sourceType: string, sourceId: number) =>
    request(`${PREFIX}/favorites/articles/${encodeURIComponent(sourceType)}/${sourceId}`, {
      method: 'DELETE',
    }),
}

// ---------------------------------------------------------------- 意见建议直通车
export const suggestionApi = {
  create: (payload: { category: string; content: string }) =>
    request<UserSuggestion>(`${PREFIX}/suggestions`, { method: 'POST', body: payload }),
  mine: (page = 1, size = 10, status?: string) =>
    request<{
      total: number
      page: number
      size: number
      items: UserSuggestion[]
      status_counts?: Record<string, number>
    }>(buildQuery(`${PREFIX}/suggestions/mine`, { page, size, status: status || undefined })),
  remove: (id: number) => request(`${PREFIX}/suggestions/${id}`, { method: 'DELETE' }),
  list: (params: Record<string, any> = {}) =>
    request(
      buildQuery(`${PREFIX}/suggestions`, {
        status: params.status,
        category: params.category,
        page: params.page,
        size: params.size,
      }),
    ),
  update: (id: number, payload: { status: string; reply?: string }) =>
    request<UserSuggestion>(`${PREFIX}/suggestions/${id}`, { method: 'PUT', body: payload }),
}
