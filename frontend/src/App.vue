<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch, type Component } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ChatDotRound,
  ChatLineSquare,
  Clock,
  Collection,
  Connection,
  DArrowLeft,
  DArrowRight,
  DataAnalysis,
  Document,
  Key,
  Message,
  Notebook,
  Reading,
  Search,
  Setting,
  Star,
  SwitchButton,
  TrendCharts,
} from '@element-plus/icons-vue'
import { authApi, statsApi } from './api'
import type { NavBadges } from './types'
import { useAuthStore } from './stores/auth'
import { useKbStore } from './stores/kb'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const kbStore = useKbStore()

const isLogin = computed(() => route.name === 'login')

interface NavItem {
  name: string
  label: string
  icon: Component
  base: string
  group: 'main' | 'admin'
  roles?: string[]
}

/** 侧边菜单（docs/07 §3）：按角色条件渲染，使用统一线框矢量图标。 */
const NAVS: NavItem[] = [
  { name: 'chat', label: '智能问答', icon: ChatDotRound, base: '/chat', group: 'main' },
  { name: 'search', label: '检索条文', icon: Search, base: '/search', group: 'main' },
  { name: 'news', label: '金融资讯', icon: Reading, base: '/news', group: 'main' },
  { name: 'documents', label: '文档管理', icon: Document, base: '/documents', group: 'main', roles: ['editor', 'admin'] },
  { name: 'knowledge-base', label: '知识库', icon: Collection, base: '/knowledge-base', group: 'main', roles: ['editor', 'admin'] },
  { name: 'knowledge-points', label: '知识点', icon: Connection, base: '/knowledge-points', group: 'main', roles: ['editor', 'admin'] },
  { name: 'favorites', label: '我的收藏', icon: Star, base: '/favorites', group: 'main' },
  { name: 'history', label: '问答历史', icon: Clock, base: '/history', group: 'main' },
  { name: 'dashboard', label: '数据概览', icon: DataAnalysis, base: '/dashboard', group: 'main' },
  { name: 'my-feedback', label: '意见反馈', icon: Message, base: '/my-feedback', group: 'main' },
  { name: 'manual', label: '用户手册', icon: Notebook, base: '/manual', group: 'main' },
  { name: 'evaluation', label: '测评', icon: TrendCharts, base: '/evaluation', group: 'admin', roles: ['editor', 'admin'] },
  { name: 'feedback', label: '反馈处理', icon: ChatLineSquare, base: '/feedback', group: 'admin', roles: ['editor', 'admin'] },
  { name: 'admin', label: '管理员界面', icon: Setting, base: '/admin', group: 'admin', roles: ['admin'] },
]

const navs = computed<NavItem[]>(() => NAVS.filter((n) => !n.roles || auth.hasRole(...n.roles)))

const collapsed = ref(localStorage.getItem('lexfin_nav_collapsed') === '1')
function toggleNav() {
  collapsed.value = !collapsed.value
  localStorage.setItem('lexfin_nav_collapsed', collapsed.value ? '1' : '0')
}

function isActive(n: NavItem): boolean {
  return route.path === n.base || route.path.startsWith(`${n.base}/`)
}

// ---------------------------------------------------------------- 侧边栏提醒徽标
const badges = ref<NavBadges | null>(null)
const feedbackSeenKey = computed(() => `lexfin_fb_seen_at_${auth.user?.id || 'anon'}`)
const feedbackSeenAt = ref('')

function syncSeenFromStorage() {
  feedbackSeenAt.value = localStorage.getItem(feedbackSeenKey.value) || ''
}

function markMyFeedbackSeen(ts?: string | null) {
  const stamp = ts || badges.value?.my_latest_reply_at || new Date().toISOString()
  feedbackSeenAt.value = stamp
  localStorage.setItem(feedbackSeenKey.value, stamp)
}

const hasNewFeedbackReply = computed(() => {
  const latest = badges.value?.my_latest_reply_at
  if (!latest) return false
  if (!feedbackSeenAt.value) return true
  return latest > feedbackSeenAt.value
})

async function loadBadges() {
  if (!auth.isLoggedIn) {
    badges.value = null
    return
  }
  syncSeenFromStorage()
  try {
    badges.value = await statsApi.badges()
    if (route.name === 'my-feedback' && badges.value?.my_latest_reply_at) {
      markMyFeedbackSeen(badges.value.my_latest_reply_at)
    }
  } catch {
    /* 徽标为非关键提示，失败静默忽略 */
  }
}

watch(
  () => route.fullPath,
  () => {
    if (!auth.isLoggedIn || route.name === 'login') return
    if (route.name === 'my-feedback') {
      markMyFeedbackSeen()
    }
    void loadBadges()
  },
)

watch(
  () => auth.user?.id,
  () => {
    syncSeenFromStorage()
    if (auth.isLoggedIn) void loadBadges()
    else badges.value = null
  },
)

onMounted(() => {
  if (auth.isLoggedIn && route.name !== 'login') {
    void loadBadges()
  }
})

async function handleLogout() {
  await auth.logout()
  router.push({ name: 'login' })
}

// ---------------------------------------------------------------- 修改密码
const pwdDlg = ref(false)
const pwdSaving = ref(false)
const pwdForm = reactive({ old: '', next: '', confirm: '' })

