"""Genuine historical Alembic schemas with preserved records, never stamped metadata."""
import asyncio
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import os
import subprocess
import sys
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import MetaData, Table, create_engine, inspect, select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.identity import SHARED_WORKSPACE_ID
from app.main import create_app
from app.processing.chunking.config import resolve_config
from support.documents import FakeStore, pdf_bytes
from support.generations_postgres import isolated_settings
from support.parsing import archive
from support.paths import PROJECT_ROOT


@dataclass
class HistoricalBaseline:
    engine: object
    settings: Settings
    ids: dict
    store: FakeStore
    config: dict
    fingerprint: str

    def migrate(self, revision):
        env = os.environ.copy()
        env['DATABASE_URL'] = self.settings.database_url
        env['PYTHONPATH'] = os.pathsep.join([str(PROJECT_ROOT / 'backend'), str(PROJECT_ROOT / 'backend/tests')])
        result = subprocess.run(
            [sys.executable, '-m', 'alembic', '-c', 'backend/alembic.ini', 'upgrade', revision],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60,
        )
        diagnostic = result.stderr
        password = make_url(self.settings.database_url).password
        if password:
            diagnostic = diagnostic.replace(password, '[REDACTED]')
        assert result.returncode == 0, diagnostic
        expected = revision
        if revision == 'head':
            config = Config(str(PROJECT_ROOT / 'backend/alembic.ini'))
            config.set_main_option('path_separator', 'os')
            expected = ScriptDirectory.from_config(config).get_current_head()
        with self.engine.connect() as conn:
            assert conn.scalar(text('SELECT version_num FROM alembic_version')) == expected

    def snapshot(self):
        # Reflect the actual old schema, not today's ORM columns.
        with self.engine.connect() as conn:
            tables = inspect(conn).get_table_names()
            snapshot = {}
            for name in tables:
                if name == 'alembic_version':
                    continue
                table = Table(name, MetaData(), autoload_with=conn)
                snapshot[name] = [dict(row) for row in conn.execute(
                    select(table).order_by(*table.primary_key.columns)
                ).mappings()]
            return snapshot

    def upgrade_preserving_records(self):
        before = self.snapshot()
        self.migrate('head')
        after = self.snapshot()
        for name, rows in before.items():
            assert len(after[name]) == len(rows), name
            for old, current in zip(rows, after[name]):
                assert {column: current[column] for column in old} == old, (name, old['id'])
        with self.engine.connect() as conn:
            doc = conn.execute(text('SELECT * FROM documents WHERE id=:id'), {'id': self.ids['document']}).mappings().one()
            assert doc['format'] == 'pdf'
            assert doc['config_snapshot'] == self.config
            assert doc['config_fingerprint'] == self.fingerprint
            assert doc['current_draft_set_id'] == self.ids['draft']
            assert doc['current_parsing_attempt_id'] == self.ids['attempt']
            attempt = conn.execute(text('SELECT * FROM parsing_attempts WHERE id=:id'), {'id': self.ids['attempt']}).mappings().one()
            assert attempt['sequence'] == 1 and attempt['previous_attempt_id'] is None
            assert attempt['step_id'] == self.ids['step']

    @contextmanager
    def client(self):
        app = create_app(self.settings)
        with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
            from support.accounts import login_admin
            login_admin(client)
            app.state.object_store.close()
            app.state.object_store = self.store
            yield client


