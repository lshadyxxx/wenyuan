<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ChunkConfig, ChunkOverrides } from '../../api/chunking'

const props = defineProps<{ modelValue: ChunkOverrides; defaults: ChunkConfig; prefix: string; disabled?: boolean; defaultSourceLabel?: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: ChunkOverrides]; validity: [valid: boolean] }>()
const effective = computed(() => ({ ...props.defaults, ...props.modelValue }))
const separatorText = ref(''), separatorError = ref('')
const numericFields = computed(() => effective.value.parent_child_enabled ? [
  { key: 'parent_size' as const, label: '父目标大小（码点）', min: 128, max: 12000 },
  { key: 'child_size' as const, label: '子目标大小（码点）', min: 64, max: 4000 },
] : [{ key: 'chunk_size' as const, label: '普通目标大小（码点）', min: 64, max: 4000 }])
const numericError = computed(() => {
  const config = effective.value
  const allSizes = [{ key: 'parent_size' as const, min: 128, max: 12000 }, { key: 'child_size' as const, min: 64, max: 4000 }, { key: 'chunk_size' as const, min: 64, max: 4000 }]
  if (allSizes.some(field => !Number.isInteger(config[field.key]) || Number(config[field.key]) < field.min || Number(config[field.key]) > field.max)) return '请在标明的范围内填写整数目标大小；切换模式前也请修正原模式中的无效输入。'
  const target = config.parent_child_enabled ? config.parent_size : config.chunk_size
  if (!Number.isInteger(config.chunk_overlap) || Number(config.chunk_overlap) < 0 || Number(config.chunk_overlap) >= Number(target)) return '重叠上限须为 0 到当前目标大小减 1 的整数。'
  if (config.parent_child_enabled && Number(config.child_size) > Number(config.parent_size)) return '子目标大小不能大于父目标大小。'
  if (!Number.isInteger(config.token_limit) || Number(config.token_limit) < 0 || Number(config.token_limit) > 131072) return 'Token 预算须为 0–131072 的整数，0 表示不增加用户预算。'
  return ''
})
const valid = computed(() => !numericError.value && !separatorError.value)
watch(valid, value => emit('validity', value), { immediate: true })
watch(() => props.modelValue.separators, () => { separatorText.value = JSON.stringify(props.modelValue.separators ?? props.defaults.separators); separatorError.value = '' }, { immediate: true, deep: true })
function set<K extends keyof ChunkOverrides>(key: K, value: ChunkOverrides[K]) { emit('update:modelValue', { ...props.modelValue, [key]: value }) }
function reset(key: keyof ChunkOverrides) { if (key === 'separators') { separatorText.value = JSON.stringify(props.defaults.separators); separatorError.value = '' } const values = { ...props.modelValue }; delete values[key]; emit('update:modelValue', values) }
function source(key: keyof ChunkOverrides) { return Object.hasOwn(props.modelValue, key) ? '已覆盖' : props.defaultSourceLabel || '系统默认' }
function numberInput(key: keyof ChunkOverrides, event: Event) {
  const raw = (event.target as HTMLInputElement).value
  set(key, raw === '' ? Number.NaN : Number(raw))
}
function languageInput(event: Event) {
  set('languages', Array.from((event.target as HTMLSelectElement).selectedOptions).map(option => option.value as 'zh' | 'en' | 'de' | 'mixed'))
}
function separatorInput(event: Event) {
  separatorText.value = (event.target as HTMLTextAreaElement).value
  try {
    const values: unknown = JSON.parse(separatorText.value)
    if (!Array.isArray(values) || values.length > 32 || values.some(value => typeof value !== 'string' || !value || Array.from(value).length > 64 || value.includes('\u0000')) || new Set(values).size !== values.length) throw new Error()
    separatorError.value = ''
    set('separators', values)
  } catch { separatorError.value = '请输入最多 32 项的 JSON 字符串数组；每项 1–64 个码点，不得为空或重复。' }
}
</script>

