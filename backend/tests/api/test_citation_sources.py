"""Citation source access through the public file HTTP boundary."""
from support.documents import world, upload


def test_original_rejects_a_different_frozen_source_version(world):
    client = world[0]
    doc = upload(world).json()['documents'][0]
    path = '/api/v1/files/' + doc['source_file_id']
    for method in (client.head, client.get):
        response = method(path, params={'version': '0' * 64})
        assert response.status_code == 409
    assert client.get(path, params={'version': '0' * 64}).json()['code'] == 'source_version_changed'
    matched = client.get(path, params={'version': doc['sha256']})
    assert matched.status_code == 200 and matched.headers['etag'] == chr(34) + doc['sha256'] + chr(34)


import pytest


@pytest.mark.parametrize('format,media', [
    ('pdf', 'application/pdf'),
    ('docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    ('pptx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation'),
    ('xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    ('csv', 'text/csv'), ('txt', 'text/plain'), ('html', 'text/plain'),
    ('markdown', 'text/markdown'), ('json', 'application/json'), ('png', 'image/png'), ('jpg', 'image/jpeg'),
])
def test_original_media_type_filename_nosniff_and_range_for_each_format(world, format, media):
    from sqlalchemy.orm import Session
    from uuid import UUID
    from app.modules.documents.models import Document
    doc = upload(world).json()['documents'][0]
    # Response metadata depends on persisted format, not the object-store MIME.
    with Session(world[2]) as db, db.begin():
        item = db.get(Document, UUID(doc['id']))
        item.format = format
        item.filename = '原件.' + format
    path = '/api/v1/files/' + doc['source_file_id']
    for method in (world[0].head, world[0].get):
        response = method(path, params={'version': doc['sha256']})
        assert response.status_code == 200
        assert response.headers['content-type'].split(';')[0] == media
        assert response.headers['x-content-type-options'] == 'nosniff'
        assert 'filename=source.' + ('md' if format == 'markdown' else format) + ';' in response.headers['content-disposition']
        assert "filename*=UTF-8''%E5%8E%9F%E4%BB%B6." + format in response.headers['content-disposition']
        partial = method(path, headers={'Range': 'bytes=0-3'})
        assert partial.status_code == 206
        assert partial.headers['content-type'].split(';')[0] == media
        assert partial.headers['content-length'] == '4'