function openPwd(): void {
  pwdForm.old = ''
  pwdForm.next = ''
  pwdForm.confirm = ''
  pwdDlg.value = true
}

async function submitPwd(): Promise<void> {
  if (!pwdForm.old) { ElMessage.warning('请输入原密码'); return }
  if (pwdForm.next.length < 8) { ElMessage.warning('新密码至少 8 位'); return }
  if (!/[A-Za-z]/.test(pwdForm.next) || !/\d/.test(pwdForm.next)) {
    ElMessage.warning('新密码需同时包含字母和数字')
    return
  }
  if (pwdForm.next !== pwdForm.confirm) { ElMessage.warning('两次输入的新密码不一致'); return }
  pwdSaving.value = true
  try {
    await authApi.changePassword(pwdForm.old, pwdForm.next)
    ElMessage.success('密码已修改')
    pwdDlg.value = false
  } catch (e: any) {
    ElMessage.error(e?.message || '修改失败')
  } finally {
    pwdSaving.value = false
  }
}

if (auth.isLoggedIn) kbStore.ensureLoaded()
</script>

<template>
  <!-- 登录页独立全屏布局 -->
  <router-view v-if="isLogin" />

  <div v-else class="app-shell" :class="{ 'nav-collapsed': collapsed }">
    <aside class="app-nav">
      <div class="brand">
        <div class="brand-logo" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path d="M5 4.5C5 3.67 5.67 3 6.5 3H19v15.5H6.5A1.5 1.5 0 0 0 5 20V4.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M5 18.5A1.5 1.5 0 0 1 6.5 17H19v4H6.5A1.5 1.5 0 0 1 5 19.5v-1Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M9 8.5h6M9 12h4.2" stroke="#D8AE62" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </div>
        <div v-if="!collapsed" class="brand-text">
          <div class="brand-name">LexFin</div>
          <div class="brand-sub">金融制度知识问答</div>
        </div>
      </div>

      <nav class="nav-list">
        <template v-for="(n, i) in navs" :key="n.name">
          <div
            v-if="n.group === 'admin' && (i === 0 || navs[i - 1].group !== 'admin') && !collapsed"
            class="nav-group"
          >
            管理与评测
          </div>
          <router-link
            :to="{ name: n.name }"
            class="nav-item"
            :class="{ active: isActive(n) }"
            :title="collapsed ? n.label : ''"
          >
            <el-icon class="nav-icon"><component :is="n.icon" /></el-icon>
            <span v-if="!collapsed" class="nav-text">{{ n.label }}</span>
            <span
              v-if="n.name === 'feedback' && (badges?.pending_feedback_total || 0) > 0"
              class="nav-badge warn"
              :title="`待处理反馈 ${badges?.pending_feedback_total} 条`"
            >{{ (badges?.pending_feedback_total || 0) > 99 ? '99+' : badges?.pending_feedback_total }}</span>
            <span
              v-else-if="n.name === 'my-feedback' && hasNewFeedbackReply"
              class="nav-dot"
              title="管理员有新的反馈回复"
            ></span>
          </router-link>
        </template>
      </nav>

      <div class="nav-footer">
        <button class="collapse-btn" :title="collapsed ? '展开菜单' : '收起菜单'" @click="toggleNav">
          <el-icon><DArrowRight v-if="collapsed" /><DArrowLeft v-else /></el-icon>
        </button>
        <div class="user-card">
          <div class="avatar">{{ auth.displayName.slice(0, 1).toUpperCase() }}</div>
          <div v-if="!collapsed" class="user-meta">
            <div class="user-name">{{ auth.displayName }}</div>
            <div class="user-role">{{ auth.isAdmin ? '管理员' : auth.canManage ? '编辑者' : '查看者' }}</div>
          </div>
        </div>
        <div v-if="!collapsed" class="nav-footer-actions">
          <button class="btn-ghost logout-btn" @click="openPwd">
            <el-icon><Key /></el-icon>
            <span>改密码</span>
          </button>
          <button class="btn-ghost logout-btn danger" @click="handleLogout">
            <el-icon><SwitchButton /></el-icon>
            <span>退出</span>
          </button>
        </div>
      </div>
    </aside>

    <main class="app-main">
      <router-view />
    </main>

    <el-dialog v-model="pwdDlg" title="修改密码" width="400px">
      <el-form label-width="88px" @submit.prevent>
        <el-form-item label="原密码">
          <el-input v-model="pwdForm.old" type="password" show-password placeholder="请输入当前密码" />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="pwdForm.next" type="password" show-password placeholder="8~32 位，含字母和数字" />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="pwdForm.confirm" type="password" show-password placeholder="再次输入新密码" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDlg = false">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="submitPwd">确认修改</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.nav-item {
  position: relative;
}

.nav-badge {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.nav-badge.warn {
  background: var(--primary);
  color: var(--primary-ink);
  border-radius: 4px;
}

.nav-dot {
  margin-left: auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
}

.nav-collapsed .nav-badge,
.nav-collapsed .nav-dot {
  position: absolute;
  top: 6px;
  right: 8px;
  margin-left: 0;
}
</style>
