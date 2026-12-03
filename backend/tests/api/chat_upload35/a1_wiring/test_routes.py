"""Coordinator public routing checks; SQLite and stored bytes, no providers."""
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.router import router
from app.modules.attachments.models import Attachment
from app.modules.conversations.models import Message
from app.modules.tasks.models import TaskStep, TaskOutbox
from unit.chat_attachments.attachment_support import world, upload


def registered_routes(value):
    for route in value.routes:
        nested = getattr(route, 'original_router', None)
        if nested is not None:
            yield from registered_routes(nested)
        else:
            yield route


def test_public_routes_have_one_real_attachment_handler_and_context_gate():
    routes = list(registered_routes(router))
    matches = [r for r in routes if getattr(r, 'path', '') == '/api/v1/sessions/{sid}/attachments' and 'POST' in r.methods]
    assert len(matches) == 1
    assert matches[0].endpoint.__module__ == 'app.api.v1.attachments.router'
    contexts = [r for r in routes if getattr(r, 'path', '') == '/api/v1/runs/{rid}/context']
    assert len(contexts) == 1
    assert contexts[0].endpoint.__module__ == 'app.api.v1.qa.router'
    assert any(r.path == '/api/v1/sessions/{sid}' and 'DELETE' in r.methods for r in routes)


def test_delete_http_fences_attachment_and_preserves_frozen_text(world):
    result, _ = upload(world)
    item = result.json()['items'][0]['attachment']
    client, store, engine, sid, *_ = world
    with Session(engine) as db, db.begin():
        mid = uuid4()
        db.add(Message(id=mid, session_id=sid, request_id=uuid4(), role='user', content='retained', attachments=[{'text':'frozen'}]))
    response = client.delete(f'/api/v1/sessions/{sid}')
    assert response.status_code == 204 and response.content == b''
    assert client.get(f'/api/v1/sessions/{sid}').status_code == 404
    assert client.get(f'/api/v1/sessions/{sid}/attachments/{item["id"]}').status_code == 404
    with Session(engine) as db:
        assert db.get(Attachment, UUID(item['id'])).parse_status == 'deleted'
        assert db.scalar(select(TaskStep)).status == 'cancelled'
        assert db.scalar(select(TaskOutbox)).cancelled_at is not None
        assert db.get(Message, mid).attachments == [{'text':'frozen'}]


def test_original_html_is_inert(world):
    raw = b'<html><body><script>alert(1)</script><p>test</p></body></html>'
    result, _ = upload(world, [('source.html', raw)])
    item = result.json()['items'][0]['attachment']
    assert item, result.text
    client, _, _, sid, *_ = world
    response = client.get(f'/api/v1/sessions/{sid}/attachments/{item["id"]}/original?version={item["source_hash"]}')
    assert response.status_code == 200 and response.content == raw
    assert response.headers['content-type'].startswith('text/plain')
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert 'sandbox' in response.headers['content-security-policy']
