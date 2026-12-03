import assert from 'node:assert/strict'
import {
  classifyHead, fileStatusMessage, missingSourceIdentity, retryableFileStatus, sourceUrlFor,
} from './citationSource.ts'
import type { CitationEvidence } from '../api/qa.ts'

const frozen = {
  version: 2, ref_no: 1, filename: '证据.pdf', source_format: 'pdf', source_hash: 'sha-frozen',
  attempt_id: 'attempt-7', generation_id: 'generation-3', actual_text: '冻结正文', content_hash: 'content',
  source_locations: [], location_status: 'located', precise_location: true, coverage: {},
  document_name: '证据.pdf', knowledge_base_name: '知识库', source_object_id: 'object 1',
  revision_id: 'revision-1',
} as unknown as CitationEvidence

assert.equal(
  sourceUrlFor({ ...frozen, source_kind: 'knowledge_base' } as CitationEvidence),
  '/api/v1/files/object%201?version=sha-frozen&attempt_id=attempt-7&generation_id=generation-3',
  'frozen knowledge source keeps hash, attempt and generation',
)
assert.equal(
  sourceUrlFor({ ...frozen, source_kind: 'attachment', attachment_id: 'attachment 2', session_id: 'session-9' } as CitationEvidence),
  '/api/v1/sessions/session-9/attachments/attachment%202/original?version=sha-frozen&attempt_id=attempt-7&generation_id=generation-3',
  'attachment source keeps frozen identity and encoded ids',
)
assert.equal(
  sourceUrlFor({ ...frozen, version: undefined, source_kind: undefined, source_version: 'legacy-version' } as unknown as CitationEvidence),
  '/api/v1/files/object%201?version=legacy-version',
  'legacy knowledge source uses its recorded source version',
)

assert.equal(missingSourceIdentity(frozen), false)
assert.equal(missingSourceIdentity({ ...frozen, attempt_id: null } as unknown as CitationEvidence), true, 'missing attempt identity')
assert.equal(missingSourceIdentity({ ...frozen, generation_id: null } as unknown as CitationEvidence), true, 'missing generation identity')
assert.equal(missingSourceIdentity({ ...frozen, source_hash: '' } as unknown as CitationEvidence), true, 'missing frozen hash')
assert.equal(missingSourceIdentity({ ...frozen, version: undefined, source_hash: undefined } as unknown as CitationEvidence), false, 'legacy evidence has no v2 identity to miss')

const classifications: Array<[number, string]> = [
  [200, 'ready'], [204, 'ready'], [299, 'ready'],
  [410, 'expired'], [404, 'inaccessible'], [401, 'inaccessible'], [403, 'inaccessible'],
  [409, 'version_mismatch'], [500, 'http_error'], [418, 'http_error'],
]
for (const [status, expected] of classifications) assert.equal(classifyHead(status), expected, 'HEAD ' + status)

for (const status of ['expired', 'inaccessible', 'version_mismatch', 'network_error', 'http_error'] as const) {
  assert.equal(retryableFileStatus(status), true, status + ' can be rechecked')
}
for (const status of ['idle', 'checking', 'ready', 'identity_missing'] as const) {
  assert.equal(retryableFileStatus(status), false, status + ' cannot be retried')
}

assert.match(fileStatusMessage({ status: 'inaccessible', httpStatus: 404 }), /404/, '404 does not claim deletion')
assert.match(fileStatusMessage({ status: 'inaccessible', httpStatus: 403 }), /无权访问/, '403 keeps the permission boundary')
assert.match(fileStatusMessage({ status: 'http_error', httpStatus: 503 }), /503/, 'http errors expose the status')
assert.match(fileStatusMessage({ status: 'identity_missing' }), /不能借用当前内容/, 'identity failure never substitutes the current version')
assert.match(fileStatusMessage({ status: 'expired' }), /重新上传不会修复旧引用身份/, 'expiry is not repaired by re-upload')
assert.match(fileStatusMessage({ status: 'version_mismatch' }), /不能移除冻结参数/, 'version mismatch never drops frozen params')
assert.match(fileStatusMessage({ status: 'network_error' }), /不能据此判断文件不存在/, 'network errors are not reported as missing files')
assert.match(fileStatusMessage({ status: 'ready' }), /以实际读取结果为准/, 'HEAD success does not promise a successful preview')

console.log('citation source: frozen URLs, identity, HEAD classification and two-axis messages passed')
