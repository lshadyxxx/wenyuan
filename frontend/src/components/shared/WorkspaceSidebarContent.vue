<script setup lang="ts">
import AppIcon from './AppIcon.vue'
import { ref, type Ref } from 'vue'
import { useRouter } from 'vue-router'
import { identity, isAdmin, logout } from '../../api/auth'
import { unreadAlerts } from '../../api/telemetry'

/**
 * One rendered copy of the workspace navigation (brand, workspace, new chat,
 * main nav, history slot, account/profile/actions), reused by the legacy
 * desktop sidebar and the opted-in mobile navigation drawer so there is never
 * a second permission/route/account copy or a duplicate ChatHistory. The host
 * owns open/close state and the back/return focus.
 */
const props = withDefaults(defineProps<{ page?: string; activeId?: string; live?: boolean }>(), {
  page: '', activeId: '', live: false,
})
defineEmits<{ navigate: [page: string] }>()
const router = useRouter(), exitError = ref('')
async function exit() {
  try { await logout(); await router.replace('/login') }
  catch (cause) { exitError.value = cause instanceof Error ? cause.message : '退出失败，请重试。' }
}
type NavItem = { id: string; icon: string; text: string; to?: string; admin?: boolean; liveOnly?: boolean
  badge?: { count: Ref<number>; label: string } }
const navigation: NavItem[] = [
  { id: 'knowledge', icon: 'book', text: '知识库' },
  { id: 'memory', icon: 'spark', text: '个人记忆', to: '/memory' },
  { id: 'capabilities', icon: 'box', text: '能力中心', to: '/capabilities', admin: true,
    badge: { count: unreadAlerts, label: '条未处理的用量提示' } },
  { id: 'accounts', icon: 'accounts', text: '账号管理', to: '/accounts', admin: true, liveOnly: true },
]
const badgeCount = (item: NavItem) => props.live && item.badge ? item.badge.count.value : 0
const navLabel = (item: NavItem) => badgeCount(item) ? `${item.text}，${badgeCount(item)} ${item.badge!.label}` : item.text
const active = (id: string) => props.activeId === id || props.page === id || (props.page === 'review' && id === 'knowledge')
</script>

<template>
  <div class="sidebar-content">
    <a class="brand" :href="live ? '/' : '/prototype/knowledge'" aria-label="问源 知识工作台首页">
      <span class="brand-mark">W<span>✦</span></span><span>问源<small>知识工作台</small></span>
    </a>
    <div class="workspace-badge"><span class="workspace-avatar">K</span><span>{{ live ? '知识工作空间' : '跨境电商团队' }}<small>共享工作空间</small></span><AppIcon name="down" :size="15" /></div>
    <button class="new-chat" aria-label="发起新对话" title="发起新对话" @click="$emit('navigate', 'new-chat')"><AppIcon name="plus" /><span class="new-chat-label">发起新对话</span><span class="new-chat-arrow" aria-hidden="true">↗</span></button>
    <nav class="main-nav" aria-label="主导航">
      <template v-for="item in navigation" :key="item.id"><button v-if="(!item.admin || isAdmin) && (!item.liveOnly || live)"
        :class="{ active: active(item.id) }" :aria-label="navLabel(item)" :title="navLabel(item)"
        :aria-current="active(item.id) ? 'page' : undefined" @click="item.to ? router.push(item.to) : $emit('navigate', item.id)">
        <AppIcon :name="item.icon" />{{ item.text }}<span v-if="badgeCount(item)" class="nav-badge-dot" aria-hidden="true" />
      </button></template>
    </nav>
    <div class="sidebar-history"><slot name="history" /></div>
    <footer class="sidebar-footer">
      <button v-if="!live || isAdmin" :class="{ active: active('models') }" aria-label="模型与服务状态" title="模型与服务状态" @click="$emit('navigate', 'models')"><AppIcon name="settings" /><span>模型与服务状态</span></button>
      <div class="profile"><span class="profile-avatar">{{ live ? identity?.account.username.slice(0, 1).toUpperCase() : 'K' }}</span><span class="profile-identity"><span class="profile-name" :title="live ? identity?.account.username : '团队工作空间'">{{ live ? identity?.account.username : '团队工作空间' }}</span><small>{{ live ? (isAdmin ? '管理员' : '普通账号 · 聊天私有') : '无需登录 · 原型模式' }}</small></span><span class="online-dot" /></div>
      <div v-if="live" class="account-profile-actions"><router-link to="/account/password" aria-label="修改密码" title="修改密码"><AppIcon class="account-action-icon" name="key" :size="18" /><span>修改密码</span></router-link><button aria-label="退出登录" title="退出登录" @click="exit"><AppIcon class="account-action-icon" name="logout" :size="18" /><span>退出登录</span></button></div><p v-if="exitError" role="alert">{{ exitError }}</p>
    </footer>
  </div>
</template>

<style scoped>
.nav-badge-dot { width: 8px; height: 8px; margin-inline-start: auto; border-radius: 50%; background: #c73b2f; box-shadow: 0 0 0 3px #f5f7f5; flex-shrink: 0; }
.main-nav button:has(.nav-badge-dot) { position: relative; }
.sidebar-footer .profile { padding: 16px 8px 0; gap: 10px; }
.profile-avatar, .online-dot { flex-shrink: 0; }
.profile-identity { min-width: 0; line-height: 1.5; }
.profile-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sidebar-footer .account-profile-actions { align-items: center; gap: 4px 14px; padding: 8px 8px 0 47px; }
.account-profile-actions a, .account-profile-actions button { display: inline-flex; align-items: center; justify-content: center; line-height: 1.5; white-space: nowrap; }
.account-profile-actions :is(a, button):focus-visible { outline: 2px solid #176b4a; outline-offset: 3px; border-radius: 3px; }
.sidebar-footer > [role="alert"] { padding: 8px; font-size: 12px; line-height: 1.6; color: #a33d2d; }
@media (max-width: 640px) {
  .main-nav .nav-badge-dot { position: absolute; top: 6px; right: 6px; margin: 0; }
  .navigation-drawer-body .main-nav .nav-badge-dot { position: static; margin-inline-start: auto; }
  .sidebar-footer .account-profile-actions { padding: 8px 0 0; }
  .navigation-drawer-body .sidebar-content { height: 100%; min-height: 0; }
  .navigation-drawer-body :is(.brand, .workspace-badge, .new-chat, .main-nav, .sidebar-footer) { flex-shrink: 0; }
  .navigation-drawer-body .workspace-badge, .navigation-drawer-body .new-chat { display: flex; }
  .navigation-drawer-body .main-nav { margin-top: 24px; gap: 4px; }
  .navigation-drawer-body .main-nav button { padding: 12px 14px; font-size: 13px; }
  .navigation-drawer-body .sidebar-history { display: block; flex: 1; min-height: 60px; overflow-y: auto; margin-top: 20px; }
  .navigation-drawer-body .sidebar-footer { display: block; width: 100%; padding-bottom: 12px; }
  .navigation-drawer-body .sidebar-footer .profile { display: flex; }
  .navigation-drawer-body .account-profile-actions { flex-direction: row; justify-content: flex-start; padding-left: 47px; }
  .navigation-drawer-body .account-profile-actions :is(a, button) { width: auto; min-height: 36px; }
  .navigation-drawer-body .account-profile-actions span { display: inline; }
  .navigation-drawer-body .account-profile-actions .account-action-icon { display: none; }
}
</style>
