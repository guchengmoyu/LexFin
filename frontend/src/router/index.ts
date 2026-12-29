import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'

declare module 'vue-router' {
  interface RouteMeta {
    requiresAuth?: boolean
    roles?: string[]
  }
}

/**
 * 路由与权限（docs/07 §2 §9，history 模式）。
 * meta.roles：仅这些角色可访问；未声明则登录即可。
 */
const routes: RouteRecordRaw[] = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue') },
  {
    path: '/chat',
    name: 'chat',
    component: () => import('../views/ChatView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/chat/:sessionNo',
    name: 'chat-session',
    component: () => import('../views/ChatView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/search',
    name: 'search',
    component: () => import('../views/SearchView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/news',
    name: 'news',
    component: () => import('../views/NewsView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/documents',
    name: 'documents',
    component: () => import('../views/DocumentsView.vue'),
    meta: { requiresAuth: true, roles: ['editor', 'admin'] },
  },
  {
    path: '/documents/:id',
    name: 'document-detail',
    component: () => import('../views/DocumentDetailView.vue'),
    // 详情页有只读模式（操作按钮按 canManage 隐藏），普通用户可通过推荐阅读、
    // 检索结果和知识点来源进入；文档管理列表仍只对编辑/管理员开放。
    meta: { requiresAuth: true },
  },
  {
    path: '/knowledge-points',
    name: 'knowledge-points',
    component: () => import('../views/KnowledgePointsView.vue'),
    meta: { requiresAuth: true, roles: ['editor', 'admin'] },
  },
  {
    path: '/knowledge-points/:id',
    name: 'knowledge-point-detail',
    component: () => import('../views/KnowledgePointDetailView.vue'),
    // 普通用户只读查看；保存、校验等操作在页面内按 canManage 隐藏。
    meta: { requiresAuth: true },
  },
  {
    path: '/knowledge-base',
    name: 'knowledge-base',
    component: () => import('../views/KnowledgeBaseView.vue'),
    meta: { requiresAuth: true, roles: ['editor', 'admin'] },
  },
  {
    path: '/history',
    name: 'history',
    component: () => import('../views/HistoryView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/favorites',
    name: 'favorites',
    component: () => import('../views/FavoritesView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/dashboard',
    name: 'dashboard',
    component: () => import('../views/DashboardView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/my-feedback',
    name: 'my-feedback',
    component: () => import('../views/UserFeedbackView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/manual',
    name: 'manual',
    component: () => import('../views/ManualView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/manual/:section',
    name: 'manual-section',
    component: () => import('../views/ManualView.vue'),
    meta: { requiresAuth: true },
  },
  {
    // 入库任务已并入知识库界面（保留旧链接跳转）
    path: '/tasks',
    redirect: (to) => ({ name: 'knowledge-base', query: { ...to.query, tab: 'tasks' } }),
  },
  {
    // 人工校验已改为测评（保留旧链接跳转）
    path: '/review',
    redirect: { name: 'evaluation' },
  },
  {
    path: '/evaluation',
    name: 'evaluation',
    component: () => import('../views/EvaluationView.vue'),
    meta: { requiresAuth: true, roles: ['editor', 'admin'] },
  },
  {
    path: '/feedback',
    name: 'feedback',
    component: () => import('../views/FeedbackView.vue'),
    meta: { requiresAuth: true, roles: ['editor', 'admin'] },
  },
  {
    path: '/admin',
    name: 'admin',
    component: () => import('../views/AdminView.vue'),
    meta: { requiresAuth: true, roles: ['admin'] },
  },
  {
    path: '/404',
    name: 'not-found',
    component: () => import('../views/NotFoundView.vue'),
  },
  { path: '/', redirect: '/chat' },
  { path: '/:pathMatch(.*)*', redirect: '/404' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

let sessionChecked = false

router.beforeEach(async (to) => {
  const auth = useAuthStore()

  // 启动脚本打开 /login?fresh=1：每次用命令行启动都先清掉上次留在
  // localStorage 的登录态，确保进入账号密码页面；正常的页面刷新不受影响。
  if (to.query.fresh === '1') {
    auth.forceLogout()
    const query = { ...to.query }
    delete query.fresh
    return { name: 'login', query }
  }

  // 应用启动后的第一次导航先向服务端校验本地 token（可能已过期或已失效）。
  if (auth.isLoggedIn && !sessionChecked) {
    sessionChecked = true
    await auth.refreshMe()
  }

  if (to.meta.requiresAuth && !auth.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.name === 'login' && auth.isLoggedIn) {
    return { name: 'chat' }
  }
  // 首次进入（刷新后 user 丢失）先拉取用户信息，再做角色判定
  if (to.meta.roles && !auth.hasRole(...to.meta.roles)) {
    ElMessage.warning('无访问权限')
    return { name: 'chat' }
  }
  return true
})

export default router
