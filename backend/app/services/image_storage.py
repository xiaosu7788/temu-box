"""图片存储抽象。

local 模式用于开发和单元测试。s3 模式使用 MinIO / R2 等 S3 兼容服务，数据库保存
对象 key，API 只返回短期签名地址。
"""
from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path
from typing import Optional

from app.config import (
    IMAGE_RESULTS_DIR,
    IMAGE_S3_ACCESS_KEY,
    IMAGE_S3_BUCKET,
    IMAGE_S3_ENDPOINT,
    IMAGE_S3_PREFIX,
    IMAGE_S3_PRESIGN_SECONDS,
    IMAGE_S3_REGION,
    IMAGE_S3_SECRET_KEY,
    IMAGE_STORAGE_MODE,
)


class ImageStorageError(RuntimeError):
    pass


def _client():
    if IMAGE_STORAGE_MODE != "s3":
        return None
    if not IMAGE_S3_ENDPOINT or not IMAGE_S3_ACCESS_KEY or not IMAGE_S3_SECRET_KEY:
        raise ImageStorageError("S3 存储已启用，但缺少 endpoint 或凭据")
    try:
        import boto3

        return boto3.client(
            "s3",
            endpoint_url=IMAGE_S3_ENDPOINT,
            region_name=IMAGE_S3_REGION,
            aws_access_key_id=IMAGE_S3_ACCESS_KEY,
            aws_secret_access_key=IMAGE_S3_SECRET_KEY,
        )
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("S3 客户端初始化失败") from exc


def object_key(kind: str, suffix: str) -> str:
    safe_suffix = suffix.strip(".").lower() or "bin"
    return f"{IMAGE_S3_PREFIX}/{kind}/{uuid.uuid4().hex}.{safe_suffix}"


def put_bytes(key: str, content: bytes, mime: str) -> str:
    client = _client()
    if client is None:
        path = IMAGE_RESULTS_DIR / key.replace("/", "_")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)
    client.put_object(Bucket=IMAGE_S3_BUCKET, Key=key, Body=content, ContentType=mime)
    return key


def put_upload(key: str, content: bytes, mime: str) -> str:
    client = _client()
    if client is None:
        from app.config import IMAGE_UPLOADS_DIR

        path = IMAGE_UPLOADS_DIR / key.replace("/", "_")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)
    client.put_object(Bucket=IMAGE_S3_BUCKET, Key=key, Body=content, ContentType=mime)
    return key


def read_bytes(key: str) -> bytes:
    client = _client()
    if client is None:
        return Path(key).read_bytes()
    return client.get_object(Bucket=IMAGE_S3_BUCKET, Key=key)["Body"].read()


def delete(key: str) -> None:
    client = _client()
    if client is None:
        Path(key).unlink(missing_ok=True)
        return
    client.delete_object(Bucket=IMAGE_S3_BUCKET, Key=key)


def exists(key: str) -> bool:
    client = _client()
    if client is None:
        return Path(key).exists()
    try:
        client.head_object(Bucket=IMAGE_S3_BUCKET, Key=key)
        return True
    except Exception:  # noqa: BLE001
        return False


def url(key: str, mime: Optional[str] = None) -> str:
    client = _client()
    if client is None:
        return key
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": IMAGE_S3_BUCKET, "Key": key, **({"ResponseContentType": mime} if mime else {})},
        ExpiresIn=IMAGE_S3_PRESIGN_SECONDS,
    )
