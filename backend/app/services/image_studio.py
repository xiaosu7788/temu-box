"""生图工作台的本地任务、渠道和结果存储。

页面与后台共用这一层，避免把任务状态、归属校验和文件路径散落到路由里。
默认 fake 渠道用于本地闭环，openai-compatible 渠道只在管理员明确配置后启用。
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import io
import json
import logging
import os
import socket
import ssl
import threading
import urllib.error
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

from openpyxl import load_workbook  # noqa: F401  # 保持后端依赖按现有项目方式加载
from sqlalchemy import and_, func, or_, select

from app.config import IMAGE_RESULTS_DIR, IMAGE_UPLOADS_DIR, IMAGE_WORKER_ENABLED, IMAGE_STORAGE_MODE, REDIS_URL
from app.database import ImageAsset, ImageChannel, ImageJob, ImageJobAttempt, ImageJobBatch, ImageJobOutput, ImagePreset, ImageUpload, SessionLocal, User
from app.services import credential_cipher, image_queue, image_storage

logger = logging.getLogger("temubox.image_studio")

IMAGE_PROMPT_MAX = 8000
IMAGE_REFERENCE_MAX = 8
IMAGE_COUNT_MAX = 4
IMAGE_BATCH_MAX = 10
IMAGE_TIMEOUT_SECONDS = 20 * 60
IMAGE_DAILY_JOB_LIMIT = 20
IMAGE_ACTIVE_JOB_LIMIT = 2
IMAGE_MAX_STORAGE_BYTES_PER_USER = 256 * 1024 * 1024
IMAGE_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
IMAGE_REFERENCE_TOTAL_MAX_BYTES = 40 * 1024 * 1024
IMAGE_RESULT_MAX_BYTES = 20 * 1024 * 1024
IMAGE_UPSTREAM_RESPONSE_MAX_BYTES = 100 * 1024 * 1024
IMAGE_PRESET_NAME_MAX = 80
IMAGE_ALLOWED_MIME = {"image/png", "image/jpeg", "image/webp"}
IMAGE_FORMAT_MIME = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
IMAGE_MIME_SUFFIX = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
SYSTEM_PRESETS = (
    {
        "id": "system:realistic",
        "name": "写实摄影",
        "prompt": "写实摄影风格，真实材质与自然光影，构图清晰，细节丰富。",
        "negative_prompt": "模糊，失焦，低分辨率，过度锐化，失真",
    },
    {
        "id": "system:illustration",
        "name": "精致插画",
        "prompt": "精致商业插画，造型简洁，色彩协调，线条清晰，细节完整。",
        "negative_prompt": "模糊，杂乱构图，脏污色块，断裂线条，低分辨率",
    },
    {
        "id": "system:product",
        "name": "电商产品图",
        "prompt": "电商产品主图，主体完整居中，干净纯色背景，柔和棚拍布光，准确呈现产品材质与细节。",
        "negative_prompt": "水印，杂乱背景，主体裁切，错误结构，模糊，低分辨率",
    },
    {
        "id": "system:portrait",
        "name": "人物肖像",
        "prompt": "自然真实的人物肖像，表情放松，肤色自然，柔和光线，背景简洁。",
        "negative_prompt": "面部变形，五官错位，额外肢体，过度磨皮，模糊，低分辨率",
    },
    {
        "id": "system:poster",
        "name": "活动海报",
        "prompt": "商业活动海报视觉，主体突出，层次明确，色彩有吸引力，留出清晰的文字排版空间。",
        "negative_prompt": "文字乱码，元素拥挤，主体不清，低分辨率，模糊",
    },
)
_JOB_LOCK = threading.Lock()
_RUNNING: set[str] = set()


class ImageStudioError(ValueError):
    def __init__(self, message: str, code: str = "IMAGE_INVALID") -> None:
        super().__init__(message)
        self.code = code


def now() -> datetime:
    return datetime.now(timezone.utc)


def _json(value, fallback):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return fallback
    return parsed


def _safe_text(value: object, max_length: int) -> str:
    return str(value or "").strip()[:max_length]


def _sniff_image_mime(content: bytes) -> Optional[str]:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def _load_image_upload(owner_id: int, upload_id: str) -> dict:
    upload = get_upload(upload_id, owner_id)
    if not upload:
        raise ImageStudioError("参考图不存在或无权访问。", "IMAGE_REFERENCE_INVALID")
    try:
        content = image_storage.read_bytes(upload["path"])
    except Exception as exc:  # noqa: BLE001 - storage backends expose different SDK exceptions
        logger.warning("参考图对象读取失败：%s", type(exc).__name__)
        raise ImageStudioError("参考图内容暂时无法读取。", "IMAGE_REFERENCE_MISSING") from exc
    actual_mime = _sniff_image_mime(content)
    if len(content) > IMAGE_UPLOAD_MAX_BYTES or actual_mime != upload["mime"]:
        raise ImageStudioError("参考图格式或大小不受支持。", "IMAGE_REFERENCE_INVALID")
    return {
        "bytes": content,
        "mime": actual_mime,
        "filename": f"reference.{IMAGE_MIME_SUFFIX[actual_mime]}",
    }


def _load_job_images(owner_id: int, params: dict) -> tuple[list[dict], Optional[dict]]:
    references = [_load_image_upload(owner_id, upload_id) for upload_id in params.get("references", [])]
    mask_id = params.get("mask_upload_id")
    mask = _load_image_upload(owner_id, mask_id) if mask_id else None
    total_bytes = sum(len(reference["bytes"]) for reference in references)
    if mask:
        total_bytes += len(mask["bytes"])
    if total_bytes > IMAGE_REFERENCE_TOTAL_MAX_BYTES:
        raise ImageStudioError("参考图与遮罩合计不能超过 40 MB。", "IMAGE_REFERENCE_TOO_LARGE")
    if mask:
        mask["filename"] = f"mask.{IMAGE_MIME_SUFFIX[mask['mime']]}"
    return references, mask


def _normalize_size(value: object) -> str:
    raw = _safe_text(value, 32).lower() or "1:1"
    if raw in {"auto", "1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4"}:
        return raw
    if "x" in raw:
        left, right = raw.split("x", 1)
        if left.isdigit() and right.isdigit() and 256 <= int(left) <= 4096 and 256 <= int(right) <= 4096:
            return f"{int(left)}x{int(right)}"
    raise ImageStudioError("图片尺寸格式无效，请使用 1:1、16:9 或 1024x1024。", "IMAGE_SIZE_INVALID")


def normalize_request(payload: dict, policy: Optional[dict] = None) -> dict:
    if not isinstance(payload, dict):
        raise ImageStudioError("请求参数无效。")
    policy = policy or {}
    prompt = _safe_text(payload.get("prompt"), IMAGE_PROMPT_MAX)
    if not prompt:
        raise ImageStudioError("请输入提示词。", "IMAGE_PROMPT_REQUIRED")
    if len(prompt) > int(policy.get("prompt_max_length", IMAGE_PROMPT_MAX)):
        raise ImageStudioError("提示词超过长度限制。", "IMAGE_PROMPT_TOO_LONG")
    count = payload.get("count", 1)
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ImageStudioError("生成数量无效。", "IMAGE_COUNT_INVALID") from None
    max_count = min(IMAGE_COUNT_MAX, int(policy.get("max_images_per_job", IMAGE_COUNT_MAX)))
    if count < 1 or count > max_count:
        raise ImageStudioError(f"单次生成数量必须在 1–{max_count} 张之间。", "IMAGE_COUNT_INVALID")
    raw_refs = payload.get("references") or payload.get("reference_upload_ids") or []
    if not isinstance(raw_refs, list):
        raw_refs = []
    references = [str(item).strip() for item in raw_refs if str(item).strip()]
    if len(references) > min(IMAGE_REFERENCE_MAX, int(policy.get("reference_max_count", IMAGE_REFERENCE_MAX))):
        raise ImageStudioError("参考图数量超过限制。", "IMAGE_REFERENCE_LIMIT")
    quality = _safe_text(payload.get("quality"), 16) or "auto"
    if quality not in {"auto", "low", "medium", "high"}:
        raise ImageStudioError("画质参数无效。", "IMAGE_QUALITY_INVALID")
    output_format = _safe_text(payload.get("output_format"), 8) or "png"
    if output_format not in IMAGE_FORMAT_MIME:
        raise ImageStudioError("输出格式仅支持 png、jpeg、webp。", "IMAGE_FORMAT_INVALID")
    return {
        "prompt": prompt,
        "negative_prompt": _safe_text(payload.get("negative_prompt"), 4000),
        "model": _safe_text(payload.get("model"), 200),
        "size": _normalize_size(payload.get("size")),
        "quality": quality,
        "output_format": output_format,
        "count": count,
        "references": references,
        "mask_upload_id": _safe_text(payload.get("mask_upload_id"), 64) or None,
    }


def _dimensions(size: str) -> tuple[int, int]:
    if "x" in size:
        width, height = (int(item) for item in size.split("x", 1))
        return min(width, 1024), min(height, 1024)
    if size in {"9:16", "2:3", "3:4"}:
        return 512, 768
    if size in {"16:9", "3:2", "4:3"}:
        return 768, 512
    return 512, 512


def _png_chunk(name: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(name + payload) & 0xFFFFFFFF
    return len(payload).to_bytes(4, "big") + name + payload + crc.to_bytes(4, "big")


def _fake_png(width: int, height: int, prompt: str, index: int) -> bytes:
    seed = int(hashlib.sha256(f"{prompt}:{index}".encode()).hexdigest()[:8], 16)
    base = ((seed >> 16) & 0xFF, (seed >> 8) & 0xFF, seed & 0xFF)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            wave = int(28 * ((x / max(width, 1)) + (y / max(height, 1))))
            raw.extend((min(255, base[0] + wave), min(255, base[1] + wave // 2), min(255, base[2] + wave // 3)))
    header = b"\x89PNG\r\n\x1a\n"
    ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes((8, 2, 0, 0, 0))
    return header + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw))) + _png_chunk(b"IEND", b"")


def _read_png_size(data: bytes) -> tuple[int | None, int | None]:
    if len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return None, None


def _channel_dict(row: ImageChannel, include_secret: bool = False) -> dict:
    result = {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "base_url": row.base_url or "",
        "model": row.model,
        "enabled": bool(row.enabled),
        "priority": row.priority,
        "health_status": row.health_status,
        "consecutive_failures": row.consecutive_failures,
        "last_error": row.last_error or "",
        "last_probe_at": row.last_probe_at.isoformat() if row.last_probe_at else None,
        "last_probe_ok": row.last_probe_ok,
        "last_probe_message": row.last_probe_message or "",
        "has_api_key": bool(row.api_key_ciphertext),
    }
    if include_secret and row.api_key_ciphertext:
        try:
            result["api_key"] = credential_cipher.decrypt(row.api_key_ciphertext)
        except credential_cipher.CredentialError:
            result["api_key"] = ""
    return result


def _preset_dict(row: ImagePreset) -> dict:
    return {
        "id": row.id,
        "system": False,
        "name": row.name,
        "prompt": row.prompt or "",
        "negative_prompt": row.negative_prompt or "",
        "model": row.model or "",
        "size": row.size or "1:1",
        "quality": row.quality or "auto",
        "output_format": row.output_format or "png",
        "count": int(row.count or 1),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _normalize_preset(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ImageStudioError("预设参数无效。", "IMAGE_PRESET_INVALID")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ImageStudioError("请输入预设名称。", "IMAGE_PRESET_NAME_REQUIRED")
    if len(name) > IMAGE_PRESET_NAME_MAX:
        raise ImageStudioError(f"预设名称不能超过 {IMAGE_PRESET_NAME_MAX} 个字符。", "IMAGE_PRESET_NAME_TOO_LONG")
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise ImageStudioError("请输入提示词后再保存预设。", "IMAGE_PROMPT_REQUIRED")
    if len(prompt) > IMAGE_PROMPT_MAX:
        raise ImageStudioError("提示词超过长度限制。", "IMAGE_PROMPT_TOO_LONG")
    normalized = normalize_request({
        "prompt": prompt,
        "negative_prompt": payload.get("negative_prompt"),
        "model": payload.get("model"),
        "size": payload.get("size"),
        "quality": payload.get("quality"),
        "output_format": payload.get("output_format"),
        "count": payload.get("count", 1),
        # 预设只保存生成参数，不能把历史上传对象带入后续任务。
        "references": [],
        "mask_upload_id": None,
    })
    return {"name": name, **{key: normalized[key] for key in (
        "prompt", "negative_prompt", "model", "size", "quality", "output_format", "count",
    )}}


def list_presets(owner_id: int) -> list[dict]:
    with SessionLocal() as session:
        rows = session.scalars(
            select(ImagePreset)
            .where(ImagePreset.owner_id == int(owner_id))
            .order_by(ImagePreset.updated_at.desc(), ImagePreset.created_at.desc())
        ).all()
        system_presets = [
            {
                "id": preset["id"],
                "system": True,
                "name": preset["name"],
                "prompt": preset["prompt"],
                "negative_prompt": preset["negative_prompt"],
                "model": "",
                "size": "1:1",
                "quality": "auto",
                "output_format": "png",
                "count": 1,
                "created_at": None,
                "updated_at": None,
            }
            for preset in SYSTEM_PRESETS
        ]
        return system_presets + [_preset_dict(row) for row in rows]


def save_preset(owner_id: int, payload: dict, preset_id: Optional[str] = None) -> dict:
    normalized = _normalize_preset(payload)
    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        row = session.get(ImagePreset, preset_id) if preset_id else None
        if preset_id and row is None:
            raise ImageStudioError("生图预设不存在。", "IMAGE_PRESET_NOT_FOUND")
        if row is not None and row.owner_id != int(owner_id):
            raise ImageStudioError("生图预设不存在。", "IMAGE_PRESET_NOT_FOUND")
        duplicate = session.scalar(select(ImagePreset).where(
            ImagePreset.owner_id == int(owner_id),
            ImagePreset.name == normalized["name"],
            ImagePreset.id != preset_id if preset_id else True,
        ))
        if duplicate is not None:
            raise ImageStudioError("已有同名生图预设，请换一个名称。", "IMAGE_PRESET_NAME_EXISTS")
        if row is None:
            row = ImagePreset(id=uuid.uuid4().hex, owner_id=int(owner_id), **normalized)
            session.add(row)
        else:
            for key, value in normalized.items():
                setattr(row, key, value)
            row.updated_at = now()
        session.flush()
        return _preset_dict(row)


def delete_preset(preset_id: str, owner_id: int) -> bool:
    with SessionLocal.begin() as session:
        row = session.get(ImagePreset, preset_id)
        if row is None or row.owner_id != int(owner_id):
            return False
        session.delete(row)
        return True


def list_channels() -> list[dict]:
    with SessionLocal() as session:
        rows = session.query(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at).all()
        return [_channel_dict(row) for row in rows]


def availability() -> dict:
    channels = list_channels()
    enabled = [row for row in channels if row["enabled"] and row["health_status"] != "disabled"]
    if not enabled:
        return {"configured": False, "reason": "管理员尚未配置生图渠道。", "channels": channels}
    primary = enabled[0]
    return {
        "configured": True,
        "provider": primary["provider"],
        "model": primary["model"],
        "models": [primary["model"]],
        "channels": channels,
        "policy": {
            "daily_jobs": IMAGE_DAILY_JOB_LIMIT,
            "max_active_jobs": IMAGE_ACTIVE_JOB_LIMIT,
            "max_images_per_job": IMAGE_COUNT_MAX,
            "max_storage_bytes": IMAGE_MAX_STORAGE_BYTES_PER_USER,
            "prompt_max_length": IMAGE_PROMPT_MAX,
            "reference_max_count": IMAGE_REFERENCE_MAX,
        },
    }


def usage(owner_id: int) -> dict:
    day_start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    with SessionLocal() as session:
        jobs_created, batch_reservations = _daily_job_usage(session, owner_id, day_start)
        active_count = _active_job_count(session, owner_id)
        storage_bytes = int(session.scalar(
            select(func.coalesce(func.sum(ImageAsset.bytes), 0)).where(
                ImageAsset.owner_id == int(owner_id),
                ImageAsset.deleted_at.is_(None),
            )
        ) or 0)
        daily_used = jobs_created + batch_reservations
        return {
            "daily_used": daily_used,
            "daily_limit": IMAGE_DAILY_JOB_LIMIT,
            "active_jobs": active_count,
            "active_limit": IMAGE_ACTIVE_JOB_LIMIT,
            "storage_bytes": storage_bytes,
            "storage_limit_bytes": IMAGE_MAX_STORAGE_BYTES_PER_USER,
        }


def _lock_owner(session, owner_id: int) -> None:
    owner = session.scalar(select(User.id).where(User.id == int(owner_id)).with_for_update())
    if owner is None:
        raise ImageStudioError("用户不存在。", "IMAGE_USER_NOT_FOUND")


def _daily_job_usage(session, owner_id: int, day_start: datetime) -> tuple[int, int]:
    jobs_created = int(session.scalar(
        select(func.count()).select_from(ImageJob).where(
            ImageJob.owner_id == int(owner_id),
            ImageJob.created_at >= day_start,
        )
    ) or 0)
    reservations = 0
    batches = session.scalars(select(ImageJobBatch).where(
        ImageJobBatch.owner_id == int(owner_id),
        ImageJobBatch.status.in_(("active", "paused", "failed")),
        ImageJobBatch.created_at >= day_start,
    )).all()
    for batch in batches:
        prompts = _json(batch.prompts_json, [])
        reservations += max(0, len(prompts) - batch.next_index)
    return jobs_created, reservations


def _check_submission_limits(session, owner_id: int, *, daily_jobs: int, active_jobs: int) -> None:
    _lock_owner(session, owner_id)
    day_start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    jobs_created, batch_reservations = _daily_job_usage(session, owner_id, day_start)
    if jobs_created + batch_reservations + daily_jobs > IMAGE_DAILY_JOB_LIMIT:
        raise ImageStudioError(
            f"每日最多提交 {IMAGE_DAILY_JOB_LIMIT} 个生图任务，包含尚未调度的批次提示词。",
            "IMAGE_DAILY_LIMIT",
        )
    active_count = int(session.scalar(
        select(func.count()).select_from(ImageJob).where(
            ImageJob.owner_id == int(owner_id),
            ImageJob.deleted_at.is_(None),
            ImageJob.status.in_(("queued", "running")),
        )
    ) or 0)
    if active_count + active_jobs > IMAGE_ACTIVE_JOB_LIMIT:
        raise ImageStudioError(
            f"同时最多运行 {IMAGE_ACTIVE_JOB_LIMIT} 个生图任务，请等待当前任务完成。",
            "IMAGE_CONCURRENCY_LIMIT",
        )
    used_bytes = int(session.scalar(
        select(func.coalesce(func.sum(ImageAsset.bytes), 0)).where(
            ImageAsset.owner_id == int(owner_id),
            ImageAsset.deleted_at.is_(None),
        )
    ) or 0)
    if used_bytes >= IMAGE_MAX_STORAGE_BYTES_PER_USER:
        raise ImageStudioError("生图结果存储空间已达上限，请先删除部分结果。", "IMAGE_STORAGE_QUOTA")


def _active_job_count(session, owner_id: int) -> int:
    return int(session.scalar(
        select(func.count()).select_from(ImageJob).where(
            ImageJob.owner_id == int(owner_id),
            ImageJob.deleted_at.is_(None),
            ImageJob.status.in_(("queued", "running")),
        )
    ) or 0)


def save_channel(payload: dict, channel_id: Optional[str] = None) -> dict:
    name = _safe_text(payload.get("name"), 120)
    provider = _safe_text(payload.get("provider"), 32) or "fake"
    if not name or provider not in {"fake", "openai-compatible"}:
        raise ImageStudioError("渠道名称或类型无效。")
    base_url = _safe_text(payload.get("base_url"), 1024)
    if provider == "openai-compatible" and not base_url.startswith(("http://", "https://")):
        raise ImageStudioError("OpenAI-compatible 渠道必须配置 http(s) Base URL。")
    model = _safe_text(payload.get("model"), 200) or "temu-box-demo"
    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id) if channel_id else None
        if row is None:
            row = ImageChannel(id=uuid.uuid4().hex, name=name, provider=provider, base_url=base_url or None, model=model)
            session.add(row)
        else:
            row.name, row.provider, row.base_url, row.model = name, provider, base_url or None, model
        row.enabled = bool(payload.get("enabled", True))
        row.priority = max(0, min(10000, int(payload.get("priority", row.priority or 100))))
        if payload.get("api_key"):
            if not credential_cipher.enabled():
                raise ImageStudioError("未配置 CREDENTIAL_KEY，无法保存渠道密钥。", "IMAGE_KEY_UNAVAILABLE")
            row.api_key_ciphertext = credential_cipher.encrypt(str(payload["api_key"]))
        row.updated_at = now()
        session.flush()
        return _channel_dict(row)


def delete_channel(channel_id: str) -> bool:
    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id)
        if not row:
            return False
        session.delete(row)
        return True


def set_channel_enabled(channel_id: str, enabled: bool) -> dict:
    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id)
        if not row:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        row.enabled = bool(enabled)
        row.updated_at = now()
        return _channel_dict(row)


def _choose_channel(session) -> ImageChannel:
    row = session.query(ImageChannel).filter(ImageChannel.enabled.is_(True), ImageChannel.health_status != "disabled").order_by(ImageChannel.priority, ImageChannel.created_at).first()
    if not row:
        raise ImageStudioError("管理员尚未配置生图渠道。", "IMAGE_CHANNEL_UNAVAILABLE")
    return row


def _job_dict(session, row: ImageJob) -> dict:
    assets = session.query(ImageAsset).filter(ImageAsset.job_id == row.id, ImageAsset.deleted_at.is_(None)).order_by(ImageAsset.sort_order).all()
    outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id).order_by(ImageJobOutput.request_index)).all()
    output_by_index = {output.request_index: output for output in outputs}
    asset_by_index = {asset.sort_order: asset for asset in assets}
    output_slots = []
    for index in range(row.requested_images or 1):
        output = output_by_index.get(index)
        asset = asset_by_index.get(index)
        if output:
            output_slots.append({
                "request_index": index,
                "status": output.status,
                "asset_id": output.asset_id,
                "error_message": output.error_message,
            })
        else:
            output_status = "succeeded" if asset else "cancelled" if row.status == "cancelled" else "failed" if row.status in {"failed", "timed_out", "succeeded"} else "pending"
            output_error = row.error_message if row.status in {"failed", "timed_out"} else "上游未返回该图片。" if row.status == "succeeded" and not asset else None
            output_slots.append({
                "request_index": index,
                "status": output_status,
                "asset_id": asset.id if asset else None,
                "error_message": output_error,
            })
    return {
        "id": row.id,
        "status": row.status,
        "stage": row.status,
        "prompt": row.prompt,
        "negative_prompt": row.negative_prompt or "",
        "params": _json(row.params_json, {}),
        "provider": row.provider,
        "channel_id": row.channel_id,
        "model": row.model,
        "requested_images": row.requested_images,
        "progress": row.progress,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "retry_of_id": row.retry_of_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "outputs": output_slots,
        "assets": [
            {"id": asset.id, "url": f"/api/images/{asset.id}", "mime": asset.mime, "bytes": asset.bytes, "width": asset.width, "height": asset.height, "sort_order": asset.sort_order, "actual_params": _json(asset.actual_params_json, {}), "revised_prompt": asset.revised_prompt}
            for asset in assets
        ],
    }


def _batch_dict(session, batch: ImageJobBatch) -> dict:
    job_ids = session.scalars(
        select(ImageJob.id)
        .where(ImageJob.owner_id == batch.owner_id, ImageJob.params_json.like(f'%"batch_id": "{batch.id}"%'), ImageJob.deleted_at.is_(None))
    ).all()
    jobs = [session.get(ImageJob, job_id) for job_id in job_ids]
    jobs = [job for job in jobs if job is not None]
    jobs.sort(key=lambda job: int(_json(job.params_json, {}).get("batch_index", 0)))
    prompts = _json(batch.prompts_json, [])
    return {
        "id": batch.id,
        "status": batch.status,
        "prompts": prompts,
        "prompt_counts": _json(batch.prompt_counts_json, []),
        "next_index": batch.next_index,
        "created_jobs": batch.created_jobs,
        "completed_jobs": batch.completed_jobs,
        "last_error": batch.last_error,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "updated_at": batch.updated_at.isoformat() if batch.updated_at else None,
        "finished_at": batch.finished_at.isoformat() if batch.finished_at else None,
        "jobs": [_job_dict(session, job) for job in jobs],
    }


def _create_next_batch_job(session, batch: ImageJobBatch) -> Optional[str]:
    prompts = _json(batch.prompts_json, [])
    counts = _json(batch.prompt_counts_json, [])
    if _active_job_count(session, batch.owner_id) >= IMAGE_ACTIVE_JOB_LIMIT:
        return None
    if batch.status != "active" or batch.next_index >= len(prompts):
        if batch.next_index >= len(prompts) and batch.status == "active":
            batch.status, batch.finished_at, batch.updated_at = "completed", now(), now()
        return None
    index = batch.next_index
    params = _json(batch.params_json, {})
    params["prompt"] = prompts[index]
    params["count"] = counts[index] if index < len(counts) else params.get("count", 1)
    normalized = normalize_request(params)
    channel = _choose_channel(session)
    job_id = uuid.uuid4().hex
    normalized.update({"batch_id": batch.id, "batch_index": index + 1, "batch_size": len(prompts)})
    session.add(ImageJob(
        id=job_id,
        owner_id=batch.owner_id,
        request_key=f"batch:{batch.id}:{index}",
        prompt=normalized["prompt"],
        negative_prompt=normalized["negative_prompt"],
        params_json=json.dumps(normalized, ensure_ascii=False),
        provider=channel.provider,
        channel_id=channel.id,
        model=normalized["model"] or channel.model,
        requested_images=normalized["count"],
        progress=0,
    ))
    for request_index in range(normalized["count"]):
        session.add(ImageJobOutput(id=uuid.uuid4().hex, job_id=job_id, request_index=request_index))
    session.flush()
    batch.next_index += 1
    batch.created_jobs += 1
    batch.updated_at = now()
    return job_id


def _advance_batch_after_job(session, job: ImageJob) -> Optional[str]:
    params = _json(job.params_json, {})
    batch_id = params.get("batch_id")
    if not batch_id:
        return None
    batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update())
    if batch is None or batch.status in {"cancelled", "completed"}:
        return None
    batch.completed_jobs += 1
    prompts = _json(batch.prompts_json, [])
    if batch.status == "active" and batch.next_index >= len(prompts):
        batch.status, batch.finished_at, batch.updated_at = "completed", now(), now()
    return None


def _schedule_pending_batches(session, owner_id: int) -> list[str]:
    session.flush()
    _lock_owner(session, owner_id)
    scheduled_job_ids: list[str] = []
    batch_ids = session.scalars(select(ImageJobBatch.id).where(
        ImageJobBatch.owner_id == int(owner_id),
        ImageJobBatch.status == "active",
    ).order_by(ImageJobBatch.created_at)).all()
    for batch_id in batch_ids:
        if _active_job_count(session, owner_id) >= IMAGE_ACTIVE_JOB_LIMIT:
            break
        batch = session.scalar(select(ImageJobBatch).where(
            ImageJobBatch.id == batch_id,
            ImageJobBatch.status == "active",
        ).with_for_update())
        if batch is None:
            continue
        has_active_job = session.scalar(select(ImageJob.id).where(
            ImageJob.owner_id == int(owner_id),
            ImageJob.params_json.like(f'%"batch_id": "{batch.id}"%'),
            ImageJob.status.in_(("queued", "running")),
            ImageJob.deleted_at.is_(None),
        ).limit(1))
        if has_active_job:
            continue
        try:
            job_id = _create_next_batch_job(session, batch)
        except ImageStudioError as exc:
            batch.status, batch.last_error, batch.finished_at, batch.updated_at = "failed", str(exc)[:500], now(), now()
            continue
        if job_id:
            scheduled_job_ids.append(job_id)
            session.flush()
    return scheduled_job_ids


def _wake_job(job_id: Optional[str]) -> None:
    if not job_id:
        return
    if IMAGE_WORKER_ENABLED and REDIS_URL:
        image_queue.enqueue(job_id)
    else:
        _spawn(job_id)


def _wake_jobs(job_ids: list[str]) -> None:
    for job_id in job_ids:
        _wake_job(job_id)


def _ensure_job_outputs(session, job: ImageJob) -> None:
    existing = set(session.scalars(select(ImageJobOutput.request_index).where(ImageJobOutput.job_id == job.id)).all())
    for request_index in range(job.requested_images or 1):
        if request_index not in existing:
            session.add(ImageJobOutput(id=uuid.uuid4().hex, job_id=job.id, request_index=request_index))


def _cancel_job_row(session, job: ImageJob) -> None:
    job.status, job.progress, job.finished_at, job.updated_at = "cancelled", 100, now(), now()
    job.worker_id, job.lease_until = None, None
    attempts = session.scalars(select(ImageJobAttempt).where(ImageJobAttempt.job_id == job.id, ImageJobAttempt.status == "running")).all()
    for attempt in attempts:
        attempt.status, attempt.last_upstream_status, attempt.finished_at, attempt.updated_at = "cancelled", "cancelled", now(), now()
    outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == job.id, ImageJobOutput.status == "pending")).all()
    for output in outputs:
        output.status, output.error_message, output.updated_at = "cancelled", "任务已取消。", now()


def create_batch(owner_id: int, payload: dict, request_key: str = "") -> dict:
    prompts = payload.get("prompts")
    if not isinstance(prompts, list):
        raise ImageStudioError("批量提示词格式无效。", "IMAGE_BATCH_INVALID")
    prompts = [_safe_text(item, IMAGE_PROMPT_MAX) for item in prompts]
    prompts = [item for item in prompts if item]
    if not prompts or len(prompts) > IMAGE_BATCH_MAX:
        raise ImageStudioError(f"批量提示词必须为 1–{IMAGE_BATCH_MAX} 条。", "IMAGE_BATCH_INVALID")
    counts = payload.get("prompt_counts") or [payload.get("count", 1)] * len(prompts)
    if not isinstance(counts, list) or len(counts) != len(prompts):
        raise ImageStudioError("批量张数与提示词数量不一致。", "IMAGE_BATCH_INVALID")
    common = {key: value for key, value in payload.items() if key not in {"prompts", "prompt_counts", "prompt"}}
    normalized_requests = [normalize_request({**common, "prompt": prompt, "count": count}) for prompt, count in zip(prompts, counts)]
    prompt_counts = [item["count"] for item in normalized_requests]
    normalized = dict(normalized_requests[0])
    normalized.pop("prompt")
    normalized.pop("count")
    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        if request_key:
            previous = session.scalar(select(ImageJobBatch).where(ImageJobBatch.owner_id == int(owner_id), ImageJobBatch.request_key == request_key))
            if previous:
                return _batch_dict(session, previous)
        _check_submission_limits(session, owner_id, daily_jobs=len(prompts), active_jobs=0)
        batch = ImageJobBatch(
            id=uuid.uuid4().hex,
            owner_id=int(owner_id),
            request_key=request_key[:160],
            status="active",
            prompts_json=json.dumps(prompts, ensure_ascii=False),
            params_json=json.dumps(normalized, ensure_ascii=False),
            prompt_counts_json=json.dumps(prompt_counts),
        )
        session.add(batch)
        session.flush()
        scheduled_job_ids = _schedule_pending_batches(session, owner_id)
        result = _batch_dict(session, batch)
    _wake_jobs(scheduled_job_ids)
    return result


def get_batch(batch_id: Optional[str], owner_id: int) -> Optional[dict]:
    with SessionLocal() as session:
        statement = select(ImageJobBatch).where(ImageJobBatch.owner_id == int(owner_id))
        if batch_id:
            statement = statement.where(ImageJobBatch.id == batch_id)
        else:
            statement = statement.order_by(ImageJobBatch.created_at.desc()).limit(1)
        batch = session.scalar(statement)
        return _batch_dict(session, batch) if batch else None


def control_batch(batch_id: str, owner_id: int, action: str) -> dict:
    if action not in {"pause", "resume", "cancel"}:
        raise ImageStudioError("批次操作无效。", "IMAGE_BATCH_ACTION_INVALID")
    if action == "cancel":
        # 先提交批次取消，再处理活动任务，避免与 Worker 的「任务行 → 批次行」锁序反转。
        with SessionLocal.begin() as session:
            _lock_owner(session, owner_id)
            batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id, ImageJobBatch.owner_id == int(owner_id)).with_for_update())
            if batch is None:
                raise ImageStudioError("生图批次不存在。", "IMAGE_BATCH_NOT_FOUND")
            if batch.status in {"active", "paused", "failed"}:
                batch.status, batch.finished_at, batch.updated_at = "cancelled", now(), now()

        with SessionLocal.begin() as session:
            _lock_owner(session, owner_id)
            related_jobs = session.query(ImageJob).filter(
                ImageJob.owner_id == int(owner_id),
                ImageJob.params_json.like(f'%"batch_id": "{batch_id}"%'),
                ImageJob.status.in_(("queued", "running")),
                ImageJob.deleted_at.is_(None),
            ).with_for_update().all()
            for job in related_jobs:
                _cancel_job_row(session, job)
            scheduled_job_ids = _schedule_pending_batches(session, owner_id)
            batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id, ImageJobBatch.owner_id == int(owner_id)))
            result = _batch_dict(session, batch)
        _wake_jobs(scheduled_job_ids)
        return result

    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id, ImageJobBatch.owner_id == int(owner_id)).with_for_update())
        if batch is None:
            raise ImageStudioError("生图批次不存在。", "IMAGE_BATCH_NOT_FOUND")
        if action == "pause" and batch.status == "active":
            batch.status = "paused"
        elif action == "resume" and batch.status in {"paused", "failed"}:
            batch.status, batch.last_error = "active", None
        batch.updated_at = now()
        if action == "resume":
            scheduled_job_ids = _schedule_pending_batches(session, owner_id)
        else:
            scheduled_job_ids = []
        result = _batch_dict(session, batch)
    _wake_jobs(scheduled_job_ids)
    return result


def get_job(job_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            return None
        return _job_dict(session, row)


def _encode_job_cursor(row: ImageJob) -> str:
    value = f"{row.created_at.isoformat()}\n{row.id}".encode("utf-8")
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode_job_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        created_at_text, job_id = decoded.split("\n", 1)
        created_at = datetime.fromisoformat(created_at_text)
        if not job_id:
            raise ValueError("empty job id")
        return created_at, job_id
    except (ValueError, UnicodeError) as exc:
        raise ImageStudioError("任务历史游标无效。", "IMAGE_CURSOR_INVALID") from exc


def list_jobs(
    owner_id: Optional[int] = None,
    query: str = "",
    status: str = "",
    limit: int = 40,
    cursor: Optional[str] = None,
) -> dict:
    with SessionLocal() as session:
        statement = session.query(ImageJob).filter(ImageJob.deleted_at.is_(None))
        if owner_id is not None:
            statement = statement.filter(ImageJob.owner_id == int(owner_id))
        if status:
            statement = statement.filter(ImageJob.status == status)
        if query:
            like = f"%{query.strip()}%"
            statement = statement.filter(ImageJob.prompt.like(like) | ImageJob.id.like(like) | ImageJob.model.like(like))
        total = statement.order_by(None).count()
        if cursor:
            created_at, job_id = _decode_job_cursor(cursor)
            statement = statement.filter(or_(
                ImageJob.created_at < created_at,
                and_(ImageJob.created_at == created_at, ImageJob.id < job_id),
            ))
        bounded_limit = max(1, min(int(limit), 200))
        rows = statement.order_by(ImageJob.created_at.desc(), ImageJob.id.desc()).limit(bounded_limit + 1).all()
        has_more = len(rows) > bounded_limit
        page = rows[:bounded_limit]
        next_cursor = _encode_job_cursor(page[-1]) if has_more and page else None
        return {
            "items": [_job_dict(session, row) for row in page],
            "total": total,
            "next_cursor": next_cursor,
            "synced_at": now().isoformat(),
        }


def list_attempts(query: str = "", status: str = "", limit: int = 100, offset: int = 0) -> dict:
    statement = select(ImageJobAttempt, ImageJob, User.username).join(
        ImageJob, ImageJob.id == ImageJobAttempt.job_id
    ).outerjoin(User, User.id == ImageJob.owner_id)
    if status:
        statement = statement.where(ImageJobAttempt.status == status)
    if query:
        like = f"%{query.strip()}%"
        statement = statement.where(or_(
            ImageJobAttempt.id.like(like),
            ImageJobAttempt.job_id.like(like),
            ImageJobAttempt.provider_task_id.like(like),
            ImageJobAttempt.worker_id.like(like),
            ImageJob.prompt.like(like),
            User.username.like(like),
        ))
    bounded_limit = max(1, min(int(limit), 200))
    bounded_offset = max(0, int(offset))
    with SessionLocal() as session:
        total = int(session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        rows = session.execute(
            statement.order_by(ImageJobAttempt.created_at.desc(), ImageJobAttempt.attempt_no.desc())
            .offset(bounded_offset)
            .limit(bounded_limit)
        ).all()
        return {
            "items": [
                {
                    "id": attempt.id,
                    "job_id": attempt.job_id,
                    "job_status": job.status,
                    "prompt": job.prompt,
                    "owner_id": job.owner_id,
                    "username": username or "",
                    "attempt_no": attempt.attempt_no,
                    "status": attempt.status,
                    "provider": attempt.provider,
                    "channel_id": attempt.channel_id,
                    "model": attempt.model,
                    "provider_task_id": attempt.provider_task_id,
                    "worker_id": attempt.worker_id,
                    "last_upstream_status": attempt.last_upstream_status,
                    "error_code": attempt.error_code,
                    "error_message": attempt.error_message,
                    "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
                    "finished_at": attempt.finished_at.isoformat() if attempt.finished_at else None,
                    "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
                }
                for attempt, job, username in rows
            ],
            "total": total,
            "limit": bounded_limit,
            "offset": bounded_offset,
        }


def create_job(owner_id: int, payload: dict, request_key: str = "", retry_of_id: Optional[str] = None) -> dict:
    normalized = normalize_request(payload)
    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        if request_key:
            existing = session.query(ImageJob).filter(ImageJob.owner_id == owner_id, ImageJob.request_key == request_key, ImageJob.deleted_at.is_(None)).first()
            if existing:
                return _job_dict(session, existing)
        _check_submission_limits(session, owner_id, daily_jobs=1, active_jobs=1)
        channel = _choose_channel(session)
        job = ImageJob(
            id=uuid.uuid4().hex,
            owner_id=int(owner_id),
            request_key=request_key[:160],
            prompt=normalized["prompt"],
            negative_prompt=normalized["negative_prompt"],
            params_json=json.dumps(normalized, ensure_ascii=False),
            provider=channel.provider,
            channel_id=channel.id,
            model=normalized["model"] or channel.model,
            requested_images=normalized["count"],
            progress=0,
            retry_of_id=retry_of_id,
        )
        session.add(job)
        session.flush()
        for request_index in range(normalized["count"]):
            session.add(ImageJobOutput(id=uuid.uuid4().hex, job_id=job.id, request_index=request_index))
        result = _job_dict(session, job)
    if IMAGE_WORKER_ENABLED and REDIS_URL:
        image_queue.enqueue(job.id)
    else:
        _spawn(job.id)
    return result


def _spawn(job_id: str) -> None:
    with _JOB_LOCK:
        if job_id in _RUNNING:
            return
        _RUNNING.add(job_id)
    thread = threading.Thread(target=_run_job, args=(job_id,), daemon=True, name=f"image-job-{job_id[:8]}")
    thread.start()


def _run_job(job_id: str, claimed: bool = False) -> None:
    attempt_id: str | None = None
    scheduled_batch_job_ids: list[str] = []
    try:
        with SessionLocal.begin() as session:
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not row or row.deleted_at or row.status == "cancelled":
                return
            if row.status not in {"queued", "running"}:
                return
            if (claimed and row.status != "running") or (not claimed and row.status != "queued"):
                return
            if not claimed:
                row.status, row.progress, row.started_at, row.updated_at = "running", 10, row.started_at or now(), now()
            _ensure_job_outputs(session, row)
            channel = session.get(ImageChannel, row.channel_id) if row.channel_id else None
            params = _json(row.params_json, {})
            previous_attempt = session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == row.id).order_by(ImageJobAttempt.attempt_no.desc()).first()
            attempt = ImageJobAttempt(
                id=uuid.uuid4().hex,
                job_id=row.id,
                attempt_no=(previous_attempt.attempt_no + 1 if previous_attempt else 1),
                provider=row.provider,
                channel_id=row.channel_id,
                model=row.model,
                request_fingerprint=hashlib.sha256(row.params_json.encode()).hexdigest(),
                worker_id=row.worker_id,
                started_at=now(),
                updated_at=now(),
            )
            session.add(attempt)
            session.flush()
            attempt_id = attempt.id
        if channel is None:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        if channel.provider == "fake":
            outputs = [("image/png", _fake_png(*_dimensions(params.get("size", "1:1")), params.get("prompt", ""), index)) for index in range(int(params.get("count", 1)))]
        else:
            references, mask = _load_job_images(row.owner_id, params)
            outputs = _openai_outputs(channel, params, references, mask)
        if not any(outputs):
            raise ImageStudioError("上游没有返回图片。", "IMAGE_UPSTREAM_EMPTY")
        if claimed:
            image_queue.heartbeat(job_id)
        with SessionLocal.begin() as session:
            owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
            if owner_id is None:
                return
            _lock_owner(session, owner_id)
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not row or row.deleted_at or row.status == "cancelled":
                return
            used_storage_bytes = int(session.scalar(
                select(func.coalesce(func.sum(ImageAsset.bytes), 0)).where(
                    ImageAsset.owner_id == row.owner_id,
                    ImageAsset.deleted_at.is_(None),
                )
            ) or 0)
            saved_count = 0
            storage_quota_hit = False
            for index, output_data in enumerate(outputs[:row.requested_images]):
                if output_data is None:
                    output = session.scalar(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.request_index == index).with_for_update())
                    if output:
                        output.status, output.error_message, output.updated_at = "failed", "上游未返回该图片。", now()
                    continue
                mime, content = output_data
                if used_storage_bytes + len(content) > IMAGE_MAX_STORAGE_BYTES_PER_USER:
                    output = session.scalar(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.request_index == index).with_for_update())
                    if output:
                        output.status, output.error_message, output.updated_at = "failed", "生图结果存储空间已达上限。", now()
                    storage_quota_hit = True
                    continue
                asset_id = uuid.uuid4().hex
                suffix = mime.split("/")[-1].replace("jpeg", "jpg")
                path = image_storage.put_bytes(image_storage.object_key("results", suffix), content, mime)
                used_storage_bytes += len(content)
                saved_count += 1
                width, height = _read_png_size(content)
                session.add(ImageAsset(id=asset_id, owner_id=row.owner_id, job_id=row.id, storage_key=path, mime=mime, bytes=len(content), width=width, height=height, actual_params_json=json.dumps(params, ensure_ascii=False), sort_order=index))
                output = session.scalar(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.request_index == index).with_for_update())
                if output:
                    output.status, output.asset_id, output.updated_at = "succeeded", asset_id, now()
            session.flush()
            pending_outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.status == "pending")).all()
            for output in pending_outputs:
                output.status, output.error_message, output.updated_at = "failed", "上游未返回该图片。", now()
            if storage_quota_hit and saved_count == 0:
                row.status, row.progress, row.error_code, row.error_message = "failed", 100, "IMAGE_STORAGE_QUOTA", "生图结果存储空间已达上限，请先删除部分结果。"
            else:
                row.status, row.progress = "succeeded", 100
                if storage_quota_hit:
                    row.error_code, row.error_message = "IMAGE_STORAGE_QUOTA", "部分图片因生图结果存储空间不足而未保存。"
            row.finished_at, row.updated_at, row.worker_id, row.lease_until = now(), now(), None, None
            if attempt_id:
                attempt = session.get(ImageJobAttempt, attempt_id)
                if attempt:
                    attempt.status, attempt.finished_at, attempt.updated_at, attempt.last_upstream_status = "succeeded", now(), now(), "succeeded"
                    if storage_quota_hit and saved_count == 0:
                        attempt.status, attempt.error_code, attempt.error_message = "failed", "IMAGE_STORAGE_QUOTA", row.error_message
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
    except Exception as exc:  # noqa: BLE001 - task failures are persisted for the user
        logger.exception("image job failed: %s", job_id)
        with SessionLocal.begin() as session:
            owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
            if owner_id is None:
                return
            _lock_owner(session, owner_id)
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if row and not row.deleted_at and row.status != "cancelled":
                row.status, row.progress, row.error_code, row.error_message, row.finished_at, row.updated_at, row.worker_id, row.lease_until = "failed", 100, getattr(exc, "code", "IMAGE_FAILED"), str(exc)[:500], now(), now(), None, None
                _advance_batch_after_job(session, row)
            if attempt_id:
                attempt = session.get(ImageJobAttempt, attempt_id)
                if attempt and attempt.status == "running":
                    attempt.status, attempt.error_code, attempt.error_message, attempt.finished_at, attempt.updated_at = "failed", getattr(exc, "code", "IMAGE_FAILED"), str(exc)[:500], now(), now()
            if row and not row.deleted_at:
                pending_outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.status == "pending")).all()
                for output in pending_outputs:
                    output.status, output.error_message, output.updated_at = "failed", str(exc)[:500], now()
                scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
    finally:
        with _JOB_LOCK:
            _RUNNING.discard(job_id)
        _wake_jobs(scheduled_batch_job_ids)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str, timeout: int) -> None:
        self._address = address
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())

    def connect(self) -> None:
        raw_socket = socket.create_connection((self._address, self.port), timeout=self.timeout)
        self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)


def _multipart_body(params: dict, references: list[dict], mask: Optional[dict]) -> tuple[str, bytes]:
    boundary = f"temubox-{uuid.uuid4().hex}"
    parts: list[bytes] = []
    fields = {
        "model": params["model"] or "",
        "prompt": params["prompt"],
        "n": str(params["count"]),
        "size": params["size"],
        "quality": params["quality"],
        "output_format": params["output_format"],
    }
    for name, value in fields.items():
        parts.extend((
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            str(value).encode("utf-8"),
            b"\r\n",
        ))
    for index, reference in enumerate(references, start=1):
        parts.extend((
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="image[]"; filename="reference-{index}.{IMAGE_MIME_SUFFIX[reference["mime"]]}"\r\n'.encode(),
            f'Content-Type: {reference["mime"]}\r\n\r\n'.encode(),
            reference["bytes"],
            b"\r\n",
        ))
    if mask:
        parts.extend((
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="mask"; filename="mask.{IMAGE_MIME_SUFFIX[mask["mime"]]}"\r\n'.encode(),
            f'Content-Type: {mask["mime"]}\r\n\r\n'.encode(),
            mask["bytes"],
            b"\r\n",
        ))
    parts.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(parts)


def _public_addresses(host: str, port: int, resolver=None) -> list[str]:
    resolve = resolver or socket.getaddrinfo
    try:
        records = resolve(host, port, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(record[4][0] for record in records))
        if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise ValueError("non-public address")
        return addresses
    except (OSError, TypeError, ValueError) as exc:
        raise ImageStudioError("上游图片结果地址不安全或无法解析。", "IMAGE_RESULT_URL_UNSAFE") from exc


def _download_result_url(value: str, resolver=None, connection_factory=None) -> tuple[str, bytes]:
    current_url = value
    create_connection = connection_factory or _PinnedHTTPSConnection
    for redirect_count in range(4):
        try:
            parsed = urlsplit(current_url)
            host = parsed.hostname
            port = parsed.port or 443
        except ValueError as exc:
            raise ImageStudioError("上游图片结果地址无效。", "IMAGE_RESULT_URL_UNSAFE") from exc
        if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.fragment:
            raise ImageStudioError("上游图片结果地址不安全。", "IMAGE_RESULT_URL_UNSAFE")
        addresses = _public_addresses(host, port, resolver)
        request_target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        response = None
        connection = None
        connection_error: Optional[Exception] = None
        for address in addresses:
            connection = create_connection(host, port, address, 30)
            try:
                connection.request("GET", request_target, headers={"Accept": "image/png,image/jpeg,image/webp", "Connection": "close"})
                response = connection.getresponse()
                break
            except (OSError, http.client.HTTPException) as exc:
                connection_error = exc
                connection.close()
                connection = None
        if response is None or connection is None:
            raise ImageStudioError("无法读取上游图片结果。", "IMAGE_RESULT_FETCH_FAILED") from connection_error
        try:
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location or redirect_count >= 3:
                    raise ImageStudioError("上游图片结果重定向无效。", "IMAGE_RESULT_URL_UNSAFE")
                current_url = urljoin(current_url, location)
                continue
            if response.status != 200:
                raise ImageStudioError("上游图片结果下载失败。", "IMAGE_RESULT_FETCH_FAILED")
            content_length = response.getheader("Content-Length")
            if content_length and int(content_length) > IMAGE_RESULT_MAX_BYTES:
                raise ImageStudioError("上游图片结果超过大小限制。", "IMAGE_RESULT_TOO_LARGE")
            content = response.read(IMAGE_RESULT_MAX_BYTES + 1)
            if len(content) > IMAGE_RESULT_MAX_BYTES:
                raise ImageStudioError("上游图片结果超过大小限制。", "IMAGE_RESULT_TOO_LARGE")
            mime = _sniff_image_mime(content)
            if mime is None:
                raise ImageStudioError("上游返回内容不是受支持的图片。", "IMAGE_RESULT_INVALID")
            return mime, content
        except ValueError as exc:
            raise ImageStudioError("上游图片结果头无效。", "IMAGE_RESULT_INVALID") from exc
        finally:
            response.close()
            connection.close()
    raise ImageStudioError("上游图片结果重定向过多。", "IMAGE_RESULT_URL_UNSAFE")


def _openai_outputs(channel: ImageChannel, params: dict, references: Optional[list[dict]] = None, mask: Optional[dict] = None) -> list[Optional[tuple[str, bytes]]]:
    if not channel.base_url:
        raise ImageStudioError("渠道未配置 Base URL。", "IMAGE_CHANNEL_INVALID")
    key = ""
    if channel.api_key_ciphertext:
        key = credential_cipher.decrypt(channel.api_key_ciphertext)
    request_params = {**params, "model": params.get("model") or channel.model}
    references = references or []
    is_edit = bool(references or mask)
    endpoint = channel.base_url.rstrip("/") + ("/images/edits" if is_edit else "/images/generations")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    def request_once(request_params: dict) -> list[Optional[tuple[str, bytes]]]:
        request_headers = dict(headers)
        if is_edit:
            boundary, body = _multipart_body(request_params, references, mask)
            request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            body = json.dumps({
                "model": request_params["model"],
                "prompt": request_params["prompt"],
                "n": request_params["count"],
                "size": request_params["size"],
                "quality": request_params["quality"],
                "output_format": request_params["output_format"],
            }).encode()
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(endpoint, data=body, headers=request_headers, method="POST")
        try:
            opener = urllib.request.build_opener(_NoRedirectHandler())
            with opener.open(request, timeout=120) as response:
                payload_body = response.read(IMAGE_UPSTREAM_RESPONSE_MAX_BYTES + 1)
            if len(payload_body) > IMAGE_UPSTREAM_RESPONSE_MAX_BYTES:
                raise ImageStudioError("上游生图响应超过大小限制。", "IMAGE_UPSTREAM_TOO_LARGE")
            payload = json.loads(payload_body.decode("utf-8"))
        except ImageStudioError:
            raise
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise ImageStudioError("上游生图请求失败。", "IMAGE_UPSTREAM_FAILED") from exc
        outputs: list[Optional[tuple[str, bytes]]] = []
        data_items = payload.get("data", []) if isinstance(payload, dict) else []
        if not isinstance(data_items, list):
            data_items = []
        for item in data_items[: int(request_params["count"])]:
            if not isinstance(item, dict):
                outputs.append(None)
                continue
            if item.get("b64_json"):
                try:
                    content = base64.b64decode(item["b64_json"], validate=True)
                    mime = _sniff_image_mime(content)
                    outputs.append((mime, content) if mime and len(content) <= IMAGE_RESULT_MAX_BYTES else None)
                except (ValueError, base64.binascii.Error):
                    outputs.append(None)
            elif item.get("url"):
                try:
                    outputs.append(_download_result_url(str(item["url"])))
                except (ImageStudioError, OSError, http.client.HTTPException) as exc:
                    logger.warning("上游图片下载失败：%s", type(exc).__name__)
                    outputs.append(None)
            else:
                outputs.append(None)
        return outputs + [None] * max(0, int(request_params["count"]) - len(outputs))

    target_count = int(params["count"])
    outputs = request_once({**request_params, "count": target_count})[:target_count]
    missing_indices = [index for index, output in enumerate(outputs) if output is None]
    for index in missing_indices[: max(0, target_count - 1)]:
        try:
            replacement = request_once({**request_params, "count": 1})
        except ImageStudioError as exc:
            logger.warning("上游第 %s 张图片补提失败：%s", index + 1, exc.code)
            continue
        if replacement and replacement[0] is not None:
            outputs[index] = replacement[0]
    if not any(outputs):
        raise ImageStudioError("上游没有返回图片。", "IMAGE_UPSTREAM_EMPTY")
    return outputs


def cancel_job(job_id: str, owner_id: Optional[int] = None) -> dict:
    scheduled_batch_job_ids: list[str] = []
    with SessionLocal.begin() as session:
        row_owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
        if row_owner_id is None or owner_id is not None and row_owner_id != int(owner_id):
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        _lock_owner(session, row_owner_id)
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if row.status in {"queued", "running"}:
            _cancel_job_row(session, row)
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
        result = _job_dict(session, row)
    _wake_jobs(scheduled_batch_job_ids)
    return result


def retry_job(job_id: str, owner_id: Optional[int] = None) -> dict:
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if row.status not in {"failed", "cancelled", "timed_out"}:
            raise ImageStudioError("当前任务状态不能重试。", "IMAGE_RETRY_INVALID")
        payload = _json(row.params_json, {})
    payload.pop("batch_id", None)
    payload.pop("batch_index", None)
    payload.pop("batch_size", None)
    return create_job(int(row.owner_id), payload, retry_of_id=row.id)


def delete_job(job_id: str, owner_id: Optional[int] = None) -> bool:
    scheduled_batch_job_ids: list[str] = []
    with SessionLocal.begin() as session:
        row_owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
        if row_owner_id is None or owner_id is not None and row_owner_id != int(owner_id):
            return False
        _lock_owner(session, row_owner_id)
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            return False
        if row.status in {"queued", "running"}:
            _cancel_job_row(session, row)
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
        row.deleted_at, row.updated_at = now(), now()
        assets = session.query(ImageAsset).filter(ImageAsset.job_id == row.id).all()
        for asset in assets:
            asset.deleted_at = now()
            try:
                image_storage.delete(asset.storage_key)
            except OSError:
                logger.warning("无法删除生图结果：%s", asset.storage_key)
    _wake_jobs(scheduled_batch_job_ids)
    return True


def upload_reference(owner_id: int, content: bytes, filename: str, mime: str) -> dict:
    if mime not in IMAGE_ALLOWED_MIME or len(content) > IMAGE_UPLOAD_MAX_BYTES or _sniff_image_mime(content) != mime:
        raise ImageStudioError("参考图格式或大小不受支持。", "IMAGE_UPLOAD_INVALID")
    upload_id = uuid.uuid4().hex
    suffix = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]
    path = image_storage.put_upload(image_storage.object_key("uploads", suffix), content, mime)
    with SessionLocal.begin() as session:
        session.add(ImageUpload(id=upload_id, owner_id=int(owner_id), storage_key=str(path), mime=mime, bytes=len(content), filename=_safe_text(filename, 255) or f"reference.{suffix}"))
    return {"id": upload_id, "url": f"/api/image-uploads/{upload_id}", "mime": mime, "bytes": len(content), "filename": filename}


def get_upload(upload_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageUpload, upload_id)
        if not row or owner_id is not None and row.owner_id != int(owner_id):
            return None
        return {"path": row.storage_key, "url": image_storage.url(row.storage_key, row.mime), "mime": row.mime, "filename": row.filename}


def get_asset(asset_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageAsset, asset_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            return None
        return {"path": row.storage_key, "url": image_storage.url(row.storage_key, row.mime), "mime": row.mime, "filename": Path(row.storage_key).name}


def list_assets(limit: int = 200) -> dict:
    with SessionLocal() as session:
        rows = session.query(ImageAsset).filter(ImageAsset.deleted_at.is_(None)).order_by(ImageAsset.created_at.desc()).limit(max(1, min(limit, 1000))).all()
        items = []
        total_bytes = 0
        for row in rows:
            path = Path(row.storage_key)
            exists = image_storage.exists(row.storage_key)
            total_bytes += int(row.bytes or 0)
            items.append({
                "id": row.id,
                "job_id": row.job_id,
                "owner_id": row.owner_id,
                "storage_key": row.storage_key,
                "mime": row.mime,
                "bytes": row.bytes,
                "width": row.width,
                "height": row.height,
                "exists": exists,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })
        return {"items": items, "total": len(items), "total_bytes": total_bytes}


def resume_queued_jobs() -> None:
    """服务重启后继续执行未完成任务。"""
    job_ids: list[str] = []
    with SessionLocal.begin() as session:
        rows = session.query(ImageJob).filter(ImageJob.deleted_at.is_(None), ImageJob.status.in_(("queued", "running"))).all()
        for row in rows:
            if row.status == "running" and row.started_at and (now() - row.started_at).total_seconds() > IMAGE_TIMEOUT_SECONDS:
                row.status, row.progress, row.error_code, row.error_message, row.finished_at, row.updated_at = "timed_out", 100, "IMAGE_TIMEOUT", "生图任务执行超时。", now(), now()
            elif row.status == "running":
                row.status = "queued"
                row.updated_at = now()
            if row.status == "queued":
                job_ids.append(row.id)
    with SessionLocal() as session:
        owner_ids = set(session.scalars(
            select(ImageJobBatch.owner_id).where(ImageJobBatch.status == "active").distinct()
        ).all())
    for owner_id in owner_ids:
        with SessionLocal.begin() as session:
            job_ids.extend(_schedule_pending_batches(session, owner_id))
    job_ids = list(dict.fromkeys(job_ids))
    for job_id in job_ids:
        if IMAGE_WORKER_ENABLED and REDIS_URL:
            image_queue.enqueue(job_id)
        else:
            _spawn(job_id)
