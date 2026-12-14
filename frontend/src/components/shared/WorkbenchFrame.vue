<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import WorkbenchNavigation from './WorkbenchNavigation.vue'
import WorkspaceTopbar from './WorkspaceTopbar.vue'
import { useServiceReadiness } from '../../composables/useServiceReadiness'
import { isAdmin } from '../../api/auth'
import { useWorkbenchMotion } from '../../composables/useWorkbenchMotion'
import '../../styles/workbench.css'

const pages = {
  knowledge: ['知识库', '/'], memory: ['个人记忆', '/memory'],
  capabilities: ['能力中心', '/capabilities'], accounts: ['账号管理', '/accounts'],
}
defineProps<{ page: keyof typeof pages; businessModalActive?: boolean }>()
const navigation = ref<InstanceType<typeof WorkbenchNavigation>>()
useWorkbenchMotion(() => navigation.value?.$el)
const router = useRouter()
const { status, refreshStatus } = useServiceReadiness()
function navigate(target: string) {
  void router.push(target === 'new-chat' ? '/chat' : target === 'models' ? '/services' : target === 'tasks' ? '/tasks' : '/')
}
onMounted(() => { if (isAdmin.value) void refreshStatus() })
</script>

<template>
  <WorkbenchNavigation ref="navigation" class="workbench" :class="{ 'kb-workspace': page === 'knowledge' }" ui2
    :page="page" :prefix="page === 'knowledge' ? 'kb' : page" :business-modal-active="businessModalActive" @navigate="navigate">
    <WorkspaceTopbar :crumb="pages[page][0]" :home-to="pages[page][1]" :status="status" />
    <slot />
  </WorkbenchNavigation>
</template>
