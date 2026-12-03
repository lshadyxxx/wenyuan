<script setup lang="ts">
import { computed, ref } from 'vue'
import type { KnowledgeBase } from '../../api/knowledgeBases'
import AppIcon from '../shared/AppIcon.vue'
import { useModalFocus } from '../../composables/useModalFocus'
const props = defineProps<{ modelValue: string[]; knowledgeBases: KnowledgeBase[] }>()
const emit = defineEmits<{ 'update:modelValue': [ids: string[]] }>()
const open = ref(false), search = ref(''), dialog = ref<HTMLElement>()
useModalFocus(dialog, () => open.value, () => { open.value = false })
const name = (id: string) => props.knowledgeBases.find(item => item.id === id)?.name || '已删除或不可用的知识库'
const filtered = computed(() => props.knowledgeBases.filter(item => item.name.toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase())))
function toggle(id: string, checked: boolean) { emit('update:modelValue', checked ? [...props.modelValue, id] : props.modelValue.filter(item => item !== id)) }
</script>
<template>
  <div class="chat-upload-kb">
    <button type="button" class="chat-upload-tool" aria-label="选择本轮知识库" aria-haspopup="dialog" :aria-expanded="open" @click="open = true"><AppIcon name="book" :size="16"/>{{ modelValue.length ? `知识库 · ${modelValue.length}` : '选择知识库' }}<AppIcon name="down" :size="12"/></button>
    <div v-if="modelValue.length" class="chat-upload-tags" aria-label="已选知识库"><span v-for="id in modelValue" :key="id" class="chat-upload-tag">{{ name(id) }}<button type="button" :aria-label="'移除知识库 ' + name(id)" @click="toggle(id, false)"><AppIcon name="close" :size="12"/></button></span><button type="button" class="text-button" @click="emit('update:modelValue', [])">清空知识库</button></div>
    <div v-if="open" class="chat-upload-picker-overlay" @click.self="open = false"><section ref="dialog" tabindex="-1" class="chat-upload-picker" role="dialog" aria-modal="true" aria-label="本轮知识库范围"><header><h3>选择本轮知识库</h3><button type="button" aria-label="关闭知识库选择" class="icon-button" @click="open = false"><AppIcon name="close" :size="18"/></button></header><p>范围在发送时固定，之后的选择只影响下一问。</p><label class="chat-upload-search"><AppIcon name="search" :size="17"/><input v-model="search" aria-label="搜索知识库" placeholder="搜索知识库名称"/></label><div class="chat-upload-options"><label v-for="kb in filtered" :key="kb.id"><input type="checkbox" :value="kb.id" :checked="modelValue.includes(kb.id)" :disabled="!modelValue.includes(kb.id) && modelValue.length >= 100" @change="toggle(kb.id, ($event.target as HTMLInputElement).checked)"/><span>{{ kb.name }}</span></label><p v-if="!filtered.length">{{ knowledgeBases.length ? '没有匹配的知识库' : '暂无知识库，可直接普通对话' }}</p></div><footer><span>已选 {{ modelValue.length }} / 100</span><button type="button" class="text-button" @click="emit('update:modelValue', [])">清空选择</button><button type="button" class="t-button" @click="open = false">完成选择</button></footer></section></div>
  </div>
</template>
