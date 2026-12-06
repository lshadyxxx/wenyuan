<script setup lang="ts">
import { computed, ref } from 'vue'
import type { KnowledgeBase } from '../../api/knowledgeBases'
import AppIcon from '../shared/AppIcon.vue'

// Second-level list inside the composer "+" menu. Selection stays with the chat page.
const KB_LIMIT = 100
const props = defineProps<{ modelValue: string[]; knowledgeBases: KnowledgeBase[] }>()
const emit = defineEmits<{ 'update:modelValue': [ids: string[]]; done: [] }>()
const search = ref('')
const filtered = computed(() => props.knowledgeBases.filter(item => item.name.toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase())))
function toggle(id: string, checked: boolean) { emit('update:modelValue', checked ? [...props.modelValue, id] : props.modelValue.filter(item => item !== id)) }
</script>

<template>
  <div class="kb-panel" role="group" aria-label="选择本轮知识库">
    <header class="add-panel-head">
      <h3>知识库</h3>
      <small>范围在发送时固定，之后的选择只影响下一问</small>
    </header>
    <label v-if="knowledgeBases.length" class="chat-upload-search"><AppIcon name="search" :size="15"/><input v-model="search" aria-label="搜索知识库" placeholder="搜索知识库名称"/></label>
    <div class="chat-upload-options">
      <label v-for="kb in filtered" :key="kb.id">
        <input type="checkbox" :value="kb.id" :checked="modelValue.includes(kb.id)" :disabled="!modelValue.includes(kb.id) && modelValue.length >= KB_LIMIT"
          @change="toggle(kb.id, ($event.target as HTMLInputElement).checked)"/>
        <span>{{ kb.name }}</span>
      </label>
      <p v-if="!filtered.length" class="add-panel-note">{{ knowledgeBases.length ? '没有匹配的知识库' : '暂无知识库，可直接普通对话' }}</p>
    </div>
    <footer>
      <span>已选 {{ modelValue.length }} / {{ KB_LIMIT }}</span>
      <button type="button" class="text-button" :disabled="!modelValue.length" @click="emit('update:modelValue', [])">清空</button>
      <button type="button" class="kb-done" @click="emit('done')">完成选择</button>
    </footer>
  </div>
</template>

<style scoped>
.kb-panel { display:flex; flex-direction:column; min-height:0; }
.kb-panel .chat-upload-search { margin:2px 8px 4px; padding:6px 9px; }
.kb-panel .chat-upload-options { flex:1; min-height:0; max-height:none; overflow:auto; margin:0; padding:0 4px; }
.kb-panel .chat-upload-options > label { padding:8px 6px; border-radius:6px; font-size:13px; color:#20352a; }
.kb-panel .chat-upload-options > label:hover { background:#f2f7f3; }
.kb-panel .chat-upload-options > label:has(input:disabled) { color:#718779; cursor:default; }
.kb-panel footer { display:flex; align-items:center; gap:10px; padding:8px 10px 4px; margin-top:4px; border-top:1px solid #e8f0eb; font-size:12px; color:#526458; }
.kb-panel footer > span { margin-right:auto; }
.kb-panel footer .text-button:disabled { opacity:.45; cursor:default; }
.kb-done { min-height:30px; padding:0 12px; border-radius:6px; background:#176b4a; color:#fff; font-size:12px; }
.kb-done:hover { background:#125a3e; }
</style>
