from support.documents import pdf_bytes, world, upload, Broker
from app.worker.delivery import CeleryPublisher
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.documents.models import Document, SourceFile, UploadBatch
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStep
from app.main import create_app
from app.modules.tasks.durable import Dispatcher, claim_step, finish_acceptance, heartbeat


def test_upload_is_durable_retry_is_idempotent_and_original_is_private(world):
    client, store, engine, kb, settings = world
    batch = str(uuid4())
    response = upload(world, batch=batch, import_overrides={"chunk_size": 900})
    assert response.status_code == 201, response.text
    doc = response.json()["documents"][0]
    task_id = doc["task"]["id"]
    assert doc["task"]["status"] == "queued"
    assert doc["page_count"] == 1 and doc["task"]["parsed_pages"] is None
    assert "object_key" not in response.text and "bucket" not in response.text
    retried = upload(world, batch=batch)
    # A different payload cannot reuse the same request UUID.
    assert retried.status_code == 409 and retried.json()["code"] == "upload_request_conflict"
    retried = upload(world, batch=batch, import_overrides={"chunk_size": 900})
    assert retried.status_code == 201 and retried.json() == response.json()
    assert store.put_count == 1
    with Session(engine) as session:
        assert len(session.scalars(select(Document)).all()) == 1
        assert len(session.scalars(select(TaskOutbox)).all()) == 1
    # A new API process reads the same persisted task; it does not need Redis or browser state.
    with TestClient(create_app(settings)) as restarted:
        from support.accounts import login_admin
        login_admin(restarted)
        assert restarted.get(f"/api/v1/tasks/{task_id}").json()["document_id"] == doc["id"]
    assert client.get(f"/api/v1/knowledge-bases/{kb}/documents").json()["total"] == 1


def test_duplicate_name_or_content_requires_explicit_new_import(world):
    client, store, engine, kb, _ = world
    assert upload(world).status_code == 201
    preflight = client.post(f"/api/v1/knowledge-bases/{kb}/uploads/check", json={"files": [{"filename": "规则.pdf", "size_bytes": 400}]})
    assert preflight.json()["duplicates"][0]["reasons"] == ["same_name"]
    response = upload(world, files=[("改名.pdf", pdf_bytes())])
    assert response.status_code == 409
    assert response.json()["details"]["duplicates"][0]["reasons"] == ["same_content"]
    assert store.put_count == 1
    accepted = upload(world, allow_duplicates=True)
    assert accepted.status_code == 201
    assert client.get(f"/api/v1/knowledge-bases/{kb}/documents").json()["total"] == 2
    assert len(store.objects) == 2


@pytest.mark.parametrize("name,content,code", [
    ("bad.pdf", b"%PDF-1.7 invalid content", "invalid_pdf"),
    ("bad.txt", b"", "invalid_file"),
    ("../bad.pdf", b"x", "invalid_pdf_filename"),
    ("large.pdf", b"x"*4097, "file_too_large"),
    ("empty.pdf", b"", "invalid_pdf"),
])
def test_invalid_files_never_create_tasks_or_objects(world, name, content, code):
    response = upload(world, files=[(name, content)])
    assert response.status_code in {422, 413}, response.text
    assert response.json()["code"] == code
    assert not world[1].objects
    assert world[0].get("/api/v1/tasks").json()["total"] == 0


def test_invalid_mode_count_batch_size_and_internal_duplicates(world):
    client, store, _, kb, _ = world
    assert upload(world, mineru_mode="bogus").json()["code"] == "invalid_upload_manifest"
    response = upload(world, files=[(f"{index}.pdf", pdf_bytes()) for index in range(4)])
    assert response.status_code == 400
    response = client.post(f"/api/v1/knowledge-bases/{kb}/uploads/check", json={"files": [
        {"filename": str(i)+".pdf", "size_bytes": 4000} for i in range(3)]})
    assert response.status_code == 413 and response.json()["code"] == "batch_too_large"
    response = upload(world, files=[("a.pdf", pdf_bytes()), ("b.pdf", pdf_bytes())])
    assert response.status_code == 409 and not store.objects


def test_storage_failure_compensates_objects_and_rolls_back_all_business_rows(world):
    client, store, engine, _, _ = world
    store.fail_at = 2
    response = upload(world, files=[("a.pdf", pdf_bytes()), ("b.pdf", pdf_bytes(73))])
    assert response.status_code == 503
    assert "secret" not in response.text and not store.objects
    with Session(engine) as session:
        for model in [Document, SourceFile, UploadBatch, ProcessingTask, TaskStep, TaskOutbox]:
            assert session.scalars(select(model)).all() == []


