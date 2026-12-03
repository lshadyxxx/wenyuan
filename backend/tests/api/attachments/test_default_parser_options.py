"""Attachment defaults through real multipart, probes, registration and SQLite."""
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.modules.attachments.models import Attachment, AttachmentAttempt, AttachmentBatch, AttachmentGeneration
from app.modules.tasks.models import ProcessingTask, TaskStep, TaskOutbox
from unit.chat_attachments.attachment_support import upload, world


@pytest.fixture(autouse=True)
def forbid_external_parser_calls(monkeypatch):
    from app.integrations.mineru import MinerUClient
    from app.integrations.models.vision import VisionClient

    def forbidden(*args, **kwargs):
        pytest.fail('Upload registration must not invoke MinerU or vision transport')

    monkeypatch.setattr(MinerUClient, '_request', forbidden)
    monkeypatch.setattr(VisionClient, 'transcribe', forbidden)


def file_bytes(extension):
    if extension == 'pdf':
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        stream = BytesIO()
        writer.write(stream)
        return stream.getvalue()
    stream = BytesIO()
    with Image.new('RGB', (8, 8), 'white') as image:
        image.save(stream, format='PNG' if extension == 'png' else 'JPEG')
    return stream.getvalue()


def assert_route(world, item, expected):
    assert item['error'] is None, item
    attachment = item['attachment']
    assert attachment['parse_status'] == 'queued'
    with Session(world[2]) as db:
        stored = db.get(Attachment, UUID(attachment['id']))
        attempt = db.get(AttachmentAttempt, stored.current_attempt_id)
        task = db.scalar(select(ProcessingTask).where(ProcessingTask.attachment_id == stored.id))
        assert stored.config_snapshot['parser'] == expected
        assert attempt.config_snapshot['parser'] == expected
        assert task.config_snapshot['parser'] == expected
    return attachment


@pytest.mark.parametrize('extension', ['pdf', 'png', 'jpg', 'jpeg'])
@pytest.mark.parametrize('default_mode', ['vlm', 'pipeline'])
@pytest.mark.parametrize('mode_option', [{}, {'mineru_mode': None}], ids=['omitted', 'null'])
def test_default_upload_uses_system_mode(world, extension, default_mode, mode_option):
    world[4].mineru_default_mode = default_mode
    manifest = {'request_id': str(uuid4()), 'client_ids': [str(uuid4())], **mode_option}
    result, _ = upload(world, [('fixture.' + extension, file_bytes(extension))], manifest)
    assert result.status_code == 202, result.text
    assert_route(world, result.json()['items'][0], {
        'format': 'jpg' if extension == 'jpeg' else extension, 'engine': 'mineru_cloud',
        'options': {'mineru_mode': default_mode},
        'sources': {'engine': 'system_default', 'mineru_mode': 'system_default'},
    })


@pytest.mark.parametrize('extension', ['pdf', 'png', 'jpg', 'jpeg'])
@pytest.mark.parametrize('mode', ['pipeline', 'vlm'])
@pytest.mark.parametrize('override_engine', [False, True])
def test_explicit_mode_overrides_system_default(world, extension, mode, override_engine):
    world[4].mineru_default_mode = 'pipeline' if mode == 'vlm' else 'vlm'
    format = 'jpg' if extension == 'jpeg' else extension
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4())], 'mineru_mode': mode,
        'parser_overrides': {format: 'mineru_cloud'} if override_engine else {},
    }
    result, _ = upload(world, [('fixture.' + extension, file_bytes(extension))], manifest)
    assert result.status_code == 202, result.text
    assert_route(world, result.json()['items'][0], {
        'format': 'jpg' if extension == 'jpeg' else extension, 'engine': 'mineru_cloud',
        'options': {'mineru_mode': mode},
        'sources': {'engine': 'upload_override' if override_engine else 'system_default', 'mineru_mode': 'upload_override'},
    })


@pytest.mark.parametrize('mode_option', [{'mineru_mode': None}, {'mineru_mode': 'pipeline'}, {'mineru_mode': 'vlm'}])
@pytest.mark.parametrize('extension', ['pdf', 'png', 'jpg', 'jpeg'])
def test_legacy_frontend_disabled_scan_flag_accepts_default_upload(world, mode_option, extension):
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4())],
        'parser_overrides': {}, 'pdf_force_scanned': False,
        'xlsx_first_row_as_header': None, **mode_option,
    }
    result, _ = upload(world, [('fixture.' + extension, file_bytes(extension))], manifest)
    assert result.status_code == 202, result.text
    mode = mode_option['mineru_mode']
    assert_route(world, result.json()['items'][0], {
        'format': 'jpg' if extension == 'jpeg' else extension, 'engine': 'mineru_cloud',
        'options': {'mineru_mode': mode or 'vlm'},
        'sources': {'engine': 'system_default', 'mineru_mode': 'upload_override' if mode else 'system_default'},
    })


