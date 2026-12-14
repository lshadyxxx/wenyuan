<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import WorkbenchFrame from '../../components/shared/WorkbenchFrame.vue'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { createAccount, identity, listAccounts, resetPassword, setAccountEnabled, type Account } from '../../api/auth'

type ActionKind = 'enable' | 'disable' | 'reset'
type CredentialKind = 'create' | 'reset'
interface Credential {
  username: string
  password: string
  kind: CredentialKind
  refreshFailed: boolean
}

const items = ref<Account[]>([])
const username = ref('')
const loading = ref(true)
const refreshing = ref(false)
const busy = ref<'' | 'create' | 'action'>('')
const loadError = ref('')
const createError = ref('')
const actionError = ref('')
const copyError = ref('')
const copied = ref(false)
const credentialNotice = ref('')
const action = ref<{ account: Account; kind: ActionKind }>()
const credential = ref<Credential>()
const heading = ref<HTMLElement>()
const refreshButton = ref<HTMLElement>()
let actionOpener: HTMLElement | null = null
let credentialOpener: HTMLElement | null = null
let disposed = false
let loadPending = false
let loadSeq = 0
let opSeq = 0
let credentialSession = 0
let copySeq = 0

const actionTitle = computed(() => action.value?.kind === 'disable' ? '停用账号' : action.value?.kind === 'reset' ? '重置密码' : '启用账号')
const actionApplyLabel = computed(() => busy.value === 'action'
  ? '正在处理…'
  : action.value?.kind === 'disable' ? '确认停用' : action.value?.kind === 'reset' ? '确认重置' : '确认启用')
const credentialTitle = computed(() => credential.value ? `${credential.value.username} 的临时密码` : '临时密码')

function messageOf(cause: unknown, fallback: string) {
  return cause instanceof Error && cause.message ? cause.message : fallback
}
function statusOf(account: Account) {
  if (!account.enabled) return { label: '已停用', tone: 'disabled' }
  if (account.must_change_password) return { label: '待修改密码', tone: 'warning' }
  return { label: '已启用', tone: 'good' }
}
function roleOf(account: Account) {
  return account.role === 'admin' ? '管理员' : '普通账号'
}
function isCurrent(account: Account) {
  return identity.value?.account.id === account.id
}

async function load(): Promise<boolean> {
  if (loadPending) return false
  loadPending = true
  const seq = ++loadSeq
  if (items.value.length) refreshing.value = true
  else loading.value = true
  loadError.value = ''
  try {
    const page = await listAccounts()
    if (disposed || seq !== loadSeq) return false
    items.value = page.items
    return true
  } catch (cause) {
    if (disposed || seq !== loadSeq) return false
    loadError.value = messageOf(cause, '读取账号列表失败，请重试。')
    return false
  } finally {
    if (seq === loadSeq) loadPending = false
    if (!disposed && seq === loadSeq) {
      loading.value = false
      refreshing.value = false
    }
  }
}

function retryLoad() {
  if (!loading.value && !refreshing.value) void load()
}

async function create() {
  if (busy.value || loading.value || refreshing.value) return
  const proposed = username.value
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
  busy.value = 'create'
  createError.value = ''
  try {
    const result = await createAccount(proposed)
    if (disposed) return
    username.value = ''
    credentialOpener = opener
    credentialSession++
    credential.value = { username: result.account.username, password: result.temporary_password, kind: 'create', refreshFailed: false }
    copied.value = false
    copyError.value = ''
    credentialNotice.value = ''
    const refreshed = await load()
    if (disposed) return
    if (!refreshed && credential.value) credential.value.refreshFailed = true
  } catch (cause) {
    if (!disposed) createError.value = messageOf(cause, '创建账号失败，请重试。')
  } finally {
    if (!disposed) busy.value = ''
  }
}

async function copyPassword() {
  const value = credential.value?.password
  if (!value || disposed) return
  const session = credentialSession
  const seq = ++copySeq
  copyError.value = ''
  try {
    await navigator.clipboard.writeText(value)
    // Latest copy wins. The session id also rejects callbacks whose credential
    // was closed, replaced or unmounted, even when the password string is equal.
    if (!disposed && session === credentialSession && seq === copySeq) copied.value = true
  } catch {
    if (!disposed && session === credentialSession && seq === copySeq) {
      copied.value = false
      copyError.value = '复制失败，请手动选中临时密码复制。'
    }
  }
}

function focusWithVisibility(target: HTMLElement) {
  const rect = target.getBoundingClientRect()
  const outsideViewport = rect.top < 0 || rect.left < 0 || rect.bottom > window.innerHeight || rect.right > window.innerWidth
  if (outsideViewport) target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  target.focus({ preventScroll: true })
}

