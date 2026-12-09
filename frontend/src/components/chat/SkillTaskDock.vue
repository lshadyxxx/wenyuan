<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { SkillTaskView } from '../../api/qa'
const props = defineProps<{ tasks: SkillTaskView[]; activeId?: string; busy?: boolean; error?: string }>()
const emit = defineEmits<{ command: [task: SkillTaskView, action: 'pause' | 'resume' | 'close' | 'transfer_to_new_session']; plain: [] }>()
// Collapsed by default: the inline task panel already shows the current task, so the list only opens on request.
const collapseKey = 'wenyuan-task-dock-collapsed'
const collapsed = ref(true), expanded = ref(''), confirmClose = ref('')
function toggle() { collapsed.value = !collapsed.value; try { localStorage.setItem(collapseKey, String(collapsed.value)) } catch {} }
const panel = ref<HTMLElement | null>(null)
const position = ref<{ x: number; y: number } | null>(null)
const mobileBottom = ref(160)
const narrow = ref(false)
const labels: Record<string, string> = { running: '执行中', waiting: '等待补充或确认', ready: '准备继续', paused: '已暂停', pausing: '正在暂停', blocked: '需要处理', ended: '已结束', closed: '已关闭', expired: '已过期' }
const outcomeLabels: Record<string, string> = { complete: '完整结果', partial: '部分结果', blocked: '未完成', none: '未完成' }
const style = computed(() => ({'--task-dock-bottom':mobileBottom.value+'px','--task-dock-top':(position.value?.y ?? 120)+'px',...(position.value ? { left: position.value.x+'px', top: position.value.y+'px', right: 'auto' } : {})}))
function bounds(x: number, y: number) {
  const host = document.querySelector('.live-chat-workspace')?.getBoundingClientRect()
  const left = host ? Math.max(8, host.left+8) : 8
  const composerTop=document.querySelector('.chat-upload-composer')?.getBoundingClientRect().top ?? innerHeight-152
  return { x: Math.max(left, Math.min(x, innerWidth-(panel.value?.offsetWidth || 320)-8)), y: Math.max(72, Math.min(y, composerTop-(panel.value?.offsetHeight || 80)-8)) }
}
let start: { x: number; y: number; px: number; py: number } | null = null
function drag(event: PointerEvent) {
  if ((event.target as HTMLElement).closest('button') || innerWidth < 700) return
  const rect = panel.value!.getBoundingClientRect()
  start = { x: event.clientX, y: event.clientY, px: rect.left, py: rect.top }
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
}
function move(event: PointerEvent) { if (start) position.value = bounds(start.px+event.clientX-start.x, start.py+event.clientY-start.y) }
function end() {
  if (!start) return
  start = null
  if (position.value) {
    if (innerWidth-position.value.x-(panel.value?.offsetWidth || 320) < 36) position.value.x = innerWidth-(panel.value?.offsetWidth || 320)-12
    try { localStorage.setItem('wenyuan-task-dock-position', JSON.stringify(position.value)) } catch {}
  }
}
function reset() { position.value = null; try { localStorage.removeItem('wenyuan-task-dock-position') } catch {} }
function resize() {
  const nextNarrow = innerWidth < 700
  if (nextNarrow && !narrow.value) collapsed.value = true
  narrow.value = nextNarrow
  if (position.value) position.value = bounds(position.value.x,position.value.y)
  const composer=document.querySelector('.chat-upload-composer')?.getBoundingClientRect()
  if (composer) mobileBottom.value=Math.max(16,innerHeight-composer.top+8)
}
let observer: ResizeObserver | undefined
watch(() => props.tasks.length, async () => { await nextTick(); resize() })
function expiry(task: SkillTaskView) { return task.expires_at ? new Date(task.expires_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })+' 到期' : '创建后24小时到期' }
function allowed(task: SkillTaskView, action: string) { return task.permitted_actions?.includes(action) ?? true }
onMounted(() => {
  try { if (innerWidth >= 700 && localStorage.getItem(collapseKey) === 'false') collapsed.value = false } catch {}
  try { const saved = JSON.parse(localStorage.getItem('wenyuan-task-dock-position') || 'null'); if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) position.value = bounds(saved.x,saved.y) } catch {}
  window.addEventListener('resize',resize)
  window.visualViewport?.addEventListener('resize',resize)
  observer=new ResizeObserver(resize)
  const composer=document.querySelector('.chat-upload-composer')
  if (composer) observer.observe(composer)
  resize()
})
onBeforeUnmount(() => { window.removeEventListener('resize',resize);window.visualViewport?.removeEventListener('resize',resize);observer?.disconnect() })
</script>

