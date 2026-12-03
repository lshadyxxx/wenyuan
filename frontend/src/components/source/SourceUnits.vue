<script setup lang="ts">
import { computed } from 'vue'
import { locatorLabel } from '../../utils/sourceLocator'
import { sanitizePreview, type PreviewUnit } from './previewModel'
const props = defineProps<{ units: PreviewUnit[]; targets: string[]; exactKey: string; quote: string; format: string; imageUrl: string; resourceImages?: Record<string, string> }>()
defineEmits<{ imageError: [] }>()
function display(unit: PreviewUnit) {
  if (unit.key !== props.exactKey || !props.quote.trim()) return unit.html
  const quote = props.quote.trim(), box = document.createElement('div'); box.innerHTML = unit.html
  const text = box.textContent || '', start = text.indexOf(quote)
  if (start < 0 || start !== text.lastIndexOf(quote)) return unit.html
  // Mark actual text nodes, including matches spanning bold/italic runs. No
  // HTML string replacement, guessed coordinates or substring fuzzy matches.
  const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), nodes: Text[] = []
  while (walker.nextNode()) nodes.push(walker.currentNode as Text)
  let offset = 0
  for (const node of nodes) {
    const end = offset + node.length, from = Math.max(start, offset), to = Math.min(start + quote.length, end)
    if (from < to) {
      const range = document.createRange(); range.setStart(node, from - offset); range.setEnd(node, to - offset)
      range.surroundContents(document.createElement('mark'))
    }
    offset = end
  }
  return sanitizePreview(box.innerHTML)
}

// Original spreadsheet rows share one table; row locators remain the focus and
// citation targets. Other formats keep their existing structure-unit renderer.
const sheetGroups = computed(() => {
  if (!['xlsx', 'csv'].includes(props.format) || !props.units.every(unit => unit.locator.kind === 'sheet_row')) return undefined
  const groups: { name: string; columns: string[]; rows: { unit: PreviewUnit; number: number; cells: { address: string; html: string; hidden: boolean }[] }[] }[] = []
  for (const unit of props.units) {
    if (unit.locator.kind !== 'sheet_row') continue
    const box = document.createElement('div'); box.innerHTML = display(unit)
    const cells = Array.from(box.querySelectorAll('tr > td')).map(cell => {
      const label = cell.querySelector('small'), address = label?.textContent || ''
      label?.remove()
      return { address, html: cell.innerHTML, hidden: address.includes('（隐藏列）') }
    })
    let group = groups[groups.length - 1]
    if (!group || group.name !== unit.locator.sheet) {
      group = { name: unit.locator.sheet, columns: cells.map(cell => /^[A-Z]+/.exec(cell.address)?.[0] || ''), rows: [] }
      groups.push(group)
    }
    group.rows.push({ unit, number: unit.locator.row, cells })
  }
  // Keep short numeric columns compact and give explanatory text more space.
  // Measure the entire visible window so every row uses the same widths.
  return groups.map(group => ({ ...group, widths: group.columns.map((_, index) => {
    let width = 88
    for (const row of group.rows) {
      const box = document.createElement('div'); box.innerHTML = row.cells[index]?.html || ''
      const characters = Array.from(box.textContent || '').reduce((sum, character) => sum + (/[^\x00-\xff]/.test(character) ? 2 : 1), 0)
      width = Math.max(width, Math.min(480, characters * 7 + 24))
    }
    return width
  }) }))
})
</script>
<template>
  <div class="source-units" :class="{ 'source-text': ['txt', 'markdown', 'html', 'json'].includes(format) }">
    <template v-if="sheetGroups">
    <section v-for="group in sheetGroups" :key="group.name" class="source-sheet" :aria-label="group.name ? '工作表：' + group.name : 'CSV 数据'">
      <h4>{{ group.name ? '工作表「' + group.name + '」' : 'CSV 数据' }}</h4>
      <p class="source-sheet-hint">可在表格内上下滚动；左右滑动查看全部列。</p>
      <div class="source-sheet-scroll" tabindex="0" aria-label="表格数据，可上下或左右滚动">
        <table :style="{ minWidth: (52 + group.widths.reduce((sum, width) => sum + width, 0)) + 'px' }">
          <colgroup><col style="width:52px"><col v-for="(width, index) in group.widths" :key="index" :style="{ width: (width / group.widths.reduce((sum, value) => sum + value, 0) * 100) + '%' }"></colgroup>
          <thead><tr><th scope="col" class="source-sheet-row-number">行</th><th v-for="(column, index) in group.columns" :key="index" scope="col">{{ column }}</th></tr></thead>
          <tbody>
            <tr v-for="row in group.rows" :key="row.unit.key" class="source-unit" :class="{ 'source-region': targets.includes(row.unit.key) }" :data-source-target="targets.includes(row.unit.key)" tabindex="0" :aria-label="locatorLabel(row.unit.locator) + (row.unit.hidden ? '（原件隐藏区域）' : '')">
              <th scope="row" class="source-sheet-row-number">{{ row.number }}<span v-if="row.unit.hidden" class="source-sheet-hidden">隐藏</span></th>
              <td v-for="(cell, index) in row.cells" :key="index" :title="cell.address"><span v-if="cell.hidden" class="source-sheet-hidden">隐藏列</span><span v-html="cell.html" /></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    </template>
    <template v-else>
    <article v-for="unit in units" :key="unit.key" class="source-unit" :class="{ 'source-region': targets.includes(unit.key), 'source-notes': unit.locator.kind === 'slide' && unit.locator.part === 'notes' }" :data-source-target="targets.includes(unit.key)" tabindex="0" :aria-label="locatorLabel(unit.locator)">
      <small class="source-unit-label">{{ locatorLabel(unit.locator) }}{{ unit.hidden ? '（原件隐藏区域）' : '' }}</small>
      <img v-if="format === 'png' || format === 'jpg'" :src="imageUrl" alt="原始图片" @error="$emit('imageError')">
      <template v-else><img v-if="unit.locator.kind === 'image' && resourceImages?.[unit.locator.resource]" :src="resourceImages[unit.locator.resource]" alt="此来源位置保存的图片" @error="$emit('imageError')"><div class="source-unit-content" v-html="display(unit)"/></template>
    </article>
    </template>
  </div>
