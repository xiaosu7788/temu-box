"""图片存储抽象。

local 模式用于开发和单元测试。s3 模式使用 MinIO / R2 等 S3 兼容服务，数据库保存
对象 key，API 只返回短期签名地址。
"""
from __future__ import annotations

import hashlib
import logging
import mimetypes
import uuid
from pathlib import Path
from typing import Optional

from app.config import (
    IMAGE_RESULTS_DIR,
    IMAGE_S3_ACCESS_KEY,
    IMAGE_S3_BACKUP_ACCESS_KEY,
    IMAGE_S3_BACKUP_BUCKET,
    IMAGE_S3_BACKUP_ENDPOINT,
    IMAGE_S3_BACKUP_PREFIX,
    IMAGE_S3_BACKUP_REGION,
    IMAGE_S3_BACKUP_SECRET_KEY,
    IMAGE_S3_BUCKET,
    IMAGE_S3_ENDPOINT,
    IMAGE_S3_PREFIX,
    IMAGE_S3_PRESIGN_SECONDS,
    IMAGE_S3_REGION,
    IMAGE_S3_RESTORE_ACCESS_KEY,
    IMAGE_S3_RESTORE_BUCKET,
    IMAGE_S3_RESTORE_ENDPOINT,
    IMAGE_S3_RESTORE_PREFIX,
    IMAGE_S3_RESTORE_REGION,
    IMAGE_S3_RESTORE_SECRET_KEY,
    IMAGE_S3_SECRET_KEY,
    IMAGE_STORAGE_MODE,
)


class ImageStorageError(RuntimeError):
    pass


logger = logging.getLogger("temubox.image_storage")


def _s3_client(endpoint: str, region: str, access_key: str, secret_key: str):
    if not endpoint or not access_key or not secret_key:
        raise ImageStorageError("S3 存储缺少 endpoint 或凭据")
    try:
        import boto3

        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("S3 客户端初始化失败") from exc


def _client():
    if IMAGE_STORAGE_MODE != "s3":
        return None
    if not IMAGE_S3_ENDPOINT or not IMAGE_S3_ACCESS_KEY or not IMAGE_S3_SECRET_KEY:
        raise ImageStorageError("S3 存储已启用，但缺少 endpoint 或凭据")
    return _s3_client(IMAGE_S3_ENDPOINT, IMAGE_S3_REGION, IMAGE_S3_ACCESS_KEY, IMAGE_S3_SECRET_KEY)


def _backup_client():
    if not IMAGE_S3_BACKUP_BUCKET:
        raise ImageStorageError("未配置生图备份桶")
    return _s3_client(IMAGE_S3_BACKUP_ENDPOINT, IMAGE_S3_BACKUP_REGION, IMAGE_S3_BACKUP_ACCESS_KEY, IMAGE_S3_BACKUP_SECRET_KEY)


def _restore_client():
    if not IMAGE_S3_RESTORE_BUCKET:
        raise ImageStorageError("未配置独立恢复演练桶")
    return _s3_client(IMAGE_S3_RESTORE_ENDPOINT, IMAGE_S3_RESTORE_REGION, IMAGE_S3_RESTORE_ACCESS_KEY, IMAGE_S3_RESTORE_SECRET_KEY)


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


def _lifecycle_missing(exc: Exception) -> bool:
    response = getattr(exc, "response", {})
    if not isinstance(response, dict):
        return False
    error = response.get("Error")
    code = error.get("Code") if isinstance(error, dict) else None
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchLifecycleConfiguration", "NoSuchLifecycle"} or status == 404


def _storage_target(target: str):
    if target == "primary":
        if IMAGE_STORAGE_MODE != "s3":
            raise ImageStorageError("当前结果存储不是 S3。")
        return _client(), IMAGE_S3_BUCKET, f"{IMAGE_S3_PREFIX}/results/"
    if target == "backup":
        if not IMAGE_S3_BACKUP_BUCKET or not IMAGE_S3_BACKUP_ENDPOINT or not IMAGE_S3_BACKUP_ACCESS_KEY or not IMAGE_S3_BACKUP_SECRET_KEY:
            raise ImageStorageError("未配置完整的生图备份桶。")
        return _backup_client(), IMAGE_S3_BACKUP_BUCKET, f"{IMAGE_S3_BACKUP_PREFIX}/results/"
    raise ImageStorageError("存储目标无效。")


