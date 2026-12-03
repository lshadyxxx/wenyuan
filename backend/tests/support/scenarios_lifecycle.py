from uuid import UUID
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.documents.models import Document
from app.modules.tasks.models import TaskStep
from app.modules.chunks.models import DraftSet
from app.modules.ingestion.models import ProcessingGeneration
from support.documents import world
from support.lifecycle import kb_url, delete_kb


def delete_while_polling_remote_result_never_publishes_drafts(world, delete_library):
    from support.parsing import prepare, tick
    doc, step, provider, runner = prepare(world)
    tick(world, step, runner)  # Remote task submitted once; now outside any local transaction.
    original_poll = provider.poll
    def deleting_poll(*args):
        result = delete_kb(world) if delete_library else world[0].delete('/api/v1/documents/' + doc['id'])
        assert result.status_code == 204
        return original_poll(*args)
    provider.poll = deleting_poll
    provider.states = ['done']
    tick(world, step, runner)
    assert provider.creates == provider.uploads == provider.polls == 1
    assert provider.downloads == 0
    with Session(world[2]) as session:
        assert session.scalar(select(DraftSet.id)) is None
        assert session.get(TaskStep, step).status == 'cancelled'
        assert session.get(Document, UUID(doc['id'])).deleted_at is not None
    assert world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').status_code == 404


def delete_during_saved_rebuild_keeps_old_history_and_blocks_publication(world):
    from support.generations import completed, request_rebuild
    from support.parsing import tick
    doc, provider, runner = completed(world)
    old_draft = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['draft_set_id']
    url, generation = request_rebuild(world, doc)
    before = len(world[1].objects)
    original_put = world[1].put
    deleted = []
    def deleting_put(key, stream, size):
        original_put(key, stream, size)
        if not deleted:
            assert world[0].delete(url).status_code == 204
            deleted.append(True)
    world[1].put = deleting_put
    tick(world, UUID(generation['step_id']), runner)
    with Session(world[2]) as session:
        assert str(session.get(Document, UUID(doc['id'])).current_draft_set_id) == old_draft
        assert session.get(ProcessingGeneration, UUID(generation['id'])).status == 'cancelled'
        assert len(session.scalars(select(DraftSet)).all()) == 1
    assert len(world[1].objects) >= before
    assert world[0].get(url + '/generations').status_code == 404
    assert provider.creates == provider.uploads == provider.downloads == 1
