"""Private local parser subprocess protocol. Stdin is trusted parent data."""
import contextlib
import json
import os
import pickle
import sys

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput, serialize_output
from .errors import ERROR_CODES


def main():
    response = sys.stdout.buffer
    try:
        # Parser diagnostics must not corrupt the wire protocol or expose data.
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            engine, source = pickle.load(sys.stdin.buffer)
            output = engine.parse(source)
            if not isinstance(output, ParsedOutput):
                raise ParserError('invalid_layout', '本地引擎必须返回 ParsedOutput')
            output = ParsedOutput.model_validate(output.model_dump())
            from app.processing.normalization.result import validate_result, validate_output_manifest
            validate_output_manifest(output, original_data=source.content, settings=engine.settings)
            try:
                validate_result(output, source.page_count, engine.settings)
            except ParserError as error:
                if error.code != 'no_text_content' or not getattr(engine, 'preserve_no_text_output', False):
                    raise
                # The shared validator intentionally rejects empty document drafts
                # before its budgets/page check. Attachments retain empty OCR
                # evidence only after these same safety checks; no fake text.
                if (len(output.markdown) > engine.settings.parser_max_text_codepoints
                        or len(output.files) > engine.settings.parser_max_archive_files
                        or sum(map(len, output.files.values())) > engine.settings.parser_max_expanded_bytes):
                    raise ParserError('archive_budget_exceeded', '空识别产物超出处理上限')
                if output.markdown.strip() or any(unit.text.strip() for unit in output.units) or not all(segment.status == 'empty' for segment in output.segments):
                    raise ParserError('invalid_layout', '空识别产物状态不一致')
                page_locators = [item.locator for item in [*output.segments, *output.units, *output.diagnostics] if item.locator is not None and item.locator.kind == 'page']
                if page_locators and (type(source.page_count) is not int or any(item.page > source.page_count for item in page_locators)):
                    raise ParserError('invalid_source_page', '页定位超出原件范围')
            if len(output.raw_artifact.data) > engine.settings.parser_max_zip_bytes:
                raise ParserError('archive_budget_exceeded', '本地解析原始产物超过大小限制')
            data = serialize_output(output)
        response.write(b'{"status":"ok"}\n' + data)
    except ParserError as error:
        code = error.code if error.code in ERROR_CODES else 'parser_local_failed'
        response.write(json.dumps({'status': 'error', 'code': code, 'retryable': error.retryable}).encode() + b'\n')
    except Exception:
        response.write(b'{"status":"error","code":"parser_local_failed"}\n')


if __name__ == '__main__':
    main()