def _bucket_governance(client, bucket: str, prefix: str) -> dict:
    versioning = client.get_bucket_versioning(Bucket=bucket)
    try:
        lifecycle = client.get_bucket_lifecycle_configuration(Bucket=bucket)
    except Exception as exc:  # noqa: BLE001 - S3 兼容存储对空生命周期的错误格式不完全一致
        if _lifecycle_missing(exc):
            lifecycle = {"Rules": []}
        else:
            raise
    rules = lifecycle.get("Rules") or []
    image_rule = next((
        rule for rule in rules
        if rule.get("ID") == "temubox-image-results-noncurrent"
        or (
            (rule.get("Filter") or {}).get("Prefix", rule.get("Prefix", "")) == prefix
            and "NoncurrentVersionExpiration" in rule
        )
    ), {})
    multipart_rule = next((rule for rule in rules if rule.get("ID") == "temubox-abort-incomplete-multipart"), {})
    return {
        "versioning": (versioning.get("Status") or "disabled").lower(),
        "noncurrent_version_expiration_days": image_rule.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays"),
        "abort_incomplete_multipart_upload_days": multipart_rule.get("AbortIncompleteMultipartUpload", {}).get("DaysAfterInitiation"),
        "error": None,
    }


def _governance_error(exc: Exception) -> str:
    response = getattr(exc, "response", {})
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code") if isinstance(error, dict) else None
    detail = str(code or type(exc).__name__)[:80]
    return f"读取对象存储规则失败（{detail}）"


def _read_bucket_governance(target: str, configured: bool, prefix: str) -> dict:
    if not configured:
        return {
            "versioning": "disabled",
            "noncurrent_version_expiration_days": None,
            "abort_incomplete_multipart_upload_days": None,
            "error": None,
        }
    try:
        client, bucket, _ = _storage_target(target)
        return _bucket_governance(client, bucket, prefix)
    except Exception as exc:  # noqa: BLE001 - 配置页呈现错误状态，不泄露凭据或 endpoint 查询串
        logger.warning("读取生图对象桶治理规则失败 target=%s error=%s", target, type(exc).__name__)
        return {
            "versioning": "disabled",
            "noncurrent_version_expiration_days": None,
            "abort_incomplete_multipart_upload_days": None,
            "error": _governance_error(exc),
        }


def set_bucket_versioning(target: str, enabled: bool) -> dict:
    client, bucket, prefix = _storage_target(target)
    try:
        client.put_bucket_versioning(
            Bucket=bucket,
            VersioningConfiguration={"Status": "Enabled" if enabled else "Suspended"},
        )
        return _bucket_governance(client, bucket, prefix)
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("更新对象桶版本保留设置失败。") from exc


def set_bucket_lifecycle(target: str, noncurrent_version_expiration_days: Optional[int]) -> dict:
    days = noncurrent_version_expiration_days
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650):
        raise ImageStorageError("非当前版本保留天数必须是 1–3650 的整数。")
    client, bucket, prefix = _storage_target(target)
    try:
        try:
            current = client.get_bucket_lifecycle_configuration(Bucket=bucket)
        except Exception as exc:  # noqa: BLE001
            if not _lifecycle_missing(exc):
                raise
            current = {"Rules": []}
        retained = [rule for rule in current.get("Rules", []) if rule.get("ID") != "temubox-image-results-noncurrent"]
        if days is not None:
            retained.append({
                "ID": "temubox-image-results-noncurrent",
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "NoncurrentVersionExpiration": {"NoncurrentDays": days},
            })
        if retained:
            client.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": retained})
        else:
            client.delete_bucket_lifecycle(Bucket=bucket)
        return _bucket_governance(client, bucket, prefix)
    except ImageStorageError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("更新对象桶生命周期规则失败。") from exc


