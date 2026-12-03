<script setup lang="ts">
import { computed } from 'vue'
import type { CapabilityEntry } from '../../api/capabilities'
import AppIcon from '../shared/AppIcon.vue'

const props = defineProps<{ modelValue: string; skills: CapabilityEntry[]; disabled: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [id: string] }>()
const available = computed(() => props.skills.filter(skill => skill.executable))
const selected = computed(() => available.value.find(skill => skill.id === props.modelValue))
</script>

<template>
  <div class="skill-picker" :class="{ selected: modelValue }">
    <label class="chat-upload-tool skill-trigger" :class="{ disabled }" :title="selected?.display_name">
      <AppIcon name="box" :size="16" />
      <select :value="modelValue" :disabled="disabled" aria-label="使用技能"
        @change="emit('update:modelValue', ($event.target as HTMLSelectElement).value)">
        <option value="" disabled hidden>使用技能</option>
        <option v-if="modelValue && !selected" :value="modelValue" disabled hidden>技能已不可用</option>
        <option v-for="skill in available" :key="skill.id" :value="skill.id">{{ skill.display_name }}</option>
        <option v-if="!available.length" disabled>暂无可用技能</option>
      </select>
      <AppIcon name="down" :size="12" />
    </label>
    <button v-if="modelValue" type="button" class="skill-clear" :disabled="disabled" aria-label="取消技能选择" title="取消技能选择" @click="emit('update:modelValue', '')"><AppIcon name="close" :size="14" /></button>
  </div>
</template>

<style scoped>
.skill-picker { display: inline-flex; align-items: center; min-width: 0; max-width: 100%; }
.skill-trigger { min-width: 0; max-width: 100%; cursor: pointer; }
.skill-trigger select { appearance: none; min-width: 0; max-width: 180px; border: 0; box-shadow: none; padding: 0; font: inherit; color: inherit; background: transparent; cursor: inherit; text-overflow: ellipsis; }
.skill-picker:not(.selected) select { width: 4em; }
.skill-trigger > svg { flex-shrink: 0; }
.skill-picker.selected { height: 36px; padding-right: 2px; border: 1px solid #b9cfc1; border-radius: 6px; background: #eaf3ed; }
.skill-picker.selected .skill-trigger { height: 100%; min-height: 0; color: #176b4a; background: transparent; border: 0; }
.skill-trigger:focus-within { outline: 2px solid #176b4a; outline-offset: 3px; }
.skill-trigger select:focus-visible { outline: none; }
.skill-trigger.disabled, .skill-clear:disabled { opacity: .5; cursor: default; }
.skill-clear { display: grid; place-items: center; flex-shrink: 0; width: 28px; min-height: 28px; border-radius: 4px; color: #536159; }
.skill-clear:hover:enabled { background: #eef5f0; color: #176b4a; }
@media (max-width: 640px) { .skill-trigger select { max-width: 150px; } }
</style>
