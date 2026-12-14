<script setup lang="ts">
import { computed, ref } from 'vue'
import type { KnowledgeBase } from '../../api/knowledgeBases'
import type { CapabilityEntry } from '../../api/capabilities'
import type { DraftAttachment } from '../../composables/chatUploadAttachments'
import AppIcon from '../shared/AppIcon.vue'
import AttachmentTray from './AttachmentTray.vue'
import ComposerAddMenu from './ComposerAddMenu.vue'
const props = withDefaults(defineProps<{
  welcome?: boolean
  modelValue: string; kbIds: string[]; knowledgeBases: KnowledgeBase[]; attachments: DraftAttachment[]; now: number
  canSend: boolean; busy: boolean; active: boolean; stopping: boolean; notice: string
  skillId?: string; skills?: CapabilityEntry[]; skillsLoading?: boolean; skillsError?: string
}>(), { skillId: '', skills: () => [], skillsLoading: false, skillsError: '' })
const emit = defineEmits<{
  'update:modelValue': [text: string]; 'update:kbIds': [ids: string[]]; 'update:skillId': [id: string]; refreshSkills: []
  files: [files: File[]]; remove: [clientId: string]; retry: [clientId: string]; send: []; stop: []
}>()
const fileInput = ref<HTMLInputElement>(), textarea = ref<HTMLTextAreaElement>()
defineExpose({ focus: () => textarea.value?.focus() })
const accept = '.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.epub,.mhtml,.xmind,.txt,.md,.markdown,.csv,.json,.xml,.html,.htm,.yaml,.yml,.log,.jpg,.jpeg,.png,.gif,.bmp,.tiff,.webp,.docm,.pptm,.xlsm,.odt,.ods,.odp,.rtf'
function files(event: Event) { const input = event.target as HTMLInputElement; emit('files', Array.from(input.files || [])); input.value = '' }
function enter(event: KeyboardEvent) { if (event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return; event.preventDefault(); emit('send') }

const kbName = (id: string) => props.knowledgeBases.find(item => item.id === id)?.name || '已删除或不可用的知识库'
const selectedSkill = computed(() => props.skills.find(skill => skill.id === props.skillId))
const skillName = computed(() => selectedSkill.value?.display_name || '之前选择的技能')
// Keep the tag while the catalog reloads; only report a reason the backend has confirmed.
const skillReason = computed(() => props.skillId && !props.skillsLoading && !props.skillsError && !selectedSkill.value?.executable
  ? selectedSkill.value?.unavailable_reason || '之前选择的技能已不可用' : '')
const fileReason = computed(() => props.skillId ? '先清除技能选择' : props.attachments.length >= 20 ? '每轮最多 20 个附件' : '')
const skillBlockedReason = computed(() => props.attachments.length ? '请先移除附件' : '')
const removeKb = (id: string) => emit('update:kbIds', props.kbIds.filter(item => item !== id))
</script>
<template>
  <div class="composer-area chat-upload-composer">
    <form class="composer" @submit.prevent="emit('send')">
      <AttachmentTray :items="attachments" :now="now" :disabled="busy" @remove="emit('remove', $event)" @retry="emit('retry', $event)" />
      <textarea ref="textarea" :value="modelValue" aria-label="输入问题" title="Enter 发送，Shift + Enter 换行" :placeholder="welcome ? '输入问题，或描述你想完成的任务…' : '输入问题…'" rows="1" maxlength="4000"
        @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)" @keydown.enter="enter" />
      <div class="chat-upload-tools">
        <div class="chat-upload-controls">
          <input ref="fileInput" type="file" multiple :accept="accept" aria-label="选择附件文件" class="chat-upload-input" :disabled="busy || !!fileReason" @change="files" />
          <ComposerAddMenu :shortcuts="welcome" :kb-ids="kbIds" :knowledge-bases="knowledgeBases" :skill-id="skillId" :skills="skills"
            :skills-loading="skillsLoading" :skills-error="skillsError" :skills-disabled="busy || active"
            :skill-blocked-reason="skillBlockedReason" :file-reason="fileReason" :file-disabled="busy"
            @pick-files="fileInput?.click()" @update:kb-ids="emit('update:kbIds', $event)"
            @update:skill-id="emit('update:skillId', $event)" @refresh-skills="emit('refreshSkills')" />
          <ul v-if="kbIds.length || skillId" class="composer-tags" aria-label="本轮已选">
            <li v-if="skillId" class="composer-tag skill" :class="{ unavailable: skillReason }">
              <AppIcon :name="skillReason ? 'warning' : 'box'" :size="13" />
              <span>{{ skillName }}</span>
              <button type="button" aria-label="清除技能选择" title="清除技能选择" :disabled="busy || active" @click="emit('update:skillId', '')"><AppIcon name="close" :size="12" /></button>
            </li>
            <li v-for="id in kbIds" :key="id" class="composer-tag">
              <AppIcon name="book" :size="13" />
              <span>{{ kbName(id) }}</span>
              <button type="button" :aria-label="'移除知识库 ' + kbName(id)" :title="'移除知识库 ' + kbName(id)" @click="removeKb(id)"><AppIcon name="close" :size="12" /></button>
            </li>
          </ul>
        </div>
        <span v-if="welcome" class="send-hint">Enter 发送</span>
        <button v-if="active" type="button" class="send-button stop-button" aria-label="停止生成" :disabled="stopping" @click="emit('stop')"><AppIcon name="stop" :size="16" />{{ stopping ? '正在停止…' : '停止' }}</button>
        <button v-else type="submit" class="send-button" aria-label="发送问题" :disabled="!canSend"><AppIcon name="send" :size="19" /></button>
      </div>
      <p v-if="skillReason" class="chat-upload-notice composer-skill-reason" role="status">{{ skillReason }}。请选择其他技能，或清除当前选择。</p>
      <slot name="notice" />
      <p v-if="notice" role="status" class="chat-upload-notice">{{ notice }}</p>
    </form>
    <span v-if="busy || active" class="composer-status" role="status">{{ active ? '正在生成回答' : '正在提交，请稍候…' }}</span>
  </div>