def admin_configuration() -> dict:
    primary_configured = IMAGE_STORAGE_MODE == "s3" and bool(IMAGE_S3_BUCKET and IMAGE_S3_ENDPOINT and IMAGE_S3_ACCESS_KEY and IMAGE_S3_SECRET_KEY)
    backup_configured = bool(IMAGE_S3_BACKUP_BUCKET and IMAGE_S3_BACKUP_ENDPOINT and IMAGE_S3_BACKUP_ACCESS_KEY and IMAGE_S3_BACKUP_SECRET_KEY)
    primary_prefix = f"{IMAGE_S3_PREFIX}/results/"
    backup_prefix = f"{IMAGE_S3_BACKUP_PREFIX}/results/"
    return {
        "mode": IMAGE_STORAGE_MODE,
        "primary": {
            "endpoint": IMAGE_S3_ENDPOINT,
            "region": IMAGE_S3_REGION,
            "bucket": IMAGE_S3_BUCKET,
            "prefix": primary_prefix,
            "credentials_configured": bool(IMAGE_S3_ACCESS_KEY and IMAGE_S3_SECRET_KEY),
            "active": IMAGE_STORAGE_MODE == "s3",
            "governance": _read_bucket_governance("primary", primary_configured, primary_prefix),
        },
        "backup": {
            "endpoint": IMAGE_S3_BACKUP_ENDPOINT,
            "region": IMAGE_S3_BACKUP_REGION,
            "bucket": IMAGE_S3_BACKUP_BUCKET,
            "prefix": backup_prefix,
            "credentials_configured": bool(IMAGE_S3_BACKUP_ACCESS_KEY and IMAGE_S3_BACKUP_SECRET_KEY),
            "configured": backup_configured,
            "governance": _read_bucket_governance("backup", backup_configured, backup_prefix),
        },
        "restore": {
            "endpoint": IMAGE_S3_RESTORE_ENDPOINT,
            "region": IMAGE_S3_RESTORE_REGION,
            "bucket": IMAGE_S3_RESTORE_BUCKET,
            "prefix": f"{IMAGE_S3_RESTORE_PREFIX}/",
            "credentials_configured": bool(IMAGE_S3_RESTORE_ACCESS_KEY and IMAGE_S3_RESTORE_SECRET_KEY),
            "configured": bool(IMAGE_S3_RESTORE_BUCKET and IMAGE_S3_RESTORE_ENDPOINT and IMAGE_S3_RESTORE_ACCESS_KEY and IMAGE_S3_RESTORE_SECRET_KEY),
        },
    }


def _backup_key(asset_id: str, mime: str) -> str:
    suffix = mimetypes.guess_extension(mime or "") or ".bin"
    if suffix == ".jpe":
        suffix = ".jpg"
    return f"{IMAGE_S3_BACKUP_PREFIX}/results/{asset_id}{suffix}"


def backup_key(asset_id: str, mime: str) -> str:
    return _backup_key(asset_id, mime)


def backup_exists(asset_id: str, mime: str) -> bool:
    client = _backup_client()
    try:
        client.head_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=_backup_key(asset_id, mime))
        return True
    except Exception as exc:  # noqa: BLE001
        response = getattr(exc, "response", {})
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(response, dict) else None
        code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
        if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise ImageStorageError("读取备份对象状态失败") from exc


def backup_presence(assets: list[tuple[str, str]]) -> dict[str, bool]:
    client = _backup_client()
    result = {}
    for asset_id, mime in assets:
        try:
            client.head_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=_backup_key(asset_id, mime))
            result[asset_id] = True
        except Exception as exc:  # noqa: BLE001
            response = getattr(exc, "response", {})
            status = response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(response, dict) else None
            code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
            if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                result[asset_id] = False
                continue
            raise ImageStorageError("读取备份对象状态失败") from exc
    return result


def put_backup_bytes(asset_id: str, content: bytes, mime: str) -> str:
    client = _backup_client()
    key = _backup_key(asset_id, mime)
    try:
        client.put_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=key, Body=content, ContentType=mime)
        head = client.head_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=key)
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("写入或复核备份对象失败") from exc
    if int(head.get("ContentLength", -1)) != len(content):
        raise ImageStorageError("备份对象大小校验失败")
    return key


def read_backup_bytes(asset_id: str, mime: str) -> bytes:
    client = _backup_client()
    try:
        body = client.get_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=_backup_key(asset_id, mime))["Body"]
        return body.read()
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("读取备份对象失败") from exc


