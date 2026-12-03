from io import BytesIO
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import create_engine
from app.db.base import Base
from app.main import create_app
from app.core.config import Settings


class FakeBody(BytesIO):
    released = False
    def release_conn(self):
        self.released = True


class FakeStore:
    def __init__(self):
        self.objects, self.bodies = {}, []
        self.put_count = 0
        self.fail_at = None
    def put(self, key, stream, size):
        self.put_count += 1
        if self.put_count == self.fail_at:
            raise OSError("secret endpoint must not escape")
        stream.seek(0)
        self.objects[key] = stream.read()
        assert len(self.objects[key]) == size
    def remove(self, key):
        self.objects.pop(key, None)
    def put_artifact(self, key, stream, size, media):
        self.put(key, stream, size)
    def open(self, bucket, key, offset, length):
        body = FakeBody(self.objects[key][offset:offset+length])
        self.bodies.append(body)
        return body
    def stat(self, bucket, key):
        return len(self.objects[key])
    def ready(self):
        return True
    def close(self):
        pass


def pdf_bytes(width=72):
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=72)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def world(tmp_path):
    database = tmp_path / "uploads.sqlite3"
    settings = Settings(_env_file=None, mineru_base_url="https://mineru.example/api/v4", mineru_api_key="test-only", database_url=f"sqlite+aiosqlite:///{database.as_posix()}", outbox_dispatch_enabled=False,
                        redis_url="redis://127.0.0.1:1/0", upload_max_file_bytes=4096, upload_max_batch_bytes=8192, upload_max_files=3)
    engine = create_engine(f"sqlite+pysqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    app = create_app(settings)
    with TestClient(app) as client:
        from support.accounts import login_admin
        login_admin(client)
        store = FakeStore()
        app.state.object_store.close()
        app.state.object_store = store
        kb = client.post("/api/v1/knowledge-bases", json={"name": "运输规则"}).json()
        yield client, store, engine, kb["id"], settings
    engine.dispose()


def upload(world, files=None, batch=None, **options):
    client, _, _, kb, _ = world
    return client.post(f"/api/v1/knowledge-bases/{kb}/uploads",
        data={"manifest": __import__("json").dumps({"batch_id": batch or str(uuid4()), "mineru_mode": "vlm", **options})},
        files=[("files", (name, content, "application/pdf")) for name, content in (files or [("规则.pdf", pdf_bytes())])])


class Broker:
    def __init__(self):
        self.sent, self.fail = [], False
    def send_task(self, *args, **kwargs):
        self.sent.append((args, kwargs))
        if self.fail:
            raise OSError("uncertain broker publish")
