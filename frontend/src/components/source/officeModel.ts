import JSZip from 'jszip'
import * as XLSX from 'xlsx'
import { escapeHtml } from '../../utils/draftMarkdown'
import { unit, type PreviewModel, type PreviewUnit } from './previewModel'

// Reject oversized archives before decompression (including ZIP64 and bombs).
export function checkArchive(buffer: ArrayBuffer) {
  const view = new DataView(buffer)
  let end = buffer.byteLength - 22
  while (end >= Math.max(0, buffer.byteLength - 65557) && view.getUint32(end, true) !== 0x06054b50) end--
  if (end < 0 || view.getUint32(end, true) !== 0x06054b50) throw new Error('Office 文件不是有效 ZIP。')
  const count = view.getUint16(end + 10, true), offset = view.getUint32(end + 16, true)
  if (count === 65535 || count > 20000 || offset === 0xffffffff) throw new Error('Office 包过大，无法安全预览。')
  let at = offset, total = 0
  for (let i = 0; i < count; i++) {
    if (at + 46 > end || view.getUint32(at, true) !== 0x02014b50) throw new Error('Office 包目录损坏。')
    const size = view.getUint32(at + 24, true)
    total += size
    if (size > 16 * 1024 * 1024 || total > 64 * 1024 * 1024) throw new Error('Office 展开内容超过预览上限（64 MB），请下载核对。')
    at += 46 + view.getUint16(at + 28, true) + view.getUint16(at + 30, true) + view.getUint16(at + 32, true)
  }
}
const all = (root: Element | Document, local: string) => Array.from(root.getElementsByTagNameNS('*', local))
const attr = (node: Element | undefined, local: string) => node ? Array.from(node.attributes).find(a => a.localName === local)?.value : undefined
const first = (root: Element | Document, local: string) => all(root, local)[0]
const content = (root: Element | Document) => all(root, 't').map(t => t.textContent || '').join('')
const xml = (text: string) => {
  if (/<!DOCTYPE|<!ENTITY/i.test(text)) throw new Error('Office XML 含不安全声明。')
  const doc = new DOMParser().parseFromString(text, 'application/xml')
  if (doc.querySelector('parsererror')) throw new Error('Office 结构损坏。')
  return doc
}
async function readXml(zip: JSZip, name: string) {
  const file = zip.file(name)
  if (!file) throw new Error('缺少 Office 结构：' + name)
  return xml(await file.async('string'))
}
async function relations(zip: JSZip, name: string): Promise<Map<string, string>> {
  const folder = name.slice(0, name.lastIndexOf('/') + 1), file = name.slice(name.lastIndexOf('/') + 1)
  if (!zip.file(`${folder}_rels/${file}.rels`)) return new Map()
  const doc = await readXml(zip, `${folder}_rels/${file}.rels`), result = new Map<string, string>()
  for (const rel of all(doc, 'Relationship')) {
    const target = rel.getAttribute('Target') || ''
    if (rel.getAttribute('TargetMode') === 'External' || target.includes(':') || target.startsWith('//') || target.includes(String.fromCharCode(92))) continue
    const resolved: string[] = []
    const packagePath = target.startsWith('/') ? target.slice(1) : folder + target
    for (const part of packagePath.split('/')) { if (part === '..') resolved.pop(); else if (part && part !== '.') resolved.push(part) }
    const id = rel.getAttribute('Id')
    if (id) result.set(id, resolved.join('/'))
  }
  return result
}
async function picture(zip: JSZip, path: string | undefined) {
  const ext = path?.split('.').pop()?.toLowerCase() || ''
  if (!path || !['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(ext)) return '<span>图片未显示（外部资源或不支持的类型）</span>'
  const file = zip.file(path)
  if (!file) return '<span>嵌入图片缺失</span>'
  return `<img alt="嵌入图片" src="data:image/${ext === 'jpg' ? 'jpeg' : ext};base64,${await file.async('base64')}">`
}
async function docx(zip: JSZip): Promise<PreviewModel> {
  const doc = await readXml(zip, 'word/document.xml'), body = first(doc, 'body')
  if (!body) throw new Error('DOCX 正文结构缺失。')
  const rels = await relations(zip, 'word/document.xml'), blocks: Element[] = []
  function walk(node: Element) {
    for (const child of Array.from(node.children)) {
      if (child.localName === 'p' || child.localName === 'tbl') blocks.push(child)
      else if (['sdt', 'sdtContent', 'customXml'].includes(child.localName)) walk(child)
    }
  }
  walk(body)
  if (blocks.length > 10000) throw new Error('DOCX 超过 1 万结构块，请下载核对。')
  const paragraph = (p: Element) => {
    const runs = all(p, 'r').map(r => {
      let value = Array.from(r.children).map(n => n.localName === 't' ? escapeHtml(n.textContent || '') : ['br', 'cr'].includes(n.localName) ? '<br>' : n.localName === 'tab' ? '　' : '').join('')
      if (first(r, 'b') && attr(first(r, 'b'), 'val') !== '0') value = `<strong>${value}</strong>`
      if (first(r, 'i') && attr(first(r, 'i'), 'val') !== '0') value = `<em>${value}</em>`
      return value
    }).join('')
    return `<p>${runs || '<br>'}</p>`
  }
  const units: PreviewUnit[] = []
  for (const [index, block] of blocks.entries()) {
    let html = block.localName === 'p' ? paragraph(block) : '<table><tbody>' + Array.from(block.children).filter(c => c.localName === 'tr').map(row => '<tr>' + Array.from(row.children).filter(c => c.localName === 'tc').map(cell => {
      const span = Number(attr(first(cell, 'gridSpan'), 'val')) || 1
      return `<td colspan="${Math.min(100, Math.max(1, span))}">${all(cell, 'p').map(paragraph).join('')}</td>`
    }).join('') + '</tr>').join('') + '</tbody></table>'
    for (const image of all(block, 'blip')) html += await picture(zip, rels.get(attr(image, 'embed') || ''))
    units.push(unit({ kind: 'block', block_index: index, block_kind: block.localName === 'p' ? 'paragraph' : 'table' }, html, content(block)))
  }
  return { units, notices: ['DOCX 按原件段落和表格结构预览；块号不是页码。复杂排版、修订及浮动对象请下载原件核对。'] }
}
async function pptx(zip: JSZip): Promise<PreviewModel> {
  const presentation = await readXml(zip, 'ppt/presentation.xml'), rels = await relations(zip, 'ppt/presentation.xml')
  const slides = all(presentation, 'sldId')
  if (slides.length > 500) throw new Error('PPTX 超过 500 张幻灯片，请下载核对。')
  const size = first(presentation, 'sldSz'), width = Number(attr(size, 'cx')) || 9144000, height = Number(attr(size, 'cy')) || 5143500
  const units: PreviewUnit[] = [], notices = ['幻灯片按原件顺序显示文字、表格和嵌入图片；演讲者备注独立显示。动画、主题及复杂图形请下载原件核对。']
  for (const [index, slide] of slides.entries()) {
    const path = rels.get(attr(slide, 'id') || '') // namespace id is resolved below
    const relationshipId = Array.from(slide.attributes).find(a => a.namespaceURI?.includes('relationships'))?.value
    const name = rels.get(relationshipId || '') || path
    if (!name) throw new Error('幻灯片关系缺失。')
    const doc = await readXml(zip, name), images = await relations(zip, name)
    const tree = first(doc, 'spTree')
    let html = ''
    function geometry(shape: Element) {
      const transform = first(shape, 'xfrm'), off = transform && first(transform, 'off'), ext = transform && first(transform, 'ext')
      if (!off || !ext) return ''
      const values = [Number(attr(off, 'x')), Number(attr(off, 'y')), Number(attr(ext, 'cx')), Number(attr(ext, 'cy'))]
      if (!values.every(Number.isFinite) || values[2]! <= 0 || values[3]! <= 0) return ''
      return `position:absolute;left:${Math.max(0, values[0]!) / width * 100}%;top:${Math.max(0, values[1]!) / height * 100}%;width:${values[2]! / width * 100}%;height:${values[3]! / height * 100}%`
    }
    for (const shape of Array.from(tree?.children || [])) {
      if (!['sp', 'graphicFrame', 'pic', 'grpSp'].includes(shape.localName)) continue
      let inner = ''
      if (shape.localName === 'pic') {
        for (const image of all(shape, 'blip')) inner += await picture(zip, images.get(attr(image, 'embed') || ''))
      } else if (first(shape, 'tbl')) {
        inner = all(shape, 'tbl').map(t => '<table><tbody>' + all(t, 'tr').map(r => '<tr>' + all(r, 'tc').map(c => `<td>${escapeHtml(content(c))}</td>`).join('') + '</tr>').join('') + '</tbody></table>').join('')
      } else {
        inner = all(shape, 'p').map(p => '<p>' + all(p, 'r').map(r => {
          let value = escapeHtml(content(r))
          const properties = first(r, 'rPr'), color = attr(first(r, 'srgbClr'), 'val')
          if (attr(properties, 'b') === '1') value = `<strong>${value}</strong>`
          if (attr(properties, 'i') === '1') value = `<em>${value}</em>`
          if (color && /^[0-9a-f]{6}$/i.test(color)) value = `<span style="color:#${color.toLowerCase()}">${value}</span>`
          return value
        }).join('') + '</p>').join('')
        // Handcrafted/minimal shapes may have direct paragraph text.
        if (!inner && content(shape)) inner = `<p>${escapeHtml(content(shape))}</p>`
      }
      html += `<div class="source-slide-shape" style="${geometry(shape)}">${inner}</div>`
    }
    // Minimal files without a shape tree still have safe structural content.
    if (!tree) html = all(doc, 'p').map(p => `<p>${escapeHtml(content(p))}</p>`).join('')
    html = `<div class="source-slide-canvas" style="position:relative;width:600px;height:${600 * height / width}px">${html}</div>`
    units.push(unit({ kind: 'slide', slide: index + 1, part: 'visible' }, html, content(doc)))
    const notesPath = [...images.values()].find(path => /notesSlides\/notesSlide[^/]*\.xml$/.test(path))
    if (notesPath) {
      const notes = await readXml(zip, notesPath)
      const body = all(notes, 'sp').filter(s => !['sldNum', 'hdr', 'ftr', 'dt', 'sldImg'].includes(attr(first(s, 'ph'), 'type') || ''))
      const text = body.map(content).filter(Boolean).join('\n')
      if (text) units.push(unit({ kind: 'slide', slide: index + 1, part: 'notes' }, body.flatMap(s => all(s, 'p')).map(p => `<p>${escapeHtml(content(p))}</p>`).join(''), text))
    }
  }
  return { units, notices }
}
export function spreadsheet(buffer: ArrayBuffer | string, csv = false): PreviewModel {
  // No formula evaluation, hyperlink activation or external connection loading.
  const book = XLSX.read(buffer, { type: typeof buffer === 'string' ? 'string' : 'array', raw: true, cellFormula: true, cellHTML: false, cellStyles: true, sheetStubs: true, sheetRows: 10001 })
  let cellCount = 0
  const units: PreviewUnit[] = [], notices = ['仅显示文件保存的单元格值，不重算公式；隐藏区域已标记。合并单元格与复杂样式请下载核对。']
  for (const [index, sheet] of book.SheetNames.entries()) {
    const data = book.Sheets[sheet]!
    const range = XLSX.utils.decode_range(data['!fullref'] || data['!ref'] || 'A1')
    if (range.e.r > 9999 || range.e.c > 255 || units.length + range.e.r + 1 > 20000) throw new Error('表格超过预览上限（每表 1 万行、256 列），请下载核对。')
    cellCount += (range.e.r + 1) * (range.e.c + 1)
    if (cellCount > 100000) throw new Error('表格超过 10 万单元格预览上限，请下载核对。')
    const sheetHidden = !!book.Workbook?.Sheets?.[index]?.Hidden
    for (let row = 0; row <= range.e.r; row++) {
      const hidden = sheetHidden || !!data['!rows']?.[row]?.hidden
      let html = '<table><tbody><tr>', text: string[] = []
      for (let col = 0; col <= range.e.c; col++) {
        const address = XLSX.utils.encode_cell({ r: row, c: col }), cell = data[address] as XLSX.CellObject | undefined
        const missing = !!cell?.f && cell.v == null
        const value = missing ? '公式结果不可用' : cell ? String(cell.w ?? cell.v ?? '') : ''
        if (missing && !notices.includes('存在公式无缓存值：未重算，未猜测结果。')) notices.push('存在公式无缓存值：未重算，未猜测结果。')
        const columnHidden = data['!cols']?.[col]?.hidden
        text.push(value)
        html += `<td><small>${address}${columnHidden ? '（隐藏列）' : ''}</small>${escapeHtml(value)}</td>`
      }
      units.push(unit({ kind: 'sheet_row', sheet: csv ? '' : sheet, row: row + 1, hidden }, html + '</tr></tbody></table>', text.join('\t'), hidden))
    }
  }
  return { units, notices }
}
export async function officeModel(buffer: ArrayBuffer, format: string): Promise<PreviewModel> {
  checkArchive(buffer)
  if (format === 'xlsx') return spreadsheet(buffer)
  const zip = await JSZip.loadAsync(buffer)
  return format === 'docx' ? docx(zip) : pptx(zip)
}