def delete_backup_object(asset_id: str, mime: str) -> None:
    client = _backup_client()
    try:
        client.delete_object(Bucket=IMAGE_S3_BACKUP_BUCKET, Key=_backup_key(asset_id, mime))
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("删除备份对象失败") from exc


def list_backup_objects(limit: int = 5000) -> list[dict]:
    client = _backup_client()
    items: list[dict] = []
    token: Optional[str] = None
    maximum = max(1, min(int(limit), 5000))
    try:
        while len(items) < maximum:
            request = {"Bucket": IMAGE_S3_BACKUP_BUCKET, "Prefix": f"{IMAGE_S3_BACKUP_PREFIX}/results/", "MaxKeys": min(1000, maximum - len(items))}
            if token:
                request["ContinuationToken"] = token
            response = client.list_objects_v2(**request)
            items.extend({
                "key": item.get("Key", ""),
                "bytes": int(item.get("Size", 0)),
                "last_modified": item.get("LastModified").isoformat() if item.get("LastModified") else None,
            } for item in response.get("Contents", []))
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
            if not token:
                break
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("扫描备份桶失败") from exc
    return items[:maximum]


def list_primary_objects(limit: int = 5000) -> list[dict]:
    maximum = max(1, min(int(limit), 5000))
    client = _client()
    if client is None:
        if not IMAGE_RESULTS_DIR.exists():
            return []
        return [{"key": str(path), "bytes": path.stat().st_size, "last_modified": None} for path in list(IMAGE_RESULTS_DIR.iterdir())[:maximum] if path.is_file()]
    items: list[dict] = []
    token: Optional[str] = None
    try:
        while len(items) < maximum:
            request = {"Bucket": IMAGE_S3_BUCKET, "Prefix": f"{IMAGE_S3_PREFIX}/results/", "MaxKeys": min(1000, maximum - len(items))}
            if token:
                request["ContinuationToken"] = token
            response = client.list_objects_v2(**request)
            items.extend({
                "key": item.get("Key", ""),
                "bytes": int(item.get("Size", 0)),
                "last_modified": item.get("LastModified").isoformat() if item.get("LastModified") else None,
            } for item in response.get("Contents", []))
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
            if not token:
                break
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("扫描主存储桶失败") from exc
    return items[:maximum]


def restore_primary_bytes(key: str, content: bytes, mime: str) -> str:
    if IMAGE_STORAGE_MODE == "s3":
        return put_bytes(key, content, mime)
    path = Path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return str(path)


def restore_drill() -> dict:
    client = _restore_client()
    content = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")
    digest = hashlib.sha256(content).hexdigest()
    key = f"{IMAGE_S3_RESTORE_PREFIX}/drill-{uuid.uuid4().hex}.png"
    try:
        client.put_object(Bucket=IMAGE_S3_RESTORE_BUCKET, Key=key, Body=content, ContentType="image/png")
        head = client.head_object(Bucket=IMAGE_S3_RESTORE_BUCKET, Key=key)
        if int(head.get("ContentLength", -1)) != len(content):
            raise ImageStorageError("恢复演练对象大小校验失败")
        restored = client.get_object(Bucket=IMAGE_S3_RESTORE_BUCKET, Key=key)["Body"].read()
        if hashlib.sha256(restored).hexdigest() != digest:
            raise ImageStorageError("恢复演练 SHA-256 校验失败")
    except Exception as exc:  # noqa: BLE001
        try:
            client.delete_object(Bucket=IMAGE_S3_RESTORE_BUCKET, Key=key)
        except Exception as cleanup_exc:  # noqa: BLE001
            logger.warning("恢复演练失败后清理临时对象失败：%s", type(cleanup_exc).__name__)
        if isinstance(exc, ImageStorageError):
            raise
        raise ImageStorageError("独立恢复桶演练失败") from exc
    try:
        client.delete_object(Bucket=IMAGE_S3_RESTORE_BUCKET, Key=key)
    except Exception as exc:  # noqa: BLE001
        raise ImageStorageError("演练完成但临时对象清理失败") from exc
    return {"verified": True, "sha256": digest, "bytes": len(content)}
