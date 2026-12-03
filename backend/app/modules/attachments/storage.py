"""Private, bounded and hash-verified attachment object access."""
import hashlib
from app.core.errors import ApiError


def read_verified(store, item):
    try:
        body = store.open(item.bucket, item.object_key, 0, item.size_bytes + 1 if item.size_bytes else 0)
        try:
            data = body.read(item.size_bytes + 1)
        finally:
            body.close()
            body.release_conn()
    except Exception:
        raise ApiError(503, 'source_unavailable', '原件或产物暂时不可读取。') from None
    digest = getattr(item, 'sha256', None) or item.source_hash
    if len(data) != item.size_bytes or hashlib.sha256(data).hexdigest() != digest:
        raise ApiError(409, 'source_version_mismatch', '原件或产物校验失败。')
    return data
