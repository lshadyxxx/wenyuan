"""Registration keeps raw identity; document mode requirements stay explicit."""
import asyncio
from copy import deepcopy
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from starlette.datastructures import UploadFile

from app.core.config import Settings
from app.core.errors import ApiError
from app.modules.attachments import service
from app.modules.attachments.contracts import AttachmentUploadManifest
from app.modules.documents.contracts import UploadManifest
from app.modules.documents.validation import resolve_parsers
from unit.chat_attachments.attachment_support import world


@pytest.mark.parametrize('mode_option', [{}, {'mineru_mode': None}], ids=['omitted', 'null'])
@pytest.mark.parametrize('default_mode', ['vlm', 'pipeline'])
def test_register_preserves_raw_manifest_and_replay(world, mode_option, default_mode):
    world[4].mineru_default_mode = default_mode
    manifest = AttachmentUploadManifest(
        request_id=uuid4(), client_ids=[uuid4()],
        pdf_force_scanned=False, **mode_option,
    )
    raw, fields = deepcopy(manifest.model_dump()), set(manifest.model_fields_set)
    stream = BytesIO()
    with Image.new('RGB', (8, 8), 'white') as image:
        image.save(stream, format='PNG')
    data = stream.getvalue()

    async def register():
        engine = create_async_engine(world[4].database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as db:
                first = await service.register_upload(
                    db, world[3], manifest, [UploadFile(BytesIO(data), filename='fixture.png')], world[1], world[4],
                )
            assert first.items[0].error is None, first
            assert manifest.model_dump() == raw
            assert manifest.model_fields_set == fields
            world[4].mineru_default_mode = 'pipeline' if default_mode == 'vlm' else 'vlm'
            async with factory() as db:
                replay = await service.register_upload(
                    db, world[3], manifest, [UploadFile(BytesIO(data), filename='fixture.png')], world[1], world[4],
                )
            assert replay.model_dump() == first.model_dump()
            assert manifest.model_dump() == raw
            assert manifest.model_fields_set == fields
            assert world[1].put_count == 1
        finally:
            await engine.dispose()

    asyncio.run(register(), loop_factory=asyncio.SelectorEventLoop)


@pytest.mark.parametrize('format', ['pdf', 'png', 'jpg'])
@pytest.mark.parametrize('default_mode', ['vlm', 'pipeline'])
@pytest.mark.parametrize('mode_option', [{}, {'mineru_mode': None}], ids=['omitted', 'null'])
def test_document_upload_still_requires_explicit_mode(format, default_mode, mode_option):
    settings = Settings(
        _env_file=None, mineru_base_url='https://fixture.invalid',
        mineru_api_key='fixture', mineru_default_mode=default_mode,
    )
    manifest = UploadManifest(batch_id=uuid4(), **mode_option)
    with pytest.raises(ApiError) as error:
        resolve_parsers([format], manifest, {}, settings)
    assert error.value.code == 'mineru_mode_required'


@pytest.mark.parametrize('scanned', [False, True])
@pytest.mark.parametrize('mode', ['pipeline', 'vlm'])
def test_document_non_builtin_pdf_still_rejects_explicit_scan_option(scanned, mode):
    settings = Settings(_env_file=None, mineru_base_url='https://fixture.invalid', mineru_api_key='fixture')
    manifest = UploadManifest(batch_id=uuid4(), mineru_mode=mode, pdf_force_scanned=scanned)
    with pytest.raises(ApiError) as error:
        resolve_parsers(['pdf'], manifest, {}, settings)
    assert error.value.code == 'invalid_parser_option'
