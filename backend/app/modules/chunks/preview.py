"""Bounded disposable subprocesses; HTTP timeout also stops CPU work."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time

from app.core.errors import ApiError


class PreviewRunner:
    def __init__(self, concurrency: int, timeout_seconds: float):
        self.timeout = timeout_seconds
        self.slots = asyncio.Queue(maxsize=concurrency)
        for _ in range(concurrency):
            self.slots.put_nowait(True)
        self.active: set[asyncio.subprocess.Process] = set()

    async def _spawn(self):
        # Never pass model credentials or database URLs to a pure chunking process.
        env = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "LC_ALL"}}
        env["PYTHONIOENCODING"] = "utf-8"
        return await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.processing.chunking.preview_worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=str(Path(__file__).resolve().parents[3]), env=env,
        )

    async def run(self, text: str, config: dict, disconnected=None) -> tuple[dict, int]:
        try:
            self.slots.get_nowait()
        except asyncio.QueueEmpty:
            raise ApiError(503, "preview_busy", "样本预览繁忙，请稍后重试") from None
        process, communication, startup = None, None, None
        started = time.monotonic()
        try:
            # Startup and stdin/stdout transfer count against the same deadline.
            startup = asyncio.create_task(self._spawn())
            # Shield creation so cancellation cannot orphan a process between spawn
            # and assignment. Finally waits for it, then kills/reaps it.
            try:
                process = await asyncio.wait_for(asyncio.shield(startup), self.timeout)
            except TimeoutError:
                raise ApiError(422, "preview_timeout", "样本预览启动超时，请稍后重试") from None
            self.active.add(process)
            data = json.dumps({"text": text, "config": config}, ensure_ascii=True).encode()
            communication = asyncio.create_task(process.communicate(data))
            while True:
                remaining = self.timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise ApiError(422, "preview_timeout", "样本预览超时，请缩短样本或调整分块参数后重试", {"timeout_seconds": self.timeout})
                done, _ = await asyncio.wait({communication}, timeout=min(.1, remaining))
                if done:
                    output, _ = communication.result()
                    if process.returncode != 0:
                        raise ApiError(500, "preview_failed", "样本分块失败，请调整样本后重试")
                    result = json.loads(output)
                    if time.monotonic() - started > self.timeout:
                        raise ApiError(422, "preview_timeout", "样本预览超时，请缩短样本后重试")
                    return result, round((time.monotonic() - started) * 1000)
                if disconnected is not None and await disconnected():
                    raise asyncio.CancelledError()
        finally:
            if process is None and startup is not None:
                try:
                    process = await asyncio.shield(startup)
                except Exception:
                    pass
            if process is not None:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                # Reap before releasing the slot, even on disconnect/cancellation.
                await asyncio.shield(process.wait())
                if communication is not None:
                    try:
                        await asyncio.shield(communication)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                self.active.discard(process)
            self.slots.put_nowait(True)

    async def close(self):
        for process in tuple(self.active):
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        await asyncio.gather(*(process.wait() for process in tuple(self.active)))


async def preview(text, overrides, settings, runner, disconnected=None):
    import hashlib
    from app.modules.chunks.configuration import validated_config
    if len(text) > settings.preview_max_codepoints:
        raise ApiError(422, "preview_sample_too_large", f"样本文本超过 {settings.preview_max_codepoints:,} 个 Unicode 码点，请缩短后重试", {"limit": settings.preview_max_codepoints, "actual": len(text)})
    values = validated_config(overrides).model_dump()
    result, elapsed = await runner.run(text, values, disconnected)
    fingerprint = hashlib.sha256(json.dumps(values, ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    return {**result, "effective": values, "config_fingerprint": fingerprint, "elapsed_ms": elapsed}