@pytest.mark.parametrize('initial_mode', ['vlm', 'pipeline'])
def test_raw_manifest_replay_survives_changed_system_default(world, initial_mode):
    from app.modules.attachments import service
    world[4].mineru_default_mode = initial_mode
    files = [('fixture.pdf', file_bytes('pdf')), ('fixture.png', file_bytes('png'))]
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4()), str(uuid4())],
        'mineru_mode': None, 'pdf_force_scanned': False,
    }
    first, _ = upload(world, files, manifest)
    assert first.status_code == 202, first.text
    assert all(item['error'] is None for item in first.json()['items']), first.text
    expected_counts = {}
    with Session(world[2]) as db:
        for model in (Attachment, AttachmentAttempt, AttachmentGeneration, ProcessingTask, TaskStep, TaskOutbox):
            expected_counts[model] = db.scalar(select(func.count()).select_from(model))
        batch = db.get(AttachmentBatch, UUID(first.json()['batch_id']))
        from app.modules.attachments.contracts import AttachmentUploadManifest
        raw = AttachmentUploadManifest.model_validate(manifest).model_dump(mode='json')
        import hashlib
        identities = [{'filename': n, 'sha256': hashlib.sha256(b).hexdigest(), 'size': len(b)} for n, b in files]
        assert batch.payload_hash == service.fingerprint({'manifest': raw, 'files': identities})
    puts = world[1].put_count
    world[4].mineru_default_mode = 'pipeline' if initial_mode == 'vlm' else 'vlm'
    repeated, _ = upload(world, files, manifest)
    assert repeated.status_code == 202 and repeated.json() == first.json()
    assert world[1].put_count == puts
    with Session(world[2]) as db:
        for model, count in expected_counts.items():
            assert db.scalar(select(func.count()).select_from(model)) == count == 2
        assert db.scalar(select(func.count()).select_from(AttachmentBatch)) == 1
        for row in db.scalars(select(Attachment)):
            assert row.config_snapshot['parser']['options'] == {'mineru_mode': initial_mode}
            assert row.config_snapshot['parser']['sources']['mineru_mode'] == 'system_default'
    changed = {**manifest, 'mineru_mode': initial_mode}
    conflict, _ = upload(world, files, changed)
    assert conflict.status_code == 409 and conflict.json()['code'] == 'idempotency_conflict'


@pytest.mark.parametrize('scanned', [False, True])
@pytest.mark.parametrize('mode', [None, 'pipeline', 'vlm'])
def test_builtin_pdf_and_mixed_item_options_stay_isolated(world, scanned, mode):
    settings = world[4]
    settings.vision_model_base_url = 'https://vision.fixture.invalid/v1'
    settings.vision_model_name = 'fixture'
    settings.vision_model_api_key = 'fixture'
    files = [('fixture.pdf', file_bytes('pdf')), ('fixture.png', file_bytes('png')), ('text.txt', b'plain text')]
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4()) for _ in files],
        'parser_overrides': {'pdf': 'builtin'}, 'pdf_force_scanned': scanned, 'mineru_mode': mode,
    }
    result, _ = upload(world, files, manifest)
    assert result.status_code == 202, result.text
    pdf, png, text = result.json()['items']
    assert_route(world, pdf, {
        'format': 'pdf', 'engine': 'builtin', 'options': {'pdf_force_scanned': scanned},
        'sources': {'engine': 'upload_override', 'pdf_force_scanned': 'upload_override'},
    })
    assert_route(world, png, {
        'format': 'png', 'engine': 'mineru_cloud', 'options': {'mineru_mode': mode or 'vlm'},
        'sources': {'engine': 'system_default', 'mineru_mode': 'upload_override' if mode else 'system_default'},
    })
    assert_route(world, text, {
        'format': 'txt', 'engine': 'lightweight', 'options': {}, 'sources': {'engine': 'system_default'},
    })


@pytest.mark.parametrize('mode', [None, 'pipeline', 'vlm'])
def test_true_scan_flag_rejects_non_builtin_pdf_without_failing_other_items(world, mode):
    files = [('fixture.pdf', file_bytes('pdf')), ('fixture.png', file_bytes('png')), ('text.txt', b'plain text')]
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4()) for _ in files],
        'pdf_force_scanned': True, 'mineru_mode': mode,
    }
    result, _ = upload(world, files, manifest)
    assert result.status_code == 202, result.text
    pdf, png, text = result.json()['items']
    assert pdf['attachment'] is None and pdf['error']['code'] == 'invalid_parser_option'
    assert_route(world, png, {
        'format': 'png', 'engine': 'mineru_cloud', 'options': {'mineru_mode': mode or 'vlm'},
        'sources': {'engine': 'system_default', 'mineru_mode': 'upload_override' if mode else 'system_default'},
    })
    assert_route(world, text, {
        'format': 'txt', 'engine': 'lightweight', 'options': {}, 'sources': {'engine': 'system_default'},
    })
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(Attachment)) == 2
        assert db.scalar(select(func.count()).select_from(TaskOutbox)) == 2


