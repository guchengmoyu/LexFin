<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock, User } from '@element-plus/icons-vue'
import { useAuthStore } from '../stores/auth'
import type { RegisterPayload } from '../types'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const mode = ref<'login' | 'register'>('login') // login | register
const loading = ref(false)
const error = ref('')

const loginForm = reactive({ username: '', password: '' })
const regForm = reactive({
  username: '',
  password: '',
  confirm: '',
  real_name: '',
  email: '',
  invite_code: '',
})

function goNext(): void {
  router.push(route.query.redirect ? String(route.query.redirect) : { name: 'chat' })
}

async function submitLogin(): Promise<void> {
  error.value = ''
  if (!loginForm.username || !loginForm.password) {
    error.value = '请输入用户名和密码'
    return
  }
  loading.value = true
  try {
    await auth.login(loginForm.username, loginForm.password)
    goNext()
  } catch (e: any) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}

async function submitRegister(): Promise<void> {
  error.value = ''
  if (regForm.username.length < 4) {
    error.value = '用户名至少 4 位'
    return
  }
  if (regForm.password.length < 8 || !/[a-zA-Z]/.test(regForm.password) || !/\d/.test(regForm.password)) {
    error.value = '密码需 8~32 位且同时包含字母与数字'
    return
  }
  if (regForm.password !== regForm.confirm) {
    error.value = '两次输入的密码不一致'
    return
  }
  loading.value = true
  try {
    await auth.register({
      username: regForm.username,
      password: regForm.password,
      real_name: regForm.real_name || undefined,
      email: regForm.email || undefined,
      invite_code: regForm.invite_code || undefined,
    } as RegisterPayload)
    // 注册成功后自动登录
    await auth.login(regForm.username, regForm.password)
    goNext()
  } catch (e: any) {
    error.value = e.message || '注册失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-grid-bg" aria-hidden="true" />
    <div class="login-card">
      <div class="login-brand">
        <div class="brand-logo big" aria-hidden="true">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
            <path d="M5 4.5C5 3.67 5.67 3 6.5 3H19v15.5H6.5A1.5 1.5 0 0 0 5 20V4.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M5 18.5A1.5 1.5 0 0 1 6.5 17H19v4H6.5A1.5 1.5 0 0 1 5 19.5v-1Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M9 8.5h6M9 12h4.2" stroke="#93c5fd" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </div>
        <h1>LexFin</h1>
        <p>金融制度智能检索与溯源问答工作台</p>
      </div>

      <div class="mode-tabs" role="tablist">
        <button
          type="button"
          class="mode-tab"
          :class="{ active: mode === 'login' }"
          @click="mode = 'login'; error = ''"
        >
          账号登录
        </button>
        <button
          type="button"
          class="mode-tab"
          :class="{ active: mode === 'register' }"
          @click="mode = 'register'; error = ''"
        >
          注册新账号
        </button>
      </div>

      <!-- 登录 -->
      <form v-if="mode === 'login'" class="login-form" @submit.prevent="submitLogin">
        <div class="field">
          <label class="field-label">用户名</label>
          <el-input
            v-model="loginForm.username"
            placeholder="请输入用户名"
            autocomplete="username"
            :prefix-icon="User"
          />
        </div>
        <div class="field">
          <label class="field-label">密码</label>
          <el-input
            v-model="loginForm.password"
            type="password"
            show-password
            placeholder="请输入密码"
            autocomplete="current-password"
            :prefix-icon="Lock"
          />
        </div>
        <div v-if="error" class="error-text">{{ error }}</div>
        <el-button type="primary" size="large" style="width: 100%" native-type="submit" :loading="loading">
          {{ loading ? '登录中…' : '登 录' }}
        </el-button>
        <p class="hint">默认管理员：admin / Admin@123（首次部署）</p>
      </form>

      <!-- 注册 -->
      <form v-else class="login-form" @submit.prevent="submitRegister">
        <div class="field-row">
          <div class="field">
            <label class="field-label">用户名<span class="req">*</span></label>
            <el-input v-model="regForm.username" placeholder="4~50 位字母数字下划线" />
          </div>
          <div class="field">
            <label class="field-label">姓名</label>
            <el-input v-model="regForm.real_name" placeholder="选填" />
          </div>
        </div>
        <div class="field">
          <label class="field-label">密码<span class="req">*</span></label>
          <el-input v-model="regForm.password" type="password" show-password placeholder="8~32 位，含字母与数字" />
        </div>
        <div class="field">
          <label class="field-label">确认密码<span class="req">*</span></label>
          <el-input v-model="regForm.confirm" type="password" show-password placeholder="再次输入密码" />
        </div>
        <div class="field-row">
          <div class="field">
            <label class="field-label">邮箱</label>
            <el-input v-model="regForm.email" placeholder="选填" />
          </div>
          <div class="field">
            <label class="field-label">编辑邀请码（有效期1天）</label>
            <el-input v-model="regForm.invite_code" placeholder="需成为编辑者时填写" />
          </div>
        </div>
        <div v-if="error" class="error-text">{{ error }}</div>
        <el-button type="primary" size="large" style="width: 100%" native-type="submit" :loading="loading">
          {{ loading ? '注册中…' : '注册并登录' }}
        </el-button>
      </form>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  position: relative;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  overflow: hidden;
  background:
    radial-gradient(900px 520px at 18% 12%, rgba(37, 99, 235, 0.28) 0%, transparent 62%),
    radial-gradient(760px 480px at 84% 88%, rgba(14, 165, 233, 0.16) 0%, transparent 60%),
    linear-gradient(155deg, #091224 0%, #0f1f3d 55%, #0c1830 100%);
}

.login-grid-bg {
  position: absolute;
  inset: 0;
  pointer-events: none;
  background-image:
    linear-gradient(rgba(148, 163, 184, 0.06) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.06) 1px, transparent 1px);
  background-size: 40px 40px;
  mask-image: radial-gradient(ellipse 75% 75% at 50% 50%, #000 35%, transparent 100%);
}

.login-card {
  position: relative;
  z-index: 1;
  width: 440px;
  max-width: 100%;
  background: rgba(255, 255, 255, 0.98);
  border: 1px solid rgba(255, 255, 255, 0.72);
  border-radius: 20px;
  box-shadow:
    0 24px 64px rgba(2, 6, 23, 0.45),
    0 4px 16px rgba(2, 6, 23, 0.22);
  padding: 38px 40px 32px;
}

.login-brand {
  text-align: center;
  margin-bottom: 24px;
}

.brand-logo.big {
  width: 54px;
  height: 54px;
  margin: 0 auto 14px;
  border-radius: 15px;
  box-shadow: 0 10px 24px rgba(29, 78, 216, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.32);
}

.login-brand h1 {
  margin: 0;
  font-size: 25px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: var(--text-1);
}

.login-brand p {
  margin: 7px 0 0;
  font-size: 13.5px;
  color: var(--text-2);
}

.mode-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  background: #f1f5f9;
  border-radius: 11px;
  padding: 4px;
  margin-bottom: 22px;
}

.mode-tab {
  border: none;
  background: transparent;
  color: var(--text-2);
  font-size: 13.5px;
  font-weight: 500;
  padding: 8px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 0.16s var(--ease-out), color 0.16s var(--ease-out),
    box-shadow 0.16s var(--ease-out);
}

.mode-tab:hover {
  color: var(--text-1);
}

.mode-tab.active {
  background: #ffffff;
  color: var(--primary);
  font-weight: 600;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.hint {
  margin: 2px 0 0;
  text-align: center;
  color: var(--text-3);
  font-size: 12px;
}
</style>
