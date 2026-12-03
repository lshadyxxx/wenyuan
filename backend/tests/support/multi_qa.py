from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.models import TaskStep
from app.modules.indexing.models import ChunkIndex
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from support.qa import world
from support.documents import upload
from support.parsing import Provider, archive, tick
from support.review import check, confirmation
from support.indexing import configured, run, Embedding, Store


def indexed(world, tmp_path, kb, text):
    local = (*world[:3], kb, world[4])
    configured(local, tmp_path)
    doc = upload(local).json()['documents'][0]
    with Session(world[2]) as db:
        step = db.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2], step, 'accept', 60)
    assert finish_acceptance(world[2], step, 'accept', epoch, queue_parser=True)
    with Session(world[2]) as db:
        step = db.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider(); provider.result = archive(text=text); provider.states = ['done']
    runner = ParserRunner(world[2], world[4], world[1], provider)
    tick(local, step, runner); tick(local, step, runner)
    chunk = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items'][0]
    assert world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(check(local, chunk), True)).status_code == 200
    with Session(world[2]) as db:
        step = db.scalar(select(ChunkIndex.step_id).where(ChunkIndex.chunk_id == UUID(chunk['id'])))
    store = Store(); run(local, step, Embedding(), store)
    return chunk, store


def ask(world, sid, ids, question='退货期限是什么？', request=None):
    return world[0].post('/api/v1/sessions/' + sid + '/questions', json={
        'request_id': request or str(uuid4()), 'question': question, 'knowledge_base_ids': ids})