<template>
  <fieldset class="chunk-config-fields" :disabled="disabled">
    <div class="field"><label :for="prefix + '-strategy'">分块策略 <small>{{ source('strategy') }}</small></label><div class="config-control"><select :id="prefix + '-strategy'" :value="effective.strategy" @change="set('strategy', ($event.target as HTMLSelectElement).value as ChunkOverrides['strategy'])"><option value="auto">自动选择 · auto</option><option value="heading">按标题 · heading</option><option value="heuristic">结构启发式 · heuristic</option><option value="legacy">递归分隔 · legacy</option></select><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'strategy')" @click="reset('strategy')">恢复默认</button></div><small>自动识别文档结构，必要时回退递归分隔；大小是目标，结构单元可能超过目标。</small></div>
    <div class="config-switch"><label :for="prefix + '-parent-child'"><strong>父子分块</strong><small>父级只读分组，子块用于后续审核和召回 · {{ source('parent_child_enabled') }}</small></label><input :id="prefix + '-parent-child'" type="checkbox" role="switch" :checked="effective.parent_child_enabled" @change="set('parent_child_enabled', ($event.target as HTMLInputElement).checked)" /><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'parent_child_enabled')" @click="reset('parent_child_enabled')">恢复默认</button></div>
    <div class="config-grid">
      <div v-for="field in numericFields" :key="field.key" class="field"><label :for="prefix + '-' + field.key">{{ field.label }} <small>{{ source(field.key) }}</small></label><div class="config-control"><input :id="prefix + '-' + field.key" type="number" :min="field.min" :max="field.max" :value="effective[field.key]" @input="numberInput(field.key, $event)" /><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, field.key)" @click="reset(field.key)">恢复默认</button></div><small>{{ field.min }}–{{ field.max }} 个 Unicode 码点</small></div>
      <div class="field"><label :for="prefix + '-overlap'">{{ effective.parent_child_enabled ? '父级重叠上限' : '普通重叠上限' }} <small>{{ source('chunk_overlap') }}</small></label><div class="config-control"><input :id="prefix + '-overlap'" type="number" min="0" :max="Number(effective.parent_child_enabled ? effective.parent_size : effective.chunk_size) - 1" :value="effective.chunk_overlap" @input="numberInput('chunk_overlap', $event)" /><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'chunk_overlap')" @click="reset('chunk_overlap')">恢复默认</button></div><small>0 表示不重叠；实际重叠按语义边界选择，上限不超过目标的一半。</small></div>
      <div class="field"><label :for="prefix + '-languages'">语言提示 <small>{{ source('languages') }}</small></label><div class="config-control"><select :id="prefix + '-languages'" multiple size="4" @change="languageInput"><option value="zh" :selected="effective.languages?.includes('zh')">中文</option><option value="en" :selected="effective.languages?.includes('en')">英文</option><option value="de" :selected="effective.languages?.includes('de')">德文</option><option value="mixed" :selected="effective.languages?.includes('mixed')">混合语言</option></select><div class="config-reset-stack"><button type="button" class="text-button" @click="set('languages', [])">清空提示</button><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'languages')" @click="reset('languages')">恢复默认</button></div></div><small>未选择时自动识别；可用 Ctrl / Command 多选，不翻译正文。</small></div>
    </div>
    <div class="effective-config" aria-live="polite">有效配置：<template v-if="effective.parent_child_enabled">父 {{ effective.parent_size }} / 子 {{ effective.child_size }} / 子重叠上限 {{ Math.floor(Number(effective.child_size) / 5) }}<br />普通目标大小暂不生效。</template><template v-else>普通 {{ effective.chunk_size }} / 重叠上限 {{ effective.chunk_overlap }}</template></div>
    <details class="advanced-details"><summary>更多分块参数</summary><div class="field"><label :for="prefix + '-separators'">有序字面分隔符 <small>{{ source('separators') }}</small></label><textarea :id="prefix + '-separators'" rows="3" :value="separatorText" :aria-invalid="!!separatorError" :aria-describedby="prefix + '-separator-error'" spellcheck="false" @input="separatorInput" /><div class="config-inline-actions"><button type="button" class="text-button" @click="set('separators', [])">使用内置序列 []</button><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'separators') && !separatorError" @click="reset('separators')">恢复默认</button></div><small>JSON 字符串数组，按顺序使用，\n 表示换行；不支持正则。[] 明确清除自定义分隔符。</small><small v-if="separatorError" :id="prefix + '-separator-error'" class="config-validation" role="alert">{{ separatorError }}</small></div>
      <div class="field"><label :for="prefix + '-token-limit'">用户附加 Token 预算 <small>{{ source('token_limit') }}</small></label><div class="config-control"><input :id="prefix + '-token-limit'" type="number" min="0" max="131072" :value="effective.token_limit" @input="numberInput('token_limit', $event)" /><button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'token_limit')" @click="reset('token_limit')">恢复默认</button></div><small>0 表示关闭额外预算；本次仅辅助估算分块目标，未做模型 Token 硬限额校验。</small></div>
    </details>
    <p v-if="numericError" class="config-validation" role="alert">{{ numericError }}</p>
  </fieldset>
</template>
