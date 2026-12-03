<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { ChunkDefaults } from '../../api/chunking'
import { imageStrategyNote, parserStrategy, parserStrategyLabel } from '../../utils/parserStrategies'
import { formatLabel, getUploadCapabilities, type UploadCapabilities, type UploadFormat, type ParserEngine } from '../../api/documents'

const props = defineProps<{ modelValue: ChunkDefaults['overrides']; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: ChunkDefaults['overrides']] }>()
const capabilities = ref<UploadCapabilities>(), error = ref(''), loading = ref(false)
const builtinXlsx = computed(() => (props.modelValue.parser_overrides?.xlsx || capabilities.value?.formats.find(item => item.format === 'xlsx')?.default_engine) === 'builtin')
async function load() {
  loading.value = true; error.value = ''
  try { capabilities.value = await getUploadCapabilities() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '无法读取解析格式，请重试。' }
  finally { loading.value = false }
}
function selectEngine(format: UploadFormat, event: Event) {
  const engine = (event.target as HTMLSelectElement).value as ParserEngine | ''
  const parsers = { ...props.modelValue.parser_overrides }
  if (engine) parsers[format] = engine
  else delete parsers[format]
  const value = { ...props.modelValue }
  if (Object.keys(parsers).length) value.parser_overrides = parsers
  else delete value.parser_overrides
  emit('update:modelValue', value)
}
function setHeader(event: Event) { emit('update:modelValue', { ...props.modelValue, xlsx_first_row_as_header: (event.target as HTMLInputElement).checked }) }
function resetHeader() { const value = { ...props.modelValue }; delete value.xlsx_first_row_as_header; emit('update:modelValue', value) }
onMounted(load)
</script>

<template>
  <fieldset class="parser-defaults-fields" :disabled="disabled">
    <legend>解析默认值</legend>
    <p class="field-hint">本次上传明确指定的选项优先；未指定时使用知识库默认，再使用系统格式默认。仅影响后续导入。</p>
    <p v-if="loading" role="status">正在读取解析格式…</p>
    <p v-if="error" class="live-error" role="alert">{{ error }} <button type="button" class="text-button" @click="load">重试</button></p>
    <template v-if="capabilities">
      <p class="field-hint">允许保存已声明但当前不可用的组合；上传时会拒绝不可用路线并说明原因，不会自动切换引擎。</p>
      <div v-for="item in capabilities.formats" :key="item.format" class="field">
        <label :for="'kb-parser-' + item.format">{{ formatLabel(item.format) }} 默认引擎 <small>{{ modelValue.parser_overrides?.[item.format] ? '知识库默认' : '系统默认' }}</small></label>
        <select :id="'kb-parser-' + item.format" :value="modelValue.parser_overrides?.[item.format] || ''" :aria-describedby="'kb-strategy-help-' + item.format" @change="selectEngine(item.format, $event)">
          <option value="">系统默认 · {{ parserStrategyLabel(item.default_engine, item.format) }}</option>
          <option v-for="engine in item.engines" :key="engine.engine" :value="engine.engine">{{ parserStrategyLabel(engine.engine, item.format) }}{{ engine.available ? '' : ' · ' + (engine.reason || '暂不可用') }}</option>
        </select>
        <div :id="'kb-strategy-help-' + item.format" class="strategy-help">
          <p>{{ parserStrategy(modelValue.parser_overrides?.[item.format] || item.default_engine, item.format).description }}</p>
          <p v-if="['png', 'jpg'].includes(item.format) && ['lightweight', 'builtin'].includes(modelValue.parser_overrides?.[item.format] || item.default_engine)">{{ imageStrategyNote }}</p>
        </div>
        <small v-if="item.engines.find(engine => engine.engine === (modelValue.parser_overrides?.[item.format] || item.default_engine) && !engine.available)" class="field-hint">{{ item.engines.find(engine => engine.engine === (modelValue.parser_overrides?.[item.format] || item.default_engine))?.reason }}</small>
      </div>
      <div v-if="builtinXlsx" class="field">
        <label for="kb-xlsx-header"><input id="kb-xlsx-header" type="checkbox" :checked="modelValue.xlsx_first_row_as_header ?? false" @change="setHeader" />XLSX 首行作为表头 <small>{{ Object.hasOwn(modelValue, 'xlsx_first_row_as_header') ? '知识库默认' : '系统默认 · 关闭' }}</small></label>
        <button type="button" class="text-button" :disabled="!Object.hasOwn(modelValue, 'xlsx_first_row_as_header')" @click="resetHeader">恢复系统默认</button>
        <small>仅用于内置 XLSX 解析；至少两行时首行作为列名，单行工作表仍保留数据。本次上传可以整批覆盖。</small>
      </div>
    </template>
  </fieldset>
</template>

<style scoped>
.parser-defaults-fields { min-width: 0; margin: 0 0 24px; padding: 0; border: 0; }
.parser-defaults-fields legend { margin-bottom: 12px; font-weight: 600; }
.parser-defaults-fields select { width: 100%; min-width: 0; }
.parser-defaults-fields .strategy-help { color:var(--td-text-color-secondary, #54675a); font-size:12px; line-height:1.7; }
</style>