def test_original_head_ranges_etag_missing_and_connection_release(world):
    client, store, _, _, _ = world
    doc = upload(world).json()["documents"][0]
    path = f"/api/v1/files/{doc['source_file_id']}"
    data = pdf_bytes()
    head = client.head(path)
    assert head.status_code == 200 and head.content == b""
    assert int(head.headers["content-length"]) == len(data)
    etag = head.headers["etag"]
    for range_value, expected in [("bytes=0-9", data[:10]), ("bytes=-10", data[-10:]), ("bytes=10-", data[10:])]:
        result = client.get(path, headers={"Range": range_value})
        assert result.status_code == 206 and result.content == expected
        assert store.bodies[-1].closed and store.bodies[-1].released
    assert client.get(path).content == data
    assert client.get(path, headers={"If-None-Match": etag}).status_code == 304
    assert client.get(path, headers={"Range": "bytes=0-1", "If-Range": "stale"}).status_code == 200
    for value in ["bytes=999999-", "bytes=-0", "bytes=10-1", "bytes=0-1,5-6", "bad"]:
        assert client.get(path, headers={"Range": value}).status_code == 416
    assert client.get(f"/api/v1/files/{uuid4()}").status_code == 404
    assert client.get(f"/api/v1/files/{doc['id']}").status_code == 404


def test_outbox_retries_both_crash_windows_and_worker_deduplicates(world):
    client, _, engine, kb, settings = world
    doc = upload(world).json()["documents"][0]
    broker = Broker()
    publisher = Dispatcher(settings, CeleryPublisher(broker))
    # Crash before send: no tick at all; pending event remains queryable.
    with Session(engine) as session:
        event = session.scalar(select(TaskOutbox))
        assert event.published_at is None
        step_id = event.step_id
    # Crash after send but before confirmed publish: event remains unmarked and safely re-sends.
    broker.fail = True
    assert publisher.tick() == 0
    queued = client.get(f"/api/v1/tasks/{doc['task']['id']}").json()
    assert queued["dispatch_error_code"] == "broker_unavailable" and queued["status"] == "queued"
    with Session(engine) as session, session.begin():
        session.execute(update(TaskOutbox).values(available_at=datetime.now(UTC)-timedelta(seconds=1)))
    broker.fail = False
    assert publisher.tick() == 1 and len(broker.sent) == 2
    assert broker.sent[0][1]["task_id"] == broker.sent[1][1]["task_id"]
    epoch = claim_step(engine, step_id, "worker-a", 60)
    assert epoch is not None
    assert claim_step(engine, step_id, "worker-b", 60) is None
    assert finish_acceptance(engine, step_id, "worker-a", epoch)
    assert claim_step(engine, step_id, "worker-b", 60) is None
    assert not finish_acceptance(engine, step_id, "worker-a", epoch)
    task = client.get(f"/api/v1/tasks/{doc['task']['id']}").json()
    assert task["status"] == "awaiting_parser" and task["parsed_pages"] is None
    assert task["config_fingerprint"]
    publisher.close()


def test_expired_lease_fences_late_worker_and_keeps_upload_snapshot(world):
    client, _, engine, kb, settings = world
    doc = upload(world, import_overrides={"chunk_size": 800}).json()["documents"][0]
    with Session(engine) as session, session.begin():
        step_id = session.scalar(select(TaskStep.id))
        session.execute(update(TaskOutbox).values(published_at=datetime.now(UTC)-timedelta(seconds=120)))
        original_hash = session.scalar(select(UploadBatch.config_fingerprint))
    epoch_a = claim_step(engine, step_id, "a", 60)
    with Session(engine) as session, session.begin():
        session.execute(update(TaskStep).values(lease_until=datetime.now(UTC)-timedelta(seconds=1)))
        session.execute(update(KnowledgeBase).values(processing_defaults={"chunk_size": 1000}, config_version=2))
    publisher = Dispatcher(settings, CeleryPublisher(Broker()))
    assert publisher.recover() == 1
    assert not heartbeat(engine, step_id, "a", epoch_a, 60)
    assert not finish_acceptance(engine, step_id, "a", epoch_a)
    epoch_b = claim_step(engine, step_id, "b", 60)
    assert epoch_b > epoch_a
    assert finish_acceptance(engine, step_id, "b", epoch_b)
    with Session(engine) as session:
        task = session.scalar(select(ProcessingTask))
        assert task.config_snapshot["chunking"]["chunk_size"] == 800
        assert task.config_fingerprint == original_hash
    publisher.close()


