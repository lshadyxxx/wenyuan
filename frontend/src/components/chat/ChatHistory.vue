<script setup lang="ts">
import type { ChatSession } from '../../api/qa'
defineProps<{ sessions: ChatSession[]; activeId?: string; more: boolean; busy: boolean; error: string }>()
defineEmits<{ open: [id: string]; loadMore: []; refresh: [] }>()
</script>
<template>
  <div class="chat-history-list"><div class="history-heading">历史对话 <button aria-label="刷新历史对话" @click="$emit('refresh')">刷新</button></div>
    <button v-for="s in sessions" :key="s.id" class="live-session-link" :class="{ active: activeId === s.id }" @click="$emit('open', s.id)">{{ s.title }}</button>
    <p v-if="error" role="alert">{{ error }}</p><p v-else-if="!sessions.length && !busy">暂无历史对话</p>
    <button v-if="more" :disabled="busy" class="history-more" @click="$emit('loadMore')">{{ busy ? '正在读取…' : '加载更多对话' }}</button>
  </div>
</template>
<style scoped>
.chat-history-list{overflow:auto;max-height:100%;font-size:12px;color:#486c54}.history-heading{display:flex;justify-content:space-between;align-items:center}.history-heading button,.history-more{font-size:12px;padding:8px;color:#087f46}.live-session-link{display:block;width:100%;padding:10px 16px;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:12px;color:#486c54}.live-session-link.active{background:#eaf7ee}.chat-history-list p{padding:10px;overflow-wrap:anywhere}
</style>
