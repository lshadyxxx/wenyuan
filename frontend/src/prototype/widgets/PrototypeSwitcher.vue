<script setup lang="ts">
import { computed,onMounted,onUnmounted } from 'vue'
import { useRoute,useRouter } from 'vue-router'
const route=useRoute(),router=useRouter();const names=['A · 源项目布局','B · 资料中心','C · 知识流水线'];const keys=['A','B','C'];const index=computed(()=>Math.max(0,keys.indexOf(String(route.query.variant||'A'))));
function change(delta:number){router.replace({query:{...route.query,variant:keys[(index.value+delta+3)%3]}})}
function key(e:KeyboardEvent){if((e.target as HTMLElement).closest('input,textarea,select,[contenteditable="true"],[role="combobox"],[role="dialog"]'))return;if(e.key==='ArrowLeft'){e.preventDefault();change(-1)}if(e.key==='ArrowRight'){e.preventDefault();change(1)}}
onMounted(()=>window.addEventListener('keydown',key));onUnmounted(()=>window.removeEventListener('keydown',key));const dev=import.meta.env.DEV
</script>
<template><div v-if="dev" class="prototype-switcher" aria-label="原型布局切换"><span class="prototype-label">布局原型</span><button aria-label="上一个布局" @click="change(-1)">←</button><span>{{names[index]}}</span><button aria-label="下一个布局" @click="change(1)">→</button></div></template>
