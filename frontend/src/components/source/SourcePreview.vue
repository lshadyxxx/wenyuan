<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { locatorLabel, sourceLocationLocator } from '../../utils/sourceLocator'
import { decodeText, fileFormat, matchingUnits, sanitizePreview, textModel, unit, type PreviewModel } from './previewModel'
import SourceUnits from './SourceUnits.vue'
import { fetchSource } from './sourceFetch'

const props = defineProps<{ url: string; filename: string; format?: string; location?: unknown; quote?: string; precise?: boolean; generationId?: string; attemptId?: string; embedded?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const host = ref<HTMLElement>(), model = ref<PreviewModel>({ units: [], notices: [] }), busy = ref(false), error = ref(''), offset = ref(0), encoding = ref('')
const format = computed(() => props.format || fileFormat(props.filename))
const text = ref(''), imageUrl = ref(''), jumpMessage = ref(''), matched = ref<string[]>([]), exactKey = ref('')
const resourceImages = ref<Record<string, string>>({})
let releaseExtracted: (() => void) | undefined
const pageSize = 80
const visible = computed(() => model.value.units.slice(offset.value, offset.value + pageSize))
const target = computed(() => sourceLocationLocator(props.location))
const textFormat = computed(() => ['txt', 'markdown', 'json', 'html', 'csv', 'xml', 'yaml', 'log'].includes(format.value))
const extractedFormat = computed(() => ['gif','bmp','tiff','webp','doc','xls','ppt','docm','xlsm','pptm','odt','ods','odp','rtf','epub','mhtml','xmind'].includes(format.value))
let controller: AbortController | undefined, serial = 0
function releaseImage() { if (imageUrl.value) URL.revokeObjectURL(imageUrl.value); imageUrl.value = '' }
async function load() {
  const mine = ++serial; controller?.abort(); releaseImage(); releaseExtracted?.(); resourceImages.value = {}
  const request = new AbortController(); controller = request
  busy.value = true; error.value = ''; model.value = { units: [], notices: [] }; text.value = ''; matched.value = []; exactKey.value = ''; offset.value = 0
  const timer = setTimeout(() => request.abort(), 30000)
  try {
    const buffer = extractedFormat.value ? new ArrayBuffer(0) : await fetchSource(props.url, request.signal)
    await nextTick(); await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
    if (mine !== serial) return
    let result: PreviewModel
    if (['docx', 'pptx', 'xlsx'].includes(format.value)) {
      const { officeModel } = await import('./officeModel')
      result = await officeModel(buffer, format.value)
    } else if (textFormat.value) {
      const decoded = decodeText(buffer, format.value === 'html', encoding.value || undefined)
      text.value = decoded.text
      if (format.value === 'csv') {
        const { spreadsheet } = await import('./officeModel')
        result = spreadsheet(decoded.text, true)
      } else {
        if (format.value === 'json') JSON.parse(decoded.text)
        result = textModel(decoded.text, format.value)
      }
      result.notices.unshift(...decoded.notices)
    } else if (['png', 'jpg'].includes(format.value)) {
      // Explicit raster MIME; SVG and uploaded markup are never image sources.
      const bytes = new Uint8Array(buffer)
      const valid = format.value === 'png' ? bytes.slice(0, 8).join(',') === '137,80,78,71,13,10,26,10' : bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255
      if (!valid) throw new Error('图片格式与原文件类型不符。')
      imageUrl.value = URL.createObjectURL(new Blob([buffer], { type: format.value === 'png' ? 'image/png' : 'image/jpeg' }))
      if (props.location) {
        const { originalImageModel } = await import('./extractedModel')
        result = await originalImageModel(props.url, buffer, request.signal, props.generationId, props.attemptId)
      } else result = { units: [unit({ kind: 'image', resource: props.filename }, '', '')], notices: ['原图仅供浏览；定位需要此解析尝试保存的资源身份。'] }
    } else if (extractedFormat.value) {
      if (props.location && !props.generationId && !props.attemptId) throw new Error('历史引用缺少解析尝试身份，不能借用当前预览；可查看采用文字并下载原件核对。')
      const { extractedModel } = await import('./extractedModel')
      const extracted = await extractedModel(props.url, request.signal, props.generationId, props.attemptId)
      if (mine !== serial) { extracted.release(); return }
      releaseExtracted = extracted.release; resourceImages.value = extracted.images; result = extracted.model
    } else throw new Error('此格式暂不支持预览，请下载原文件核对。')
    if (mine !== serial) return
    if (request.signal.aborted) throw new Error('预览已取消。')
    result.units = result.units.map(u => ({ ...u, html: sanitizePreview(u.html) }))
    model.value = result
    busy.value = false
    await jump()
  } catch (reason) {
    if (mine === serial) error.value = request.signal.aborted ? '原文件读取超时或已取消，请重试或下载核对。' : reason instanceof Error ? reason.message : '预览失败，请重试或下载核对。'
  } finally { clearTimeout(timer); if (mine === serial) busy.value = false }
}
async function jump() {
  matched.value = []; exactKey.value = ''; jumpMessage.value = ''
  if (!target.value) { jumpMessage.value = '定位不可用：未提供可核验的位置，可浏览整份原件。'; await nextTick(); host.value?.focus({ preventScroll: true }); return }
  let hits: ReturnType<typeof matchingUnits> = []
  try { hits = matchingUnits(model.value, target.value, format.value, text.value) } catch { /* malformed/ambiguous JSON paths stay unavailable */ }
  if (!hits.length) { jumpMessage.value = '定位不可用：原件中未找到此结构，未跳转或猜测位置。'; return }
  matched.value = hits.map(u => u.key)
  const location = props.location as { mapping?: string; partial?: boolean } | undefined
  const quote = props.quote?.trim() || ''
  const candidates = quote && location?.mapping === 'exact' && props.precise !== false && !location.partial ? hits.filter(u => {
    const box = document.createElement('div'); box.innerHTML = u.html
    const value = box.textContent || ''
    return u.text.includes(quote) && u.text.indexOf(quote) === u.text.lastIndexOf(quote)
      && value.includes(quote) && value.indexOf(quote) === value.lastIndexOf(quote)
  }) : []
  if (candidates.length === 1 && format.value !== 'html' && !extractedFormat.value) exactKey.value = candidates[0]!.key
  jumpMessage.value = (exactKey.value ? '文字命中：已在对应结构核验唯一引文。' : '结构区域定位：已核验目标存在，未提供精确文字高亮。')
    + (location?.partial ? ' 部分覆盖，仍有正文未定位。' : '')
    + (props.precise === false ? ' 定位精度受限，仅用于原结构核对。' : '')
    + (hits.length > pageSize ? ' 目标跨多个预览窗口，可使用下一组继续核对。' : '')
  const index = model.value.units.findIndex(u => u.key === hits[0]!.key)
  offset.value = Math.floor(index / pageSize) * pageSize
  await nextTick()
  host.value?.querySelector<HTMLElement>('[data-source-target="true"]')?.focus({ preventScroll: true })
  host.value?.querySelector('[data-source-target="true"]')?.scrollIntoView({ block: 'nearest' })
}
watch(() => [props.url, props.filename, format.value, encoding.value, props.generationId, props.attemptId], load, { immediate: true })
watch(() => [props.location, props.quote, props.precise], () => { if (!busy.value) void jump() })
onBeforeUnmount(() => { serial++; controller?.abort(); releaseImage(); releaseExtracted?.() })
</script>

<template>
  <section ref="host" class="source-preview" :class="{ 'source-preview-embedded': embedded }" aria-label="原件预览" :aria-busy="busy" tabindex="-1">
    <header v-if="!embedded"><h3>{{ filename }} · 原件预览</h3><button type="button" class="text-button" aria-label="关闭原件预览" @click="emit('close')">关闭预览</button></header>
    <p v-if="busy" role="status">正在读取并生成预览…<button type="button" class="text-button" @click="controller?.abort()">取消读取</button></p>
    <div v-else-if="error" role="alert"><p>{{ error }}</p><button type="button" class="text-button" @click="load">重试预览</button></div>
    <template v-else>
      <p class="source-jump-status" role="status">{{ jumpMessage }}</p>
      <p v-for="notice in model.notices" :key="notice" class="source-preview-notice">{{ notice }}</p>
      <button v-if="target" type="button" class="text-button" @click="jump">重新定位：{{ locatorLabel(target) }}</button>
      <nav v-if="model.units.length" class="source-pagination" aria-label="预览窗口">
        <span role="status">{{ offset + 1 }}–{{ Math.min(offset + pageSize, model.units.length) }} / {{ model.units.length }}{{ ['xlsx', 'csv'].includes(format) ? ' 行' : ' 项' }}</span>
        <template v-if="model.units.length > pageSize"><button type="button" class="text-button" :disabled="offset === 0" @click="offset = Math.max(0, offset - pageSize)">上一组</button><button type="button" class="text-button" :disabled="offset + pageSize >= model.units.length" @click="offset += pageSize">下一组</button></template>
      </nav>
      <SourceUnits :units="visible" :targets="matched" :exact-key="exactKey" :quote="quote || ''" :format="format" :image-url="imageUrl" :resource-images="resourceImages" @image-error="error = '图片无法解码，请下载原件核对。'"/>
    </template>
    <label v-if="textFormat" class="source-encoding">预览编码 <select v-model="encoding"><option value="">文件声明 / 自动检测</option><option value="utf-8">UTF-8</option><option value="gb18030">GB18030</option><option value="big5">Big5</option><option value="utf-16le">UTF-16LE</option><option value="utf-16be">UTF-16BE</option></select></label>
    <a class="text-button" :href="url + (url.includes('?') ? '&' : '?') + 'download=true'" download>下载原文件核对</a>
  </section>
</template>

<style scoped>
.source-preview { min-width:0; max-width:100%; border:1px solid var(--line, #d7e3da); border-radius:8px; padding:12px; margin-top:16px; background:#fff; color:#233c2e; overflow-wrap:anywhere; }
.source-preview header { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; }.source-preview h3 { font-size:13px; margin:0; min-width:0; }.source-preview button,.source-preview select { min-height:32px; }.source-jump-status { line-height:1.8; font-size:12px; }.source-preview-notice { font-size:11px; color:#65786b; }.source-preview nav { display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:12px 0; }.source-encoding { display:block; margin:12px 0; font-size:12px; }.source-encoding select { max-width:100%; }.source-preview a { display:inline-block; }.source-preview :focus-visible { outline:2px solid #377b51; outline-offset:3px; }
@media(max-width:420px) { .source-preview { padding:8px; }.source-preview header { flex-wrap:wrap; } }
.source-preview-embedded { border:0; padding:0; margin-top:0; }
.source-preview-embedded .source-jump-status { margin-top:0; }
.source-pagination { position:sticky; top:0; z-index:1; background:#fff; padding:8px 0; border-bottom:1px solid var(--line,#d7e3da); font-size:12px; font-variant-numeric:tabular-nums; }.source-pagination span { margin-right:auto; }
</style>
