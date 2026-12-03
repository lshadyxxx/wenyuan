from uuid import UUID
from sqlalchemy.orm import Session
from app.modules.tasks.models import TaskStep
from support.parsing import world, tick
from support.generations import completed, request_rebuild


def failed_rebuild_keeps_old_edits_and_disabled_until_explicit_retry(world):
    from app.modules.chunks.models import Chunk, ChunkRevision
    from sqlalchemy import update
    doc,provider,runner=completed(world)
    url='/api/v1/documents/'+doc['id']
    old=world[0].get(url+'/chunks').json()
    row=old['items'][0]
    # Seed existing reviewed/editable state through the persistence fixture;
    # editing/confirmation HTTP is intentionally the next batch, not 04-B.
    with Session(world[2]) as session,session.begin():
        chunk=session.get(Chunk,UUID(row['id']))
        chunk.enabled=False;chunk.edit_version=2
        chunk.confirmed_revision_id=chunk.active_revision_id=chunk.draft_revision_id
        session.get(ChunkRevision,chunk.draft_revision_id).content='人工保留正文'
    before=world[0].get(url+'/chunks').json()
    url,generation=request_rebuild(world,doc)
    world[1].fail_at=world[1].put_count+1
    tick(world,UUID(generation['step_id']),runner)
    assert world[0].get(url+'/chunks').json()==before
    failed=world[0].get(url+'/generations').json()[0]
    assert failed['status']=='failed' and failed['draft_set_id'] is None
    # The document list must still expose the old draft after a failed rebuild,
    # so a browser reload cannot hide the only preview entry behind task state.
    listed=world[0].get('/api/v1/knowledge-bases/'+doc['knowledge_base_id']+'/documents').json()['items']
    assert next(item for item in listed if item['id']==doc['id'])['current_draft_set_id']==before['draft_set_id']
    _,retry=request_rebuild(world,doc)
    assert retry['id']==generation['id']
    tick(world,UUID(retry['step_id']),runner)
    current=world[0].get(url+'/chunks').json()
    assert current['draft_set_id']!=old['draft_set_id']
    assert all(not v['enabled'] and not v['searchable'] for v in current['items'])
    history=world[0].get(url+'/chunks?draft_set_id='+old['draft_set_id']).json()
    assert history['items']==before['items']
    assert provider.creates==provider.uploads==provider.downloads==1


def late_rebuild_worker_cannot_switch_and_recovery_uses_same_generation(world):
    from datetime import UTC,datetime,timedelta
    from sqlalchemy import update
    from app.modules.tasks.durable import Dispatcher,claim_step
    doc,provider,runner=completed(world)
    url,generation=request_rebuild(world,doc)
    before=world[0].get(url+'/chunks').json()
    step=UUID(generation['step_id'])
    original=world[1].put_artifact
    def expire(key,stream,size,media_type):
        original(key,stream,size,media_type)
        with Session(world[2]) as session,session.begin():
            session.execute(update(TaskStep).where(TaskStep.id==step).values(lease_until=datetime.now(UTC)-timedelta(seconds=2)))
    world[1].put_artifact=expire
    epoch=tick(world,step,runner)
    assert world[0].get(url+'/chunks').json()==before
    world[1].put_artifact=original
    dispatcher=Dispatcher(world[4],None)
    try:
        assert dispatcher.recover()>=1
    finally:dispatcher.close()
    tick(world,step,runner)
    after=world[0].get(url+'/chunks').json()
    assert after['draft_set_id']!=before['draft_set_id']
    runner.run(step,'parser',epoch)
    assert world[0].get(url+'/chunks').json()==after
    assert claim_step(world[2],step,'duplicate',60) is None
    assert len(world[0].get(url+'/generations').json())==2
    assert provider.downloads==1
