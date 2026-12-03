<script setup lang="ts">
import { computed } from 'vue'
import { parserGroups, parserGroupFor, selectedParserEngine, type MineruMode, type ParserEngine } from '../prototypeParsing'
const props = defineProps<{ files: File[]; mode: MineruMode; engines: Record<string, ParserEngine> }>()
const emit = defineEmits<{ 'update:mode': [mode: MineruMode]; 'update:engines': [engines: Record<string, ParserEngine>] }>()
const selection = computed(() => ({ engines: props.engines, mineruMode: props.mode }))
const groups = computed(() => parserGroups.filter(group => props.files.some(file => parserGroupFor(file.name)?.key === group.key)))
const selectedEngine = (group: typeof parserGroups[number]) => props.engines[group.key] ?? group.defaultEngine
const selectedOption = (group: typeof parserGroups[number]) => group.options.find(option => option.engine === selectedEngine(group))!
const mineruCount = computed(() => props.files.filter(file => selectedParserEngine(file.name, selection.value) === 'mineru_cloud').length)
function setEngine(group: typeof parserGroups[number], value: string) {
  const option = group.options.find(item => item.engine === value)
  if (option) emit('update:engines', {...props.engines, [group.key]: option.engine})
}
</script>
<template>
  <div class="prototype-parser-settings">
    <div v-if="!files.length" class="parser-empty">先添加文件，系统会按文件类型显示适用的解析器和设置。</div>
    <template v-else>
      <div class="parser-section-heading"><span>按文件类型选择解析器</span><span class="outline-badge">原型模拟选择</span></div>
      <p class="field-hint">同类型文件共用本次选择。默认使用推荐路径，也可以切换源项目的其它候选引擎。</p>
      <div class="parser-type-list" aria-label="本批文件解析器">
        <div v-for="group in groups" :key="group.key" class="parser-type-row" :data-file-group="group.key">
          <div><strong>{{ group.name }}</strong><small>{{ files.filter(file => parserGroupFor(file.name)?.key === group.key).length }} 份 · {{ group.extensions.map(ext => '.' + ext).join(' / ') }}</small></div>
          <div>
            <label class="sr-only" :for="'parser-' + group.key">{{ group.name }}解析器</label>
            <select :id="'parser-' + group.key" :value="selectedEngine(group)" @change="setEngine(group, ($event.target as HTMLSelectElement).value)">
              <option v-for="option in group.options" :key="option.engine" :value="option.engine">{{ option.label }}{{ option.engine === group.defaultEngine ? '（默认）' : '' }}</option>
            </select>
            <small class="parser-engine-note">{{ selectedOption(group).note }}</small>
            <small v-if="selectedEngine(group) !== 'simple' || group.key === 'image'" class="parser-simulation-note">仅模拟此解析器 · 未接入真实服务</small>
          </div>
        </div>
      </div>
      <div v-if="mineruCount" class="field mineru-mode-field">
        <label>MinerU 云端解析模式</label>
        <p class="field-hint">仅影响本批选择「MinerU 云端精准解析」的 {{ mineruCount }} 份文件；其它解析器不携带此模式。</p>
        <label class="radio-card" :class="{ selected: mode === 'vlm' }"><input name="mineru-mode" type="radio" value="vlm" :checked="mode === 'vlm'" @change="emit('update:mode', 'vlm')"/><span><strong>VLM <span class="recommended">默认</span></strong><small>本批所有 MinerU 云端文件统一使用 VLM</small></span></label>
        <label class="radio-card" :class="{ selected: mode === 'pipeline' }"><input name="mineru-mode" type="radio" value="pipeline" :checked="mode === 'pipeline'" @change="emit('update:mode', 'pipeline')"/><span><strong>Pipeline</strong><small>本批所有 MinerU 云端文件统一使用 Pipeline</small></span></label>
      </div>
      <p v-else class="field-hint parser-local-hint">当前未选择 MinerU 云端，因此不显示 VLM／Pipeline 设置。</p>
      <p class="field-hint">候选来自本地源项目的格式能力声明。生产环境应由后端按已安装依赖、配置与连接状态筛选可用引擎；此处未做可用性检测。</p>
    </template>
    <div class="info-box">此处选择只影响演示标签与配置快照。仅 TXT／Markdown + Simple 实际读取本地正文；其它组合使用演示替代正文。文件不会发送到解析服务。</div>
  </div>
</template>
<style scoped>
.parser-empty{padding:20px 16px;border:1px dashed #d8e5db;border-radius:8px;color:#8b9e91;font-size:12px;line-height:1.9;margin-bottom:16px}
.parser-section-heading{display:flex;align-items:center;justify-content:space-between;gap:8px;color:#5a7764;font-size:12px;margin-bottom:10px;flex-wrap:wrap}
.parser-section-heading .outline-badge{font-size:9px}
.parser-type-list{border:1px solid #e4ece6;border-radius:8px;overflow:hidden;margin:12px 0 16px}
.parser-type-row{display:grid;grid-template-columns:104px minmax(0,1fr);gap:12px;padding:14px 12px;border-bottom:1px solid #e9eeeb;background:#fcfdfc}
.parser-type-row:last-child{border-bottom:0}.parser-type-row strong{font-size:12px;font-weight:500;color:#5a7764}
.parser-type-row small{display:block;color:#96a69b;font-size:10px;line-height:1.8;margin-top:7px;overflow-wrap:anywhere}
.parser-type-row small.parser-simulation-note{color:#a58b5b}
.parser-type-row select{width:100%;font-size:11px;padding:8px 9px;color:#557563;background:#f3f8f5;border-color:#e0e9e3;opacity:1;cursor:pointer}
.mineru-mode-field>label:first-child{font-size:12px;color:#627e6c}.mineru-mode-field>.field-hint{margin:8px 0 12px}
.parser-local-hint{padding:0 0 12px}.prototype-parser-settings>.info-box{margin-top:16px}
.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
@media(max-width:640px){.parser-type-row{grid-template-columns:90px minmax(0,1fr);gap:8px}}
</style>
