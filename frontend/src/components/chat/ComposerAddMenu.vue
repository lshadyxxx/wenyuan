<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import type { KnowledgeBase } from '../../api/knowledgeBases'
import type { CapabilityEntry } from '../../api/capabilities'
import AppIcon from '../shared/AppIcon.vue'
import KnowledgeBasePicker from './KnowledgeBasePicker.vue'
import SkillPicker from './SkillPicker.vue'

// The composer "+" entry. Only open/closed state and the visible level live here;
// file, knowledge-base and skill selections are emitted to the chat page.
type Category = 'kb' | 'skill'
const props = defineProps<{
  shortcuts?: boolean
  kbIds: string[]
  knowledgeBases: KnowledgeBase[]
  skillId: string
  skills: CapabilityEntry[]
  skillsLoading: boolean
  skillsError: string
  /** Generation or submission in progress: skill switching is paused. */
  skillsDisabled: boolean
  /** Attachments in the draft block every otherwise usable skill. */
  skillBlockedReason: string
  /** Visible reason why files cannot be added; empty when allowed. */
  fileReason: string
  fileDisabled: boolean
}>()
const emit = defineEmits<{ pickFiles: []; 'update:kbIds': [ids: string[]]; 'update:skillId': [id: string]; refreshSkills: [] }>()

const menuId = useId()
const root = ref<HTMLElement>(), trigger = ref<HTMLButtonElement>(), menu = ref<HTMLElement>(), sub = ref<HTMLElement>()
const skillPanel = ref<InstanceType<typeof SkillPicker>>()
const open = ref(false), category = ref<Category | null>(null)
const direct = ref<Category | null>(null)
const kbTrigger = ref<HTMLButtonElement>(), skillTrigger = ref<HTMLButtonElement>()
const stacked = ref(false), placement = ref<'up' | 'down'>('up'), maxHeight = ref(400)

const selectedSkill = computed(() => props.skills.find(skill => skill.id === props.skillId))
const fileBlocked = computed(() => props.fileDisabled || !!props.fileReason)
const kbHint = computed(() => props.kbIds.length ? `已选 ${props.kbIds.length} 个` : '按名称搜索，可多选')
const skillHint = computed(() => props.skillsDisabled ? '回答生成中，完成后可切换'
  : props.skillId ? `当前：${selectedSkill.value?.display_name || '之前选择的技能'}` : '本轮使用一个技能')

const SIDE_BY_SIDE_WIDTH = 590
function place() {
  const anchor = root.value?.closest('form') ?? root.value
  if (!anchor) return
  const rect = anchor.getBoundingClientRect()
  const workspace = anchor.closest<HTMLElement>('.chat-workspace')
  const frame = workspace?.getBoundingClientRect() ?? { top: 0, bottom: innerHeight }
  const above = rect.top - frame.top - 12
  let below = frame.bottom - rect.bottom - 12
  if (workspace?.classList.contains('chat-start') && Math.max(above, below) < 220) {
    const shift = Math.min(220 - below, rect.bottom - frame.top - 72)
    if (shift > 0) {
      workspace.scrollTop += shift
      below = frame.bottom - anchor.getBoundingClientRect().bottom - 12
    }
  }
  placement.value = above >= 260 || above >= below ? 'up' : 'down'
  maxHeight.value = Math.max(180, Math.min(420, placement.value === 'up' ? above : below))
  stacked.value = rect.width < SIDE_BY_SIDE_WIDTH
}

function items() { return Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? []) }
function focusItem(target: number | Category) {
  const entries = items()
  const node = typeof target === 'number' ? entries.at(target) : entries.find(entry => entry.dataset.category === target)
  node?.focus({ preventScroll: true })
}

async function show(focus: 'first' | 'last' = 'first') {
  place()
  open.value = true
  await nextTick()
  focusItem(focus === 'first' ? 0 : -1)
}
function close(restoreFocus = false) {
  const target = direct.value === 'kb' ? kbTrigger : direct.value === 'skill' ? skillTrigger : trigger
  open.value = false
  category.value = null
  direct.value = null
  if (restoreFocus) target.value?.focus({ preventScroll: true })
}
function toggle() {
  if (open.value && !direct.value) return close(true)
  close()
  void show()
}
function shortcut(next: Category) {
  if (direct.value === next) return close(true)
  if (next === 'skill' && props.skillsDisabled) return
  direct.value = next
  void enter(next)
}

