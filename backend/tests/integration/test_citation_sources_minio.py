"""Public PDF proxy with real local PG and a disposable private MinIO bucket."""
import os
from uuid import UUID, uuid4
import pytest
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.integrations.minio import MinioObjectStore
from app.modules.documents.models import Document
from support.generations_postgres import world
from support.documents import upload, pdf_bytes


@pytest.fixture
def original(world):
    if os.environ.get('WENYUAN_TEST_MINIO') != '1':
        pytest.skip('Set WENYUAN_TEST_MINIO=1 to exercise a disposable private MinIO bucket')
    base = Settings()
    settings = base.model_copy(update={'minio_bucket': 'qa10-' + uuid4().hex})
    store = MinioObjectStore(settings)
    assert store.ready()
    world[0].app.state.object_store = store
    world[4].minio_bucket = settings.minio_bucket
    try:
        response = upload(world)
        assert response.status_code == 201, response.text
        doc = response.json()['documents'][0]
        yield world[0], store, world[2], doc
    finally:
        for item in store.client.list_objects(store.bucket, recursive=True):
            store.client.remove_object(store.bucket, item.object_name)
        store.client.remove_bucket(store.bucket)
        store.close()


def test_real_pdf_head_single_ranges_etag_and_invalid_ranges(original):
    client, store, _, doc = original
    path = '/api/v1/files/' + doc['source_file_id'] + '?version=' + doc['sha256']
    head = client.head(path)
    data = pdf_bytes()
    assert head.status_code == 200 and head.content == b''
    assert head.headers['content-type'] == 'application/pdf'
    assert int(head.headers['content-length']) == len(data)
    assert head.headers['accept-ranges'] == 'bytes'
    assert 'inline;' in head.headers['content-disposition']
    assert client.get(path).content == data
    for value, expected in [('bytes=0-8', data[:9]), ('bytes=8-', data[8:]), ('bytes=-8', data[-8:]), ('bytes=0-99999', data)]:
        result = client.get(path, headers={'Range': value})
        assert result.status_code == 206 and result.content == expected
        assert int(result.headers['content-length']) == len(expected)
        assert result.headers['content-range'].endswith('/' + str(len(data)))
    assert client.head(path, headers={'Range': 'bytes=1-4'}).status_code == 206
    etag = head.headers['etag']
    cached = client.get(path, headers={'If-None-Match': etag})
    assert cached.status_code == 304 and not cached.content
    assert client.head(path, headers={'If-None-Match': etag}).status_code == 304
    assert client.get(path, headers={'Range': 'bytes=1-4', 'If-Range': etag}).content == data[1:5]
    assert client.get(path, headers={'Range': 'bytes=1-4', 'If-Range': 'stale'}).content == data
    for value in ['bytes=999999-', 'bytes=-0', 'bytes=10-1', 'bytes=0-1,5-6', 'bytes=-', 'bytes=a-b', 'items=0-1']:
        response = client.get(path, headers={'Range': value})
        assert response.status_code == 416
        assert response.headers['content-range'] == 'bytes */' + str(len(data))
    assert client.get(path + '&download=true').headers['content-disposition'].startswith('attachment;')
    assert store.ready()


def test_real_source_business_association_and_missing_object(original):
    client, store, engine, doc = original
    path = '/api/v1/files/' + doc['source_file_id']
    assert client.get('/api/v1/files/' + doc['id']).status_code == 404
    assert client.get('/api/v1/files/' + str(uuid4())).status_code == 404
    assert client.head(path + '?version=' + '0' * 64).status_code == 409
    for obj in store.client.list_objects(store.bucket, recursive=True):
        store.client.remove_object(store.bucket, obj.object_name)
    assert client.head(path).status_code == 503
    assert client.get(path).json()['code'] == 'source_unavailable'
    with Session(engine) as db, db.begin():
        db.get(Document, UUID(doc['id'])).workspace_id = uuid4()
    assert client.get(path).status_code == 404
    assert client.head(path).status_code == 404
