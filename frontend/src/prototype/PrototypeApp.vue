<script setup lang="ts">
// PROTOTYPE — source-inspired workspace in three layouts, no backend calls.
import { computed,ref } from 'vue'
import { useRoute,useRouter } from 'vue-router'
import { useDemo,type Doc,type Reference } from './demo'
import VariantA from './variants/VariantA.vue'
import VariantB from './variants/VariantB.vue'
import VariantC from './variants/VariantC.vue'
import AppIcon from '../components/shared/AppIcon.vue'
import PrototypeSwitcher from './widgets/PrototypeSwitcher.vue'
import KnowledgePage from './pages/KnowledgePage.vue'
import ReviewPage from './pages/ReviewPage.vue'
import ChatPage from './pages/ChatPage.vue'
import ServicesPage from './pages/ServicesPage.vue'
import PrototypeDialogs from './pages/PrototypeDialogs.vue'
import CitationDrawer from './widgets/CitationDrawer.vue'
const route=useRoute(),router=useRouter(),store=useDemo()
const page=computed(()=>String(route.params.page||'knowledge'))
const variant=computed(()=>String(route.query.variant||'A'))
const shell=computed(()=>({A:VariantA,B:VariantB,C:VariantC}[variant.value]||VariantA))
const selectedKb=computed(()=>store.kbs.find(k=>k.id===route.query.kb))
const currentDoc=computed(()=>store.docs.find(d=>d.id===route.query.doc))
const dialog=ref(''),reference=ref<Reference>()
function go(p:string,extra:Record<string,string>={}){if(p==='new-chat'){store.newSession();p='chat'}router.push({path:'/prototype/'+p,query:{variant:variant.value,...extra}})}
function review(doc:Doc){go('review',{kb:doc.kbId,doc:doc.id})}
</script>
<template>
  <component :is="shell" :page="page" @navigate="go">
    <template #history><div class="history-heading">最近对话 <span>{{store.sessions.length}}</span></div><button v-for="s in store.sessions.slice(0,5)" :key="s.id" class="history-item" :class="{selected:page==='chat'&&store.currentSessionId===s.id}" @click="store.currentSessionId=s.id;go('chat')"><AppIcon name="chat" :size="15"/><span>{{s.title}}</span></button></template>
    <header class="topbar"><div class="breadcrumbs"><span>工作空间</span><AppIcon name="chevron" :size="13"/><button @click="go('knowledge')">{{page==='chat'?'知识问答':page==='tasks'?'处理任务':page==='models'?'模型与服务':'知识库'}}</button><template v-if="selectedKb"><AppIcon name="chevron" :size="13"/><span>{{selectedKb.name}}</span></template></div><span class="demo-indicator"><span/>交互演示 <span class="topbar-separator">/</span> 数据仅保存在内存</span></header>
    <div class="demo-banner"><AppIcon name="spark" :size="15"/><span>前端 MVP 原型 · 解析、索引与回答均为模拟；TXT / Markdown 可读取本地正文，刷新将重置演示。</span><button @click="go('models')">查看范围 <AppIcon name="arrow" :size="14"/></button></div>
    <KnowledgePage v-if="page==='knowledge'" :kb="selectedKb" @open="id=>go('knowledge',{kb:id})" @back="go('knowledge')" @create="dialog='create'" @upload="dialog='upload'" @review="review" @ask="id=>{if(id)store.selectedKbIds=[id];go('chat')}"/>
    <ReviewPage v-else-if="page==='review'&&currentDoc" :key="currentDoc.id" :doc="currentDoc" @back="go('knowledge',{kb:currentDoc.kbId})" @ask="store.selectedKbIds=[currentDoc.kbId];go('chat')"/>
    <ChatPage v-else-if="page==='chat'" @reference="r=>reference=r"/>
    <ServicesPage v-else-if="page==='tasks'||page==='models'" :page="page" @review="review" @knowledge="go('knowledge')" @upload="dialog='upload'"/>
    <div v-else class="empty-state"><h2>页面关联的数据已重置</h2><p>原型只保存当前内存中的操作。</p><t-button @click="go('knowledge')">返回知识库</t-button></div>
  </component>
  <PrototypeDialogs :dialog="dialog" :kb="page==='knowledge'?selectedKb:undefined" @create="dialog='create'" @close="dialog=''" @created="id=>go('knowledge',{kb:id})"/>
  <CitationDrawer v-if="reference" :reference="reference" @close="reference=undefined"/>
  <Transition name="toast"><div v-if="store.notice" class="toast"><span class="online-dot"/>{{store.notice}}</div></Transition>
  <PrototypeSwitcher/>
</template>
