import { createRouter, createWebHistory } from 'vue-router'
import KnowledgeBaseListPage from '../pages/knowledge-base/KnowledgeBaseListPage.vue'
import KnowledgeBaseDetailPage from '../pages/knowledge-base/KnowledgeBaseDetailPage.vue'
import DocumentDetailPage from '../pages/knowledge-base/DocumentDetailPage.vue'
import ServicesPage from '../pages/services/ServicesPage.vue'
import TasksPage from '../pages/tasks/TasksPage.vue'
import LiveChatPage from '../pages/chat/ChatPage.vue'
import PrototypeApp from '../prototype/PrototypeApp.vue'
import LoginPage from '../pages/account/LoginPage.vue'
import PasswordPage from '../pages/account/PasswordPage.vue'
import AccountsPage from '../pages/account/AccountsPage.vue'
import CapabilitiesPage from '../pages/capabilities/CapabilitiesPage.vue'
import MemoryPage from '../pages/memory/MemoryPage.vue'
import { identity, loadIdentity } from '../api/auth'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: LoginPage },
    { path: '/account/password', name: 'account-password', component: PasswordPage },
    { path: '/accounts', name: 'accounts', component: AccountsPage, meta: { admin: true } },
    { path: '/capabilities', name: 'capabilities', component: CapabilitiesPage, meta: { admin: true } },
    { path: '/memory', name: 'memory', component: MemoryPage },
    { path: '/', name: 'knowledge-bases', component: KnowledgeBaseListPage },
    { path: '/knowledge-bases/processing', name: 'document-processing', meta: { admin: true }, component: TasksPage },
    { path: '/knowledge-bases/:id/processing', name: 'knowledge-base-processing', meta: { admin: true }, component: TasksPage },
    { path: '/knowledge-bases/:id/documents/:documentId', name: 'document-detail', meta: { admin: true }, component: DocumentDetailPage },
    { path: '/knowledge-bases/:id', name: 'knowledge-base-detail', component: KnowledgeBaseDetailPage },
    { path: '/services', name: 'services', meta: { admin: true }, component: ServicesPage },
    { path: '/tasks', redirect: to => ({ path: '/knowledge-bases/processing', query: to.query, hash: to.hash }) },
    { path: '/chat/:id?', name: 'chat', component: LiveChatPage },
    { path: '/prototype/:page?', name: 'prototype', meta: { admin: true }, component: PrototypeApp },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async to => {
  if (to.name === 'login') return true
  try { await loadIdentity() } catch { return { name: 'login', query: { next: to.fullPath } } }
  if (identity.value?.account.must_change_password && to.name !== 'account-password') return { name: 'account-password' }
  if (to.meta.admin && identity.value?.account.role !== 'admin') return { name: 'knowledge-bases' }
  return true
})
