import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.processing.formats import combination
from app.modules.documents.models import Document, UploadBatch
from app.modules.documents.service import fingerprint
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.durable import claim_step
from app.modules.tasks.models import ProcessingTask, TaskStep
from support.documents import pdf_bytes, upload, world


def test_capabilities_v2_and_health_use_same_registry(world):
    client, _, _, _, settings = world
    cap = client.get("/api/v1/upload-capabilities").json()
    expected_extensions = {'.' + item for item in (
        'pdf docx xlsx pptx txt csv json md markdown html htm png jpg jpeg '
        'xml yaml yml log gif bmp tiff webp doc xls ppt docm xlsm pptm odt ods odp '
        'rtf epub mhtml xmind'
    ).split()}
    assert len(cap["formats"]) == 31
    assert len({item["format"] for item in cap["formats"]}) == 31
    extensions = [ext for item in cap["formats"] for ext in item["extensions"]]
    assert len(extensions) == len(set(extensions)) == 35
    assert set(extensions) == expected_extensions
    assert cap["max_files"] == settings.upload_max_files
    assert cap["max_batch_bytes"] == settings.upload_max_batch_bytes
    assert cap["max_file_bytes"] == settings.upload_max_file_bytes
    assert cap["max_pdf_pages"] == settings.mineru_max_pages
    assert "mineru_modes" not in cap
    enabled = [(f["format"], e["engine"]) for f in cap["formats"] for e in f["engines"] if e["available"]]
    assert {
        ("pdf", "mineru_cloud"),
        ("txt", "lightweight"), ("csv", "lightweight"), ("json", "lightweight"),
        ("markdown", "lightweight"), ("png", "mineru_cloud"), ("jpg", "mineru_cloud"),
        ("xml", "lightweight"), ("yaml", "lightweight"), ("log", "lightweight"),
    } <= set(enabled)
    for closed in ("docx", "pptx"):
        route = next(e for f in cap["formats"] if f["format"] == closed for e in f["engines"] if e["engine"] == "mineru_cloud")
        assert not route["available"] and "来源覆盖验收未通过" in route["reason"]
    for item in cap["formats"]:
        for engine in item["engines"]:
            state = combination(item["format"], engine["engine"], settings)
            assert engine["available"] == state.available
            assert engine["reason"] == state.reason
            assert state.declared
            if engine["available"]:
                assert state.verified
    mineru = next(e for e in cap["formats"][0]["engines"] if e["engine"] == "mineru_cloud")
    assert mineru["options"]["mineru_mode"] == {"values": ["vlm", "pipeline"], "default": "vlm"}
    status = client.get("/api/v1/health/ready").json()["components"]["parsing"]
    assert status["status"] == status["engines"]["mineru_cloud"]["status"] == "ready"
    assert status["engines"]["builtin"]["status"] == "ready"
    settings.mineru_api_key = ""
    cap = client.get("/api/v1/upload-capabilities").json()
    assert cap["parsing_available"]  # Local builtin and lightweight formats remain ready without MinerU.
    mineru = next(e for e in cap["formats"][0]["engines"] if e["engine"] == "mineru_cloud")
    assert not mineru["available"] and "mineru_api_key" in mineru["reason"]
    assert client.get("/api/v1/health/ready").json()["components"]["parsing"]["engines"]["mineru_cloud"]["status"] == "not_configured"


@pytest.mark.parametrize("overrides", [{"pdf": "builtin"}, {"pdf": "lightweight"}])
def test_unverified_or_undeclared_override_is_rejected_before_storage(world, overrides):
    result = upload(world, parser_overrides=overrides)
    assert result.status_code == 422 and result.json()["code"] == "parser_unavailable"
    assert result.json()["details"]["reason"]
    assert not world[1].objects and world[0].get("/api/v1/tasks").json()["total"] == 0


def test_unconfigured_parser_and_missing_conditional_mode_reject_upload(world):
    world[4].mineru_api_key = ""
    rejected = upload(world)
    assert rejected.status_code == 422 and rejected.json()["code"] == "parser_unavailable"
    world[4].mineru_api_key = "test-only"
    for manifest in [{"batch_id": str(uuid4())}, {"batch_id": str(uuid4()), "mineru_mode": None}]:
        rejected = world[0].post(f"/api/v1/knowledge-bases/{world[3]}/uploads",
            data={"manifest": json.dumps(manifest)}, files=[("files", ("test.pdf", pdf_bytes(), "application/pdf"))])
        assert rejected.status_code == 422 and rejected.json()["code"] == "mineru_mode_required"
    assert not world[1].objects