function usable(node: HTMLElement | null | undefined): node is HTMLElement {
  return !!node && node.isConnected && !node.matches(':disabled') && node.getClientRects().length > 0
}

function focusFallback() {
  if (usable(refreshButton.value)) {
    focusWithVisibility(refreshButton.value)
    return
  }
  if (usable(heading.value)) focusWithVisibility(heading.value)
}

function restoreFocus(target: HTMLElement | null) {
  void nextTick(() => {
    if (disposed) return
    if (usable(target)) {
      focusWithVisibility(target)
      return
    }
    focusFallback()
  })
}

function confirmAction(account: Account, kind: ActionKind) {
  if (busy.value) return
  actionOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null
  actionError.value = ''
  action.value = { account, kind }
}

function closeAction() {
  if (busy.value) return
  const target = actionOpener
  actionOpener = null
  action.value = undefined
  actionError.value = ''
  restoreFocus(target)
}

function closeCredential() {
  const target = credentialOpener
  credentialOpener = null
  credentialSession++
  credential.value = undefined
  copied.value = false
  copyError.value = ''
  credentialNotice.value = ''
  restoreFocus(target)
}

async function retryCredentialLoad() {
  if (!credential.value || refreshing.value || loading.value) return
  credentialNotice.value = ''
  const refreshed = await load()
  if (disposed || !credential.value) return
  credential.value.refreshFailed = !refreshed
  if (refreshed) credentialNotice.value = '账号列表已更新。'
}

async function applyAction() {
  if (!action.value || busy.value) return
  const target = action.value
  const targetOpener = actionOpener
  const seq = ++opSeq
  busy.value = 'action'
  actionError.value = ''
  try {
    if (target.kind === 'reset') {
      const result = await resetPassword(target.account.id)
      if (disposed || seq !== opSeq) return
      actionOpener = null
      action.value = undefined
      credentialOpener = targetOpener
      credentialSession++
      credential.value = { username: result.account.username, password: result.temporary_password, kind: 'reset', refreshFailed: false }
      copied.value = false
      copyError.value = ''
      credentialNotice.value = ''
      const refreshed = await load()
      if (disposed || seq !== opSeq) return
      if (!refreshed && credential.value) credential.value.refreshFailed = true
    } else {
      await setAccountEnabled(target.account.id, target.kind === 'enable')
      if (disposed || seq !== opSeq) return
      actionOpener = null
      action.value = undefined
      await load()
      if (disposed || seq !== opSeq) return
      // Release the busy lock before choosing the fallback so a still-present
      // refresh control is a usable target, not a disabled one.
      busy.value = ''
      restoreFocus(targetOpener)
    }
  } catch (cause) {
    if (!disposed && seq === opSeq) actionError.value = messageOf(cause, '操作失败，请重试。')
  } finally {
    if (!disposed && seq === opSeq) busy.value = ''
  }
}


onMounted(() => void load())
onBeforeUnmount(() => {
  disposed = true
  loadSeq++
  opSeq++
  credentialSession++
  action.value = undefined
  credential.value = undefined
  actionOpener = null
  credentialOpener = null
})
</script>