</template>
<style scoped>
.source-units { margin:12px 0; max-width:100%; min-width:0; }.source-unit { min-width:0; border:1px solid #e5ece7; padding:10px; margin:8px 0; overflow:auto; max-width:100%; }.source-unit:focus-visible { outline:2px solid #377b51; outline-offset:1px; }.source-unit-label { display:block; color:#647b6c; font-size:10px; margin-bottom:5px; }.source-region { border-color:#378555; background:#f4faf5; }.source-notes { border-left:3px solid #97723b; }.source-unit img,.source-unit-content :deep(img) { max-width:100%; max-height:600px; object-fit:contain; }.source-unit-content :deep(.source-slide-canvas) { background:white; border:1px solid #dce5de; }.source-unit-content :deep(.source-slide-shape) { overflow-wrap:anywhere; font-size:12px; }.source-unit-content :deep(.source-slide-shape img) { width:100%; height:100%; object-fit:contain; }.source-unit-content :deep(table) { border-collapse:collapse; min-width:100%; font-size:12px; }.source-unit-content :deep(td),.source-unit-content :deep(th) { border:1px solid #dce5de; padding:6px; min-width:70px; vertical-align:top; }.source-unit-content :deep(td small) { display:block; color:#78887c; font-size:9px; }.source-unit-content :deep(mark) { background:#ffe49a; color:#26392c; }.source-unit-content :deep(p) { margin:6px 0; }.source-text .source-unit { display:grid; grid-template-columns:70px minmax(0,1fr); gap:8px; margin:0; border-width:0 0 1px; padding:5px; }.source-text .source-unit-content { white-space:pre; overflow-x:auto; font:12px/1.8 ui-monospace,monospace; }.source-text .source-unit-label { margin:0; }.source-unit-content :deep(.hljs-tag),.source-unit-content :deep(.hljs-name) { color:#0758a0; }.source-unit-content :deep(.hljs-string) { color:#8a352d; }.source-unit-content :deep(.hljs-comment) { color:#66776b; }
@media(max-width:420px) { .source-text .source-unit { grid-template-columns:48px minmax(0,1fr); gap:4px; }.source-unit { padding:6px; } }
.source-sheet { min-width:0; margin:12px 0; }.source-sheet h4 { margin:0 0 8px; font-size:12px; font-weight:600; }.source-sheet-hint { margin:0 0 8px; color:#506558; font-size:11px; }
.source-sheet-scroll { max-width:100%; max-height:clamp(160px, calc(100dvh - 380px), 560px); overflow:auto; overscroll-behavior:contain; scrollbar-color:#789584 #edf2ef; border:1px solid var(--line,#d7e3da); }.source-sheet table { width:100%; table-layout:fixed; border-collapse:collapse; font-size:12px; }.source-sheet th,.source-sheet td { padding:8px 12px; border:1px solid var(--line,#d7e3da); text-align:left; vertical-align:top; white-space:pre-wrap; overflow-wrap:anywhere; }.source-sheet thead th,.source-sheet .source-sheet-row-number { background:#f4f7f5; color:#506558; font-weight:500; font-variant-numeric:tabular-nums; }.source-sheet .source-sheet-row-number { width:52px; padding:8px; text-align:center; }.source-sheet .source-unit { border:0; padding:0; margin:0; overflow:visible; }.source-sheet .source-region td { background:#f4faf5; }.source-sheet thead th { position:sticky; top:0; z-index:2; }
.source-sheet .source-sheet-row-number { position:sticky; left:0; z-index:1; }
.source-sheet thead .source-sheet-row-number { z-index:3; }
.source-sheet-hidden { display:block; color:#65786b; font-size:10px; }.source-sheet :deep(mark) { background:#ffe49a; color:#26392c; }
</style>