PROBE_SAMPLES = [
    (extension, next((Path(__file__).resolve().parents[3] / "test-data" / directory).glob("*." + directory)))
    for extension, directory in [("docx", "docx"), ("xlsx", "xlsx"), ("pptx", "pptx"),
        ("txt", "txt"), ("csv", "csv"), ("json", "json"), ("md", "md"), ("markdown", "md"),
        ("htm", "html"), ("html", "html"), ("png", "png"), ("jpg", "jpg"), ("jpeg", "jpg")]
]


@pytest.mark.parametrize("extension,sample", [("pptx", Path(__file__).resolve().parents[3] / "test-data/pptx/01-equipment-briefing.pptx")])
def test_non_pdf_probes_do_not_open_unverified_parser_combinations(world, extension, sample):
    client, store, engine, kb, settings = world
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 3 * 1024 * 1024
    name, content = "a." + extension, sample.read_bytes()
    # Preflight has metadata only; actual content is probed by the real upload.
    check = client.post(f"/api/v1/knowledge-bases/{kb}/uploads/check",
        json={"files": [{"filename": name, "size_bytes": len(content)}]})
    assert check.status_code == 200 and check.json()["duplicates"] == []
    actual = upload(world, files=[("valid.pdf", pdf_bytes()), (name, content)], parser_overrides={"pptx": "builtin"})
    assert actual.status_code == 422 and actual.json()["code"] == "parser_unavailable"
    assert "尚未验证" in actual.json()["message"]
    assert not store.objects and store.put_count == 0
    assert client.get("/api/v1/tasks").json()["total"] == 0
    with Session(engine) as session:
        assert session.scalar(select(Document.id)) is None
        assert session.scalar(select(UploadBatch.id)) is None


@pytest.mark.parametrize("extension,sample", PROBE_SAMPLES)
def test_non_pdf_structure_failure_aborts_batch_before_storage(world, extension, sample):
    client, store, engine, _, _ = world
    actual = upload(world, files=[("valid.pdf", pdf_bytes()), ("broken." + extension, bytes([0, 1, 2]))])
    assert actual.status_code == 422
    expected = "file_type_mismatch" if extension in {"docx", "xlsx", "pptx"} else "invalid_file"
    assert actual.json()["code"] == expected
    assert actual.json()["details"]["filename"] == "broken." + extension
    assert not store.objects and store.put_count == 0
    assert client.get("/api/v1/tasks").json()["total"] == 0
    with Session(engine) as session:
        assert session.scalar(select(Document.id)) is None
        assert session.scalar(select(UploadBatch.id)) is None


def test_effective_document_snapshot_is_persisted_fingerprinted_and_immutable(world):
    client, _, engine, _, settings = world
    batch_id = str(uuid4())
    result = upload(world, batch=batch_id, parser_overrides={"pdf": "mineru_cloud"}, mineru_mode="pipeline")
    assert result.status_code == 201, result.text
    doc_response = result.json()["documents"][0]
    assert doc_response["format"] == "pdf" and doc_response["media_type"] == "application/pdf"
    with Session(engine) as session:
        doc = session.get(Document, UUID(doc_response["id"]))
        batch = session.get(UploadBatch, UUID(batch_id))
        task = session.get(ProcessingTask, UUID(doc_response["task"]["id"]))
        assert batch.parser_overrides == {"pdf": "mineru_cloud"}
        assert doc.config_snapshot == batch.config_snapshot == task.config_snapshot
        assert doc.config_fingerprint == task.config_fingerprint == fingerprint(doc.config_snapshot)
        assert doc.config_snapshot["parser"] == {"format": "pdf", "engine": "mineru_cloud",
            "options": {"mineru_mode": "pipeline"}, "sources": {"engine": "upload_override", "mineru_mode": "upload_override"}}
        original = doc.config_snapshot
        step_id = session.scalar(select(TaskStep.id))
    settings.mineru_default_mode = "vlm"
    assert claim_step(engine, step_id, "test", 60)
    with Session(engine) as session:
        assert session.get(ProcessingTask, UUID(doc_response["task"]["id"])).config_snapshot == original
    replay = upload(world, batch=batch_id, parser_overrides={"pdf": "mineru_cloud"}, mineru_mode="pipeline")
    assert replay.status_code == 201 and len(replay.json()["documents"]) == 1
    assert upload(world, batch=batch_id, parser_overrides={}, mineru_mode="pipeline").status_code == 409