<template>
  <aside v-if="tasks.length || error" ref="panel" class="skill-task-dock" :class="{ collapsed }" :style="style" aria-label="业务任务列表" @keydown.esc.stop="collapsed = true">
    <header @pointerdown="drag" @pointermove="move" @pointerup="end" @pointercancel="end">
      <strong title="最多保留5个任务、24小时；满额新建时移出最早结束的任务，历史结果保留。">业务任务 <span>{{ tasks.length }}/5</span></strong>
      <div><button v-if="!narrow && !collapsed" type="button" @click="reset">重置位置</button><button type="button" :aria-expanded="!collapsed" @click="toggle">{{ collapsed ? '展开' : '折叠' }}</button></div>
    </header>
    <div v-if="!collapsed" class="dock-body">
      <ol>
        <li v-for="task in tasks" :key="task.id" :class="{ selected: activeId === task.id }">
          <button class="task-heading" type="button" :aria-expanded="expanded === task.id" @click="expanded = expanded === task.id ? '' : task.id">
            <strong>{{ task.display_name }}<span v-if="task.parameters.sku || task.parameters.item_keyword"> · {{ task.parameters.sku || task.parameters.item_keyword }}</span></strong>
            <span>{{ activeId === task.id && task.status !== 'ended' ? '当前 · ' : '' }}{{ labels[task.status] || task.status }}{{ task.status === 'ended' ? ' · '+(outcomeLabels[task.outcome || 'none'] || '未完成') : task.outcome === 'partial' ? ' · 部分结果' : '' }}</span>
          </button>
          <div v-if="expanded === task.id" class="task-detail">
            <p>{{ expiry(task) }}</p>
            <p v-if="task.interaction">{{ task.interaction.payload.question }}</p>
            <div class="dock-actions">
              <button v-if="allowed(task, 'resume')" type="button" :disabled="busy || ['running','pausing'].includes(task.status)" @click="emit('command',task,'resume')">在本会话继续</button>
              <button v-if="allowed(task, 'pause')" type="button" :disabled="busy || ['paused','pausing'].includes(task.status)" @click="emit('command',task,'pause')">暂停</button>
              <button v-if="allowed(task, 'transfer_to_new_session')" type="button" :disabled="busy || task.status === 'pausing'" @click="emit('command',task,'transfer_to_new_session')">在新会话继续</button>
              <button v-if="allowed(task, 'close')" type="button" :disabled="busy || task.status === 'pausing'" @click="confirmClose = task.id">关闭任务</button>
            </div>
            <div v-if="confirmClose === task.id" class="close-confirm">
              <p>关闭后不能直接续接；已有消息和结果保留。</p>
              <button type="button" :disabled="busy" @click="emit('command',task,'close'); confirmClose = ''">确认关闭</button>
              <button type="button" @click="confirmClose = ''">保留任务</button>
            </div>
          </div>
        </li>
      </ol>
      <button type="button" class="plain-action" @click="emit('plain')">切回普通咨询</button>
      <details class="dock-note"><summary>保留规则</summary><p>最多保留5个任务、24小时；满额新建时移出最早结束的任务，历史结果保留。</p></details>
      <p v-if="error" class="dock-error" role="alert">{{ error }}</p>
    </div>
  </aside>
</template>

<style scoped>
.skill-task-dock { position: fixed; z-index: 35; right: 24px; top: 120px; width: 326px; max-width: calc(100vw - 24px); color: #294536; background: #fff; border: 1px solid #bacdc0; border-radius: 12px; font-size: 13px; line-height: 1.5; }
.skill-task-dock header { display:flex; justify-content:space-between; align-items:center; padding:12px; gap:8px; cursor:grab; touch-action:none; background:#f0f5f1; border-radius:12px 12px 0 0; }
.skill-task-dock.collapsed { width:auto; right:12px; }
.skill-task-dock.collapsed header { padding:4px 4px 4px 12px; border-radius:12px; }
.skill-task-dock header strong { white-space:nowrap; }
.skill-task-dock header span { font-weight:400; font-variant-numeric:tabular-nums; }
.skill-task-dock button { font:inherit; color:inherit; background:transparent; border:0; padding:6px 8px; min-height:34px; border-radius:5px; cursor:pointer; }
.skill-task-dock button:hover { background:#e7f0e9; }
.skill-task-dock button:disabled { opacity:.55; cursor:default; }
.skill-task-dock button:focus-visible { outline:2px solid #176b4a; outline-offset:2px; }
.dock-body { max-height:max(40px,min(55vh,520px,calc(100dvh - var(--task-dock-bottom,160px) - var(--task-dock-top,120px) - 64px))); overflow:auto; padding:0 12px 12px; }
.dock-note { color:#526457; font-size:12px; margin:12px 0; }
.dock-note summary { cursor:pointer; width:fit-content; }
.dock-note summary:focus-visible { outline:2px solid #176b4a; outline-offset:3px; }
ol { padding:0; margin:0; list-style:none; }
li { border-top:1px solid #dae4dc; padding:7px 0; }
li.selected { background:#f4f8f4; }
.task-heading { display:grid; gap:3px; text-align:left; width:100%; overflow-wrap:anywhere; }
.task-heading > span,.task-detail > p { font-size:12px; color:#526457; }
.task-detail { padding:0 8px; }
.dock-actions { display:flex; flex-wrap:wrap; gap:4px; }
.dock-actions button { border:1px solid #bfd0c4; }
.close-confirm { padding:8px; background:#fff6eb; color:#714b21; }
.plain-action { margin-top:10px; text-decoration:underline; text-underline-offset:3px; }
.dock-error { color:#a33d2d; }
@media(max-width:699px) { .skill-task-dock { top:auto!important; left:12px!important; right:12px!important; bottom:var(--task-dock-bottom,160px); width:auto; } .dock-body { max-height:max(80px,min(40vh,calc(100dvh - var(--task-dock-bottom,160px) - 140px))); } .skill-task-dock header { cursor:default; } }
@media(max-height:650px) { .skill-task-dock { top:auto!important; bottom:var(--task-dock-bottom,160px); } .dock-body { max-height:max(40px,calc(100dvh - var(--task-dock-bottom,160px) - 132px)); } }
</style>
