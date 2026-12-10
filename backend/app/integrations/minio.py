"""Private S3 storage boundary. SDK calls and reads stay off the API event loop."""
from typing import BinaryIO

import urllib3
from minio import Minio
from minio.error import S3Error

from app.core.config import Settings


class MinioObjectStore:
    def __init__(self, settings: Settings):
        self.bucket = settings.minio_bucket
        self.http = urllib3.PoolManager(
            maxsize=settings.object_transfer_concurrency, block=True, retries=False,
            timeout=urllib3.Timeout(connect=settings.object_connect_timeout_seconds, read=settings.object_read_timeout_seconds),
        )
        self.client = Minio(settings.minio_endpoint, access_key=settings.minio_access_key_id,
                            secret_key=settings.minio_secret_access_key, secure=settings.minio_secure, http_client=self.http)

    def _ensure_bucket(self, bucket=None):
        bucket = bucket or self.bucket
        if not self.client.bucket_exists(bucket):
            try:
                self.client.make_bucket(bucket)
            except S3Error as error:
                if error.code != "BucketAlreadyOwnedByYou":
                    raise
        # Never set a public policy or expose presigned URLs.

    def put(self, key: str, stream: BinaryIO, size: int) -> None:
        if not self.ready():
            raise RuntimeError("Business bucket must be private")
        stream.seek(0)
        self.client.put_object(self.bucket, key, stream, size, content_type="application/pdf", num_parallel_uploads=1)

    def put_artifact(self, key: str, stream: BinaryIO, size: int, media_type: str) -> None:
        if not self.ready():
            raise RuntimeError("Business bucket must be private")
        stream.seek(0)
        self.client.put_object(self.bucket, key, stream, size, content_type=media_type, num_parallel_uploads=1)

    def open(self, bucket: str, key: str, offset: int, length: int):
        return self.client.get_object(bucket, key, offset=offset, length=length)

    def stat(self, bucket: str, key: str) -> int:
        return self.client.stat_object(bucket, key).size

    def remove(self, key: str) -> None:
        self.client.remove_object(self.bucket, key)

    def put_to(self, bucket: str, key: str, data: bytes) -> None:
        """Write a small JSON object to another private bucket (trace content)."""
        import io
        if not self.ready(bucket):
            raise RuntimeError("Trace content bucket must be private")
        self.client.put_object(bucket, key, io.BytesIO(data), len(data),
            content_type="application/json", num_parallel_uploads=1)

    def read_from(self, bucket: str, key: str) -> bytes:
        response = self.client.get_object(bucket, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def remove_from(self, bucket: str, key: str) -> None:
        self.client.remove_object(bucket, key)

    def ready(self, bucket=None) -> bool:
        bucket = bucket or self.bucket
        self._ensure_bucket(bucket)
        # An existing public bucket violates the private-storage contract.
        try:
            self.client.get_bucket_policy(bucket)
        except S3Error as error:
            if error.code == "NoSuchBucketPolicy":
                return True
            raise
        return False

    def close(self):
        self.http.clear()
