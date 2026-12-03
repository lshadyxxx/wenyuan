<script setup lang="ts">
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
defineProps<{ page: string }>()
defineEmits<{ navigate: [page: string] }>()
</script>
<template>
  <WorkspaceShell :page="page" @navigate="$emit('navigate', $event)">
    <template #history><slot name="history" /></template>
    <slot />
  </WorkspaceShell>
</template>
