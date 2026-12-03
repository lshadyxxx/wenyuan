"""Run with PF2_MIGRATION_TEST_URL pointing at a local PostgreSQL admin DB.

Only newly created, uniquely named databases are migrated and always dropped.
"""
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def migration_database():
    url = os.environ.get("PF2_MIGRATION_TEST_URL")
    if not url:
        pytest.skip("PF2_MIGRATION_TEST_URL is required for isolated PostgreSQL migrations")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    name = "pf2_migration_" + uuid4().hex
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    test_url = make_url(url).set(database=name).render_as_string(hide_password=False)
    engine = create_engine(test_url)
    try:
        yield test_url, engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def alembic(url, *args, succeeds=True):
    env = {**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(BACKEND)}
    result = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == succeeds, result.stdout + result.stderr
    return result


def columns(engine, table):
    return {item["name"]: item for item in inspect(engine).get_columns(table)}


def test_empty_database_upgrade_downgrade_and_upgrade_again(migration_database):
    url, engine = migration_database
    alembic(url, "upgrade", "0010_multi_format_parsing")
    assert not columns(engine, "documents")["format"]["nullable"]
    assert columns(engine, "documents")["page_count"]["nullable"]
    assert columns(engine, "documents")["media_type"]["type"].length == 128
    assert columns(engine, "upload_batches")["mineru_mode"]["nullable"]
    alembic(url, "downgrade", "-1")
    assert "format" not in columns(engine, "documents")
    assert not columns(engine, "documents")["page_count"]["nullable"]
    assert columns(engine, "documents")["media_type"]["type"].length == 64
    assert "parser_overrides" not in columns(engine, "upload_batches")
    assert not columns(engine, "upload_batches")["mineru_mode"]["nullable"]
    alembic(url, "upgrade", "0010_multi_format_parsing")


def seed_legacy(engine):
    from sqlalchemy import MetaData, Table
    from datetime import UTC, datetime
    now = datetime.now(UTC)
    kb_id, batch_id, doc_id, workspace_id, task_id = [uuid4() for _ in range(5)]
    metadata = MetaData()
    kb = Table("knowledge_bases", metadata, autoload_with=engine)
    batch = Table("upload_batches", metadata, autoload_with=engine)
    doc = Table("documents", metadata, autoload_with=engine)
    task = Table("tasks", metadata, autoload_with=engine)
    snapshot = {"chunking": {"chunk_size": 700}, "mineru_mode": "vlm", "kb_config_version": 1}
    with engine.begin() as connection:
        connection.execute(kb.insert().values(id=kb_id, workspace_id=workspace_id, name="legacy"))
        connection.execute(batch.insert().values(id=batch_id, workspace_id=workspace_id, knowledge_base_id=kb_id, payload_hash="a"*64,
            mineru_mode="vlm", import_overrides={}, config_snapshot=snapshot, config_fingerprint="b"*64, kb_config_version=1, created_at=now))
        connection.execute(doc.insert().values(id=doc_id, workspace_id=workspace_id, knowledge_base_id=kb_id, batch_id=batch_id,
            filename="旧资料.pdf", media_type="application/pdf", size_bytes=100, sha256="c"*64, page_count=3, created_at=now))
        connection.execute(task.insert().values(id=task_id, document_id=doc_id, status="queued", stage="waiting_dispatch", received_files=1,
            config_snapshot=snapshot, config_fingerprint="b"*64, created_at=now, updated_at=now))
    return doc_id, batch_id, snapshot


def test_existing_pdf_rows_backfill_without_changing_historical_inputs(migration_database):
    url, engine = migration_database
    alembic(url, "upgrade", "0009_qa_messages")
    doc_id, batch_id, snapshot = seed_legacy(engine)
    alembic(url, "upgrade", "0010_multi_format_parsing")
    with engine.connect() as connection:
        row = connection.execute(text("SELECT format, page_count, media_type, config_snapshot, config_fingerprint FROM documents WHERE id=:id"), {"id": doc_id}).one()
        assert tuple(row) == ("pdf", 3, "application/pdf", snapshot, "b"*64)
        assert connection.scalar(text("SELECT parser_overrides FROM upload_batches WHERE id=:id"), {"id": batch_id}) == {}
        assert connection.scalar(text("SELECT config_fingerprint FROM tasks")) == "b"*64
    alembic(url, "downgrade", "-1")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT page_count FROM documents WHERE id=:id"), {"id": doc_id}) == 3
        assert connection.scalar(text("SELECT config_snapshot FROM upload_batches WHERE id=:id"), {"id": batch_id}) == snapshot
    alembic(url, "upgrade", "0010_multi_format_parsing")


def test_non_pdf_data_is_representable_but_unsafe_downgrade_is_atomic(migration_database):
    url, engine = migration_database
    alembic(url, "upgrade", "0009_qa_messages")
    doc_id, batch_id, _ = seed_legacy(engine)
    alembic(url, "upgrade", "0010_multi_format_parsing")
    media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    with engine.begin() as connection:
        connection.execute(text("UPDATE documents SET format='docx', page_count=NULL, media_type=:media WHERE id=:id"), {"id": doc_id, "media": media_type})
        connection.execute(text("UPDATE upload_batches SET mineru_mode=NULL WHERE id=:id"), {"id": batch_id})
    result = alembic(url, "downgrade", "-1", succeeds=False)
    assert "Cannot downgrade to PDF-only schema" in result.stderr
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0010_multi_format_parsing"
        assert tuple(connection.execute(text("SELECT format, page_count, media_type FROM documents")).one()) == ("docx", None, media_type)
    assert "parser_overrides" in columns(engine, "upload_batches")
