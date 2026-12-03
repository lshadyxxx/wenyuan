"""Actual child execution validates controlled output; no actual OCR/provider acceptance."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import pytest
from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.local import parse_local
from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.source_manifest import build_source_manifest,serialize_source_manifest,SOURCE_MANIFEST_NAME
from unit.chat_attachments.attachment_support import ControlledEngine,parsed


def execute(output,settings=None,*,preserve=True,source=None):
    return parse_local(ControlledEngine(settings or Settings(_env_file=None),output,preserve),source or ParserInput(b'original','original.png','png',None),10)


def test_actual_child_preserves_empty_attachment_and_document_default_rejects():
    output=parsed(empty=True)
    assert execute(output).segments[0].status=='empty'
    with pytest.raises(ParserError) as error:execute(output,preserve=False)
    assert error.value.code=='no_text_content'


def test_actual_child_all_failed_never_becomes_empty():
    output=parsed(partial=True)
    output.markdown='';output.units=[];output.segments=output.segments[1:]
    with pytest.raises(ParserError) as error:execute(output)
    assert error.value.code=='recognition_failed'


def test_actual_child_empty_checks_resource_and_raw_budgets():
    output=parsed(empty=True)
    output.resources={'images/pic.png':b'x'*2048}
    with pytest.raises(ParserError) as error:execute(output,Settings(_env_file=None,parser_max_expanded_bytes=1024))
    assert error.value.code=='archive_budget_exceeded'
    output.resources={}
    output.raw_artifact.data=b'x'*2048
    with pytest.raises(ParserError) as error:execute(output,Settings(_env_file=None,parser_max_zip_bytes=1024))
    assert error.value.code=='archive_budget_exceeded'


def test_actual_child_empty_rejects_invalid_page_and_manifest():
    output=ParsedOutput(markdown='',units=[],resources={},segments=[{'locator':{'kind':'page','page':2},'status':'empty'}],diagnostics=[],raw_artifact={'data':b'original','extension':'txt','media_type':'text/plain'})
    with pytest.raises(ParserError) as error:execute(output,source=ParserInput(b'original','x.pdf','pdf',1))
    assert error.value.code=='invalid_source_page'
    output=parsed(empty=True)
    output.artifacts[SOURCE_MANIFEST_NAME]=b'{}'
    with pytest.raises(ParserError) as error:execute(output)
    assert error.value.code=='invalid_layout'
