"""P1 snapshot and persisted execution-version contracts."""
from copy import deepcopy
import hashlib
import pytest
from app.modules.qa.planning_context import append_revision
from app.modules.qa.planning_contracts import RequestFacts
from app.modules.qa.planning import validate_plan
from app.modules.attachments.contracts import read_execution_context, question_digest
from qa_routing.planning_fixtures import facts, concept


def test_snapshot_revisions_append_without_mutating_previous_or_replacing_facts():
    request = RequestFacts.model_validate(facts('ACOS 是什么？'))
    plan = validate_plan(concept(), request)
    first = append_revision({}, request, plan)
    before = deepcopy(first)
    second = append_revision(first, request, plan)
    assert first == before
    assert [p['revision'] for p in second['revisions']] == [1, 2]
    other = request.model_copy(update={'original_question': '不同目标'})
    with pytest.raises(ValueError):
        append_revision(second, other, plan)


def test_legacy_reader_keeps_stored_representation_and_empty_scope():
    old = {'question': '旧问题', 'knowledge_base_ids': []}
    value = read_execution_context(old)
    assert value['mode'] == 'plain' and value['attachment_ids'] == []
    assert old == {'question': '旧问题', 'knowledge_base_ids': []}
    assert 'planning_context' not in value


@pytest.mark.parametrize('version', [True, 3.0, 4, 3])
def test_reader_rejects_invalid_or_incomplete_versions(version):
    with pytest.raises(ValueError):
        read_execution_context({'version': version, 'question': '你好'})


def test_absent_continuation_preserves_legacy_digest_bytes():
    expected = hashlib.sha256(b'{"knowledge_base_ids": [], "question": "hello"}').hexdigest()
    assert question_digest('hello', [], []) == expected
    assert question_digest('hello', [], [], continuation={'clarification_of': 'old'}) != expected


def test_request_facts_version_does_not_accept_boolean_one():
    value=facts()
    value['version']=True
    with pytest.raises(ValueError):
        RequestFacts.model_validate(value)


def test_retrieval_configuration_invalidates_frozen_evidence_path():
    from app.core.config import Settings
    from app.modules.qa.planning_context import path_config_hash
    settings = Settings(_env_file=None)
    before = path_config_hash(settings, 'evidence_qa')
    settings.retrieval_agent_enabled = True
    assert path_config_hash(settings, 'evidence_qa') != before
