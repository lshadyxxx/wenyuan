import { computed, ref } from 'vue'
import { request, setCsrfToken } from './client'
import type { ApiSchemas } from './generated'
export type Account = ApiSchemas['AccountView']
export type Auth = ApiSchemas['AuthView']
export const identity = ref<Auth | null>(null)
export const isAdmin = computed(() => identity.value?.account.role === 'admin')
function accept(value: Auth) {
  const previous = identity.value?.account.id
  identity.value = value; setCsrfToken(value.csrf_token)
  if (previous && previous !== value.account.id) location.replace('/chat')
  return value
}
let pending: Promise<Auth> | undefined
export async function loadIdentity() {
  if (!pending) pending = request<Auth>('/api/v1/auth/me').then(accept).finally(() => { pending = undefined })
  return pending
}
export async function login(username: string, password: string) {
  accept(await request<Auth>('/api/v1/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }))
  return identity.value!
}
export async function changePassword(current_password: string, password: string) {
  accept(await request<Auth>('/api/v1/auth/password', { method: 'POST', body: JSON.stringify({ current_password, password }) }))
  return identity.value!
}
export async function logout() {
  await request('/api/v1/auth/logout', { method: 'POST' }); identity.value = null; setCsrfToken('')
}

// Server revocation is immediate. Idle visible tabs also discard private UI
// after a revocation or a login change in another tab; focus rechecks hidden tabs.
export function watchIdentity() {
  const check = () => {
    if (identity.value && location.pathname !== '/login' && !document.hidden) void loadIdentity().catch(() => {})
  }
  window.addEventListener('focus', check)
  document.addEventListener('visibilitychange', check)
  window.setInterval(check, 5000)
}
export const listAccounts = () => request<ApiSchemas['AccountPage']>('/api/v1/accounts')
export const createAccount = (username: string) => request<ApiSchemas['CredentialView']>('/api/v1/accounts', { method: 'POST', body: JSON.stringify({ username }) })
export const setAccountEnabled = (id: string, enabled: boolean) => request<Account>(`/api/v1/accounts/${id}`, { method: 'PATCH', body: JSON.stringify({ enabled }) })
export const resetPassword = (id: string) => request<ApiSchemas['CredentialView']>(`/api/v1/accounts/${id}/reset-password`, { method: 'POST' })
