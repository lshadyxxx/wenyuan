"""Killable synchronous local execution, also usable inside Celery prefork.

Do not use threads (timeout cannot stop them), or multiprocessing children
(Celery prefork workers are daemonic). No storage or DB handle crosses this seam.
"""
import json
import os
import pickle
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryFile

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import deserialize_output


def parse_local(engine, source, timeout):
    env = os.environ.copy()
    backend = str(Path(__file__).resolve().parents[3])
    env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys([backend, *filter(None, sys.path)]))
    # This pickle contains only trusted, application-owned engine/input objects.
    payload = pickle.dumps((engine, source))
    with TemporaryFile() as result:
        try:
            process = subprocess.run([sys.executable, '-m', 'app.processing.engines.local_worker'],
                input=payload, stdout=result, stderr=subprocess.DEVNULL, env=env, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            # subprocess.run kills and reaps its child before raising.
            raise ParserError('parser_local_timeout', '本地解析超时') from None
        if process.returncode != 0:
            raise ParserError('parser_local_failed', '本地解析子进程异常退出')
        result.seek(0)
        try:
            header = json.loads(result.readline(4096))
            if not isinstance(header, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            raise ParserError('parser_local_failed', '本地解析子进程返回无效结果') from None
        if header.get('status') != 'ok':
            raise ParserError(header.get('code', 'parser_local_failed'), '本地解析失败', header.get('retryable') is True)
        limit = 2 * (engine.settings.parser_max_expanded_bytes + engine.settings.parser_max_zip_bytes +
                     16 * engine.settings.parser_max_text_codepoints)
        data = result.read(limit + 1)
        if len(data) > limit:
            raise ParserError('archive_budget_exceeded', '本地解析产物超出大小限制')
        try:
            output = deserialize_output(data)
        except (ValueError, TypeError, KeyError):
            raise ParserError('invalid_layout', '本地解析产出不符合共享契约') from None
        if len(output.raw_artifact.data) > engine.settings.parser_max_zip_bytes:
            raise ParserError('archive_budget_exceeded', '本地解析原始产物超过大小限制')
        return output