async function enter(next: Category) {
  if (next === 'skill' && props.skillsDisabled) return
  if (!open.value) { place(); open.value = true }
  category.value = next
  if (next === 'skill') emit('refreshSkills')
  await nextTick()
  if (next === 'skill') { if (!skillPanel.value?.focusFirst()) sub.value?.focus({ preventScroll: true }) }
  else (sub.value?.querySelector<HTMLElement>('input') ?? sub.value)?.focus({ preventScroll: true })
}
async function back() {
  if (direct.value) return close(true)
  const previous = category.value
  category.value = null
  await nextTick()
  if (previous) focusItem(previous)
}

function pickFiles() {
  if (fileBlocked.value) return
  close(true)
  emit('pickFiles')
}
function chooseSkill(id: string) {
  emit('update:skillId', id)
  close(true)
}

function onKey(event: KeyboardEvent) {
  if (!open.value) return
  const target = event.target as HTMLElement
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    category.value ? void back() : close(true)
    return
  }
  if (menu.value?.contains(target)) {
    const entries = items(), index = entries.indexOf(target as HTMLButtonElement)
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? entries.length - 1
        : (index + entries.length + (event.key === 'ArrowDown' ? 1 : -1)) % entries.length
      entries[next]?.focus()
    } else if (event.key === 'ArrowRight' && target.dataset.category) {
      event.preventDefault()
      void enter(target.dataset.category as Category)
    }
  } else if (target === sub.value && event.key === 'ArrowDown' && category.value === 'skill') {
    // Focus waits on the panel while the catalog loads; move into the list once it has entries.
    if (skillPanel.value?.focusFirst()) event.preventDefault()
  } else if (sub.value?.contains(target) && event.key === 'ArrowLeft' && !(target instanceof HTMLInputElement && target.type !== 'checkbox')) {
    event.preventDefault()
    void back()
  }
}

function outside(event: Event) {
  if (open.value && event.target instanceof Node && !root.value?.contains(event.target)) close()
}
function onResize() { if (open.value) place() }
watch(() => props.skillsDisabled, value => { if (value && category.value === 'skill') void back() })
watch(() => props.shortcuts, enabled => { if (!enabled && direct.value) close() })
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  window.addEventListener('resize', onResize)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  window.removeEventListener('resize', onResize)
})
defineExpose({ open: enter, close })
</script>

