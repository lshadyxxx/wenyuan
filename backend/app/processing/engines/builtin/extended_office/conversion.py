"""Bounded application-side UNO launcher, with no Docker CLI dependency."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from tempfile import TemporaryDirectory, TemporaryFile

from app.core.parsing_errors import ParserError
from .common import MEDIA, checked, finding, finish

WORKER = Path(__file__).with_name('uno_worker.py')


def runtime_reason(settings):
    if sys.platform != 'linux':
        return 'DOC/PPT/RTF 转换需要 Linux LibreOffice、系统 python3-uno 与隔离运行环境'
    if os.geteuid() == 0:
        return 'DOC/PPT/RTF 转换必须由非 root 用户运行'
    if (getattr(settings, 'office_soffice_path', None) != '/usr/bin/soffice'
            or getattr(settings, 'office_uno_python_path', None) != '/usr/bin/python3'):
        return 'Office 转换仅接受固定 /usr/bin/soffice 与 /usr/bin/python3'
    if not all(os.path.isfile(p) and os.access(p, os.X_OK) for p in
               (settings.office_soffice_path, settings.office_uno_python_path)):
        return 'LibreOffice 或系统 python3-uno 可执行文件不存在'
    try:
        with TemporaryDirectory(prefix='chat35-office-check-') as directory:
            result = subprocess.run([settings.office_uno_python_path, '-I', str(WORKER), '--check', directory],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': directory}, timeout=4, check=False)
        if result.returncode != 0 or result.stdout.strip() != b'{"ready":true}':
            return '系统 python3-uno、只读 cgroup v2 pids.max≤128、seccomp 或 Landlock 隔离不可用'
    except (OSError, subprocess.TimeoutExpired):
        return '系统 python3-uno 隔离自检失败'
    return None


def convert_legacy(source, settings):
    checked(source, settings)
    reason = runtime_reason(settings)
    if reason:
        raise ParserError('parser_local_failed', reason)
    timeout = float(settings.office_conversion_timeout_seconds)
    if not 1 <= timeout <= 120:
        raise ParserError('parser_local_failed', 'Office 转换超时配置无效')
    with TemporaryDirectory(prefix='chat35-office-') as directory, TemporaryFile() as stdout:
        root = Path(directory)
        os.chmod(root, 0o700)
        original = root / ('input.' + source.format)
        original.write_bytes(source.content)
        original.chmod(0o400)
        job = {'root': str(root), 'format': source.format, 'soffice': settings.office_soffice_path,
               'timeout': timeout, 'output_limit': settings.parser_max_zip_bytes}
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': str(root),
               'TMPDIR': str(root), 'OSL_SOCKET_PATH': str(root), 'SAL_USE_VCLPLUGIN': 'svp'}
        process = subprocess.Popen([settings.office_uno_python_path, '-I', str(WORKER)],
            stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL, cwd=str(root),
            env=env, start_new_session=True, close_fds=True)
        try:
            deadline = time.monotonic() + timeout + 5
            payload = json.dumps(job).encode()
            while True:
                try:
                    process.communicate(payload, timeout=min(.25, max(.01, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    payload = None
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired('office-conversion', timeout + 5)
                    total, count = 0, 0
                    for folder, directories, filenames in os.walk(root, followlinks=False):
                        for filename in filenames:
                            entry = Path(folder) / filename
                            if entry.is_symlink():
                                raise ParserError('invalid_layout', 'Office 转换临时目录含链接')
                            try:
                                total += entry.stat().st_size
                            except FileNotFoundError:
                                continue
                            count += 1
                            if total > settings.parser_max_expanded_bytes or count > settings.parser_max_archive_files:
                                raise ParserError('archive_budget_exceeded', 'Office 转换临时产物超过预算')
                    if os.fstat(stdout.fileno()).st_size > 8192:
                        raise ParserError('archive_budget_exceeded', 'Office 转换响应超过预算')
        except BaseException as error:
            # The worker's SIGTERM handler reaps descendants. Hard-kill the whole
            # group only when cleanup itself cannot finish.
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    pid_file = root / 'office-process-group'
                    group = int(pid_file.read_text(encoding='ascii'))
                    if group > 1:
                        os.killpg(group, signal.SIGKILL)
                except (FileNotFoundError, ValueError, ProcessLookupError):
                    pass
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            if isinstance(error, subprocess.TimeoutExpired):
                raise ParserError('parser_local_timeout', 'Office 转换超时') from None
            raise
        # A crashed worker must not leave Office descendants running.
        try:
            group = int((root / 'office-process-group').read_text(encoding='ascii'))
            if group > 1:
                os.killpg(group, signal.SIGKILL)
        except (FileNotFoundError, ValueError, ProcessLookupError):
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout.seek(0)
        wire = stdout.read(8193)
        if process.returncode or len(wire) > 8192:
            raise ParserError('parser_local_failed', 'Office 受限转换失败')
        try:
            metadata = json.loads(wire)
            modern = 'pptx' if source.format == 'ppt' else 'docx'
            if metadata['output'] != 'converted.' + modern or not metadata['version']:
                raise ValueError('invalid conversion response')
            output_path = root / metadata['output']
            if (output_path.is_symlink() or output_path.resolve().parent != root.resolve()
                    or not output_path.is_file() or not 0 < output_path.stat().st_size <= settings.parser_max_zip_bytes
                    or original.read_bytes() != source.content):
                raise ValueError('unsafe conversion output')
            data = output_path.read_bytes()
        except (ValueError, KeyError, OSError) as error:
            raise ParserError('invalid_layout', 'Office 转换产物无效') from error
    return modern, data, metadata


def parse(source, settings):
    modern, converted, metadata = convert_legacy(source, settings)
    from .ooxml import sanitize, read_modern
    data, removed = sanitize(converted, modern, settings)
    output = read_modern(replace(source, content=data, filename='converted.' + modern, format=modern), settings)
    output.diagnostics.extend([
        finding('conversion_applied', '原件经隔离 LibreOffice UNO 转换；仅派生结构定位，原件精确位置未验证',
                adapter_version=metadata['version'], derived_structure_only=True),
        finding('coverage_limited', '转换不保证原始排版、图片、嵌入对象及所有字段的完整语义', original_layout_verified=False),
        finding('safety_content_omitted', '宏禁止执行，链接禁止更新，网络由内核禁止；读取副本移除执行与外部引用',
                removed_items=removed, external_fetch=False),
    ])
    name = 'derived/' + hashlib.sha256(data).hexdigest() + '.' + modern
    derived = {name: (MEDIA[modern], data)}
    if converted != data:
        # Both are inert output packages; the sanitized reading copy is canonical.
        # Do not publish the pre-sanitized package, which may contain external refs.
        metadata['conversion_output_sha256'] = hashlib.sha256(converted).hexdigest()
    metadata.update({'adapter': 'LibreOffice UNO', 'reading_sha256': hashlib.sha256(data).hexdigest(),
                     'mapping_precision': 'derived_structure_only', 'removed_items': removed})
    return finish(output, source, settings, derived=derived, adapter='libreoffice-' + metadata['version'],
                  label='LibreOffice 派生读取副本结构位置；原 DOC/PPT/RTF 精确位置未验证', metadata=metadata)
