<script setup lang="ts">
import WorkbenchNavigation from '../shared/WorkbenchNavigation.vue'
</script>

<template>
  <WorkbenchNavigation class="kb-workspace" prefix="kb" page="knowledge">
    <slot />
  </WorkbenchNavigation>
</template>
