// PROTOTYPE — static parser demonstration catalogue; never calls a parser service.
export type MineruMode = 'vlm' | 'pipeline'
export type ParserEngine = 'builtin' | 'simple' | 'anydoc' | 'markitdown' | 'opendataloader' | 'mineru' | 'mineru_cloud' | 'paddleocr_vl' | 'paddleocr_vl_cloud'
export type ParsePlan = { fileType: string; engine: ParserEngine; mode?: MineruMode; label: string; execution: 'local_text' | 'simulation' }
export type ParserSelection = { engines: Record<string, ParserEngine>; mineruMode: MineruMode }
export type ParserOption = { engine: ParserEngine; label: string; note: string }

// Demonstration options are separate from the production capability API.
// The prototype never verifies availability or calls these external services.
const engines: Record<ParserEngine, ParserOption> = {
  builtin: { engine: 'builtin', label: 'Python 内置解析（DocReader）', note: 'Python 文档读取候选；不使用独立 gRPC 服务。扫描 PDF 的 OCR／视觉链需单独接入。' },
  simple: { engine: 'simple', label: '轻量读取（Simple）', note: 'TXT／Markdown 在原型中读取本地正文；图片路径仅模拟，OCR／视觉处理尚未接入。' },
  anydoc: { engine: 'anydoc', label: 'anydoc', note: '进程内文档转换候选，受构建链接条件限制；Python 重构的接入方式待确定。PDF 图片与版面能力需单独验证。' },
  markitdown: { engine: 'markitdown', label: 'MarkItDown', note: 'Python 文档转换候选，当前尚未接入；解析效果与所需转换依赖须按样本验证。' },
  opendataloader: { engine: 'opendataloader', label: 'OpenDataLoader PDF', note: 'PDF 解析候选，需要 opendataloader-pdf 与 Java 11+；当前尚未接入。' },
  mineru: { engine: 'mineru', label: 'MinerU 自建服务', note: '自建 MinerU 候选，需要部署服务与接入地址；当前尚未接入。' },
  mineru_cloud: { engine: 'mineru_cloud', label: 'MinerU 云端精准解析', note: '已确认的 PDF／扫描图片默认路径。此处仅模拟，可切换 VLM／Pipeline；未配置或调用真实服务。' },
  paddleocr_vl: { engine: 'paddleocr_vl', label: 'PaddleOCR-VL 自建服务', note: '自建视觉解析候选，需要服务地址；当前尚未接入。' },
  paddleocr_vl_cloud: { engine: 'paddleocr_vl_cloud', label: 'PaddleOCR-VL 云服务', note: '云解析候选，需要云端 Token；当前尚未接入。' },
}
const options = (...ids: ParserEngine[]) => ids.map(id => engines[id])
export const parserGroups = [
  { key: 'pdf', name: 'PDF 文档', extensions: ['pdf'], defaultEngine: 'mineru_cloud', options: options('mineru_cloud', 'builtin', 'markitdown', 'opendataloader', 'anydoc', 'mineru', 'paddleocr_vl', 'paddleocr_vl_cloud') },
  { key: 'word', name: 'Word 文档', extensions: ['doc', 'docx'], defaultEngine: 'builtin', options: options('builtin', 'markitdown', 'anydoc', 'mineru', 'mineru_cloud') },
  { key: 'markdown', name: 'Markdown', extensions: ['md', 'markdown'], defaultEngine: 'simple', options: options('simple', 'builtin', 'markitdown') },
  { key: 'text', name: '纯文本', extensions: ['txt'], defaultEngine: 'simple', options: options('simple') },
  { key: 'image', name: '扫描图片', extensions: ['png', 'jpg', 'jpeg'], defaultEngine: 'mineru_cloud', options: options('mineru_cloud', 'builtin', 'simple', 'mineru', 'paddleocr_vl', 'paddleocr_vl_cloud') },
] satisfies { key: string; name: string; extensions: string[]; defaultEngine: ParserEngine; options: ParserOption[] }[]

export const fileExtension = (name: string) => name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : ''
export const parserGroupFor = (name: string) => parserGroups.find(group => group.extensions.includes(fileExtension(name)))
export const supportedFileAccept = parserGroups.flatMap(group => group.extensions.map(ext => '.' + ext)).join(',')
export const isTextFile = (name: string) => /\.(txt|md|markdown)$/i.test(name)
export const defaultParserSelection = (): ParserSelection => ({ engines: Object.fromEntries(parserGroups.map(group => [group.key, group.defaultEngine])), mineruMode: 'vlm' })
export function selectedParserEngine(name: string, selection: ParserSelection): ParserEngine {
  const group = parserGroupFor(name)
  if (!group) throw new Error('原型不支持此文件类型：' + name)
  const engine = selection.engines[group.key] ?? group.defaultEngine
  if (!group.options.some(option => option.engine === engine)) throw new Error(name + ' 不支持解析器 ' + engine)
  return engine
}
export function resolveParser(name: string, selection: ParserSelection): ParsePlan {
  const engine = selectedParserEngine(name, selection)
  const cloud = engine === 'mineru_cloud'
  return { fileType: fileExtension(name), engine, ...(cloud ? { mode: selection.mineruMode } : {}), label: cloud ? 'MinerU 云端 · ' + (selection.mineruMode === 'vlm' ? 'VLM' : 'Pipeline') : engines[engine].label, execution: engine === 'simple' && isTextFile(name) ? 'local_text' : 'simulation' }
}
