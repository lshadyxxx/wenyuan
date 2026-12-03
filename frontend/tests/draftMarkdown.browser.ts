// Run in a real browser through Vite: import('/tests/draftMarkdown.browser.ts')
// then runDraftMarkdownRegression(). No product route or test API is added.
import { renderDraftMarkdown, tableContextPreview, type DraftResourceScope } from '../src/utils/draftMarkdown'

export function runDraftMarkdownRegression() {
  const passed: string[] = []
  function check(condition: unknown, name: string) { if (!condition) throw new Error(name); passed.push(name) }
  const documentId = '11111111-1111-4111-8111-111111111111', generationId = '22222222-2222-4222-8222-222222222222'
  const url = `/api/v1/documents/${documentId}/generations/${generationId}/resources/33333333-3333-4333-8333-333333333333`
  const scope: DraftResourceScope = { documentId, generationId, resourceUrls: [url] }
  function render(text: string, resourceScope = scope) {
    const output = renderDraftMarkdown(text, resourceScope)
    const template = document.createElement('template'); template.innerHTML = output.html
    return { dom: template.content, ...output }
  }
  const content = render('# 标题 😀\n\n- **加粗**\n- *强调*\n\n[资料](https://example.com/help)\n\n```javascript\nconst value = "<script>literal</script>";\nconst math = String.raw`\\(literal\\)`;\n```\n\n$E=mc^2$\n\n$$\n\\frac{a}{b}=\\sqrt{c}\n$$\n\n\\(x+y\\)\n\n\\[\nx^2+y^2\n\\]\n\n| SKU | 运费 |\n|---|---|\n| A01 | 12.50 |\n\n<table><tr><th colspan="2">合并</th></tr><tr><td rowspan="2">SKU</td><td>7</td></tr><tr><td>14</td></tr></table>\n\n![业务图](' + url + ')')
  check(content.dom.querySelector('h1')?.textContent === '标题 😀', 'heading preserves unicode')
  check(content.dom.querySelectorAll('li').length === 2 && !!content.dom.querySelector('strong'), 'list and emphasis')
  check(content.dom.querySelector('a')?.getAttribute('rel') === 'noopener noreferrer', 'external link isolated')
  check(!!content.dom.querySelector('code .hljs-keyword'), 'code highlighted')
  check(content.dom.querySelector('code')?.textContent?.includes('<script>literal</script>'), 'code stays literal')
  check(content.dom.querySelector('code')?.textContent?.includes('\\(literal\\)'), 'math in code unchanged')
  check(content.dom.querySelectorAll('.katex').length === 4, 'dollar and bracket math inline and display')
  check(content.dom.querySelectorAll('math').length === 4, 'math retains accessible MathML')
  check(content.dom.querySelectorAll('.rich-table-scroll > table').length === 2, 'ordinary and merged tables scroll locally')
  check(content.dom.querySelector('th[colspan="2"]')?.textContent === '合并' && !!content.dom.querySelector('td[rowspan="2"]'), 'merged cells retained')
  check(content.dom.querySelector('img')?.getAttribute('src') === url, 'associated image retained')
  const reference = 'resource://abcdefghijklmnopqrstuvwxyz'.slice(0, 33)
  const shortScope = { ...scope, resourceBindings: [{ reference, url }] }
  check(render(`![短引用](${reference})`, shortScope).dom.querySelector('img')?.getAttribute('src') === url, 'short reference resolves through the current generation manifest')
  check(render(`<table><tr><td><img src="${reference}" alt="结构图"></td></tr></table>`, shortScope).dom.querySelector('img')?.getAttribute('src') === url, 'raw HTML short reference uses the same verified binding')
  check(!render(`![未绑定](${reference})`, scope).dom.querySelector('img'), 'short scheme alone grants no image access')
  check(!render(`![过滤图标](images/icon.png) <img src="images/missing.png">`, shortScope).dom.querySelector('img'), 'safe unresolved references are evidence only and never fetch relative paths')
  const attacks = [
    '<script>window.__draftAttack=1</script><p>保留正文</p>',
    '<img src="https://example.invalid/probe" onerror="window.__draftAttack=2" srcset="https://example.invalid/2x 2x">',
    '<iframe srcdoc="<script>window.__draftAttack=3</script>"></iframe><object data="https://example.invalid/probe"></object>',
    '<svg><foreignObject><iframe src="https://example.invalid/probe"></iframe></foreignObject><a xlink:href="javascript:alert(1)">a</a></svg>',
    '<math><mtext><table><mglyph><style><!--</style><img title="--><img src=x onerror=alert(1)>">',
    '<div class="katex preview-resource-notice" style="background:url(https://example.invalid/probe)" onclick="alert(1)">保留正文</div>',
    '[x](javascript:alert%281%29) [x](data:text/html,evil) [x](file:///secret) [x](//example.invalid/probe)',
    '<a href="jav&#x61;script:alert(1)">x</a><a href="java&#10;script:alert(1)">x</a>',
    '<form id="app"><input name="__proto__"><button formaction="https://example.invalid">send</button></form>',
    '<style>@import "https://example.invalid/probe";</style><link rel="stylesheet" href="https://example.invalid/probe"><base href="https://example.invalid">',
    '$\\href{javascript:alert(1)}{click}$ $\\includegraphics{https://example.invalid/probe}$ $\\htmlStyle{background:url(x)}{x}$',
    `![forged](${url}?download=true) ![remote](https://example.invalid/probe) ![svg](data:image/svg+xml,evil)`,
  ]
  for (const [index, attack] of attacks.entries()) {
    const { dom } = render(attack)
    check(!dom.querySelector('script,style,iframe,object,embed,foreignObject,form,input,button,link,base,video,audio'), `attack ${index}: active elements removed`)
    check([...dom.querySelectorAll('*')].every(node => [...node.attributes].every(attr => !/^on|srcset|xlink:href/i.test(attr.name) && !(/^(href|src)$/i.test(attr.name) && /javascript:|data:|file:|^\/\//i.test(attr.value)) && !(attr.name === 'style' && /url\s*\(|expression\s*\(/i.test(attr.value)))), `attack ${index}: attributes and protocols removed`)
    check([...dom.querySelectorAll('img')].every(image => image.getAttribute('src') === url), `attack ${index}: no unverified image`)
  }
  const otherGeneration = url.replace(generationId, '44444444-4444-4444-8444-444444444444')
  const otherDocument = url.replace(documentId, '55555555-5555-4555-8555-555555555555')
  const forgedScope = { ...scope, resourceUrls: [otherGeneration, otherDocument, url + '?x', 'https://example.invalid/image'] }
  check(!render(`![old](${otherGeneration}) ![other](${otherDocument})`, forgedScope).dom.querySelector('img'), 'scope rejects other generation and document even if supplied in allowlist')
  check(!render(`![unknown](${url})`, { ...scope, resourceUrls: [] }).dom.querySelector('img'), 'manifest missing fails closed')
  for (const invalid of [otherGeneration, otherDocument, url + '?x', 'https://example.invalid/image']) {
    check(!render(`![伪造](${reference}) <img src="${reference}">`, { ...forgedScope, resourceBindings: [{ reference, url: invalid }] }).dom.querySelector('img'), 'short binding cannot bypass document generation or exact proxy path: ' + invalid)
  }
  const anotherUrl = url.replace('33333333-3333-4333-8333-333333333333', '66666666-6666-4666-8666-666666666666')
  check(!render(`![歧义](${reference})`, { ...scope, resourceUrls: [url, anotherUrl], resourceBindings: [{ reference, url }, { reference, url: anotherUrl }, { reference, url }] }).dom.querySelector('img'), 'ambiguous short binding stays rejected after repeated entries')
  check(render('$\\notARealCommand{x}$').notices.some(value => value.includes('公式')), 'invalid formula explained')
  check(render('$' + 'x'.repeat(8193) + '$').notices.some(value => value.includes('公式')), 'oversize formula bounded and explained')
  check(render('<p>正文</p><img src=x>').dom.textContent?.includes('图片未显示'), 'blocked raw HTML image explained')
  const continuation = tableContextPreview('| A01 | 12.50 |', '# 运费\n| SKU | 运费 |\n|---|---|')
  check(continuation.restoredTableHeader && !!render(continuation.markdown).dom.querySelector('table'), 'continued table uses separate context header for rendering')
  check(!tableContextPreview('| A01 | 12.50 | 3 |', '| SKU | 运费 |\n|---|---|').restoredTableHeader, 'mismatched context cannot invent a table header')
  check(!tableContextPreview('| SKU | 运费 |\n|---|---|\n| A01 | 12.50 |', '| SKU | 运费 |\n|---|---|').restoredTableHeader, 'existing table header not duplicated')
  return { passed: passed.length, checks: passed }
}
