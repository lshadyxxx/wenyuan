<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { changePassword, identity, logout } from '../../api/auth'

const router = useRouter()
const forced = computed(() => identity.value?.account.must_change_password === true)
const current = ref('')
const password = ref('')
const confirm = ref('')
const changing = ref(false)
const exiting = ref(false)
const busy = computed(() => changing.value || exiting.value)
const error = ref('')
const exitError = ref('')

async function submit() {
  if (busy.value) return
  error.value = ''
  exitError.value = ''
  if (password.value.length < 12 || password.value.length > 128) {
    error.value = '新密码需为 12～128 个字符。'
    return
  }
  if (password.value !== confirm.value) {
    error.value = '两次输入的新密码不一致。'
    return
  }
  changing.value = true
  try {
    await changePassword(current.value, password.value)
    current.value = password.value = confirm.value = ''
    error.value = ''
    await router.replace('/chat')
  } catch (cause) {
    error.value = cause instanceof Error && cause.message ? cause.message : '修改失败，请重试。'
  } finally {
    changing.value = false
  }
}

async function exit() {
  if (busy.value) return
  exitError.value = ''
  exiting.value = true
  try {
    await logout()
    await router.replace('/login')
  } catch (cause) {
    exitError.value = cause instanceof Error && cause.message ? cause.message : '退出失败，请重试。'
  } finally {
    exiting.value = false
  }
}
</script>

<template>
  <main class="auth-screen">
    <section class="auth-panel auth-panel-password" aria-labelledby="password-title">
      <p class="auth-eyebrow">{{ forced ? 'PASSWORD REQUIRED' : 'ACCOUNT SECURITY' }}</p>
      <div class="auth-brand auth-brand-static">
        <span class="auth-brand-mark">W</span>
        <span>问源<small>{{ identity?.account.username || '知识工作台' }}</small></span>
      </div>
      <h1 id="password-title">{{ forced ? '设置你的新密码' : '修改密码' }}</h1>
      <p class="auth-lead">{{ forced ? '当前使用的是临时密码。设置新密码后即可进入工作台；在此之前，其他页面不可访问。' : '修改后其他设备将退出登录，当前设备继续使用。' }}</p>

      <form class="account-form" :aria-busy="busy" @submit.prevent="submit">
        <label for="current-password">{{ forced ? '临时密码' : '当前密码' }}</label>
        <input id="current-password" v-model="current" type="password" autocomplete="current-password"
          required maxlength="128" :disabled="busy" />
        <label for="new-password">新密码</label>
        <input id="new-password" v-model="password" type="password" autocomplete="new-password"
          required minlength="12" maxlength="128" aria-describedby="password-hint" :disabled="busy" />
        <small id="password-hint">使用 12～128 个字符；支持中文、空格和符号，首尾空格不会被自动删除。</small>
        <label for="confirm-password">再次输入新密码</label>
        <input id="confirm-password" v-model="confirm" type="password" autocomplete="new-password"
          required minlength="12" maxlength="128" :disabled="busy" />
        <p v-if="error" class="account-error" role="alert">{{ error }}</p>
        <button class="account-primary auth-submit" type="submit" :disabled="busy">{{ changing ? '正在保存…' : '保存新密码' }}</button>
      </form>

      <div class="account-actions auth-actions">
        <button v-if="!forced" type="button" class="account-secondary" :disabled="busy" @click="router.push('/chat')">返回工作台</button>
        <button type="button" class="account-secondary" :disabled="busy" @click="exit">{{ exiting ? '正在退出…' : '退出登录' }}</button>
      </div>
      <p v-if="exitError" class="account-error" role="alert">{{ exitError }}</p>
      <p v-if="forced" class="account-note">如果无法完成改密，请使用“退出登录”返回登录页并联系管理员。</p>
    </section>
  </main>
</template>