<template>
  <WorkbenchFrame page="accounts" :business-modal-active="!!(action || credential)">
    <main class="page account-admin">
      <header class="account-page-head wb-head">
        <div class="account-page-head-copy">
          <p class="account-eyebrow wb-eyebrow">ACCOUNT DIRECTORY</p>
          <h1 ref="heading" tabindex="-1">账号管理</h1>
          <p class="account-lead wb-lead">创建和管理普通账号。每个人的聊天和附件仅本人可见。</p>
        </div>
        <button ref="refreshButton" type="button" class="account-refresh" :disabled="loading || refreshing || !!busy" @click="retryLoad">
          <AppIcon name="refresh" :size="16" />{{ refreshing ? '正在刷新…' : '刷新列表' }}
        </button>
      </header>

      <section class="account-create" aria-labelledby="create-title">
        <div class="account-section-copy">
          <p class="account-section-kicker">CREATE MEMBER</p>
          <h2 id="create-title">创建普通账号</h2>
          <p>创建后自动生成一次性临时密码，对方首次登录必须修改。</p>
        </div>
        <form class="account-create-form" @submit.prevent="create">
          <div class="account-field">
            <label for="account-username">用户名</label>
            <input id="account-username" v-model="username" required minlength="3" maxlength="64"
              pattern="[a-zA-Z0-9][a-zA-Z0-9_.\-]{2,63}" autocomplete="off" spellcheck="false"
              aria-describedby="username-hint" :disabled="!!busy || loading" />
            <p id="username-hint" class="account-field-hint">3～64 位英文字母、数字、下划线、点或短横线；服务端会转为小写。</p>
          </div>
          <button class="account-primary" type="submit" :disabled="!!busy || loading || refreshing">
            {{ busy === 'create' ? '正在创建…' : '创建账号' }}
          </button>
        </form>
        <p v-if="createError" class="account-error" role="alert">{{ createError }}</p>
      </section>

      <section class="account-list-section" aria-labelledby="accounts-list-title">
        <div class="account-list-head">
          <div>
            <p class="account-section-kicker">DIRECTORY</p>
            <h2 id="accounts-list-title">账号列表</h2>
            <p v-if="!loading">{{ items.length }} 个账号 · 唯一管理员不提供停用或重置入口</p>
          </div>
        </div>

        <p v-if="loading" class="account-loading wb-skeleton" role="status">正在读取账号列表…</p>

        <div v-else-if="loadError && !items.length" class="account-empty" role="alert">
          <AppIcon name="warning" :size="26" />
          <h3>账号列表读取失败</h3>
          <p>{{ loadError }}</p>
          <button type="button" class="account-secondary" @click="retryLoad">重试读取</button>
        </div>

        <div v-else-if="!items.length" class="account-empty">
          <AppIcon name="accounts" :size="26" />
          <h3>还没有账号</h3>
          <p>刷新列表以读取当前账号；管理员账号会随部署初始化。</p>
          <button type="button" class="account-secondary" @click="retryLoad">刷新列表</button>
        </div>

        <template v-else>
          <div v-if="loadError" class="account-error account-list-error" role="alert">
            <p>{{ loadError }}</p>
            <button type="button" class="account-inline-action" @click="retryLoad">重试刷新</button>
          </div>
          <div class="account-table-wrap" role="region" aria-label="账号列表，可用键盘滚动" tabindex="0" :aria-busy="refreshing ? 'true' : 'false'">
            <table class="account-table">
              <caption>账号列表 · {{ items.length }} 个账号</caption>
              <thead>
                <tr><th scope="col">用户名</th><th scope="col">角色</th><th scope="col">状态</th><th scope="col">操作</th></tr>
              </thead>
              <tbody>
                <tr v-for="account in items" :key="account.id">
                  <th scope="row">
                    <span class="account-name">{{ account.username }}</span>
                    <small v-if="isCurrent(account)" class="account-current">当前账号</small>
                  </th>
                  <td>{{ roleOf(account) }}</td>
                  <td>
                    <span :class="['account-status', statusOf(account).tone]"><i aria-hidden="true"></i>{{ statusOf(account).label }}</span>
                  </td>
                  <td>
                    <div v-if="account.role !== 'admin'" class="account-row-actions">
                      <button v-if="account.enabled" type="button" :aria-label="`停用账号：${account.username}`" :disabled="!!busy || loading || refreshing" @click="confirmAction(account, 'disable')">停用</button>
                      <button v-else type="button" :aria-label="`启用账号：${account.username}`" :disabled="!!busy || loading || refreshing" @click="confirmAction(account, 'enable')">启用</button>
                      <button type="button" :aria-label="`重置密码：${account.username}`" :disabled="!!busy || loading || refreshing" @click="confirmAction(account, 'reset')">重置密码</button>
                    </div>
                    <span v-else class="account-protected">唯一管理员</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="account-scroll-hint">窄屏时可在表格内左右滚动；键盘可用方向键或 Page Up / Page Down 读取。</p>
        </template>
      </section>

      <p class="account-footnote">停用或重置会立即撤销该账号的所有登录会话并停止正在生成的回答；个人聊天与附件仍仅本人可见。</p>

      <ModalSurface v-if="action" overlay-class="account-dialog-overlay" initial-focus=".account-confirm-cancel" :before-close="() => !!busy" @close="closeAction">
        <section class="account-dialog account-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="account-confirm-title" tabindex="-1">
          <header class="account-dialog-head">
            <div>
              <p class="account-section-kicker">{{ action.kind === 'reset' ? 'RESET CREDENTIAL' : action.kind === 'disable' ? 'DISABLE ACCOUNT' : 'ENABLE ACCOUNT' }}</p>
              <h2 id="account-confirm-title">{{ actionTitle }}</h2>
            </div>
            <button type="button" class="account-dialog-close" aria-label="关闭确认对话框" :disabled="!!busy" @click="closeAction"><AppIcon name="close" :size="18" /></button>
          </header>
          <div class="account-dialog-body account-confirm-body" role="region" aria-label="确认操作详情，可用键盘滚动" tabindex="0">
            <p class="account-dialog-account">账号：<strong>{{ action.account.username }}</strong> · {{ roleOf(action.account) }}</p>
            <p v-if="action.kind === 'disable'">该账号的所有设备将立即退出登录，正在生成的回答会停止；个人数据和聊天记录保留，重新启用后恢复登录。</p>
            <p v-else-if="action.kind === 'reset'">该账号的所有设备将退出登录，正在生成的回答会停止，并生成仅显示一次的临时密码；下次登录必须修改密码。</p>
            <p v-else>该账号将恢复登录能力，个人数据和聊天记录保持不变。</p>
            <p v-if="actionError" class="account-error" role="alert">{{ actionError }}</p>
          </div>
          <footer class="account-dialog-actions">
            <button type="button" class="account-secondary account-confirm-cancel" :disabled="!!busy" @click="closeAction">取消</button>
            <button type="button" class="account-primary account-confirm-apply" :disabled="!!busy" @click="applyAction">{{ actionApplyLabel }}</button>
          </footer>
        </section>
      </ModalSurface>

      <ModalSurface v-if="credential" overlay-class="account-dialog-overlay" initial-focus=".account-credential-copy" @close="closeCredential">
        <section class="account-dialog account-credential-dialog" role="dialog" aria-modal="true" aria-labelledby="account-credential-title" tabindex="-1">
          <header class="account-dialog-head">
            <div>
              <p class="account-section-kicker">{{ credential.kind === 'create' ? 'ACCOUNT CREATED' : 'PASSWORD RESET' }}</p>
              <h2 id="account-credential-title">{{ credentialTitle }}</h2>
            </div>
            <button type="button" class="account-dialog-close account-credential-close" aria-label="关闭临时密码对话框" @click="closeCredential"><AppIcon name="close" :size="18" /></button>
          </header>
          <div class="account-dialog-body account-credential-body" role="region" aria-label="临时密码详情，可用键盘滚动" tabindex="0">
            <p>仅此次显示，请交给账号使用者。关闭后无法再次查看；如未保存，可对成员重新执行重置密码。</p>
            <code class="account-credential-value" role="region" aria-label="临时密码，可用键盘滚动" tabindex="0">{{ credential.password }}</code>
            <p class="account-copy-status" role="status" aria-live="polite">{{ copied ? '已复制到剪贴板。' : '' }}</p>
            <p v-if="copyError" class="account-error" role="alert">{{ copyError }}</p>
            <div v-if="credential.refreshFailed" class="account-credential-warning" role="alert">
              <p>{{ credential.kind === 'create' ? '账号已创建' : '临时密码已生成' }}，但刷新账号列表失败：{{ loadError }}</p>
              <button type="button" class="account-inline-action" :disabled="refreshing" @click="retryCredentialLoad">{{ refreshing ? '正在刷新…' : '重试刷新列表' }}</button>
            </div>
            <p v-else-if="credentialNotice" class="account-notice" role="status">{{ credentialNotice }}</p>
          </div>
          <footer class="account-dialog-actions">
            <button type="button" class="account-primary account-credential-copy" @click="copyPassword">{{ copied ? '再次复制临时密码' : '复制临时密码' }}</button>
            <button type="button" class="account-secondary" @click="closeCredential">我已保存，关闭</button>
          </footer>
        </section>
      </ModalSurface>
    </main>
  </WorkbenchFrame>
</template>

<style scoped>
.workbench .account-admin { --aa-surface: var(--wb-surface); --aa-line: var(--wb-line); }
.account-admin .account-create { display: grid; gap: 18px; padding: 18px; }
.account-admin .account-create-form { margin: 0; }
.account-admin .account-list-section { padding: 0; border: none; background: transparent; }
.account-admin .account-table-wrap { background: var(--wb-surface); max-width: 100%; }
.account-admin .account-table :is(th,td) { overflow-wrap: anywhere; }
.account-admin .account-section-kicker { display: none; }
.account-admin .account-refresh { min-height: 44px; }
@media (min-width: 920px) {
  .account-admin .account-create { grid-template-columns: minmax(210px, 1fr) minmax(430px, 1.75fr); align-items: center; }
  .account-admin .account-create-form { flex-wrap: nowrap; }
  .account-create > .account-error { grid-column: 2; }
}
@media (max-width: 640px) {
  .account-admin .account-create-form { flex-direction: column; align-items: stretch; }
  .account-create-form .account-field { flex: auto; }
  .account-admin .account-create-form .account-primary { margin: 0; }
}
</style>
