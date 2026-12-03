import { engineLabels, type ParserEngine, type UploadFormat } from '../api/documents'

type Strategy = { title: string; description: string }

const localImage: Strategy = {
  title: '图片文字识别',
  description: '调用已配置的视觉模型识别图片中的文字，并保留原图。图片会发送至该模型服务，可能产生调用费用。',
}

const strategies: Record<ParserEngine, Partial<Record<UploadFormat, Strategy>>> = {
  lightweight: {
    png: localImage, jpg: localImage,
    txt: { title: '纯文本读取', description: '直接读取文件中的文字，保留行号；适合 TXT 文本。' },
    markdown: { title: 'Markdown 文本读取', description: '读取 Markdown 正文和表格，按原文行号定位来源。' },
    csv: { title: '表格数据读取', description: '读取 CSV 行列数据，保留行号；适合核对表格内容。' },
    json: { title: '结构化数据读取', description: '读取 JSON 数据，按字段路径定位来源。' },
  },
  builtin: {
    png: localImage, jpg: localImage,
    pdf: { title: '逐页文字提取与识别', description: '优先提取每页已有文字，扫描页调用已配置的视觉模型识别。适合文字页与扫描页混合的 PDF；识别页面会发送至模型服务，可能产生调用费用。' },
    docx: { title: '文档结构提取', description: '按段落和表格提取 Word 正文，保留来源位置；不识别文档内图片中的文字。' },
    xlsx: { title: '工作表数据读取', description: '逐个读取工作表，保留工作表名称和行号；可设置首行是否作为表头。' },
    markdown: { title: 'Markdown 结构解析', description: '解析 Markdown 正文、表格和嵌入图片，按原文行号定位；不识别图片中的文字。' },
    html: { title: '网页正文提取', description: '提取 HTML 正文、表格和嵌入图片；不会执行网页脚本，也不识别图片中的文字。' },
  },
  markitdown: {
    pdf: { title: 'PDF 文字转换', description: '将 PDF 中已有文字转换为 Markdown；不识别扫描图片中的文字。' },
    docx: { title: '文档转 Markdown', description: '将 Word 段落和表格转换为 Markdown，保留来源位置；不识别图片中的文字。' },
    xlsx: { title: '工作表转 Markdown', description: '将工作表内容转换为 Markdown 表格，保留工作表和行号来源。' },
    pptx: { title: '幻灯片与备注提取', description: '提取幻灯片正文和演讲者备注，按幻灯片定位来源；不识别图片中的文字。' },
    csv: { title: '表格转 Markdown', description: '将 CSV 行列数据转换为 Markdown 表格，保留行号来源。' },
    markdown: { title: 'Markdown 文本转换', description: '读取 Markdown 文本，按原文行号定位来源。' },
  },
  mineru_cloud: {},
}

export function parserStrategy(engine: ParserEngine, format: UploadFormat): Strategy {
  if (engine === 'mineru_cloud') return {
    title: format === 'png' || format === 'jpg' ? '云端图片解析' : '云端文档解析',
    description: '将原文发送至 MinerU Cloud 识别文字与版面结构，处理完成后取回解析结果。',
  }
  return strategies[engine][format] || { title: '文档内容提取', description: '按所选引擎提取文档内容。是否可用以当前服务配置为准。' }
}

export function parserStrategyLabel(engine: ParserEngine, format: UploadFormat): string {
  return `${parserStrategy(engine, format).title} · ${engineLabels[engine]}`
}

export const imageStrategyNote = '轻量引擎与内置引擎在图片格式下共用同一视觉模型和识字流程，选择不同引擎不会切换识别模型。'