<template>
  <div ref="root" class="composer-add" @keydown="onKey">
    <span class="composer-add-anchor">
      <button ref="trigger" type="button" class="composer-add-trigger" aria-label="添加文件、知识库和技能"
        aria-haspopup="menu" :aria-expanded="open && !direct" :aria-controls="open && !direct ? menuId : undefined"
        @click="toggle" @keydown.down.prevent="!open && show()" @keydown.up.prevent="!open && show('last')">
        <AppIcon name="plus" :size="18" />
      </button>
      <span v-if="!open" class="composer-add-tip" aria-hidden="true">可添加文件、知识库和技能</span>
    </span>
    <template v-if="shortcuts">
      <button type="button" class="start-action start-file" :disabled="fileBlocked" :title="fileReason || '选择本地文件'" @click="pickFiles">
        <AppIcon name="upload" :size="16" />上传文件
      </button>
      <button ref="kbTrigger" type="button" class="start-action" :class="{ chosen: kbIds.length }" :aria-expanded="direct === 'kb'" @click="shortcut('kb')">
        <AppIcon name="book" :size="17" />知识库<AppIcon name="down" :size="13" />
      </button>
      <button ref="skillTrigger" type="button" class="start-action" :class="{ chosen: skillId }" :aria-expanded="direct === 'skill'" :disabled="skillsDisabled" @click="shortcut('skill')">
        <AppIcon name="box" :size="17" />技能<AppIcon name="down" :size="13" />
      </button>
    </template>

    <div v-if="open" class="composer-add-pop" :class="[direct, { stacked, direct: !!direct, down: placement === 'down' }]" :style="{ '--add-max': `${maxHeight}px` }">
      <div v-if="!direct" v-show="!stacked || !category" :id="menuId" ref="menu" role="menu" aria-label="添加到本轮" class="composer-add-menu">
        <button type="button" role="menuitem" class="add-item" :aria-disabled="fileBlocked" :aria-describedby="`${menuId}-file`" @click="pickFiles">
          <span class="add-glyph"><AppIcon name="file" :size="16" /></span>
          <span class="add-copy"><strong>添加文件</strong><small :id="`${menuId}-file`" :class="{ warn: fileReason }">{{ fileReason || '文档、表格或图片，每轮最多 20 个' }}</small></span>
        </button>
        <button type="button" role="menuitem" class="add-item" data-category="kb" aria-haspopup="true" :aria-expanded="category === 'kb'"
          :class="{ current: category === 'kb' }" :aria-describedby="`${menuId}-kb`" @click="enter('kb')">
          <span class="add-glyph"><AppIcon name="book" :size="16" /></span>
          <span class="add-copy"><strong>知识库</strong><small :id="`${menuId}-kb`">{{ kbHint }}</small></span>
          <AppIcon name="chevron" :size="14" class="add-chevron" />
        </button>
        <button type="button" role="menuitem" class="add-item" data-category="skill" aria-haspopup="true" :aria-expanded="category === 'skill'"
          :class="{ current: category === 'skill' }" :aria-disabled="skillsDisabled" :aria-describedby="`${menuId}-skill`" @click="enter('skill')">
          <span class="add-glyph"><AppIcon name="box" :size="16" /></span>
          <span class="add-copy"><strong>技能</strong><small :id="`${menuId}-skill`">{{ skillHint }}</small></span>
          <AppIcon name="chevron" :size="14" class="add-chevron" />
        </button>
      </div>

      <section v-if="category" ref="sub" class="composer-add-sub" tabindex="-1" :aria-label="category === 'kb' ? '知识库列表' : '技能列表'">
        <button v-if="stacked && !direct" type="button" class="add-back" @click="back"><AppIcon name="chevron" :size="14" class="add-back-icon" />返回</button>
        <KnowledgeBasePicker v-if="category === 'kb'" :model-value="kbIds" :knowledge-bases="knowledgeBases"
          @update:model-value="emit('update:kbIds', $event)" @done="close(true)" />
        <SkillPicker v-else ref="skillPanel" :model-value="skillId" :skills="skills" :loading="skillsLoading" :error="skillsError"
          :blocked-reason="skillBlockedReason" @update:model-value="chooseSkill" @refresh="emit('refreshSkills')" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.composer-add { flex:none; }
