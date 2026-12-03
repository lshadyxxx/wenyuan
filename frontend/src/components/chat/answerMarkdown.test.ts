import { citationParts, modelAnswerOffset } from './citations.ts'
import {
  ANSWER_PLACEHOLDER_BASES, planAnswerMarkdown, splitAnswerNotice,
  type AnswerMarkdownPlan,
} from '../../utils/answerMarkdown.ts'

/** No added test dependency: runnable with Node --experimental-strip-types. */
function equal(actual: unknown, expected: unknown, label: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) throw new Error(label + ': ' + JSON.stringify({ actual, expected }))
}
const lines = (...values: string[]) => values.join('\n')
const notice = '附件《[1]示例.pdf》只取得或使用部分内容。'
const refs = [1, 2, 3, 4].map(ref_no => ({ ref_no }))
const noticeCoverage = { limitations: [notice] }

const mixed = lines(
  '### 退货条件',
  '',
  '1. 商品保持完好，附件齐全[1]。',
  '2. 保留购买凭证[2]，七天内提交申请[1]。',
  '3. 定制商品不适用[3]。',
  '',
  '| 情形 | 处理方式 |',
  '| --- | --- |',
  '| 七天无理由 | 可申请退货[1] |',
  '| 质量问题 | 需先检测[2] |',
  '',
  '```text',
  '示例代码中的 [1] 只是文本，不应生成引用按钮。',
  '```',
  '',
  '补充说明：未知编号[9]保持普通文本。',
)
const mixedPlan = planAnswerMarkdown(mixed, refs)
equal(mixedPlan.mode, 'block', 'mixed answer stays block')
const mixedParts = citationParts(mixed, refs, 0)
const existingOccurrences = mixedParts.flatMap((part, index) => part.ref ? [{ refNo: part.ref.ref_no, occurrence: index }] : [])
equal(
  mixedPlan.tokens.filter(token => token.legal).map(token => ({ refNo: token.refNo, occurrence: token.occurrence })),
  existingOccurrences,
  'legal occurrences reuse the existing citationParts index',
)
equal(mixedPlan.tokens.map(token => token.refNo), [1, 2, 1, 3, 1, 2, 9], 'code is excluded and the unknown token remains a text token')
equal(mixedPlan.tokens.at(-1)?.legal, false, 'unknown number is restored as text, not a button')
equal(mixedPlan.tokens.at(-1)?.occurrence, null, 'unknown number has no occurrence')
equal(mixedPlan.tokens.filter(token => token.legal).length, 6, 'six legal citations in the mixed sample')
equal(mixedPlan.source.includes('```text'), true, 'fenced markers stay available to the block renderer')
equal(mixedPlan.source.includes('示例代码中的 [1]'), true, 'code citation stays literal in the Markdown source')
equal(mixedPlan.tokens.some(token => token.refNo === 1 && token.occurrence === null), false, 'code citation is not a planned token')
equal(new Set(mixedPlan.tokens.map(token => token.token)).size, mixedPlan.tokens.length, 'tokens are unique')

const repeated = planAnswerMarkdown(mixed, refs)
equal(repeated.tokens.map(token => token.token), mixedPlan.tokens.map(token => token.token), 'same text produces stable tokens')
equal(repeated.tokens.map(token => token.occurrence), mixedPlan.tokens.map(token => token.occurrence), 'same text produces stable occurrences')

const noticeContent = lines('本轮资料限制：', notice, '', '### 标题', '', '正文[1]')
const noticePlan = planAnswerMarkdown(noticeContent, refs, noticeCoverage)
equal(noticePlan.mode, 'block', 'notice + legal body citation stays block')
equal(noticePlan.notice.includes('[1]'), true, 'notice text is preserved')
equal(noticePlan.tokens.map(token => token.refNo), [1], 'notice citation never becomes a token')
equal(noticePlan.tokens[0]?.occurrence, 1, 'body citation keeps its existing part index after the notice offset')
equal(splitAnswerNotice(noticeContent, noticeCoverage).noticeEnd, modelAnswerOffset(noticeContent, noticeCoverage), 'frozen notice boundary is used')

