<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { authApi } from './api'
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
  icon: string
  base: string
  group: 'main' | 'admin'
  roles?: string[]
}

/** 侧边菜单（docs/07 §3）：按角色条件渲染。
 *  文档管理、知识库、知识点属于管理入口，仅编辑者与管理员可见；普通用户（viewer）
 *  只保留智能问答、检索条文、我的收藏、问答历史、数据概览、意见反馈。
 */
const NAVS: NavItem[] = [
  { name: 'chat', label: '智能问答', icon: '💬', base: '/chat', group: 'main' },
  { name: 'search', label: '检索条文', icon: '🔍', base: '/search', group: 'main' },
  { name: 'news', label: '金融资讯', icon: '📰', base: '/news', group: 'main' },
  { name: 'documents', label: '文档管理', icon: '📄', base: '/documents', group: 'main', roles: ['editor', 'admin'] },
  { name: 'knowledge-base', label: '知识库', icon: '📚', base: '/knowledge-base', group: 'main', roles: ['editor', 'admin'] },
  { name: 'knowledge-points', label: '知识点', icon: '🧩', base: '/knowledge-points', group: 'main', roles: ['editor', 'admin'] },
  { name: 'favorites', label: '我的收藏', icon: '⭐', base: '/favorites', group: 'main' },
  { name: 'history', label: '问答历史', icon: '🕘', base: '/history', group: 'main' },
  { name: 'dashboard', label: '数据概览', icon: '📊', base: '/dashboard', group: 'main' },
  { name: 'my-feedback', label: '意见反馈', icon: '📮', base: '/my-feedback', group: 'main' },
  { name: 'evaluation', label: '测评', icon: '📈', base: '/evaluation', group: 'admin', roles: ['editor', 'admin'] },
  { name: 'feedback', label: '反馈处理', icon: '🗣', base: '/feedback', group: 'admin', roles: ['editor', 'admin'] },
  { name: 'admin', label: '管理员界面', icon: '🛠', base: '/admin', group: 'admin', roles: ['admin'] },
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
        <div class="brand-logo">LF</div>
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
            管理
          </div>
          <router-link
            :to="{ name: n.name }"
            class="nav-item"
            :class="{ active: isActive(n) }"
            :title="collapsed ? n.label : ''"
          >
            <span class="nav-icon">{{ n.icon }}</span>
            <span v-if="!collapsed" class="nav-text">{{ n.label }}</span>
          </router-link>
        </template>
      </nav>

      <div class="nav-footer">
        <button class="collapse-btn" :title="collapsed ? '展开菜单' : '收起菜单'" @click="toggleNav">
          {{ collapsed ? '»' : '«' }}
        </button>
        <div class="user-card">
          <div class="avatar">{{ auth.displayName.slice(0, 1).toUpperCase() }}</div>
          <div v-if="!collapsed" class="user-meta">
            <div class="user-name">{{ auth.displayName }}</div>
            <div class="user-role">{{ auth.isAdmin ? '管理员' : auth.canManage ? '编辑者' : '查看者' }}</div>
          </div>
        </div>
        <button v-if="!collapsed" class="btn-ghost logout-btn" @click="openPwd">修改密码</button>
        <button v-if="!collapsed" class="btn-ghost logout-btn" @click="handleLogout">退出登录</button>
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
