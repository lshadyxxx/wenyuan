<script setup lang="ts">
defineProps<{ label: string; enabled: boolean; busy: boolean; pending: boolean }>()
defineEmits<{ toggle: [] }>()
</script>

<template>
  <button type="button" role="switch" class="cap-switch" :aria-label="label" :aria-checked="enabled"
    :aria-busy="pending" :disabled="busy" @click="$emit('toggle')">
    <span class="cap-switch-track" />
  </button>
</template>

<style scoped>
.cap-switch { display:grid; place-items:center; width:44px; height:36px; border-radius:7px; padding:0; }
.cap-switch-track { display:flex; align-items:center; width:36px; height:22px; padding:2px; border:1px solid #697970; border-radius:20px; background:#fff; }
.cap-switch-track::before { content:''; width:14px; height:14px; border-radius:50%; background:#62736a; }
.cap-switch[aria-checked=true] .cap-switch-track { justify-content:end; background:#176347; border-color:#176347; }
.cap-switch[aria-checked=true] .cap-switch-track::before { background:#fff; }
.cap-switch[aria-busy=true] .cap-switch-track::before { background:transparent; border:2px solid #a6b9ad; border-top-color:#344e40; animation:cap-spin .7s linear infinite; }
.cap-switch:disabled { opacity:.62; }
.cap-switch:focus-visible { outline:2px solid #176347; outline-offset:2px; }
@keyframes cap-spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion:reduce) { .cap-switch-track::before { animation:none !important; } }
</style>