const syntheticNotice = lines('本轮资料限制：', notice, '', '正文[1]')
equal(splitAnswerNotice(syntheticNotice).noticeEnd > 0, true, 'the exact notice prefix is protected even without coverage')
equal(planAnswerMarkdown(syntheticNotice, refs).tokens.map(token => token.refNo), [1], 'synthetic notice is not scanned for buttons')

const conflict = [
  ['link text', '[见 [1]](https://example.com)', 'citation-in-link'],
  ['link destination', '[见](https://example.com/[1])', 'citation-in-link'],
  ['reference link', '[见][1]\n\n[1]: https://example.com', 'citation-in-link-definition'],
  ['link definition', '[1]: https://example.com\n\n正文', 'citation-in-link-definition'],
  ['raw html attribute', '<span title="[1]">正文</span>', 'citation-in-html'],
  ['autolink', '<https://example.com/[1]>', 'citation-in-html'],
  ['script block', '<script>const x = "[1]"</script>', 'citation-in-html'],
  ['unclosed script block', '<script>const x = "[1]"', 'citation-in-html'],
  ['comment', '<!-- [1] -->正文', 'citation-in-html'],
] as const
for (const [label, content, reason] of conflict) {
  const plan = planAnswerMarkdown(content, refs)
  equal(plan.mode, 'fallback', label + ' falls back entirely')
  equal(plan.reason, reason, label + ' reports the conflicting context')
}
const noticeConflict = planAnswerMarkdown(lines('本轮资料限制：', notice, '', '[1]: https://example.com', '', '正文[1]'), refs, noticeCoverage)
equal(noticeConflict.mode, 'fallback', 'notice plus numeric link definition falls back')
equal(noticeConflict.reason, 'citation-in-link-definition', 'notice plus numeric link definition reports the definition conflict')
equal(splitAnswerNotice(lines('本轮资料限制：', notice, '', '[1]: https://example.com'), noticeCoverage).notice.includes('[1]'), true, 'fallback still sees the protected notice')

const unknownInCode = planAnswerMarkdown('`代码[1]` 正文[9]', refs)
equal(unknownInCode.tokens.map(token => token.refNo), [9], 'inline code is excluded; unknown prose number remains literal')
equal(unknownInCode.tokens[0]?.legal, false, 'unknown prose number is not a button')

const heading = planAnswerMarkdown('## 标题[1]\n\n| A | B |\n| --- | --- |\n| [2] | 正文 |', refs)
equal(heading.mode, 'block', 'heading and table citations are legal block positions')
equal(heading.tokens.map(token => token.refNo), [1, 2], 'heading and table citations both become tokens')

const empty = planAnswerMarkdown('', refs)
equal(empty.mode, 'block', 'empty answer is not a parse conflict')
equal(empty.tokens, [], 'empty answer has no tokens')
const onlyCitation = planAnswerMarkdown('[1]', refs)
equal(onlyCitation.mode, 'block', 'citation-only answer stays block')
equal(onlyCitation.tokens.length, 1, 'citation-only answer keeps its token')

const firstBase = ANSWER_PLACEHOLDER_BASES[0]!
const firstCollision = firstBase[0] + '0' + firstBase[1]
const shifted = planAnswerMarkdown('占位符' + firstCollision + ' 正文[1]', refs)
equal(shifted.mode, 'block', 'a first-base collision selects another base')
equal(shifted.tokens[0]?.token.startsWith(firstBase[0]), false, 'colliding base is not reused')
const allCollisions = ANSWER_PLACEHOLDER_BASES.map(([open, close]) => open + '0' + close).join('')
const exhausted = planAnswerMarkdown('占位符' + allCollisions + ' 正文[1]', refs)
equal(exhausted.mode, 'fallback', 'exhausted placeholder bases fail closed')
equal(exhausted.reason, 'placeholder-collision', 'placeholder collision has a distinct reason')

const malformed = planAnswerMarkdown('### 标题\n\n```text\n未闭合[1]\n\n正文[2]', refs)
equal(malformed.mode, 'block', 'unclosed fence remains a block plan')
equal(malformed.tokens.map(token => token.refNo), [], 'citations after an unclosed fence are not fabricated')

const plans: AnswerMarkdownPlan[] = [mixedPlan, noticePlan, heading, onlyCitation]
equal(plans.every(plan => plan.mode === 'block' && plan.source.length > 0), true, 'all planned samples have source')

