"""Q1 mode seams use no real model, embedding or vector service."""
import asyncio
import hashlib
import json
from unittest.mock import Mock, AsyncMock
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.modules.attachments.contracts import chat_mode, question_digest, read_execution_context
from app.modules.qa import retrieval, service


def settings():
    return Settings(_env_file=None, chat_model_base_url='https://chat.test/v1',
                    chat_model_name='test', chat_model_api_key='test-only', qa_executor_enabled=True,
                    embedding_model_base_url='', embedding_model_name='', embedding_model_api_key='',
                    milvus_uri='', rerank_model_base_url='', rerank_model_name='', rerank_model_api_key='')


def test_plain_requires_only_answer_configuration():
    config = settings()
    service.check_configuration(config, 'plain')
    with pytest.raises(ApiError) as error:
        service.check_configuration(config, 'knowledge_base')
    assert set(error.value.details['missing']) == {
        'embedding_model_base_url', 'embedding_model_name', 'embedding_model_api_key', 'milvus_uri'}
    config.chat_model_api_key = ''
    with pytest.raises(ApiError) as error:
        service.check_configuration(config, 'plain')
    assert error.value.details['missing'] == ['chat_model_api_key']


def test_plain_fingerprint_ignores_unrelated_retrieval_configuration():
    config = settings()
    plain, kb = service.config_hash(config, 'plain'), service.config_hash(config)
    config.embedding_model_name = 'changed'
    config.milvus_uri = 'http://unrelated.test'
    config.rerank_model_name = 'changed'
    assert service.config_hash(config, 'plain') == plain
    assert service.config_hash(config) != kb
    config.chat_model_name = 'different-answer'
    assert service.config_hash(config, 'plain') != plain


def test_empty_scope_never_queries_kb_or_initializes_milvus(monkeypatch):
    db = Mock()
    db.scalars = AsyncMock(side_effect=AssertionError('KB query forbidden'))
    store = Mock(side_effect=AssertionError('Milvus forbidden'))
    monkeypatch.setattr(retrieval, 'VectorStore', store)
    asyncio.run(service.validate_scope(db, []))
    assert retrieval.search(settings(), 'hello', [], [], 0) == [[], []]
    db.scalars.assert_not_called()
    store.assert_not_called()


@pytest.mark.parametrize('kb,attachments,mode', [
    ([], [], 'plain'), ([uuid4()], [], 'knowledge_base'),
    ([], [uuid4()], 'attachment'), ([uuid4()], [uuid4()], 'combined')])
def test_modes_and_canonical_digest(kb, attachments, mode):
    assert chat_mode(kb, attachments) == mode
    assert question_digest('问题', kb, attachments) == question_digest('问题', kb + kb, attachments + attachments)
    assert question_digest('问题', kb, attachments) != question_digest('问题', kb, [uuid4()])
    if not attachments:
        old = dict(question='问题', knowledge_base_ids=sorted(map(str, kb)))
        assert question_digest('问题', kb) == hashlib.sha256(
            json.dumps(old, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def test_prompt_retains_history_without_new_evidence_or_grounding_requirement():
    history = [('我的名字是小王', '旧知识库答案。[7]')]
    messages = retrieval.prompt('我是谁？', history, [], mode='plain')
    assert messages[-1].content == '我是谁？'
    assert messages[1].content == history[0][0] and messages[2].content == history[0][1]
    assert '未检索任何知识库' in messages[0].content
    assert '不沿用历史引用编号' in messages[0].content
    assert '只依据本轮证据' not in messages[0].content
    assert '历史引用编号不属于本轮证据' in retrieval.prompt('问题', history, [])[0].content
    original = dict(version=1, mode='knowledge_base', question='旧问题', knowledge_base_ids=[str(uuid4())])
    assert read_execution_context(original)['attachment_ids'] == []
    assert 'attachment_ids' not in original
