from uuid import UUID, uuid4
from app.modules.qa.executor import Execution, Executor
from support.indexing import world, confirmed, run, Embedding, Store


from support.chat_counting import ControlledChatCounter


class FakeModels(ControlledChatCounter):
    def __init__(self):
        self.generated = 0
        self.prompts = []
        self.output = '退货规则要求保留原包装。[1]'
        self.fail = False
    async def rewrite(self, query, history):
        return query
    async def embed(self, query):
        if self.fail: raise RuntimeError('SECRET must not leak')
        return [1.0] + [0.0] * 1023
    async def stream(self, messages, *, max_output_tokens=None):
        self.generated += 1
        self.prompts.append(messages)
        from support.memory_transport import simulate_memory_body_send
        await simulate_memory_body_send(messages)
        for text in (self.output[:8], self.output[8:]):
            yield text


def ready(world, tmp_path):
    doc, chunk, step = confirmed(world, tmp_path, '退货规则：收到商品七天内可申请退货，必须保留原包装。')
    store = Store(); run(world, step, Embedding(), store)
    s = world[4]
    s.chat_model_base_url = 'https://chat.test/v1'; s.chat_model_name = 'test-chat'; s.chat_model_api_key = 'SECRET'
    s.qa_executor_enabled = True
    def search(settings, query, vector, ids, limit):
        return [[{'id': row['id'], 'entity': row} for row in store.rows.values()], []]
    return doc, chunk, store, search


def create_question(world, question='退货需要什么？', sid=None, request_id=None, kb=None):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    payload = {'request_id': request_id or str(uuid4()), 'question': question, 'knowledge_base_ids': [kb or world[3]]}
    return sid, payload, client.post(f'/api/v1/sessions/{sid}/questions', json=payload)


async def execute(world, rid, models, search):
    models.settings = world[4]
    executor = Executor(world[0].app.state.session_factory, world[4])
    claim = await executor.claim()
    assert claim and claim[0] == UUID(rid)
    execution = Execution(executor.factory, world[4], *[claim[0], executor.owner, claim[1]], models=models, search=search)
    await execution.run()
