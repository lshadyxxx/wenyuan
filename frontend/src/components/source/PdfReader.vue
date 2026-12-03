<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { getDocument, GlobalWorkerOptions, type PDFDocumentLoadingTask, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { fetchSource, safeSourceUrl } from './sourceFetch'
import { sourceLocationLocator } from '../../utils/sourceLocator'
GlobalWorkerOptions.workerSrc = workerUrl
const props = defineProps<{ url: string; filename: string; location?: unknown }>()
const pdf = shallowRef<PDFDocumentProxy>(), canvas = ref<HTMLCanvasElement>(), viewportHost = ref<HTMLElement>()
const loading = ref(true), rendering = ref(false), error = ref(''), page = ref(1), pageInput = ref(1), zoom = ref('fit'), showThumbs = ref(true), jumpNote = ref('')
const thumbs = ref<{ page: number; url: string }[]>([]), thumbBusy = ref(false), thumbError = ref(''), thumbStart = ref(1)
const total = computed(() => pdf.value?.numPages || 0)
const original = computed(() => { try { return safeSourceUrl(props.url) } catch { return '' } })
const download = computed(() => original.value + (original.value.includes('?') ? '&' : '?') + 'download=true')
let controller: AbortController | undefined, task: PDFDocumentLoadingTask | undefined, renderTask: RenderTask | undefined, observer: ResizeObserver | undefined
let epoch = 0, renderEpoch = 0, thumbsEpoch = 0, alive = true
function go(value: number) { if (!Number.isSafeInteger(value) || value < 1 || value > total.value) { pageInput.value = page.value; return }; page.value = value; pageInput.value = value }
function locate() {
  const target = sourceLocationLocator(props.location)
  const mapped = props.location as { mapping?: string; partial?: boolean } | undefined
  if (target?.kind === 'page' && ['exact','region'].includes(mapped?.mapping || '') && mapped?.partial !== true && target.page <= total.value) { go(target.page); jumpNote.value = `已定位第 ${target.page} 页；请按原始版式核对。` }
  else { jumpNote.value = props.location ? '缺少可核验的页码映射，未猜测位置，可浏览整份原件。' : '按 PDF 原始版式阅读。'; go(1) }
}
async function render() {
  const doc = pdf.value, target = canvas.value, host = viewportHost.value
  if (!doc || !target || !host || !alive) return
  const mine = ++renderEpoch, pageNumber = page.value, selectedZoom = zoom.value, previous = renderTask
  previous?.cancel(); rendering.value = true
  try {
    // PDF.js must release a cancelled canvas before it can render again.
    if (previous) await previous.promise.catch(() => {})
    if (mine !== renderEpoch || !alive) return
    const sheet = await doc.getPage(pageNumber)
    if (mine !== renderEpoch || !alive) return
    const natural = sheet.getViewport({ scale: 1 })
    const scale = selectedZoom === 'fit' ? Math.min(2.5, Math.max(.2, (host.clientWidth - 40) / natural.width)) : Number(selectedZoom)
    const view = sheet.getViewport({ scale })
    // Bound the backing bitmap even for unusually large PDF page dimensions.
    const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(16000000 / (view.width * view.height)))
    target.width = Math.floor(view.width * ratio); target.height = Math.floor(view.height * ratio)
    target.style.width = `${view.width}px`; target.style.height = `${view.height}px`
    renderTask = sheet.render({ canvas: target, viewport: view, transform: ratio !== 1 ? [ratio,0,0,ratio,0,0] : undefined })
    await renderTask.promise
  } catch (cause) { if (mine === renderEpoch && alive && !(cause instanceof Error && cause.name === 'RenderingCancelledException')) error.value = '此页无法渲染，请重试或下载原件核对。' }
  finally { if (mine === renderEpoch && alive) rendering.value = false }
}
async function thumbnails() {
  const doc = pdf.value; if (!doc || !showThumbs.value) return
  const mine = ++thumbsEpoch; thumbBusy.value = true; thumbError.value = ''; thumbs.value = []
  try {
    // Render one bounded window; never allocate a canvas for every document page.
    for (let number = thumbStart.value; number <= Math.min(total.value, thumbStart.value + 11); number++) {
      const sheet = await doc.getPage(number)
      if (mine !== thumbsEpoch || !alive) return
      const c = document.createElement('canvas'), base = sheet.getViewport({ scale: 1 }), view = sheet.getViewport({ scale: Math.min(140 / base.width, 180 / base.height) })
      c.width = Math.ceil(view.width); c.height = Math.ceil(view.height)
      await sheet.render({ canvas: c, viewport: view }).promise
      if (mine !== thumbsEpoch || !alive) return
      thumbs.value.push({ page: number, url: c.toDataURL('image/png') }); c.width = 0; c.height = 0
    }
  } catch { if (mine === thumbsEpoch && alive) thumbError.value = '缩略图暂不可用，可使用页码阅读。' }
  finally { if (mine === thumbsEpoch && alive) thumbBusy.value = false }
}
async function load() {
  const mine = ++epoch; ++renderEpoch; ++thumbsEpoch; controller?.abort(); renderTask?.cancel(); void task?.destroy()
  const activeController = new AbortController(); controller = activeController
  loading.value = true; error.value = ''; pdf.value = undefined; thumbs.value = []
  const timeout = setTimeout(() => activeController.abort(), 30000)
  try {
    const data = await fetchSource(props.url, activeController.signal)
    if (!alive || mine !== epoch) return
    if (!new TextDecoder('ascii').decode(data.slice(0, 1024)).includes('%PDF-')) throw new Error('原文件不是有效的 PDF。')
    const activeTask = getDocument({ data, cMapUrl:'/pdfjs/cmaps/', cMapPacked:true, standardFontDataUrl:'/pdfjs/standard_fonts/', wasmUrl:'/pdfjs/wasm/', useWorkerFetch:true })
    task = activeTask
    activeTask.onPassword = () => { if (alive && mine === epoch) { error.value = '此 PDF 需要密码，请下载后使用本地阅读器打开。'; loading.value = false; void activeTask.destroy() } }
    const doc = await activeTask.promise
    if (!alive || mine !== epoch) { void activeTask.destroy(); return }
    pdf.value = doc; loading.value = false; page.value = 1; pageInput.value = 1; thumbStart.value = 1
    locate(); await nextTick(); await render(); void thumbnails()
  } catch (cause) { if (alive && mine === epoch && !error.value) error.value = activeController.signal.aborted ? '原文件读取超时或已取消，请重试或下载核对。' : cause instanceof Error ? cause.message : 'PDF 读取失败，请下载核对。' }
  finally { clearTimeout(timeout); if (alive && mine === epoch) loading.value = false }
}
watch(() => props.url, load, { immediate: true })
watch(() => props.location, () => { if (pdf.value) locate() })
watch([page, zoom], () => { pageInput.value = page.value; error.value = ''; void render() })
watch([showThumbs, thumbStart], async () => { await nextTick(); void render(); void thumbnails() })
onMounted(() => { observer = new ResizeObserver(() => { if (zoom.value === 'fit') void render() }); if (viewportHost.value) observer.observe(viewportHost.value) })
onBeforeUnmount(() => { alive = false; epoch++; renderEpoch++; thumbsEpoch++; observer?.disconnect(); controller?.abort(); renderTask?.cancel(); void task?.destroy(); thumbs.value = [] })
</script>
<template>
  <section class="pdf-reader" aria-label="PDF 原文阅读器" :aria-busy="loading">
    <div class="pdf-controls">
      <button type="button" class="text-button" :aria-pressed="showThumbs" @click="showThumbs = !showThumbs">缩略图</button>
      <button type="button" class="text-button" :disabled="!total || page <= 1" @click="go(page - 1)">上一页</button>
      <form class="pdf-page-input" @submit.prevent="go(Number(pageInput))"><label>页码 <input v-model.number="pageInput" type="number" min="1" :max="total" :disabled="!total" /></label><span>/ {{ total || '—' }}</span><button type="submit" class="text-button" :disabled="!total">跳转</button></form>
      <button type="button" class="text-button" :disabled="!total || page >= total" @click="go(page + 1)">下一页</button>
      <label>缩放 <select v-model="zoom" :disabled="!total"><option value="fit">适合宽度</option><option value="0.5">50%</option><option value="0.75">75%</option><option value="1">100%</option><option value="1.25">125%</option><option value="1.5">150%</option><option value="2">200%</option></select></label>
      <a v-if="original" :href="original + '#page=' + page" target="_blank" rel="noopener">新窗口打开</a><a v-if="original" :href="download" download>下载原文</a>
    </div>
    <p class="pdf-location" role="status">{{ loading ? '正在读取实际 PDF…' : jumpNote }}</p>
    <div v-if="error" class="live-error" role="alert"><span>{{ error }}</span><button type="button" class="text-button" @click="load">重试读取</button></div>
    <div class="pdf-layout" :class="{ 'without-thumbs': !showThumbs }">
      <aside v-if="showThumbs" class="pdf-thumbnails" aria-label="PDF 页缩略图">
        <p v-if="thumbBusy" role="status">正在生成缩略图…</p><p v-if="thumbError">{{ thumbError }}</p>
        <button v-for="item in thumbs" :key="item.page" type="button" :aria-label="'转到第 ' + item.page + ' 页'" :aria-current="page === item.page ? 'page' : undefined" @click="go(item.page)"><img :src="item.url" alt="" /><span>第 {{ item.page }} 页</span></button>
        <nav v-if="total > 12" aria-label="缩略图窗口"><button :disabled="thumbStart === 1 || thumbBusy" @click="thumbStart = Math.max(1, thumbStart - 12)">前 12 页</button><button :disabled="thumbStart + 12 > total || thumbBusy" @click="thumbStart += 12">后 12 页</button></nav>
      </aside>
      <div ref="viewportHost" class="pdf-viewport" tabindex="0" aria-label="PDF 原始版式">
        <p v-if="loading || rendering" class="pdf-render-status" role="status">{{ loading ? '正在加载原文…' : '正在渲染页面…' }}</p>
        <canvas ref="canvas" v-show="total && !error" role="img" :aria-label="filename + '，第 ' + page + ' 页；可在新窗口使用浏览器 PDF 阅读器选择文字'" />
      </div>
    </div>
  </section>
