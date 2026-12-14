<script setup lang="ts">
import { computed } from 'vue'
import type { MemoryItem } from '../../api/memory'
import ModalSurface from '../shared/ModalSurface.vue'
import AppIcon from '../shared/AppIcon.vue'
import { formatDate } from '../../utils/datetime'
import { visibleText } from '../../utils/memoryWorkbench'

const props = defineProps<{ row?: MemoryItem; error: string }>()
defineEmits<{ close: []; retry: [] }>()
const allowed = computed(() => props.row && !props.row.deleted_at && !['invalidated','deleted'].includes(props.row.status))
</script>

<template>
  <ModalSurface overlay-class="wb-overlay mem-history" initial-focus=".mem-history-close" @close="$emit('close')">
    <section role="dialog" aria-modal="true" aria-label="历史与来源">
      <header class="mem-line"><h2>历史与来源</h2><button class="mem-history-close" aria-label="关闭历史与来源" @click="$emit('close')"><AppIcon name="close"/></button></header>
      <p v-if="error" role="alert">{{ error }} <button @click="$emit('retry')">重试</button></p>
      <p v-else-if="!row" role="status">正在读取历史…</p>
      <p v-else-if="!allowed">来源已撤销或条目已删除。</p>
      <template v-else>
        <h3>{{ row.attribute_name || row.attribute_key }}</h3>
        <p class="mem-value">{{ visibleText(row) }}</p>
        <small>最近 30 版</small>
        <article v-for="revision in row.revisions.slice(0,30)" :key="revision.id">
          <strong>版本 {{ revision.revision_no }}</strong> · {{ formatDate(revision.recorded_at) }}
          <p v-if="revision.redacted || !revision.text">正文已脱敏或不可用</p>
          <template v-else>
            <p class="mem-value">{{ revision.text }}</p>
            <p v-if="revision.conditions.length">条件：{{ revision.conditions.map(value => typeof value === 'string' ? value : JSON.stringify(value)).join('、') }}</p>
            <p>有效期：{{ revision.valid_from ? formatDate(revision.valid_from) : '不限' }} 至 {{ revision.valid_to ? formatDate(revision.valid_to) : '不限' }}</p>
            <p v-for="source in revision.sources" :key="source.source_id">{{ source.message_created_at ? formatDate(source.message_created_at) : '来源' }} · {{ source.status !== 'eligible' ? '来源已撤销' : source.quote_redacted || !source.quote ? '摘录已脱敏' : source.quote }}</p>
          </template>
        </article>
      </template>
    </section>
  </ModalSurface>
</template>

<style scoped>
section { width:min(480px,100vw); height:100dvh; margin-left:auto; padding:0 22px 24px; background:#fffdf7; overflow:auto; overscroll-behavior:contain; }
header { position:sticky; top:0; padding:12px 0; justify-content:space-between; background:#fffdf7; border-bottom:1px solid #d8ded8; }
button { width:44px; height:44px; }
article { padding:18px 0; border-top:1px solid #d8ded8; }
p { margin:10px 0; }
h3 { margin:20px 0 0; }
</style>
