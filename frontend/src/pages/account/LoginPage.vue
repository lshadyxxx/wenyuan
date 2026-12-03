<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login } from '../../api/auth'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

function safeNext(value: unknown) {
  return typeof value === 'string' && value.startsWith('/') && !value.startsWith('//') && !value.includes('\\') ? value : '/chat'
}
const target = computed(() => safeNext(route.query.next))
const returnsToPrevious = computed(() => typeof route.query.next === 'string' && target.value !== '/chat')

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const auth = await login(username.value, password.value)
    password.value = ''
    await router.replace(auth.account.must_change_password ? '/account/password' : target.value)
  } catch (cause) {
    error.value = cause instanceof Error && cause.message ? cause.message : '登录失败，请重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="auth-screen">
    <section class="auth-panel" aria-labelledby="login-title">
      <p class="auth-eyebrow">WENYUAN WORKSPACE</p>
      <a class="auth-brand" href="/login" aria-label="问源知识工作台登录页">
        <span class="auth-brand-mark">W</span>
        <span>问源<small>知识工作台</small></span>
      </a>
      <h1 id="login-title">登录工作台</h1>
      <p class="auth-lead">使用管理员为你创建的账号，继续你的对话。每个人的聊天和附件仅本人可见。</p>

      <form class="account-form" :aria-busy="busy" @submit.prevent="submit">
        <label for="login-username">用户名</label>
        <input id="login-username" v-model="username" name="username" autocomplete="username" autocapitalize="none" spellcheck="false"
          required maxlength="64" autofocus :disabled="busy" />
        <label for="login-password">密码</label>
        <input id="login-password" v-model="password" name="password" type="password" autocomplete="current-password"
          required maxlength="128" :disabled="busy" />
        <p v-if="error" class="account-error" role="alert">{{ error }}</p>
        <p v-if="returnsToPrevious" class="account-return-note">登录成功后将返回你之前打开的页面。</p>
        <button class="account-primary auth-submit" type="submit" :disabled="busy || !username.trim() || !password">
          {{ busy ? '正在登录…' : '登录' }}
        </button>
      </form>

      <p class="account-note">登录保持 30 天。忘记密码或需要账号，请联系管理员。</p>
    </section>
  </main>
</template>
