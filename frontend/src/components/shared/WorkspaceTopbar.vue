<script setup lang="ts">
import { computed } from 'vue'
import { isAdmin } from '../../api/auth'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ crumb: string; homeTo: string; status: 'ready' | 'degraded' | 'unknown'; detailName?: string; detailTo?: string; currentName?: string }>()
const router = useRouter()
const serviceSummary = computed(() => props.status === 'ready' ? '基础服务就绪' : props.status === 'degraded' ? '基础服务降级' : '服务状态未知')
</script>

<template>
  <header class="topbar">
    <div class="breadcrumbs" :class="{ 'has-current-page': currentName }"><span>工作空间</span><AppIcon name="chevron" :size="13" />
      <button @click="router.push(homeTo)">{{ crumb }}</button>
      <template v-if="detailName"><AppIcon name="chevron" :size="13" /><router-link v-if="detailTo" class="breadcrumb-detail" :to="detailTo" :title="detailName">{{ detailName }}</router-link><span v-else class="breadcrumb-detail" :title="detailName">{{ detailName }}</span></template>
      <template v-if="currentName"><AppIcon name="chevron" :size="13" /><span aria-current="page">{{ currentName }}</span></template>
    </div>
    <button v-if="isAdmin" class="workspace-health" :class="status" @click="router.push('/services')"><i />{{ serviceSummary }}<AppIcon name="chevron" :size="12" /></button>
  </header>
</template>