// The block renderer must reuse citationParts() indices verbatim, including
// the notice prefix that precedes a first-character body citation.
function expectedOccurrences(text: string, references: { ref_no: number }[], coverage?: Record<string, unknown>) {
  const offset = modelAnswerOffset(text, coverage)
  return citationParts(text, references, offset)
    .flatMap((part, index) => part.ref ? [{ refNo: part.ref.ref_no, occurrence: index }] : [])
}
function legalOccurrences(plan: AnswerMarkdownPlan) {
  return plan.tokens.filter(token => token.legal).map(token => ({ refNo: token.refNo, occurrence: token.occurrence }))
}
const noticeRefs = [{ ref_no: 1 }, { ref_no: 2 }]
const noticeCoverageFirst = { limitations: ['说明'] }
const noticeFirst = lines('本轮资料限制：', '说明', '', '[1] 开头引用')
const noticeFirstPlan = planAnswerMarkdown(noticeFirst, noticeRefs, noticeCoverageFirst)
equal(legalOccurrences(noticeFirstPlan), expectedOccurrences(noticeFirst, noticeRefs, noticeCoverageFirst), 'notice + first-character citation reuses citationParts indices')
equal(legalOccurrences(noticeFirstPlan), [{ refNo: 1, occurrence: 1 }], 'notice contributes the leading text part index')
const noticeConsecutive = lines('本轮资料限制：', '说明', '', '[1]，[2]')
const noticeConsecutivePlan = planAnswerMarkdown(noticeConsecutive, noticeRefs, noticeCoverageFirst)
equal(legalOccurrences(noticeConsecutivePlan), expectedOccurrences(noticeConsecutive, noticeRefs, noticeCoverageFirst), 'notice + consecutive prose citations reuse citationParts indices')
const noticeAfterText = lines('本轮资料限制：', '说明', '', '普通正文[1]')
const noticeAfterTextPlan = planAnswerMarkdown(noticeAfterText, noticeRefs, noticeCoverageFirst)
equal(legalOccurrences(noticeAfterTextPlan), expectedOccurrences(noticeAfterText, noticeRefs, noticeCoverageFirst), 'notice + ordinary prose citation reuses citationParts indices')
const noticeWithUnknown = lines('本轮资料限制：', '说明', '', '[9]，[1]')
const noticeWithUnknownPlan = planAnswerMarkdown(noticeWithUnknown, noticeRefs, noticeCoverageFirst)
equal(legalOccurrences(noticeWithUnknownPlan), expectedOccurrences(noticeWithUnknown, noticeRefs, noticeCoverageFirst), 'notice + unknown + known citation reuses citationParts indices')
equal(legalOccurrences(noticeWithUnknownPlan), [{ refNo: 1, occurrence: 1 }], 'unknown text stays inside the leading text part')
const adjacent = planAnswerMarkdown(lines('本轮资料限制：', '说明', '', '[1][2]'), noticeRefs, noticeCoverageFirst)
equal(adjacent.mode, 'fallback', 'adjacent numeric reference-link syntax keeps the conservative fallback')

const hugeUnknown = '[999999999999999999999]'
const longUnknown = '[123456789012345678901234567890]'
const hugePlan = planAnswerMarkdown('正文[1] 未知' + hugeUnknown + ' 末尾[2]', noticeRefs)
equal(hugePlan.mode, 'block', 'huge unknown number stays renderable')
equal(hugePlan.tokens[1]?.legal, false, 'huge unknown number is not a legal citation')
equal((hugePlan.tokens[1] as { raw?: string } | undefined)?.raw, hugeUnknown, 'huge unknown number keeps its exact source text')
const longPlan = planAnswerMarkdown('未知' + longUnknown + ' 正文[1]', noticeRefs)
equal(longPlan.mode, 'block', 'long unknown number stays renderable')
equal((longPlan.tokens[0] as { raw?: string } | undefined)?.raw, longUnknown, 'long unknown number keeps its exact source text')
equal(legalOccurrences(longPlan), expectedOccurrences('未知' + longUnknown + ' 正文[1]', noticeRefs), 'long unknown number does not disturb legal occurrence indices')
console.log('answer markdown preflight: mixed blocks, stable occurrences, notice, conflicts, unknown, collisions, oversized unknown numbers and malformed markdown passed')