def seed_legacy_records(baseline, *, enabled, confirmed, active):
    """Insert a parent/child PDF result using only columns present at revision 0003."""
    ids = baseline.ids
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    source, raw = pdf_bytes(), archive()
    digest = hashlib.sha256(source).hexdigest()
    key = 'legacy/' + str(ids['source']) + '.pdf'
    raw_key = 'legacy/' + str(ids['artifact']) + '.zip'
    baseline.store.objects.update({key: source, raw_key: raw})
    with baseline.engine.begin() as conn:
        def insert(table_name, **values):
            table = Table(table_name, MetaData(), autoload_with=conn)
            conn.execute(table.insert().values(**values))

        insert('knowledge_bases', id=ids['kb'], workspace_id=SHARED_WORKSPACE_ID, name='迁移前知识库',
               description='历史记录必须完整保留', processing_defaults={}, config_version=1, created_at=now, updated_at=now)
        insert('upload_batches', id=ids['batch'], workspace_id=SHARED_WORKSPACE_ID, knowledge_base_id=ids['kb'],
               payload_hash='a' * 64, mineru_mode='vlm', import_overrides={}, config_snapshot=baseline.config,
               config_fingerprint=baseline.fingerprint, kb_config_version=1, created_at=now)
        insert('documents', id=ids['document'], workspace_id=SHARED_WORKSPACE_ID, knowledge_base_id=ids['kb'],
               batch_id=ids['batch'], filename='历史规则.pdf', media_type='application/pdf', size_bytes=len(source),
               sha256=digest, page_count=1, created_at=now)
        insert('source_files', id=ids['source'], document_id=ids['document'], bucket=baseline.settings.minio_bucket, object_key=key, created_at=now)
        insert('tasks', id=ids['task'], document_id=ids['document'], status='awaiting_review', stage='drafts_ready',
               received_files=1, parsed_pages=1, config_snapshot=baseline.config, config_fingerprint=baseline.fingerprint,
               created_at=now, updated_at=now, started_at=now)
        insert('task_steps', id=ids['step'], task_id=ids['task'], kind='parse_document', status='completed', lease_epoch=1)
        insert('task_outbox', id=ids['outbox'], step_id=ids['step'], dispatch_no=1, attempts=1, available_at=now, published_at=now)
        insert('parsing_attempts', id=ids['attempt'], task_id=ids['task'], document_id=ids['document'], parser='mineru_cloud',
               phase='completed', config_snapshot=baseline.config, config_fingerprint=baseline.fingerprint, retry_count=0,
               wait_windows=[], warnings=[], page_states=[{'page': 1, 'state': 'done'}], created_at=now, updated_at=now)
        insert('parsing_artifacts', id=ids['artifact'], attempt_id=ids['attempt'], name='__raw_result.zip', kind='raw_result',
               media_type='application/zip', bucket=baseline.settings.minio_bucket, object_key=raw_key,
               size_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        insert('draft_sets', id=ids['draft'], attempt_id=ids['attempt'], document_id=ids['document'], source_file_id=ids['source'],
               core_version='legacy-core-v0', diagnostics={'warnings': []}, warnings=[], created_at=now)
        body = '退货规则：商品签收后七天内可申请退货。'
        for kind in ('parent', 'child'):
            revision_id = ids[kind + '_revision']
            insert('chunks', id=ids[kind], draft_set_id=ids['draft'], document_id=ids['document'],
                   parent_id=ids['parent'] if kind == 'child' else None, kind=kind, seq=0, enabled=enabled, edit_version=1,
                   draft_revision_id=revision_id, confirmed_revision_id=revision_id if confirmed else None,
                   active_revision_id=revision_id if active else None)
            insert('chunk_revisions', id=revision_id, chunk_id=ids[kind], revision=1, content=body, context_header='历史规则',
                   source_start=0, source_end=len(body), source_locations=[{'start': 0, 'end': len(body), 'page': 1, 'mapping': 'exact'}],
                   warnings=[], created_at=now)


@contextmanager
def historical_baseline(revision, *, enabled=True, confirmed=False, active=False):
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 to test a disposable schema on the configured local PostgreSQL')
    base = Settings()
    schema = 'chat35_b0r_' + uuid4().hex
    admin = create_engine(base.database_url)
    engine = None
    try:
        with admin.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
        url = make_url(base.database_url).update_query_dict({'options': f'-csearch_path={schema}'})
        settings = isolated_settings(url.render_as_string(hide_password=False))
        engine = create_engine(url)
        config = {'chunking': resolve_config({}).model_dump(), 'mineru_mode': 'vlm'}
        fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        ids = {name: uuid4() for name in ('kb', 'batch', 'document', 'source', 'task', 'step', 'outbox', 'attempt',
                                          'artifact', 'draft', 'parent', 'child', 'parent_revision', 'child_revision')}
        baseline = HistoricalBaseline(engine, settings, ids, FakeStore(), config, fingerprint)
        baseline.migrate('0003_parsing_drafts')
        seed_legacy_records(baseline, enabled=enabled, confirmed=confirmed, active=active)
        if revision != '0003_parsing_drafts':
            baseline.migrate(revision)
        # A current-metadata schema masquerading as old would fail here.
        assert 'format' not in {column['name'] for column in inspect(engine).get_columns('documents')}
        yield baseline
    finally:
        if engine is not None:
            engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS {schema} CASCADE'))
        admin.dispose()


@pytest.fixture
def migration_baseline():
    with ExitStack() as stack:
        def create(revision, **options):
            return stack.enter_context(historical_baseline(revision, **options))
        yield create