def test_knowledge_base_parser_default_is_used_and_recorded(world):
    with Session(world[2]) as session, session.begin():
        session.execute(update(KnowledgeBase).values(processing_defaults={"parser_overrides": {"pdf": "mineru_cloud"}, "chunk_size": 700}))
    result = upload(world)
    assert result.status_code == 201, result.text
    with Session(world[2]) as session:
        doc = session.scalar(select(Document))
        assert doc.config_snapshot["parser"]["sources"]["engine"] == "knowledge_base_default"
        assert doc.config_snapshot["chunking"]["chunk_size"] == 700


@pytest.mark.parametrize("overrides", [{"unknown": "builtin"}, {"pdf": "unknown"}, {"pdf": "vlm"}])
def test_invalid_manifest_override_keys_and_values_do_not_create_rows(world, overrides):
    result = upload(world, parser_overrides=overrides)
    assert result.status_code == 422 and result.json()["code"] == "invalid_upload_manifest"
    assert not world[1].objects and world[0].get("/api/v1/tasks").json()["total"] == 0


def test_idempotent_completed_upload_is_readable_after_configuration_disappears(world):
    batch_id = str(uuid4())
    first = upload(world, batch=batch_id, parser_overrides={"pdf": "mineru_cloud"})
    assert first.status_code == 201
    world[4].mineru_api_key = ""
    replay = upload(world, batch=batch_id, parser_overrides={"pdf": "mineru_cloud"})
    assert replay.status_code == 201 and replay.json() == first.json()
    assert world[1].put_count == 1


def test_invalid_override_returns_422_even_when_content_is_a_duplicate(world):
    assert upload(world).status_code == 201
    rejected = upload(world, parser_overrides={"pdf": "builtin"})
    assert rejected.status_code == 422 and rejected.json()["code"] == "parser_unavailable"
    assert world[1].put_count == 1


def test_readonly_parser_uses_document_snapshot_not_batch_or_current_defaults(world):
    client, _, engine, kb, settings = world
    doc = upload(world, parser_overrides={"pdf": "mineru_cloud"}, mineru_mode="pipeline").json()["documents"][0]
    assert doc["parser"] == {"engine": "mineru_cloud", "options": {"mineru_mode": "pipeline"},
        "sources": {"engine": "upload_override", "mineru_mode": "upload_override"}}
    assert doc["task"]["format"] == "pdf"
    parser = {"engine": "builtin", "options": {}, "sources": {"engine": "knowledge_base_default"}}
    with Session(engine) as session, session.begin():
        session.execute(update(Document).where(Document.id == UUID(doc["id"])).values(
            format="docx", page_count=None, config_snapshot={"parser": {"format": "docx", **parser}}))
    settings.mineru_default_mode = "vlm"
    listing = client.get(f"/api/v1/knowledge-bases/{kb}/documents").json()["items"][0]
    assert listing["format"] == "docx" and listing["page_count"] is None
    assert listing["parser"] == parser
    assert listing["task"]["format"] == "docx"
    assert client.get("/api/v1/tasks").json()["items"][0]["format"] == "docx"
    assert client.get(f"/api/v1/tasks/{doc['task']['id']}").json()["format"] == "docx"
    assert client.get(f"/api/v1/tasks/{doc['task']['id']}/timeline").json()["task"]["format"] == "docx"


@pytest.mark.parametrize("snapshot", [None, {}, {"chunking": {"chunk_size": 512}}])
def test_legacy_document_without_parser_returns_null_without_guessing(world, snapshot):
    client, _, engine, kb, _ = world
    doc = upload(world).json()["documents"][0]
    with Session(engine) as session, session.begin():
        session.execute(update(Document).where(Document.id == UUID(doc["id"])).values(config_snapshot=snapshot))
    listing = client.get(f"/api/v1/knowledge-bases/{kb}/documents")
    assert listing.status_code == 200
    item = listing.json()["items"][0]
    assert item["parser"] is None
    assert item["task"]["format"] == "pdf"


@pytest.mark.parametrize('extension', ['docx', 'xlsx', 'pptx'])
def test_encrypted_non_pdf_upload_never_creates_records(world, extension):
    content = (Path(__file__).resolve().parents[1] / 'fixtures/probes/encrypted-package.bin').read_bytes()
    response = upload(world, files=[('encrypted.' + extension, content)])
    assert response.status_code == 422 and response.json()['code'] == 'encrypted_file'
    assert not world[1].objects and world[1].put_count == 0
    with Session(world[2]) as session:
        assert session.scalar(select(Document.id)) is None
        assert session.scalar(select(UploadBatch.id)) is None
        assert session.scalar(select(ProcessingTask.id)) is None
