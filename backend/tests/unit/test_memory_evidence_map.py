"""No model doubles: pure evidence, size and permission invariants."""
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.modules.memory import evidence, policy
from app.modules.memory.contracts import ExtractedOperation
from app.modules.memory.scope import read_scope
from app.modules.memory.values import normalize_value


def test_redaction_offsets_preserve_original_codepoints_and_emoji():
    original = '🌱密码是abc123。我的名字是林舟。'
    units = evidence.make_units(original, Settings(_env_file=None))
    op = ExtractedOperation(server_unit_id='u001', value='林舟', quote='我的名字是林舟',
        field_evidence=[dict(path='/value/text', unit_id='u001', quote='我的名字是林舟')])
    proof = evidence.build_map(original, policy.sha(original), op, {'text': '林舟'}, [], units=units)
    span = proof['fields'][0]['spans'][0]
    assert original[span['start']:span['end']] == '我的名字是林舟'
    assert span['start'] == original.index('我的名字是林舟')
    assert 'abc123' not in str(proof)


@pytest.mark.parametrize('text,locator', [('我叫林舟。我叫林舟。', '我叫林舟'),
                                         ('密码是abc123。', '【已屏蔽敏感内容】')])
def test_ambiguous_or_masked_locator_never_certifies(text, locator):
    units = evidence.make_units(text, Settings(_env_file=None))
    op = ExtractedOperation(server_unit_id='u001', value='林舟', field_evidence=[dict(
        path='/value/text', unit_id='u001', quote=locator)])
    with pytest.raises(evidence.EvidenceError):
        evidence.build_map(text, policy.sha(text), op, {'text': '林舟'}, [], units=units)


def test_missing_condition_evidence_fails_whole_claim():
    original = '仅本机开发时我使用 PowerShell。'
    op = ExtractedOperation(server_unit_id='u001', field_evidence=[dict(
        path='/value/text', unit_id='u001', quote=original)])
    with pytest.raises(evidence.EvidenceError, match='semantic_incomplete'):
        evidence.build_map(original, policy.sha(original), op, {'text': 'PowerShell'},
            ['仅本机开发时'], units=evidence.make_units(original, Settings(_env_file=None)))


def test_text_normalization_and_condition_object_preserve_real_field_proof():
    text = '我叫林舟，仅本机开发时适用。'
    op = ExtractedOperation(server_unit_id='u001', value='林舟', field_evidence=[
        dict(path='/value', unit_id='u001', quote='我叫林舟'),
        dict(path='/conditions/0', unit_id='u001', quote='仅本机开发时适用')])
    proof = evidence.build_map(text, policy.sha(text), op, {'text':'林舟'},
        [{'text':'仅本机开发时适用'}], units=evidence.make_units(text, Settings(_env_file=None)))
    assert {f['path'] for f in proof['fields']} == {'/value/text', '/conditions/0'}


def test_set_sorting_remaps_proof_by_exact_value_not_old_position():
    text = '我使用 zsh 和 Bash。'
    op = ExtractedOperation(server_unit_id='u001', value={'values':['zsh','Bash']}, field_evidence=[
        dict(path='/value/values/0', unit_id='u001', quote='zsh'),
        dict(path='/value/values/1', unit_id='u001', quote='Bash')])
    proof = evidence.build_map(text, policy.sha(text), op, {'values':['Bash','zsh']}, [],
        units=evidence.make_units(text, Settings(_env_file=None)))
    for field in proof['fields']:
        span = field['spans'][0]
        assert text[span['start']:span['end']] == ['Bash','zsh'][int(field['path'].split('/')[-1])]


def test_fields_require_and_but_each_field_accepts_alternative_sources():
    text = '我叫林舟，仅本机适用。'
    source = NS(message_content_hash=policy.sha(text))
    message = NS(content=text)
    op = ExtractedOperation(server_unit_id='u001', value='林舟', field_evidence=[
        dict(path='/value', unit_id='u001', quote='我叫林舟'),
        dict(path='/conditions/0', unit_id='u001', quote='仅本机适用')])
    proof = evidence.build_map(text, policy.sha(text), op, {'text':'林舟'}, ['仅本机适用'],
        units=evidence.make_units(text, Settings(_env_file=None)))
    value_proof = {**proof, 'fields': proof['fields'][:1]}
    condition_proof = {**proof, 'fields': proof['fields'][1:]}
    revision = NS(value={'text':'林舟'},conditions=['仅本机适用'],valid_from=None,valid_to=None)
    assert evidence.complete_supports([(proof,message,source)],revision)
    assert evidence.complete_supports([(value_proof,message,source),(condition_proof,message,source)],revision)
    assert not evidence.complete_supports([(value_proof,message,source)],revision)
    assert not evidence.complete_supports([(condition_proof,message,source)],revision)


@pytest.mark.parametrize('raw,kind', [('x' * 601, 'text'),
    ({'method': 'x' * 601}, 'experience'), ({'values': ['x' * 201]}, 'set')])