def test_import_config_is_validated_against_inherited_kb_defaults(world):
    client, store, _, kb, _ = world
    defaults = client.get(f"/api/v1/knowledge-bases/{kb}/processing-defaults").json()
    assert client.patch(f"/api/v1/knowledge-bases/{kb}/processing-defaults", json={
        "expected_config_version": defaults["config_version"],
        "overrides": {"parent_child_enabled": False, "chunk_size": 1200, "chunk_overlap": 700},
    }).status_code == 200
    rejected = upload(world, import_overrides={"chunk_size": 600})
    assert rejected.status_code == 422 and rejected.json()["code"] == "invalid_chunk_config"
    assert not store.objects
    accepted = upload(world, import_overrides={"chunk_size": 600, "chunk_overlap": 0})
    assert accepted.status_code == 201


def test_batch_request_id_cannot_be_reused_across_knowledge_bases(world):
    client, store, _, _, _ = world
    batch = str(uuid4())
    assert upload(world, batch=batch).status_code == 201
    kb = client.post("/api/v1/knowledge-bases", json={"name": "另一知识库"}).json()["id"]
    response = client.post(f"/api/v1/knowledge-bases/{kb}/uploads",
        data={"manifest": __import__("json").dumps({"batch_id": batch, "mineru_mode": "vlm"})},
        files=[("files", ("规则.pdf", pdf_bytes(), "application/pdf"))])
    assert response.status_code == 409
    assert store.put_count == 1


def test_head_reports_missing_source_instead_of_a_false_success(world):
    client, store, _, _, _ = world
    doc = upload(world).json()["documents"][0]
    store.objects.clear()
    path = f"/api/v1/files/{doc['source_file_id']}"
    assert client.head(path).status_code == 503
    assert client.get(path).json()["code"] == "source_unavailable"


def test_body_limit_is_enforced_without_trusting_content_length(world):
    from app.api.middleware import UploadBodyLimit
    from starlette.formparsers import MultiPartException
    import asyncio
    messages = []
    async def inner(scope, receive, send):
        try:
            await receive()
            await receive()
        except MultiPartException:
            messages.append(scope["state"]["upload_limit_exceeded"])
    async def receive():
        return {"type": "http.request", "body": b"abcdef", "more_body": True}
    async def send(message):
        raise AssertionError("not sending a response in this boundary probe")
    asyncio.run(UploadBodyLimit(inner, 10)({"type": "http", "method": "POST", "path": "/api/v1/kb/uploads", "headers": []}, receive, send))
    assert messages == [True]


def test_recovery_is_not_starved_by_recent_pending_deliveries(world):
    from uuid import UUID
    _, _, engine, _, settings = world
    doc = upload(world).json()["documents"][0]
    now = datetime.now(UTC)
    expired_id = UUID(int=1000)
    with Session(engine) as session, session.begin():
        first = session.scalar(select(TaskStep))
        first.status = "completed"
        # These sort ahead of expired_id but are not eligible for recovery yet.
        for number in range(1, 102):
            step = TaskStep(id=UUID(int=number), task_id=first.task_id, kind=f"future_{number}")
            session.add(step)
        session.add(TaskStep(id=expired_id, task_id=first.task_id, kind="expired", status="running",
                            owner="dead-worker", lease_epoch=2, lease_until=now-timedelta(seconds=1)))
        session.flush()
        for number in range(1, 102):
            session.add(TaskOutbox(id=uuid4(), step_id=UUID(int=number), published_at=now))
        session.add(TaskOutbox(id=uuid4(), step_id=expired_id, published_at=now-timedelta(seconds=120)))
    publisher = Dispatcher(settings, CeleryPublisher(Broker()))
    assert publisher.recover(now) == 1
    with Session(engine) as session:
        expired = session.get(TaskStep, expired_id)
        assert expired.status == "pending" and expired.lease_epoch == 3
        assert session.get(ProcessingTask, __import__("uuid").UUID(doc["task"]["id"])).stage == "waiting_recovery_dispatch"
    publisher.close()
