import hashlib
import json
from uuid import uuid4
from unittest.mock import Mock

import pytest
from app.core.config import Settings
from app.modules.attachments.contracts import AttachmentCandidate
from app.modules.qa import retrieval, attachment_context, turn_context, service


def candidate(text='line one', **kwargs):
    return AttachmentCandidate(attachment_id=uuid4(), session_id=uuid4(), filename='source.txt', format='txt',
        attempt_id=uuid4(), generation_id=uuid4(), source_hash='a'*64, text=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(), coverage={'complete':True},
        source_locations=[{'start':0, 'end':len(text), 'locator':{'kind':'line','line_start':1,'line_end':2}}], **kwargs)


def test_canonical_logical_messages_hash():
    messages = [{'role':'user', 'content':'中文\nquote "test"'}]
    expected = hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode('utf-8')).hexdigest()
    assert turn_context.messages_hash(messages) == expected
    assert turn_context.logical_messages(turn_context.model_messages(messages)) == messages


def test_attachment_configuration_hash_ignores_all_retrieval_dependencies():
    settings = Settings(_env_file=None)
    old = service.config_hash(settings, 'attachment')
    settings.embedding_model_name='changed'
    settings.embedding_model_max_tokens=42
    settings.index_request_timeout_seconds=99
    settings.rerank_model_name='changed'
    settings.milvus_uri='http://never.test'
    assert service.config_hash(settings, 'attachment') == old


def test_exact_spans_preserve_normalized_full_text_offsets():
    item = candidate('irrelevant '*160 + 'CAPITAL requirement tail')
    spans = attachment_context.candidate_spans(item, 'CAPITAL requirement')
    for span in spans:
        assert span['actual_text'] == item.text[span['span_start']:span['span_end']]
        assert span['text_offset_basis']=='normalized_full_text'
        assert span['source_locations'][0]['start']==0
        assert span['source_locations'][0]['end']==len(item.text)
    assert not spans[0]['coverage']['text_complete']
    assert len(attachment_context.candidate_spans(item, 'summarize entire file'))==1


@pytest.mark.parametrize('ordered_kinds', [('attachment', 'knowledge_base'), ('knowledge_base', 'attachment')])
def test_joint_budget_preserves_upstream_ranking(ordered_kinds):
    refs=[]
    for kind in ordered_kinds:
        text=('capital requirement '*8) if kind==ordered_kinds[0] else 'irrelevant unrelated '*8
        refs.append(dict(source_kind=kind, actual_text=text, filename='x.txt', knowledge_base_name='K', document_name='D', revision_id=kind,ref_no=1))
    settings=Settings(_env_file=None,qa_evidence_max_tokens=250)
    selected,_,skipped=retrieval.joint_budget(refs, [], 'capital requirement', settings, mode='combined')
    assert len(selected)==1 and len(skipped)==1
    assert selected[0]['source_kind']==ordered_kinds[0]


def test_joint_budget_counts_serialization_escapes_before_answer_admission():
    import asyncio
    from app.integrations.models.chat_budget import inspect_budget
    from app.modules.qa.turn_context import logical_messages
    settings = Settings(_env_file=None, qa_model_context_tokens=8192, qa_evidence_max_tokens=5000,
        qa_output_max_tokens=512, qa_chat_budget_admission='bounded')
    refs = [dict(source_kind='knowledge_base', actual_text='\\' * 4500,
        knowledge_base_name='K', document_name='D', revision_id='one', ref_no=1)]
    selected, history, skipped = retrieval.joint_budget(refs, [], '规则', settings, mode='knowledge_base')
    messages = logical_messages(retrieval.prompt('规则', history, selected))
    report = asyncio.run(inspect_budget(object(), settings, messages, purpose='answer'))
    assert report['status'] == 'ready', 'Selection and final admission must count the same serialized input'
    assert not selected and skipped[0]['reason'] == 'context_budget'


def test_prompt_injects_an_application_clock_only_when_provided():
    from datetime import UTC, datetime
    stamp = datetime(2026, 11, 1, 3, 30, tzinfo=UTC)
    messages = retrieval.prompt('今天是几号？', [], [], mode='plain', clock=stamp)
    assert '2026-11-01 11:30:00' in messages[0].content
    assert '当前时间（应用提供，UTC+8）' in messages[0].content
    legacy = retrieval.prompt('问题', [], [], mode='plain')
    assert '当前时间' not in legacy[0].content


def test_comparison_without_two_sides_and_fulltext_are_detected():
    assert attachment_context.task_kind('对比文件与知识库')=='comparison'
    assert attachment_context.task_kind('总结整份文件')=='full_text'
