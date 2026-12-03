import copy
import json
from pathlib import Path
from datetime import UTC, datetime
from uuid import uuid4
from support.chat_counting import ControlledChatCounter


class UnusedModel:
    async def invoke(self, messages, *, max_output_tokens=None):
        raise AssertionError('an exact standalone greeting needs no model proposal')


def facts(question='你好', **changes):
    value = dict(version=1, run_id=uuid4(), session_id=uuid4(), principal_id=uuid4(),
        original_question=question, request_clock=datetime(2026, 10, 29, tzinfo=UTC),
        resource_mode='knowledge_base', source_catalog={
            'msg_1': dict(kind='current_message', text=question),
            'kb_1': dict(kind='selected_knowledge_base', resource_id=uuid4(), label='测试知识库'),
        }, history=[], continuation=None, capabilities={name: dict(status='available') for name in ('text_generation','kb_retrieval','attachment_read','full_document_read')}, config_fingerprints={})
    value.update(changes)
    return value


EXAMPLES = json.loads((Path(__file__).resolve().parents[3] / 'docs/specs/cross-border-qa-proposed-plan.examples.json').read_text(encoding='utf-8'))['examples']


class ProposalModel(ControlledChatCounter):
    def __init__(self, proposal):
        self.output = proposal if isinstance(proposal, str) else json.dumps(proposal, ensure_ascii=False)
        self.calls = []

    async def invoke(self, messages, *, max_output_tokens=None):
        self.calls.append(messages)
        return type('Response', (), {'content': self.output})()


def concept():
    return copy.deepcopy(EXAMPLES[0]['plan'])