def test_oversized_claim_is_rejected_without_silent_truncation(raw, kind):
    with pytest.raises(ValueError, match='oversized_claim'):
        normalize_value({'value_type': kind}, raw)


def test_large_single_paragraph_never_splits_condition_chain():
    text = '前提' + 'x' * 3100 + '只有全部条件成立才能采用。'
    units = evidence.make_units(text, Settings(_env_file=None))
    assert len(units) == 1 and units[0]['reason'] == 'oversized_unit'
    assert units[0]['end'] == len(text)


@pytest.mark.parametrize('text', ['我日常使用 PowerShell。\n仅在本机开发时适用。',
    '仅在本机开发时适用。\n我日常使用 PowerShell。',
    '我日常使用 PowerShell，\n并且仅在本机开发时适用。'])
def test_newline_does_not_separate_a_condition_from_its_claim(text):
    units=evidence.make_units(text,Settings(_env_file=None))
    assert len(units)==1
    assert evidence.public_units(units,text)[0]['text']==text


def test_fully_sensitive_unit_is_no_capture_without_any_model_attempt():
    units = evidence.make_units('密码是abc123。', Settings(_env_file=None))
    assert len(units) == 1 and units[0]['status'] == 'no_capture'
    assert units[0]['reason'] == 'sensitive_content'


def test_explicit_validity_needs_the_date_span_not_any_nonempty_quote():
    text = '从2026年11月12日起生效，我日常使用 PowerShell。'
    from datetime import UTC, datetime
    op = ExtractedOperation(server_unit_id='u001', value={'text':'PowerShell'},field_evidence=[
        dict(path='/value/text',unit_id='u001',quote='PowerShell'),
        dict(path='/valid_from',unit_id='u001',quote='我日常使用')])
    with pytest.raises(evidence.EvidenceError,match='semantic_incomplete'):
        evidence.build_map(text, policy.sha(text),op,op.value,[],
            valid_from=datetime(2026,11,12,tzinfo=UTC),units=evidence.make_units(text,Settings(_env_file=None)))


def test_value_field_cannot_cite_a_negated_predicate():
    text = '我不使用 Bash。'
    op = ExtractedOperation(server_unit_id='u001',value={'text':'使用 Bash'},field_evidence=[
        dict(path='/value/text',unit_id='u001',quote=text)])
    with pytest.raises(evidence.EvidenceError,match='semantic_incomplete'):
        evidence.build_map(text,policy.sha(text),op,op.value,[],units=evidence.make_units(text,Settings(_env_file=None)))


def test_legacy_mapping_recovers_original_quote_not_old_redacted_coordinates():
    from datetime import UTC, datetime
    text='密码是abc123。我的姓名是林舟。'
    support=NS(quote_redacted=False,span_text='我的姓名是林舟',span_start=0,span_end=8)
    source=NS(message_content_hash=policy.sha(text))
    message=NS(content=text,created_at=datetime.now(UTC))
    revision=NS(value={'text':'林舟'},conditions=[],valid_from=None,valid_to=None)
    proof=evidence.legacy_map(support,source,message,revision,attribute_key='profile.name')
    span=proof['fields'][0]['spans'][0]
    assert span['start']==text.index('我的姓名是林舟')
    support.span_text='我的姓名是'  # Truncated legacy quote is not sufficient.
    assert evidence.legacy_map(support,source,message,revision,attribute_key='profile.name') is None
    support.span_text='我的姓名是林舟'
    message.content+='我的姓名是林舟'
    source.message_content_hash=policy.sha(message.content)
    assert evidence.legacy_map(support,source,message,revision,attribute_key='profile.name') is None


def test_cross_topic_is_explicit_unique_and_turn_local():
    a, b = NS(id=uuid4(), name='项目甲', aliases=[], status='active'), NS(
        id=uuid4(), name='项目乙', aliases=[], status='active')
    assert read_scope('不要读取项目乙。', [a, b])['allowed_topic_ids'] == []
    assert read_scope('他说“查看项目乙”。', [a, b])['allowed_topic_ids'] == []
    assert read_scope('项目乙是个名字。', [a, b])['allowed_topic_ids'] == []
    result = read_scope('请比较项目甲和项目乙的历史决定。', [a, b])
    assert set(result['allowed_topic_ids']) == {str(a.id), str(b.id)}
    assert result['history_topic_ids'] == result['allowed_topic_ids']
    duplicate = NS(id=uuid4(), name='项目甲', aliases=[], status='active')
    result = read_scope('查看项目甲。', [a, duplicate])
    assert result['scope_status'] == 'unresolved' and result['allowed_topic_ids'] == []