</template>
<style scoped>
.pdf-reader { min-width:0; display:flex; flex-direction:column; height:min(76dvh, calc(100dvh - 180px)); color:var(--ink,#233c2e); }.pdf-controls { display:flex; flex-wrap:wrap; align-items:center; gap:8px 14px; padding:0 0 12px; }.pdf-controls button,.pdf-controls select,.pdf-controls input { min-height:34px; }.pdf-controls a { font-size:13px; color:var(--green,#176441); text-underline-offset:3px; }.pdf-controls label { font-size:13px; }.pdf-page-input { display:flex; align-items:center; gap:7px; }.pdf-page-input input { width:62px; }.pdf-controls select,.pdf-controls input { border:1px solid var(--line); border-radius:5px; background:white; color:inherit; padding:4px; }.pdf-location { margin:0 0 10px; font-size:12px; }.pdf-layout { display:grid; grid-template-columns:176px minmax(0,1fr); flex:1; min-height:0; border:1px solid var(--line); }.pdf-layout.without-thumbs { grid-template-columns:minmax(0,1fr); }.pdf-thumbnails { overflow:auto; padding:12px; background:#f4f6f4; border-right:1px solid var(--line); }.pdf-thumbnails > button { display:grid; justify-items:center; gap:5px; width:100%; padding:8px; margin-bottom:12px; border:1px solid transparent; border-radius:5px; background:transparent; color:inherit; }.pdf-thumbnails > button[aria-current] { border-color:#207c4a; background:#e6f2e9; }.pdf-thumbnails img { max-width:100%; height:auto; box-shadow:0 2px 6px #0002; }.pdf-thumbnails span { font-size:12px; }.pdf-thumbnails nav { display:flex; flex-wrap:wrap; gap:6px; }.pdf-viewport { min-width:0; overflow:auto; background:#e7ebe8; padding:20px; position:relative; }.pdf-viewport canvas { display:block; margin:auto; box-shadow:0 3px 12px #0002; }.pdf-render-status { font-size:12px; }.pdf-reader :focus-visible { outline:2px solid #207c4a; outline-offset:2px; }
@media(max-width:600px) { .pdf-layout { grid-template-columns:96px minmax(0,1fr); }.pdf-thumbnails { padding:5px; }.pdf-thumbnails > button { padding:4px; }.pdf-controls { gap:6px 10px; }.pdf-reader { height:min(78dvh, calc(100dvh - 180px)); }.pdf-viewport { padding:12px; } }
</style>