def test_unconfigured_mineru_does_not_fail_builtin_pdf_or_text(world):
    settings = world[4]
    settings.mineru_api_key = ''
    settings.vision_model_base_url = 'https://vision.fixture.invalid/v1'
    settings.vision_model_name = 'fixture'
    settings.vision_model_api_key = 'fixture'
    files = [('fixture.pdf', file_bytes('pdf')), ('fixture.png', file_bytes('png')), ('text.txt', b'plain text')]
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4()) for _ in files],
        'parser_overrides': {'pdf': 'builtin'}, 'mineru_mode': None,
    }
    result, _ = upload(world, files, manifest)
    assert result.status_code == 202, result.text
    pdf, png, text = result.json()['items']
    assert_route(world, pdf, {
        'format': 'pdf', 'engine': 'builtin', 'options': {'pdf_force_scanned': False},
        'sources': {'engine': 'upload_override', 'pdf_force_scanned': 'system_default'},
    })
    assert png['error']['code'] == 'parser_unavailable'
    assert_route(world, text, {
        'format': 'txt', 'engine': 'lightweight', 'options': {}, 'sources': {'engine': 'system_default'},
    })


@pytest.mark.parametrize('mode', [None, 'pipeline', 'vlm'])
def test_xlsx_option_remains_independent_of_mineru_mode(world, mode):
    from openpyxl import Workbook
    stream = BytesIO()
    workbook = Workbook()
    workbook.active.append(['heading', 'value'])
    workbook.active.append(['row', 42])
    workbook.save(stream)
    workbook.close()
    files = [('fixture.xlsx', stream.getvalue()), ('text.txt', b'independent')]
    manifest = {
        'request_id': str(uuid4()), 'client_ids': [str(uuid4()) for _ in files],
        'mineru_mode': mode, 'xlsx_first_row_as_header': True,
    }
    result, _ = upload(world, files, manifest)
    assert result.status_code == 202, result.text
    xlsx, text = result.json()['items']
    assert_route(world, xlsx, {
        'format': 'xlsx', 'engine': 'builtin', 'options': {'xlsx_first_row_as_header': True},
        'sources': {'engine': 'system_default', 'xlsx_first_row_as_header': 'upload_override'},
    })
    assert_route(world, text, {
        'format': 'txt', 'engine': 'lightweight', 'options': {}, 'sources': {'engine': 'system_default'},
    })


def test_invalid_mode_is_rejected_before_registering_any_attachment(world):
    manifest = {'request_id': str(uuid4()), 'client_ids': [str(uuid4())], 'mineru_mode': 'auto'}
    result, _ = upload(world, [('fixture.pdf', file_bytes('pdf'))], manifest)
    assert result.status_code == 422 and result.json()['code'] == 'invalid_upload_manifest'
    assert not world[1].objects
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(AttachmentBatch)) == 0
        assert db.scalar(select(func.count()).select_from(Attachment)) == 0
        assert db.scalar(select(func.count()).select_from(TaskOutbox)) == 0


def test_same_client_identity_is_reused_across_requests(world):
    files = [('fixture.png', file_bytes('png'))]
    manifest = {'request_id': str(uuid4()), 'client_ids': [str(uuid4())], 'mineru_mode': None}
    first, _ = upload(world, files, manifest)
    assert first.status_code == 202 and first.json()['items'][0]['error'] is None, first.text
    second, _ = upload(world, files, {**manifest, 'request_id': str(uuid4())})
    assert second.status_code == 202, second.text
    from app.modules.attachments.contracts import AttachmentUploadItem
    from app.modules.attachments.service import utc
    # SQLite reload loses timezone information; compare the complete response
    # with UTC restored, retaining both timestamps and every identity field.
    before = AttachmentUploadItem.model_validate(first.json()['items'][0])
    after = AttachmentUploadItem.model_validate(second.json()['items'][0])
    assert after.error is None
    before.attachment.created_at = utc(before.attachment.created_at)
    before.attachment.expires_at = utc(before.attachment.expires_at)
    after.attachment.created_at = utc(after.attachment.created_at)
    after.attachment.expires_at = utc(after.attachment.expires_at)
    assert after.model_dump() == before.model_dump()
    assert second.json()['batch_id'] != first.json()['batch_id']
    assert world[1].put_count == 1
    with Session(world[2]) as db:
        for model in (Attachment, AttachmentAttempt, AttachmentGeneration, ProcessingTask, TaskStep, TaskOutbox):
            assert db.scalar(select(func.count()).select_from(model)) == 1