@pytest.mark.parametrize('continuation', [
    '这条偏好只针对本机开发，服务器维护时不适用。',
    '上述约定仅用于本机开发，服务器维护时不适用。',
    '这里指的是本机开发，服务器维护时不适用。',
])
def test_referential_qualifier_cannot_be_split_from_its_claim(continuation):
    from app.core.config import Settings
    text = '请记住：我日常使用 PowerShell。\n' + continuation
    units = evidence.make_units(text, Settings(_env_file=None))
    assert len(units) == 1
    assert evidence.public_units(units, text)[0]['text'] == text


def test_partial_condition_cannot_certify_a_source_with_a_dropped_exception():
    text = '请记住：我日常使用 PowerShell。\n这条偏好只针对本机开发，服务器维护时不适用。'
    settings = Settings(_env_file=None)
    operation = ExtractedOperation(attribute='profile.skill', scope='global',
        value={'values': ['PowerShell']}, conditions=['本机开发'], server_unit_id='u001', quote=text,
        field_evidence=[dict(path='/value/values/0', unit_id='u001', quote='PowerShell'),
                        dict(path='/conditions/0', unit_id='u001', quote='这条偏好只针对本机开发，服务器维护时不适用')])
    with pytest.raises(evidence.EvidenceError, match='required_qualifier_dropped'):
        evidence.build_map(text, policy.sha(text), operation, operation.value, operation.conditions,
                           units=evidence.make_units(text, settings))


def test_existing_wide_condition_evidence_cannot_hide_a_dropped_exception():
    text = '我日常使用 PowerShell。这条偏好只针对本机开发，服务器维护时不适用。'
    def field(path, quote):
        start = text.index(quote)
        return dict(path=path, coverage='complete', spans=[dict(start=start, end=start+len(quote), sha256=policy.sha(quote))])
    proof = dict(version=1, basis=evidence.BASIS, redaction_version=evidence.REDACTION, message_sha256=policy.sha(text),
        fields=[field('/value/values/0', 'PowerShell'),
                field('/conditions/0', '这条偏好只针对本机开发，服务器维护时不适用')])
    revision = NS(value={'values': ['PowerShell']}, conditions=['本机开发'], valid_from=None, valid_to=None)
    assert not evidence.complete_supports([(proof, NS(content=text), NS(message_content_hash=policy.sha(text)))], revision)


def test_old_narrow_value_proof_does_not_hide_a_later_referential_condition():
    text = '我日常使用 PowerShell。\n这条偏好只针对本机开发，服务器维护时不适用。'
    start = text.index('PowerShell')
    proof = dict(version=1, basis=evidence.BASIS, redaction_version=evidence.REDACTION,
        message_sha256=policy.sha(text), fields=[dict(path='/value/values/0', coverage='complete',
            spans=[dict(start=start, end=start+10, sha256=policy.sha('PowerShell'))])])
    revision = NS(value={'values': ['PowerShell']}, conditions=[], valid_from=None, valid_to=None)
    assert not evidence.complete_supports([(proof, NS(content=text), NS(message_content_hash=policy.sha(text)))], revision)


@pytest.mark.parametrize('text', [
    '我的姓名是陈溪。我日常使用 Fish，仅在本机开发时适用。',
    '我日常使用 Fish，仅在本机开发时适用。我的姓名是陈溪。',
    '我的姓名是陈溪。我日常使用 Fish，仅在本地脚本开发时适用，线上排障时不适用。',
    '我日常使用 Fish，仅在本地脚本开发时适用，线上排障时不适用。我的姓名是陈溪。',
])
def test_unrelated_fact_does_not_inherit_another_claims_qualifier(text):
    operation = ExtractedOperation(attribute='profile.name', scope='global',
        value={'text': '陈溪'}, conditions=[], server_unit_id='u001', quote='我的姓名是陈溪',
        field_evidence=[dict(path='/value/text', unit_id='u001', quote='陈溪')])
    proof = evidence.build_map(text, policy.sha(text), operation, operation.value, [],
                              units=evidence.make_units(text, Settings(_env_file=None)))
    revision = NS(value=operation.value, conditions=[], valid_from=None, valid_to=None)
    assert evidence.complete_supports([(proof, NS(content=text), NS(message_content_hash=policy.sha(text)))], revision)


def test_same_claim_still_requires_positive_scope_and_negative_exception():
    text = '我的姓名是陈溪。我日常使用 Fish。该习惯只针对本机开发，线上排障时不适用。'
    with pytest.raises(evidence.EvidenceError, match='required_qualifier_dropped'):
        evidence._require_qualifiers(text, {'values': ['Fish']}, ['本机开发'])
    evidence._require_qualifiers(text, {'values': ['Fish']}, ['只针对本机开发', '线上排障时不适用'])


@pytest.mark.parametrize('text', [
    '仅在本机开发时适用。我日常使用 Fish。',
    '我日常使用 Fish。线上排障时不适用。',
])
def test_sentence_association_keeps_leading_scope_and_following_exception(text):
    with pytest.raises(evidence.EvidenceError, match='required_qualifier_dropped'):
        evidence._require_qualifiers(text, {'values': ['Fish']}, [])
