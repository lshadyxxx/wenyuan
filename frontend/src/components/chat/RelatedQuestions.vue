<script setup lang="ts">
import type { RelatedQuestion } from './relatedQuestions'
defineProps<{ questions: RelatedQuestion[]; disabled: boolean }>()
const emit = defineEmits<{ choose: [item: RelatedQuestion] }>()
</script>
<template>
  <section v-if="questions.length" class="related-questions" aria-label="相关问题">
    <p>相关问题 · 点击只填入草稿，确认发送后才查询</p>
    <button v-for="item in questions" :key="item.id" type="button" :disabled="disabled" @click="emit('choose', item)">{{ item.question }}</button>
  </section>
</template>
<style scoped>
.related-questions{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}.related-questions p{flex-basis:100%;margin:0;color:#668773;font-size:12px}.related-questions button{padding:8px 12px;border:1px solid #dce8e0;border-radius:8px;background:#f6faf7;color:#385743;text-align:left;font:inherit;cursor:pointer}.related-questions button:disabled{opacity:.5;cursor:default}
</style>