</template>

<style scoped>
.composer-status { position:absolute; width:1px; height:1px; padding:0; overflow:hidden; clip-path:inset(50%); white-space:nowrap; }
.composer { position:relative; }
.send-hint { font-size:12px; line-height:38px; color:#62766b; }
@media (max-width:780px), (pointer:coarse) { .send-hint { display:none; } }
.chat-upload-composer .chat-upload-controls { align-items:flex-start; gap:8px; }
/* Tags sit beside "+" while there is room and move to their own row on narrow composers. */
.composer-tags { display:flex; flex-wrap:wrap; align-items:center; gap:6px; min-width:0; flex:1 1 200px; min-height:34px; margin:0; padding:0; list-style:none; }
.composer-tag { display:inline-flex; align-items:center; gap:5px; max-width:100%; min-height:30px; padding:0 2px 0 8px; border:1px solid #dcebe1; border-radius:6px; background:#f3f8f5; color:#2f5a42; font-size:12px; line-height:1.4; }
.composer-tag > svg { flex:none; color:#176347; }
.composer-tag > span { min-width:0; overflow-wrap:anywhere; }
.composer-tag button { display:grid; place-items:center; flex:none; width:24px; height:24px; border-radius:5px; color:#536159; }
.composer-tag button:hover:enabled { background:#e3efe7; color:#176347; }
.composer-tag button:disabled { opacity:.45; cursor:default; }
.composer-tag.skill { background:#e9f3ec; border-color:#c4d9cb; color:#176347; font-weight:500; }
.composer-tag.unavailable { background:#fbf2e4; border-color:#e5d5b9; color:#794e1c; }
.composer-tag.unavailable > svg { color:#794e1c; }
.composer-skill-reason { color:#794e1c; overflow-wrap:anywhere; }
</style>