.composer-add-anchor { position:relative; display:inline-flex; }
.composer-add-trigger { display:grid; place-items:center; width:34px; height:34px; border:1px solid #dfeae2; border-radius:8px; background:#f8fbf9; color:#435f4f; transition:background-color .15s, color .15s, border-color .15s; }
.composer-add-trigger:hover { background:#eef5f0; color:#176347; }
.composer-add-trigger[aria-expanded=true] { background:#e9f3ec; border-color:#c4d9cb; color:#176347; }
.composer-add-trigger[aria-expanded=true] svg { transform:rotate(45deg); }
.start-action[aria-expanded=true] svg:last-child { transform:rotate(180deg); }
.composer-add-tip { position:absolute; left:0; bottom:calc(100% + 8px); z-index:41; padding:5px 9px; border-radius:6px; background:#20352a; color:#fff; font-size:12px; line-height:1.5; white-space:nowrap; opacity:0; pointer-events:none; transition:opacity .12s; }
.composer-add-trigger:is(:hover, :focus-visible) + .composer-add-tip { opacity:1; transition-delay:.25s; }
.composer-add-trigger:focus-visible + .composer-add-tip { transition-delay:0s; }
@media (hover:none) { .composer-add-tip { display:none; } }

/* Anchored to the composer form so the draft stays visible while the menu is open. */
.composer-add-pop { position:absolute; left:0; bottom:calc(100% + 8px); z-index:40; display:flex; align-items:flex-end; gap:8px; max-width:100%; }
.composer-add-pop.down { bottom:auto; top:calc(100% + 8px); align-items:flex-start; }
.composer-add-menu, .composer-add-sub { max-height:var(--add-max); border:1px solid #d8e4db; border-radius:10px; background:#fff; box-shadow:0 8px 24px #112c201c; color:#20352a; }
.composer-add-menu { flex:none; width:244px; padding:5px; overflow:auto; }
.composer-add-sub { display:flex; flex-direction:column; width:340px; min-height:0; padding:5px 4px 6px; overflow:hidden; }
.composer-add-sub > :deep(div) { max-height:calc(var(--add-max) - 12px); }
.composer-add-sub:focus-visible { outline:2px solid #176347; outline-offset:2px; }
.stacked .composer-add-menu, .stacked .composer-add-sub { width:min(340px, calc(100vw - 32px)); }
.stacked .composer-add-sub > :deep(div) { max-height:calc(var(--add-max) - 48px); }
.composer-add:has(.start-action) { display:flex; align-items:center; gap:4px; max-width:100%; }
.start-action { display:inline-flex; gap:6px; align-items:center; min-height:36px; padding:0 10px; color:#405d4e; border-radius:8px; white-space:nowrap; font-size:13px; }
.start-action:is(:hover:enabled,[aria-expanded=true],.chosen) { color:#125b3e; background:#e9f3ec; }
.start-action:disabled { cursor:not-allowed; opacity:.5; }
.direct .composer-add-sub > :deep(div) { max-height:calc(var(--add-max) - 12px); }
@media (min-width:641px) {
  .composer-add:has(.start-action) .composer-add-anchor { margin-right:6px; }
  .composer-add-pop.kb { left:clamp(0px, 100% - 340px, 146px); }
  .composer-add-pop.skill { left:clamp(0px, 100% - 340px, 240px); }
}
@media (max-width:640px) {
  .start-file { display:none; }
  .start-action { min-height:40px; gap:4px; padding:0 6px; }
  .composer-add:has(.start-action) .composer-add-trigger { width:38px; height:40px; }
}
@media (max-width:360px) { .start-action svg:last-child { display:none; } }
@media (prefers-reduced-motion:no-preference) {
  .start-action { transition:background-color 130ms, color 130ms, transform 100ms; }
  .start-action:enabled:active { transform:scale(.97); }
  .composer-add-trigger svg, .start-action svg:last-child { transition:transform 170ms cubic-bezier(.2,.7,.22,1); }
  .composer-add-pop { --entry-offset:5px; transform-origin:bottom left; animation:show-tools 150ms cubic-bezier(.2,.7,.22,1); }
  .composer-add-pop.down { --entry-offset:-5px; transform-origin:top left; }
  @keyframes show-tools { from { opacity:.6; transform:translateY(var(--entry-offset)) scale(.985); } }
}
@media (prefers-reduced-motion:reduce) {
  .composer-add-trigger, .composer-add-tip { transition:none; }
}

.add-item { display:grid; grid-template-columns:30px minmax(0,1fr) auto; align-items:center; gap:10px; width:100%; padding:7px 8px; border-radius:7px; color:inherit; text-align:start; }
.add-item:not([aria-disabled=true]):hover { background:#f2f7f3; }
.add-item.current { background:#e9f3ec; }
.add-item.current .add-copy strong { color:#176347; }
.add-item:focus-visible { outline:2px solid #176347; outline-offset:-2px; }
.add-item[aria-disabled=true] { cursor:not-allowed; color:#5f7166; }
.add-glyph { display:grid; place-items:center; width:30px; height:30px; border-radius:7px; background:#f0f5f1; color:#176347; }
.add-item[aria-disabled=true] .add-glyph { color:#8a9b90; background:#f3f5f3; }
.add-copy { min-width:0; }
.add-copy strong { display:block; font-size:13px; font-weight:500; line-height:1.5; }
.add-copy small { display:block; font-size:12px; line-height:1.45; color:#5f7166; overflow-wrap:anywhere; }
.add-copy small.warn { color:#794e1c; }
.add-chevron { color:#8a9b90; }
.add-item.current .add-chevron { color:#176347; }
.add-back { display:inline-flex; align-items:center; gap:4px; align-self:flex-start; min-height:30px; margin:0 0 4px 2px; padding:0 8px 0 4px; border-radius:6px; color:#435f4f; font-size:12px; }
.add-back:hover { background:#f2f7f3; color:#176347; }
.add-back-icon { transform:rotate(180deg); }

:deep(.add-panel-head) { display:flex; flex-direction:column; gap:1px; padding:4px 8px 6px; }
:deep(.add-panel-head h3) { margin:0; font-size:13px; font-weight:600; color:#20352a; }
:deep(.add-panel-head small) { font-size:12px; color:#5f7166; line-height:1.5; }
:deep(.add-panel-note) { margin:0; padding:8px; color:#526458; font-size:13px; line-height:1.6; }
:deep(.add-panel-retry) { padding:2px 4px; color:#176347; text-decoration:underline; }
</style>
