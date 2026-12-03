<script setup lang="ts">
import AppIcon from '../../components/shared/AppIcon.vue'
defineProps<{page:string}>();defineEmits(['navigate'])
</script>
<template><div class="shell variant-b"><header class="horizontal-nav"><a class="brand" href="/prototype/knowledge"><span class="brand-mark">W<span>✦</span></span><strong>问源</strong></a><nav><button v-for="n in [{id:'knowledge',text:'资料中心'},{id:'chat',text:'知识问答'},{id:'tasks',text:'处理任务'},{id:'models',text:'服务状态'}]" :key="n.id" :class="{active:page===n.id}" @click="$emit('navigate',n.id)">{{n.text}}</button></nav><span class="team-pill">跨境电商团队</span><t-button @click="$emit('navigate','new-chat')"><template #icon><AppIcon name="plus" :size="16"/></template>新对话</t-button></header><div class="shell-main"><slot/></div></div></template>
