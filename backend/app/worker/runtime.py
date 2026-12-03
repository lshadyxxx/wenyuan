"""Assemble per-delivery resources without coupling business code to Celery."""
from contextlib import contextmanager
from sqlalchemy import create_engine

from app.core.indexing import IndexFailure
from app.integrations.minio import MinioObjectStore
from app.integrations.milvus import VectorStore
from app.integrations.models.embedding import EmbeddingClient
from app.modules.ingestion.service import ParserRunner
from app.modules.indexing.runner import IndexRunner
from app.modules.tasks.durable import finish_acceptance, sync_url
from app.modules.tasks.execution import execute_leased


@contextmanager
def task_engine(settings):
    engine = create_engine(sync_url(settings.database_url), pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


def accept_source(settings, step_id):
    with task_engine(settings) as engine:
        execute_leased(engine, settings, step_id,
            lambda step, owner, epoch: finish_acceptance(engine, step, owner, epoch, queue_parser=True))


def parse_document(settings, step_id):
    with task_engine(settings) as engine:
        def parse(step, owner, epoch):
            store = MinioObjectStore(settings)
            try:
                ParserRunner(engine, settings, store).run(step, owner, epoch)
            finally:
                store.close()
        execute_leased(engine, settings, step_id, parse)


def memory_job(settings, job_id):
    from app.modules.memory.jobs import process_memory_job
    process_memory_job(settings, job_id)


def index_chunk(settings, step_id):
    with task_engine(settings) as engine:
        def index(step, owner, epoch):
            embedding, store = None, None
            try:
                try:
                    embedding = EmbeddingClient(settings)
                    store = VectorStore(settings)
                except Exception:
                    IndexRunner(engine, settings, None, None).fail(step, owner, epoch, IndexFailure('index_configuration'))
                else:
                    IndexRunner(engine, settings, embedding, store).run(step, owner, epoch)
            finally:
                if store:
                    store.close()
                if embedding:
                    embedding.close()
        execute_leased(engine, settings, step_id, index)
