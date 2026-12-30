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
import math
import os
import random
import re
import socket
import ssl
import threading
import urllib.error
import urllib.request
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from openpyxl import load_workbook  # noqa: F401  # 保持后端依赖按现有项目方式加载
from sqlalchemy import and_, func, or_, select

from app.config import IMAGE_RESULTS_DIR, IMAGE_THUMBNAILS_DIR, IMAGE_UPLOADS_DIR, IMAGE_WORKER_ENABLED, IMAGE_STORAGE_MODE, REDIS_URL
from app.database import AppSetting, ImageAsset, ImageBillingEntry, ImageChannel, ImageEcomProject, ImageEcomSlot, ImageJob, ImageJobAttempt, ImageJobBatch, ImageJobOutput, ImageJobPreview, ImageLogicalModel, ImageMaterial, ImagePointAccount, ImagePointTransaction, ImagePointsRule, ImagePreset, ImageUpload, SYSTEM_COMPANY_ID, SessionLocal, User
from app.services import credential_cipher, image_queue, image_storage

logger = logging.getLogger("temubox.image_studio")

UPSTREAM_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UPSTREAM_ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.8"

IMAGE_PROMPT_MAX = 8000
IMAGE_REFERENCE_MAX = 8
IMAGE_COUNT_MAX = 4
IMAGE_BATCH_MAX = 10
IMAGE_ECOM_SLOT_MAX = 16
IMAGE_TIMEOUT_SECONDS = 20 * 60
IMAGE_ACTIVE_JOB_LIMIT = 2
IMAGE_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
IMAGE_REFERENCE_TOTAL_MAX_BYTES = 40 * 1024 * 1024
IMAGE_RESULT_MAX_BYTES = 20 * 1024 * 1024
IMAGE_THUMBNAIL_MAX_SIZE = 480
IMAGE_THUMBNAIL_VERSION = 1
IMAGE_THUMBNAIL_QUALITY = 78
IMAGE_MODEL_CATEGORY_KEY = "image_model_categories"
LEGACY_IMAGE_CHANNEL_CATEGORY_KEY = "image_channel_categories"
IMAGE_MODEL_CATEGORIES = {"image", "text", "vision"}
_IMAGE_MODEL_PATTERNS = (
    "gpt-image",
    "dall-e",
    "stable-diffusion",
    "sdxl",
    "flux",
    "midjourney",
    "imagen",
    "ideogram",
    "seedream",
    "seededit",
    "kolors",
    "wanx",
    "cogview",
    "hidream",
    "recraft",
    "qwen-image",
    "image-gen",
    "playground",
    "nano-banana",
)
_TEXT_MODEL_PATTERNS = (
    "gpt-",
    "chatgpt",
    "o1-",
    "o3-",
    "o4-",
    "claude",
    "gemini",
    "deepseek",
    "qwen",
    "llama",
    "mistral",
    "mixtral",
    "text-",
    "embedding",
    "rerank",
    "tts",
    "whisper",
    "transcribe",
    "speech",
)
_VISION_MODEL_PATTERNS = (
    "vision",
    "-vl",
    "_vl",
    "vl-",
    "llava",
    "pixtral",
    "glm-4v",
    "qwen-vl",
    "omni",
)
IMAGE_PREVIEW_MAX_SIZE = 960
IMAGE_PREVIEW_QUALITY = 76
IMAGE_UPSTREAM_RESPONSE_MAX_BYTES = 100 * 1024 * 1024
IMAGE_QUERY_RESPONSE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_POLL_DELAY_SECONDS = 5
IMAGE_PRESET_NAME_MAX = 80
IMAGE_MATERIAL_MAX_ITEMS = 500
IMAGE_MATERIAL_BATCH_MAX = 100
IMAGE_GALLERY_FORMAT = "xsu-cloud/image-gallery/v1"
IMAGE_GALLERY_MAX_JOBS = 50
IMAGE_GALLERY_MAX_ASSETS = 200
IMAGE_GALLERY_MAX_MANIFEST_BYTES = 2 * 1024 * 1024
IMAGE_GALLERY_MAX_IMAGE_BYTES = 20 * 1024 * 1024
IMAGE_JOB_BULK_DELETE_MAX = 100
DEFAULT_IMAGE_POINT_MULTIPLIERS = {"auto": 100, "low": 50, "medium": 100, "high": 200}
IMAGE_STUDIO_SETTINGS_KEY = "image_studio_defaults"
DEFAULT_IMAGE_STUDIO_SETTINGS = {
    "default_model_id": "",
    "default_size": "1:1",
    "default_count": 1,
    "default_quality": "auto",
    "default_output_format": "png",
    "default_negative_prompt": "",
    "image_retention_enabled": False,
    "image_retention_days": 30,
}
IMAGE_RETENTION_MAX_DAYS = 3650
IMAGE_RETENTION_BATCH_SIZE = 200
IMAGE_RETENTION_MAX_BATCHES = 25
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


class ImageProviderOutputs(list):
    """保持同步结果列表兼容，同时携带异步供应商任务信息。"""

    def __init__(self, outputs, provider_task_id: str = "", upstream_status: str = "succeeded"):
        super().__init__(outputs)
        self.provider_task_id = provider_task_id
        self.upstream_status = upstream_status
_JOB_LOCK = threading.Lock()
_RUNNING: set[str] = set()


class ImageStudioError(ValueError):
    def __init__(self, message: str, code: str = "IMAGE_INVALID") -> None:
        super().__init__(message)
        self.code = code


def now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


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
    if upload_id.startswith("material:"):
        material = get_material(upload_id.removeprefix("material:"), owner_id)
        upload = material
    else:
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
    raise ImageStudioError("图片尺寸格式无效，请使用 1:1、4:3、3:4、16:9 或 1024x1024。", "IMAGE_SIZE_INVALID")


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


def _model_category_overrides(session) -> dict[str, str]:
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, IMAGE_MODEL_CATEGORY_KEY))
    if row is None:
        legacy_row = session.get(AppSetting, (SYSTEM_COMPANY_ID, LEGACY_IMAGE_CHANNEL_CATEGORY_KEY))
        legacy = _json(legacy_row.value, {}) if legacy_row else {}
        if not isinstance(legacy, dict):
            return {}
        migrated: dict[str, str] = {}
        for channel in session.scalars(select(ImageChannel)).all():
            category = legacy.get(channel.id)
            if category not in IMAGE_MODEL_CATEGORIES:
                continue
            for model in _channel_models(channel):
                auto = _auto_model_category(model, channel.provider, channel.protocol or "")
                if auto != category:
                    migrated[model] = category
        return migrated
    stored = _json(row.value, {})
    if not isinstance(stored, dict):
        return {}
    return {
        str(model): category
        for model, category in stored.items()
        if category in IMAGE_MODEL_CATEGORIES
    }


def _save_model_category_overrides(session, value: dict[str, str]) -> None:
    now_value = now()
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, IMAGE_MODEL_CATEGORY_KEY))
    encoded = json.dumps(value, ensure_ascii=False)
    if row is None:
        session.add(AppSetting(
            company_id=SYSTEM_COMPANY_ID,
            key=IMAGE_MODEL_CATEGORY_KEY,
            value=encoded,
            updated_at=now_value,
        ))
    else:
        row.value = encoded
        row.updated_at = now_value


def _auto_model_category(model: str, provider: str = "", protocol: str = "") -> str:
    normalized = _safe_text(model, 200).lower()
    if provider == "fake" or protocol == "stable-diffusion":
        return "image"
    if any(pattern in normalized for pattern in _IMAGE_MODEL_PATTERNS):
        return "image"
    if any(pattern in normalized for pattern in _VISION_MODEL_PATTERNS):
        return "vision"
    if any(pattern in normalized for pattern in _TEXT_MODEL_PATTERNS):
        return "text"
    # 生图渠道中的自定义部署名通常不包含公开模型标识，默认按图片模型兼容。
    return "image"


def _channel_model_categories(
    row: ImageChannel,
    model_overrides: Optional[dict[str, str]] = None,
) -> tuple[dict[str, dict], dict[str, str]]:
    overrides = model_overrides or {}
    resolved: dict[str, dict] = {}
    manual: dict[str, str] = {}
    for model in _channel_models(row):
        override = overrides.get(model)
        category = (
            override
            if override in IMAGE_MODEL_CATEGORIES
            else _auto_model_category(model, row.provider, row.protocol or "")
        )
        resolved[model] = {
            "category": category,
            "source": "manual" if override else "auto",
        }
        if override:
            manual[model] = override
    return resolved, manual


def _channel_dict(
    row: ImageChannel,
    include_secret: bool = False,
    model_overrides: Optional[dict[str, str]] = None,
) -> dict:
    model_categories, manual_categories = _channel_model_categories(row, model_overrides)
    result = {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "protocol": getattr(row, "protocol", "openai") or "openai",
        "auth_mode": getattr(row, "auth_mode", "bearer") or "bearer",
        "auth_header": getattr(row, "auth_header", None) or "",
        "auth_prefix": getattr(row, "auth_prefix", None) or "",
        "create_path": getattr(row, "create_path", None) or "",
        "edit_path": getattr(row, "edit_path", None) or "",
        "query_path": getattr(row, "query_path", None) or "",
        "model_routes": _channel_routes(row),
        "base_url": row.base_url or "",
        "model": row.model,
        "models": _channel_models(row),
        "model_categories": model_categories,
        "model_category_overrides": manual_categories,
        "enabled": bool(row.enabled),
        "priority": row.priority,
        "health_status": row.health_status,
        "consecutive_failures": row.consecutive_failures,
        "cooldown_until": row.cooldown_until.isoformat() if getattr(row, "cooldown_until", None) else None,
        "last_error": row.last_error or "",
        "last_probe_at": row.last_probe_at.isoformat() if row.last_probe_at else None,
        "last_probe_ok": row.last_probe_ok,
        "last_probe_message": row.last_probe_message or "",
        "has_api_key": bool(row.api_key_ciphertext),
        "masked_api_key": _masked_channel_key(row),
        "api_key_updated_at": row.api_key_updated_at.isoformat() if row.api_key_updated_at else None,
        "cost_per_image_cents": int(row.cost_per_image_cents or 0),
        "cost_currency": row.cost_currency or "USD",
    }
    if include_secret and row.api_key_ciphertext:
        try:
            result["api_key"] = credential_cipher.decrypt(row.api_key_ciphertext)
        except credential_cipher.CredentialError:
            result["api_key"] = ""
    return result


def _channel_models(row: Optional[ImageChannel]) -> list[str]:
    if row is None:
        return []
    value = _json(getattr(row, "models_json", None), [])
    models: list[str] = []
    if isinstance(value, list):
        for item in value:
            model = _safe_text(item, 200)
            if model and model not in models:
                models.append(model)
    default_model = _safe_text(row.model, 200)
    if default_model and default_model not in models:
        models.insert(0, default_model)
    elif default_model and models and models[0] != default_model:
        models.remove(default_model)
        models.insert(0, default_model)
    return models


def _refresh_expired_channel_cooldowns(session) -> None:
    expired = session.scalars(select(ImageChannel).where(
        ImageChannel.health_status == "cooling",
        ImageChannel.cooldown_until.is_not(None),
        ImageChannel.cooldown_until <= now(),
    ).with_for_update()).all()
    for channel in expired:
        channel.health_status = "healthy"
        channel.cooldown_until = None
        channel.consecutive_failures = 0
        channel.updated_at = now()
    if expired:
        _sync_logical_models(session)


def _masked_channel_key(row: ImageChannel) -> str:
    if not row.api_key_ciphertext:
        return ""
    try:
        key = credential_cipher.decrypt(row.api_key_ciphertext)
    except credential_cipher.CredentialError:
        return "密钥不可读取"
    return f"••••{key[-4:]}" if key else ""


def _channel_routes(row: Optional[ImageChannel]) -> list[dict]:
    if row is None:
        return []
    value = _json(getattr(row, "model_routes_json", None), [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _logical_bindings(row: ImageLogicalModel) -> list[dict]:
    value = _json(row.bindings_json, [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _logical_model_dict(session, row: ImageLogicalModel) -> dict:
    bindings = _logical_bindings(row)
    channels = {channel.id: channel for channel in session.scalars(select(ImageChannel).where(
        ImageChannel.id.in_([item.get("channel_id") for item in bindings if item.get("channel_id")]),
    )).all()} if bindings else {}
    return {
        "id": row.id,
        "model": row.id,
        "nickname": row.nickname or row.id,
        "enabled": bool(row.enabled),
        "is_default": bool(row.is_default),
        "capabilities": _json(row.capabilities_json, {}),
        "fallback_chain": _json(row.fallback_chain_json, []),
        "base_points": int(row.base_points or 0),
        "bindings": [{
            "channel_id": item.get("channel_id", ""),
            "channel_name": channels[item.get("channel_id")].name if item.get("channel_id") in channels else "",
            "upstream_model": item.get("upstream_model", row.id),
            "priority": int(item.get("priority", 100)),
            "weight": int(item.get("weight", 1)),
            "enabled": bool(item.get("enabled", True)),
            "channel_enabled": bool(channels[item.get("channel_id")].enabled) if item.get("channel_id") in channels else False,
            "health_status": channels[item.get("channel_id")].health_status if item.get("channel_id") in channels else "missing",
        } for item in bindings],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _sync_logical_models(session) -> list[ImageLogicalModel]:
    channels = session.scalars(select(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at)).all()
    overrides = _model_category_overrides(session)
    existing = {row.id: row for row in session.scalars(select(ImageLogicalModel)).all()}
    catalog: dict[str, list[ImageChannel]] = {}
    for channel in channels:
        model_categories, _ = _channel_model_categories(channel, overrides)
        for model in _channel_models(channel):
            if model_categories[model]["category"] != "image":
                continue
            catalog.setdefault(model, []).append(channel)

    now_value = now()
    for model_name, model_channels in catalog.items():
        row = existing.get(model_name)
        if row is None:
            row = ImageLogicalModel(id=model_name, nickname=model_name)
            session.add(row)
            existing[model_name] = row
        current = {(item.get("channel_id"), item.get("upstream_model")): item for item in _logical_bindings(row)}
        bindings = []
        for channel in model_channels:
            key = (channel.id, model_name)
            previous = current.get(key, {})
            bindings.append({
                "channel_id": channel.id,
                "upstream_model": model_name,
                "priority": max(0, min(10000, int(previous.get("priority", channel.priority or 100)))),
                "weight": max(1, min(1000, int(previous.get("weight", 1)))),
                "enabled": bool(previous.get("enabled", True)),
            })
        row.bindings_json = json.dumps(bindings, ensure_ascii=False)
        row.updated_at = now_value

    for model_name, row in existing.items():
        if model_name not in catalog:
            row.bindings_json = "[]"
            row.is_default = False
            row.updated_at = now_value

    default_exists = any(row.is_default and row.enabled and row.id in catalog for row in existing.values())
    if not default_exists and catalog:
        preferred = next(
            (
                model
                for channel in channels
                if channel.enabled
                for model in _channel_models(channel)
                if model in catalog
            ),
            next(iter(catalog)),
        )
        default_row = existing[preferred]
        for row in existing.values():
            row.is_default = row.id == preferred
        default_row.is_default = True
    session.flush()
    active = [row for row in existing.values() if row.id in catalog]
    return sorted(active, key=lambda row: (not row.is_default, row.nickname.casefold(), row.id.casefold()))


def sync_logical_models() -> list[dict]:
    with SessionLocal.begin() as session:
        rows = _sync_logical_models(session)
        return [_logical_model_dict(session, row) for row in rows]


def list_logical_models() -> list[dict]:
    with SessionLocal() as session:
        rows = session.scalars(select(ImageLogicalModel).order_by(ImageLogicalModel.is_default.desc(), ImageLogicalModel.nickname, ImageLogicalModel.id)).all()
        if rows:
            active_rows = [row for row in rows if _logical_bindings(row)]
            if active_rows:
                return [_logical_model_dict(session, row) for row in active_rows]
        channels = session.scalars(select(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at)).all()
        overrides = _model_category_overrides(session)
        ephemeral: dict[str, list[ImageChannel]] = {}
        for channel in channels:
            model_categories, _ = _channel_model_categories(channel, overrides)
            for model in _channel_models(channel):
                if model_categories[model]["category"] != "image":
                    continue
                ephemeral.setdefault(model, []).append(channel)
        first_image_model = next(iter(ephemeral), "")
        return [{
            "id": model,
            "model": model,
            "nickname": model,
            "enabled": True,
            "is_default": model == first_image_model,
            "capabilities": {},
            "fallback_chain": [],
            "base_points": 0,
            "bindings": [{
                "channel_id": channel.id,
                "channel_name": channel.name,
                "upstream_model": model,
                "priority": channel.priority,
                "weight": 1,
                "enabled": True,
                "channel_enabled": channel.enabled,
                "health_status": channel.health_status,
            } for channel in model_channels],
            "created_at": None,
            "updated_at": None,
        } for model, model_channels in ephemeral.items()]


def channel_capability_matrix() -> dict:
    """按渠道模型汇总前台可用能力，管理端只读取不含密钥的能力视图。"""
    channels = list_channels()
    logical_models = list_logical_models()
    rows = []
    for channel in channels:
        route_by_model = {item.get("model"): item for item in channel.get("model_routes") or []}
        for model in channel.get("models") or []:
            model_meta = (channel.get("model_categories") or {}).get(model) or {}
            if model_meta.get("category") != "image":
                continue
            route = route_by_model.get(model)
            matching_logical = [
                item for item in logical_models
                if any(
                    binding.get("channel_id") == channel["id"]
                    and binding.get("upstream_model") == model
                    for binding in item.get("bindings") or []
                )
            ]
            capabilities = [item.get("capabilities") or {} for item in matching_logical]
            sizes: list[str] = []
            qualities: list[str] = []
            output_formats: list[str] = []
            for capability in capabilities:
                for target, key in (
                    (sizes, "sizes"),
                    (qualities, "qualities"),
                    (output_formats, "output_formats"),
                ):
                    values = capability.get(key)
                    if isinstance(values, list):
                        target.extend(str(value) for value in values if str(value).strip())
            protocol = route.get("protocol") if route else None
            protocol = protocol or channel.get("protocol") or "openai"
            api_format = route.get("api_format") if route else None
            api_format = api_format or "openai"
            configured_stream = bool(
                route
                and route.get("stream_previews")
                and protocol == "openai"
                and api_format == "openai"
            )
            auto_stream = not route and protocol == "openai" and api_format == "openai" and model.lower().startswith("gpt-image-")
            query_path = route.get("query_path") if route else None
            query_path = query_path or channel.get("query_path") or ""
            rows.append({
                "channel_id": channel["id"],
                "channel_name": channel["name"],
                "channel_enabled": bool(channel.get("enabled")),
                "health_status": channel.get("health_status") or "unknown",
                "provider": channel.get("provider") or "",
                "protocol": protocol,
                "api_format": api_format,
                "model": model,
                "route_protocol": route.get("protocol") if route else None,
                "logical_models": [item["id"] for item in matching_logical],
                "supports_reference_image": (
                    bool(route.get("supports_reference_image", True)) if route else True
                ) and not any(item.get("supports_reference_image") is False for item in capabilities),
                "supports_mask": any(item.get("supports_mask") is not False for item in capabilities) if capabilities else True,
                "max_images_per_job": max(
                    [int(item.get("max_images_per_job") or 4) for item in capabilities] or [4]
                ),
                "sizes": list(dict.fromkeys(sizes)),
                "qualities": list(dict.fromkeys(qualities)),
                "output_formats": list(dict.fromkeys(output_formats)),
                "stream_previews": configured_stream or auto_stream,
                "stream_previews_mode": "enabled" if configured_stream else "auto" if auto_stream else "disabled",
                "supports_async_query": bool(query_path and ":task_id" in query_path),
            })
    rows.sort(key=lambda item: (item["channel_name"].casefold(), item["model"].casefold()))
    return {"items": rows}


def save_logical_model(model_id: str, payload: dict) -> dict:
    model_id = _safe_text(model_id, 200)
    if not model_id or not isinstance(payload, dict):
        raise ImageStudioError("逻辑模型参数无效。", "IMAGE_LOGICAL_MODEL_INVALID")
    with SessionLocal.begin() as session:
        _sync_logical_models(session)
        row = session.scalar(select(ImageLogicalModel).where(ImageLogicalModel.id == model_id).with_for_update())
        if row is None:
            raise ImageStudioError("逻辑模型不存在。", "IMAGE_LOGICAL_MODEL_NOT_FOUND")

        nickname = _safe_text(payload.get("nickname", row.nickname), 120)
        bindings_input = payload.get("bindings", _logical_bindings(row))
        if not isinstance(bindings_input, list) or len(bindings_input) > 100:
            raise ImageStudioError("逻辑模型绑定格式无效。", "IMAGE_LOGICAL_BINDINGS_INVALID")
        current = {(item.get("channel_id"), item.get("upstream_model")): item for item in _logical_bindings(row)}
        bindings = []
        seen: set[tuple[str, str]] = set()
        for item in bindings_input:
            if not isinstance(item, dict):
                raise ImageStudioError("逻辑模型绑定格式无效。", "IMAGE_LOGICAL_BINDINGS_INVALID")
            channel_id = _safe_text(item.get("channel_id"), 64)
            upstream_model = _safe_text(item.get("upstream_model") or model_id, 200)
            key = (channel_id, upstream_model)
            if not channel_id or key in seen or key not in current:
                raise ImageStudioError("绑定渠道或上游模型已变化，请同步模型后重试。", "IMAGE_LOGICAL_BINDINGS_INVALID")
            seen.add(key)
            try:
                priority = int(item.get("priority", current[key].get("priority", 100)))
                weight = int(item.get("weight", current[key].get("weight", 1)))
            except (TypeError, ValueError) as exc:
                raise ImageStudioError("绑定优先级或权重无效。", "IMAGE_LOGICAL_BINDINGS_INVALID") from exc
            if not 0 <= priority <= 10000 or not 1 <= weight <= 1000:
                raise ImageStudioError("绑定优先级或权重超出范围。", "IMAGE_LOGICAL_BINDINGS_INVALID")
            bindings.append({"channel_id": channel_id, "upstream_model": upstream_model, "priority": priority, "weight": weight, "enabled": bool(item.get("enabled", current[key].get("enabled", True)))})

        capabilities = payload.get("capabilities", _json(row.capabilities_json, {}))
        capability_keys = {"supports_reference_image", "supports_mask", "max_images_per_job", "sizes", "qualities", "output_formats"}
        if not isinstance(capabilities, dict) or set(capabilities) - capability_keys or len(json.dumps(capabilities, ensure_ascii=False)) > 4000:
            raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID")
        capabilities = dict(capabilities)
        for boolean_key in ("supports_reference_image", "supports_mask"):
            if boolean_key in capabilities and not isinstance(capabilities[boolean_key], bool):
                raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID")
        if "max_images_per_job" in capabilities:
            try:
                capabilities["max_images_per_job"] = int(capabilities["max_images_per_job"])
            except (TypeError, ValueError) as exc:
                raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID") from exc
            if not 1 <= capabilities["max_images_per_job"] <= IMAGE_COUNT_MAX:
                raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID")
        capability_enums = {
            "qualities": {"auto", "low", "medium", "high"},
            "output_formats": set(IMAGE_FORMAT_MIME),
        }
        for field, allowed_values in capability_enums.items():
            if field not in capabilities:
                continue
            values = capabilities[field]
            if not isinstance(values, list) or len(values) > 20 or any(value not in allowed_values for value in values):
                raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID")
            capabilities[field] = list(dict.fromkeys(values))
        if "sizes" in capabilities:
            sizes = capabilities["sizes"]
            if not isinstance(sizes, list) or len(sizes) > 20:
                raise ImageStudioError("能力配置格式无效。", "IMAGE_LOGICAL_CAPABILITIES_INVALID")
            try:
                capabilities["sizes"] = list(dict.fromkeys(_normalize_size(value) for value in sizes))
            except ImageStudioError as exc:
                raise ImageStudioError("能力配置包含无效的图片比例。", "IMAGE_LOGICAL_CAPABILITIES_INVALID") from exc
        fallback_chain = payload.get("fallback_chain", _json(row.fallback_chain_json, []))
        if not isinstance(fallback_chain, list) or len(fallback_chain) > 20:
            raise ImageStudioError("备用模型链格式无效。", "IMAGE_LOGICAL_FALLBACK_INVALID")
        fallback_chain = list(dict.fromkeys(_safe_text(item, 200) for item in fallback_chain if _safe_text(item, 200)))
        if model_id in fallback_chain:
            raise ImageStudioError("备用模型链不能包含自身。", "IMAGE_LOGICAL_FALLBACK_INVALID")
        known_ids = set(session.scalars(select(ImageLogicalModel.id)).all())
        if any(item not in known_ids for item in fallback_chain):
            raise ImageStudioError("备用模型链包含不存在的逻辑模型。", "IMAGE_LOGICAL_FALLBACK_INVALID")
        fallback_graph = {
            item.id: _json(item.fallback_chain_json, [])
            for item in session.scalars(select(ImageLogicalModel)).all()
        }
        fallback_graph[model_id] = fallback_chain
        for fallback_id in fallback_chain:
            pending = [fallback_id]
            visited: set[str] = set()
            while pending:
                current_id = pending.pop()
                if current_id == model_id:
                    raise ImageStudioError("备用模型链存在循环引用。", "IMAGE_LOGICAL_FALLBACK_INVALID")
                if current_id in visited:
                    continue
                visited.add(current_id)
                next_ids = fallback_graph.get(current_id, [])
                if isinstance(next_ids, list):
                    pending.extend(item for item in next_ids if isinstance(item, str))
        try:
            base_points = int(payload.get("base_points", row.base_points or 0))
        except (TypeError, ValueError) as exc:
            raise ImageStudioError("基础积分无效。", "IMAGE_LOGICAL_MODEL_INVALID") from exc
        if not 0 <= base_points <= 1_000_000:
            raise ImageStudioError("基础积分超出范围。", "IMAGE_LOGICAL_MODEL_INVALID")

        enabled = bool(payload.get("enabled", row.enabled))
        is_default = bool(payload.get("is_default", row.is_default))
        if is_default and not enabled:
            raise ImageStudioError("已停用的逻辑模型不能设为默认模型。", "IMAGE_LOGICAL_MODEL_INVALID")
        row.nickname = nickname or model_id
        row.enabled = enabled
        row.bindings_json = json.dumps(bindings, ensure_ascii=False)
        row.capabilities_json = json.dumps(capabilities, ensure_ascii=False)
        row.fallback_chain_json = json.dumps(fallback_chain, ensure_ascii=False)
        row.base_points = base_points
        if is_default:
            session.query(ImageLogicalModel).filter(ImageLogicalModel.id != model_id).update({ImageLogicalModel.is_default: False})
            row.is_default = True
        elif "is_default" in payload:
            row.is_default = False
        row.updated_at = now()
        session.flush()
        return _logical_model_dict(session, row)


def _normalize_model_routes(value: object, models: list[str]) -> list[dict]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ImageStudioError("模型级路由格式无效。", "IMAGE_MODEL_ROUTES_INVALID") from exc
    if not isinstance(value, list) or len(value) > 100:
        raise ImageStudioError("模型级路由格式无效。", "IMAGE_MODEL_ROUTES_INVALID")
    normalized: list[dict] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ImageStudioError("模型级路由格式无效。", "IMAGE_MODEL_ROUTES_INVALID")
        model = _safe_text(item.get("model"), 200)
        if not model or model not in models or model in seen:
            raise ImageStudioError("模型级路由必须绑定到唯一的渠道模型。", "IMAGE_MODEL_ROUTES_INVALID")
        seen.add(model)
        api_format = _safe_text(item.get("api_format"), 24) or "openai"
        protocol = _safe_text(item.get("protocol"), 24)
        if api_format not in {"openai", "compatible"} or protocol and protocol not in {"openai", "sub2api", "stable-diffusion", "compatible"}:
            raise ImageStudioError("模型级路由协议无效。", "IMAGE_MODEL_ROUTES_INVALID")
        result_field = _safe_text(item.get("result_field"), 200)
        if result_field and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\[(?:\d+|\*)\])?(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\[(?:\d+|\*)\])?)*", result_field):
            raise ImageStudioError("结果字段路径格式无效。", "IMAGE_MODEL_ROUTES_INVALID")
        request_template = str(item.get("request_template") or "")
        if len(request_template) > 10000:
            raise ImageStudioError("请求字段模板不能超过 10000 个字符。", "IMAGE_MODEL_ROUTES_INVALID")
        query_path = _safe_channel_path(item.get("query_path"))
        if query_path and query_path.count(":task_id") != 1:
            raise ImageStudioError("异步查询路径必须且只能包含一个 :task_id。", "IMAGE_MODEL_ROUTES_INVALID")
        normalized.append({
            "model": model,
            "api_format": api_format,
            "protocol": protocol or None,
            "create_path": _safe_channel_path(item.get("create_path")) or None,
            "edit_path": _safe_channel_path(item.get("edit_path")) or None,
            "query_path": query_path or None,
            "result_field": result_field,
            "request_template": request_template,
            "supports_reference_image": bool(item.get("supports_reference_image", True)),
            "stream_previews": bool(item.get("stream_previews", False)),
        })
    return normalized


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
    with SessionLocal.begin() as session:
        _refresh_expired_channel_cooldowns(session)
        rows = session.query(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at).all()
        overrides = _model_category_overrides(session)
        return [
            _channel_dict(row, model_overrides=overrides)
            for row in rows
        ]


def _image_channel_view(channel: dict) -> Optional[dict]:
    categories = channel.get("model_categories") or {}
    image_models = [
        model
        for model in channel.get("models") or []
        if (categories.get(model) or {}).get("category") == "image"
    ]
    if not image_models:
        return None
    result = dict(channel)
    result["models"] = image_models
    if result.get("model") not in image_models:
        result["model"] = image_models[0]
    result["model_routes"] = [
        route
        for route in channel.get("model_routes") or []
        if route.get("model") in image_models
    ]
    return result


def _read_image_studio_settings(session) -> dict:
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, IMAGE_STUDIO_SETTINGS_KEY))
    stored = _json(row.value, {}) if row else {}
    if not isinstance(stored, dict):
        stored = {}
    result = dict(DEFAULT_IMAGE_STUDIO_SETTINGS)
    result["default_model_id"] = _safe_text(stored.get("default_model_id"), 200)
    try:
        result["default_size"] = _normalize_size(stored.get("default_size"))
    except ImageStudioError:
        pass
    try:
        stored_count = int(stored.get("default_count", 1))
        if 1 <= stored_count <= IMAGE_COUNT_MAX:
            result["default_count"] = stored_count
    except (TypeError, ValueError):
        pass
    quality = _safe_text(stored.get("default_quality"), 16)
    if quality in {"auto", "low", "medium", "high"}:
        result["default_quality"] = quality
    output_format = _safe_text(stored.get("default_output_format"), 8).lower()
    if output_format in IMAGE_FORMAT_MIME:
        result["default_output_format"] = output_format
    result["default_negative_prompt"] = _safe_text(stored.get("default_negative_prompt"), 4000)
    result["image_retention_enabled"] = stored.get("image_retention_enabled") is True
    try:
        retention_days = int(stored.get("image_retention_days", 30))
        if 1 <= retention_days <= IMAGE_RETENTION_MAX_DAYS:
            result["image_retention_days"] = retention_days
    except (TypeError, ValueError):
        pass
    return result


def image_studio_settings() -> dict:
    with SessionLocal() as session:
        return _read_image_studio_settings(session)


def save_image_studio_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ImageStudioError("生图基础配置格式无效。", "IMAGE_SETTINGS_INVALID")
    default_model_id = _safe_text(payload.get("default_model_id"), 200)
    try:
        default_size = _normalize_size(payload.get("default_size"))
    except ImageStudioError as exc:
        raise ImageStudioError("默认画面比例格式无效。", "IMAGE_SETTINGS_SIZE_INVALID") from exc
    raw_count = payload.get("default_count", 1)
    if isinstance(raw_count, bool):
        raise ImageStudioError("默认生成张数必须是整数。", "IMAGE_SETTINGS_COUNT_INVALID")
    try:
        default_count = int(raw_count)
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("默认生成张数必须是整数。", "IMAGE_SETTINGS_COUNT_INVALID") from exc
    if not 1 <= default_count <= IMAGE_COUNT_MAX:
        raise ImageStudioError(f"默认生成张数必须在 1–{IMAGE_COUNT_MAX} 张之间。", "IMAGE_SETTINGS_COUNT_INVALID")
    default_quality = _safe_text(payload.get("default_quality"), 16) or "auto"
    if default_quality not in {"auto", "low", "medium", "high"}:
        raise ImageStudioError("默认画质参数无效。", "IMAGE_SETTINGS_QUALITY_INVALID")
    default_output_format = (_safe_text(payload.get("default_output_format"), 8) or "png").lower()
    if default_output_format not in IMAGE_FORMAT_MIME:
        raise ImageStudioError("默认输出格式仅支持 png、jpeg、webp。", "IMAGE_SETTINGS_FORMAT_INVALID")
    default_negative_prompt = _safe_text(payload.get("default_negative_prompt"), 4000)
    image_retention_enabled = payload.get("image_retention_enabled", False)
    if not isinstance(image_retention_enabled, bool):
        raise ImageStudioError("图片自动清理开关格式无效。", "IMAGE_SETTINGS_RETENTION_INVALID")
    raw_retention_days = payload.get("image_retention_days", 30)
    if isinstance(raw_retention_days, bool):
        raise ImageStudioError("图片保留周期必须是整数。", "IMAGE_SETTINGS_RETENTION_INVALID")
    try:
        image_retention_days = int(raw_retention_days)
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("图片保留周期必须是整数。", "IMAGE_SETTINGS_RETENTION_INVALID") from exc
    if not 1 <= image_retention_days <= IMAGE_RETENTION_MAX_DAYS:
        raise ImageStudioError(
            f"图片保留周期必须在 1–{IMAGE_RETENTION_MAX_DAYS} 天之间。",
            "IMAGE_SETTINGS_RETENTION_INVALID",
        )

    with SessionLocal.begin() as session:
        if default_model_id:
            logical_model = session.get(ImageLogicalModel, default_model_id)
            if not logical_model or not logical_model.enabled:
                raise ImageStudioError("默认模型必须是当前已启用的逻辑模型。", "IMAGE_SETTINGS_MODEL_INVALID")
            capabilities = _json(logical_model.capabilities_json, {})
            allowed_sizes = capabilities.get("sizes") if isinstance(capabilities.get("sizes"), list) else []
            if allowed_sizes and default_size not in allowed_sizes:
                raise ImageStudioError("默认画面比例不在该模型支持的能力范围内。", "IMAGE_SETTINGS_SIZE_INVALID")
            allowed_qualities = capabilities.get("qualities") if isinstance(capabilities.get("qualities"), list) else []
            if allowed_qualities and default_quality not in allowed_qualities:
                raise ImageStudioError("默认画质不在该模型支持的能力范围内。", "IMAGE_SETTINGS_QUALITY_INVALID")
            allowed_formats = capabilities.get("output_formats") if isinstance(capabilities.get("output_formats"), list) else []
            if allowed_formats and default_output_format not in allowed_formats:
                raise ImageStudioError("默认输出格式不在该模型支持的能力范围内。", "IMAGE_SETTINGS_FORMAT_INVALID")
            try:
                max_count = min(IMAGE_COUNT_MAX, int(capabilities.get("max_images_per_job") or IMAGE_COUNT_MAX))
            except (TypeError, ValueError):
                max_count = IMAGE_COUNT_MAX
            if default_count > max_count:
                raise ImageStudioError(f"该模型单次最多支持 {max_count} 张图片。", "IMAGE_SETTINGS_COUNT_INVALID")

        settings = {
            "default_model_id": default_model_id,
            "default_size": default_size,
            "default_count": default_count,
            "default_quality": default_quality,
            "default_output_format": default_output_format,
            "default_negative_prompt": default_negative_prompt,
            "image_retention_enabled": image_retention_enabled,
            "image_retention_days": image_retention_days,
        }
        encoded = json.dumps(settings, ensure_ascii=False)
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, IMAGE_STUDIO_SETTINGS_KEY))
        if row is None:
            session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key=IMAGE_STUDIO_SETTINGS_KEY, value=encoded))
        else:
            row.value = encoded
            row.updated_at = now()
        return settings


def availability() -> dict:
    channels = list_channels()
    image_channels = [
        image_channel
        for row in channels
        if (image_channel := _image_channel_view(row)) is not None
    ]
    with SessionLocal() as session:
        points_rule = _image_points_rule(session)
        settings = _read_image_studio_settings(session)
    configured_channels = [row for row in image_channels if row["enabled"] and row["models"]]
    if not configured_channels:
        return {
            "configured": False,
            "available": False,
            "reason": "管理员尚未配置生图渠道。",
            "channels": image_channels,
            "logical_models": [],
            "points": points_rule,
            "defaults": settings,
        }

    active_channels = [row for row in configured_channels if row["health_status"] in {"healthy", "degraded"}]
    primary = (active_channels or configured_channels)[0]
    usable_logical_models = [item for item in list_logical_models() if item["enabled"] and any(
        binding["enabled"] and binding["channel_enabled"] and binding["health_status"] in {"healthy", "degraded"}
        for binding in item["bindings"]
    )]
    all_logical_models = [item for item in list_logical_models() if item["enabled"] and any(
        binding["enabled"] and binding["channel_enabled"]
        for binding in item["bindings"]
    )]
    logical_models = usable_logical_models if active_channels else all_logical_models
    models = list(dict.fromkeys(
        model
        for channel in (active_channels or configured_channels)
        for model in channel["models"]
    ))
    configured_default = next((item for item in logical_models if item["id"] == settings["default_model_id"]), None)
    default_model = configured_default or next((item for item in logical_models if item["is_default"]), None)
    default_model_id = default_model["id"] if default_model else settings["default_model_id"] or primary["model"]
    defaults = {**settings, "default_model_id": default_model_id}
    available = bool(active_channels)
    return {
        "configured": True,
        "available": available,
        "reason": "" if available else "生图渠道已配置，但当前全部渠道正在冷却，请稍后重试或检查渠道配置。",
        "provider": primary["provider"],
        "model": primary["model"],
        "models": models,
        "logical_models": logical_models,
        "default_model_id": default_model_id,
        "defaults": defaults,
        "points": points_rule,
        "channels": image_channels,
        "policy": {
            "daily_jobs": None,
            "max_active_jobs": IMAGE_ACTIVE_JOB_LIMIT,
            "max_images_per_job": IMAGE_COUNT_MAX,
            "max_storage_bytes": None,
            "prompt_max_length": IMAGE_PROMPT_MAX,
            "reference_max_count": IMAGE_REFERENCE_MAX,
        },
    }


def usage(owner_id: int) -> dict:
    day_start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    with SessionLocal() as session:
        points_rule = session.get(ImagePointsRule, 1)
        daily_used = int(session.scalar(
            select(func.count()).select_from(ImageJob).where(
                ImageJob.owner_id == int(owner_id),
                ImageJob.created_at >= day_start,
            )
        ) or 0)
        active_count = _active_job_count(session, owner_id)
        storage_bytes = int(session.scalar(
            select(func.coalesce(func.sum(ImageAsset.bytes), 0)).where(
                ImageAsset.owner_id == int(owner_id),
                ImageAsset.deleted_at.is_(None),
            )
        ) or 0)
        return {
            "daily_used": daily_used,
            "daily_limit": None,
            "active_jobs": active_count,
            "active_limit": IMAGE_ACTIVE_JOB_LIMIT,
            "storage_bytes": storage_bytes,
            "storage_limit_bytes": None,
            "points_balance": int(session.scalar(select(ImagePointAccount.balance).where(ImagePointAccount.owner_id == int(owner_id))) or 0),
            "points_enabled": bool(points_rule.enabled) if points_rule else False,
        }


def _image_points_rule(session) -> dict:
    row = session.get(ImagePointsRule, 1)
    multipliers = _json(row.quality_multipliers_json, DEFAULT_IMAGE_POINT_MULTIPLIERS) if row else DEFAULT_IMAGE_POINT_MULTIPLIERS
    if not isinstance(multipliers, dict):
        multipliers = DEFAULT_IMAGE_POINT_MULTIPLIERS
    return {
        "enabled": bool(row.enabled) if row else False,
        "default_base_points": int(row.default_base_points or 0) if row else 0,
        "quality_multipliers": {**DEFAULT_IMAGE_POINT_MULTIPLIERS, **multipliers},
        "updated_by": row.updated_by if row else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


def _reserve_image_points(session, owner_id: int, job_id: str, params: dict, requested_model_id: Optional[str]) -> None:
    rule = _image_points_rule(session)
    actual_model_id = params.get("actual_logical_model_id") or requested_model_id
    logical_model = session.get(ImageLogicalModel, actual_model_id) if actual_model_id else None
    base_points = int(logical_model.base_points or 0) if logical_model else 0
    if base_points <= 0:
        base_points = rule["default_base_points"]
    multiplier = int(rule["quality_multipliers"].get(params.get("quality", "auto"), 100))
    count = int(params.get("count", 1))
    reserved = math.ceil(base_points * multiplier * count / 100) if rule["enabled"] else 0
    params["points_snapshot"] = {
        "enabled": rule["enabled"],
        "base_points": base_points,
        "quality_multiplier": multiplier,
        "count": count,
        "reserved": reserved,
        "settled": False,
        "model_id": actual_model_id,
    }
    if not rule["enabled"] or reserved <= 0:
        return
    account = session.scalar(select(ImagePointAccount).where(ImagePointAccount.owner_id == int(owner_id)).with_for_update())
    if account is None:
        account = ImagePointAccount(owner_id=int(owner_id), balance=0, updated_at=now())
        session.add(account)
        session.flush()
    if int(account.balance or 0) < reserved:
        raise ImageStudioError(f"生图积分不足，本次需要 {reserved} 分，当前余额 {int(account.balance or 0)} 分。", "IMAGE_POINTS_INSUFFICIENT")
    account.balance = int(account.balance or 0) - reserved
    account.updated_at = now()
    session.add(ImagePointTransaction(
        id=uuid.uuid4().hex,
        transaction_key=f"reserve:{job_id}",
        owner_id=int(owner_id),
        job_id=job_id,
        kind="reserve",
        delta=-reserved,
        balance_after=account.balance,
        note=f"生图预扣 {reserved} 分",
        created_at=now(),
    ))


def _settle_image_points(session, job: ImageJob, succeeded_images: int, note: str = "") -> int:
    params = _json(job.params_json, {})
    snapshot = params.get("points_snapshot")
    if not isinstance(snapshot, dict) or not snapshot.get("enabled") or snapshot.get("settled"):
        return 0
    reserved = max(0, int(snapshot.get("reserved", 0)))
    if reserved <= 0:
        snapshot["settled"] = True
        job.params_json = json.dumps(params, ensure_ascii=False)
        return 0
    transaction_key = f"settle:{job.id}"
    if session.scalar(select(ImagePointTransaction.id).where(ImagePointTransaction.transaction_key == transaction_key)):
        snapshot["settled"] = True
        job.params_json = json.dumps(params, ensure_ascii=False)
        return 0
    count = max(0, min(int(succeeded_images), int(snapshot.get("count", job.requested_images or 1))))
    actual = math.ceil(int(snapshot.get("base_points", 0)) * int(snapshot.get("quality_multiplier", 100)) * count / 100)
    refund = max(0, reserved - actual)
    account = session.scalar(select(ImagePointAccount).where(ImagePointAccount.owner_id == int(job.owner_id)).with_for_update())
    if account is None:
        raise ImageStudioError("生图积分账户不存在，无法结算。", "IMAGE_POINTS_ACCOUNT_MISSING")
    account.balance = int(account.balance or 0) + refund
    account.updated_at = now()
    snapshot["settled"] = True
    snapshot["succeeded_images"] = count
    snapshot["charged"] = reserved - refund
    params["points_snapshot"] = snapshot
    job.params_json = json.dumps(params, ensure_ascii=False)
    session.add(ImagePointTransaction(
        id=uuid.uuid4().hex,
        transaction_key=transaction_key,
        owner_id=int(job.owner_id),
        job_id=job.id,
        kind="refund" if refund else "settlement",
        delta=refund,
        balance_after=account.balance,
        note=_safe_text(note, 300) or (f"部分结果退款 {refund} 分" if refund else f"生图结算 {actual} 分"),
        created_at=now(),
    ))
    return refund


def image_points_overview(limit: int = 100) -> dict:
    with SessionLocal() as session:
        rule = _image_points_rule(session)
        balances = session.scalars(select(ImagePointAccount).order_by(ImagePointAccount.balance.desc(), ImagePointAccount.owner_id).limit(1000)).all()
        entries = session.scalars(select(ImagePointTransaction).order_by(ImagePointTransaction.created_at.desc(), ImagePointTransaction.id).limit(max(1, min(int(limit), 200)))).all()
        usernames = {user.id: user.username for user in session.scalars(select(User).where(User.id.in_([row.owner_id for row in balances] + [row.owner_id for row in entries]))).all()}
        return {
            "rule": rule,
            "total_balance": sum(int(row.balance or 0) for row in balances),
            "accounts": [{"owner_id": row.owner_id, "username": usernames.get(row.owner_id, ""), "balance": int(row.balance or 0)} for row in balances],
            "entries": [{
                "id": row.id,
                "owner_id": row.owner_id,
                "username": usernames.get(row.owner_id, ""),
                "job_id": row.job_id,
                "kind": row.kind,
                "delta": row.delta,
                "balance_after": row.balance_after,
                "note": row.note,
                "created_by": row.created_by,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            } for row in entries],
        }


def update_image_points_rule(admin_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ImageStudioError("积分规则格式无效。", "IMAGE_POINTS_RULE_INVALID")
    try:
        default_base_points = int(payload.get("default_base_points", 0))
        multipliers = payload.get("quality_multipliers", DEFAULT_IMAGE_POINT_MULTIPLIERS)
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("积分规则格式无效。", "IMAGE_POINTS_RULE_INVALID") from exc
    if not 0 <= default_base_points <= 1_000_000 or not isinstance(multipliers, dict):
        raise ImageStudioError("积分规则格式无效。", "IMAGE_POINTS_RULE_INVALID")
    normalized_multipliers = {}
    for quality in ("auto", "low", "medium", "high"):
        try:
            value = int(multipliers.get(quality, DEFAULT_IMAGE_POINT_MULTIPLIERS[quality]))
        except (TypeError, ValueError) as exc:
            raise ImageStudioError("画质积分倍率无效。", "IMAGE_POINTS_RULE_INVALID") from exc
        if not 0 <= value <= 10000:
            raise ImageStudioError("画质积分倍率范围为 0 到 10000。", "IMAGE_POINTS_RULE_INVALID")
        normalized_multipliers[quality] = value
    with SessionLocal.begin() as session:
        row = session.get(ImagePointsRule, 1)
        if row is None:
            row = ImagePointsRule(id=1)
            session.add(row)
        row.enabled = bool(payload.get("enabled", False))
        row.default_base_points = default_base_points
        row.quality_multipliers_json = json.dumps(normalized_multipliers)
        row.updated_by, row.updated_at = int(admin_id), now()
        session.flush()
        return _image_points_rule(session)


def grant_image_points(admin_id: int, owner_id: int, amount: int, note: str, request_key: str) -> dict:
    try:
        owner_id = int(owner_id)
        amount = int(amount)
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("赠送积分数量无效。", "IMAGE_POINTS_GRANT_INVALID") from exc
    note = _safe_text(note, 300)
    request_key = _safe_text(request_key, 100)
    if not 1 <= amount <= 100_000_000 or not note or not request_key:
        raise ImageStudioError("赠送积分需要正数数量、说明和幂等键。", "IMAGE_POINTS_GRANT_INVALID")
    transaction_key = f"grant:{request_key}"
    with SessionLocal.begin() as session:
        existing = session.scalar(select(ImagePointTransaction).where(ImagePointTransaction.transaction_key == transaction_key))
        if existing:
            return {"owner_id": existing.owner_id, "balance": existing.balance_after, "delta": existing.delta, "transaction_id": existing.id}
        _lock_owner(session, owner_id)
        account = session.scalar(select(ImagePointAccount).where(ImagePointAccount.owner_id == int(owner_id)).with_for_update())
        if account is None:
            account = ImagePointAccount(owner_id=int(owner_id), balance=0, updated_at=now())
            session.add(account)
            session.flush()
        account.balance = int(account.balance or 0) + amount
        account.updated_at = now()
        transaction = ImagePointTransaction(
            id=uuid.uuid4().hex,
            transaction_key=transaction_key,
            owner_id=int(owner_id),
            kind="grant",
            delta=amount,
            balance_after=account.balance,
            note=note,
            created_by=int(admin_id),
            created_at=now(),
        )
        session.add(transaction)
        return {"owner_id": int(owner_id), "balance": account.balance, "delta": amount, "transaction_id": transaction.id}


def _lock_owner(session, owner_id: int) -> None:
    owner = session.scalar(select(User.id).where(User.id == int(owner_id)).with_for_update())
    if owner is None:
        raise ImageStudioError("用户不存在。", "IMAGE_USER_NOT_FOUND")


def _check_submission_limits(session, owner_id: int, *, active_jobs: int) -> None:
    _lock_owner(session, owner_id)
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
    protocol = _safe_text(payload.get("protocol"), 24) or "openai"
    if protocol not in {"openai", "sub2api", "stable-diffusion", "compatible"}:
        raise ImageStudioError("接口协议无效。", "IMAGE_PROTOCOL_INVALID")
    auth_mode = _safe_text(payload.get("auth_mode"), 24) or "bearer"
    if auth_mode not in {"bearer", "x-api-key", "custom", "none"}:
        raise ImageStudioError("鉴权方式无效。", "IMAGE_AUTH_MODE_INVALID")
    auth_header = _safe_text(payload.get("auth_header"), 120)
    auth_prefix = _safe_text(payload.get("auth_prefix"), 64)
    api_key = str(payload.get("api_key") or "")
    if len(api_key) > 4096 or "\r" in api_key or "\n" in api_key or "\r" in auth_prefix or "\n" in auth_prefix:
        raise ImageStudioError("渠道鉴权信息格式无效。", "IMAGE_API_KEY_INVALID")
    try:
        cost_per_image_cents = int(payload["cost_per_image_cents"]) if "cost_per_image_cents" in payload else None
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("单张上游成本无效。", "IMAGE_CHANNEL_COST_INVALID") from exc
    cost_currency = _safe_text(payload.get("cost_currency"), 3).upper() if "cost_currency" in payload else None
    if cost_per_image_cents is not None and (cost_per_image_cents < 0 or cost_per_image_cents > 100_000_000):
        raise ImageStudioError("单张上游成本或币种格式无效。", "IMAGE_CHANNEL_COST_INVALID")
    if cost_currency is not None and not re.fullmatch(r"[A-Z]{3}", cost_currency):
        raise ImageStudioError("单张上游成本或币种格式无效。", "IMAGE_CHANNEL_COST_INVALID")
    if auth_mode == "custom" and (not auth_header or not re.fullmatch(r"[A-Za-z0-9-]{1,120}", auth_header)):
        raise ImageStudioError("自定义鉴权需要有效的请求头名称。", "IMAGE_AUTH_HEADER_INVALID")
    base_url = _safe_text(payload.get("base_url"), 1024)
    if provider == "openai-compatible":
        try:
            parsed_base_url = urlsplit(base_url)
            _ = parsed_base_url.port
        except ValueError as exc:
            raise ImageStudioError("Base URL 格式无效。", "IMAGE_CHANNEL_URL_INVALID") from exc
        if parsed_base_url.scheme not in {"http", "https"} or not parsed_base_url.hostname or parsed_base_url.username or parsed_base_url.password or parsed_base_url.query or parsed_base_url.fragment:
            raise ImageStudioError("生图渠道必须配置不带凭证和查询参数的 http(s) Base URL。", "IMAGE_CHANNEL_URL_INVALID")
    create_path = _safe_channel_path(payload.get("create_path"))
    edit_path = _safe_channel_path(payload.get("edit_path"))
    query_path = _safe_channel_path(payload.get("query_path"))
    if query_path and query_path.count(":task_id") != 1:
        raise ImageStudioError("异步查询路径必须且只能包含一个 :task_id。", "IMAGE_CHANNEL_PATH_INVALID")
    with SessionLocal.begin() as session:
        model_overrides = _model_category_overrides(session)
        row = session.get(ImageChannel, channel_id) if channel_id else None
        requested_model = _safe_text(payload.get("model"), 200)
        if "models" in payload:
            raw_models = payload.get("models")
            if isinstance(raw_models, str):
                raw_models = raw_models.replace("，", ",").replace("\r", "\n").replace(",", "\n").split("\n")
            if not isinstance(raw_models, list):
                raise ImageStudioError("模型目录格式无效。", "IMAGE_MODELS_INVALID")
            models: list[str] = []
            for item in raw_models:
                model_name = _safe_text(item, 200)
                if model_name and model_name not in models:
                    models.append(model_name)
            models = models[:100]
        else:
            models = _channel_models(row)

        model = requested_model or (row.model if row is not None else "") or (models[0] if models else "temu-box-demo")
        if model not in models:
            models.insert(0, model)
        else:
            models.remove(model)
            models.insert(0, model)
        raw_model_categories = payload.get("model_categories")
        if raw_model_categories is not None:
            if not isinstance(raw_model_categories, dict):
                raise ImageStudioError("模型类型配置格式无效。", "IMAGE_MODEL_CATEGORY_INVALID")
            for raw_model, raw_category in raw_model_categories.items():
                model_name = _safe_text(raw_model, 200)
                if model_name not in models:
                    continue
                category = _safe_text(raw_category, 24)
                if category and category not in IMAGE_MODEL_CATEGORIES:
                    raise ImageStudioError(
                        f"模型「{model_name}」的类型无效。",
                        "IMAGE_MODEL_CATEGORY_INVALID",
                    )
                if category:
                    model_overrides[model_name] = category
                else:
                    model_overrides.pop(model_name, None)
        for model_name in models:
            category = model_overrides.get(model_name, "")
            if (
                category in {"text", "vision"}
                and (provider == "fake" or protocol == "stable-diffusion")
            ):
                raise ImageStudioError(
                    "本地模拟和 Stable Diffusion 渠道只能配置图片模型。",
                    "IMAGE_MODEL_CATEGORY_PROTOCOL_INVALID",
                )
        raw_model_routes = payload.get("model_routes") if "model_routes" in payload else [
            route for route in _channel_routes(row) if route.get("model") in models
        ]
        model_routes = _normalize_model_routes(raw_model_routes, models)
        if row is None:
            row = ImageChannel(id=uuid.uuid4().hex, name=name, provider=provider, base_url=base_url or None, model=model)
            session.add(row)
        else:
            row.name, row.provider, row.base_url, row.model = name, provider, base_url or None, model
        row.protocol = protocol
        row.auth_mode = auth_mode
        row.auth_header = auth_header or None
        row.auth_prefix = auth_prefix or None
        row.create_path = create_path or None
        row.edit_path = edit_path or None
        row.query_path = query_path or None
        row.models_json = json.dumps(models, ensure_ascii=False)
        row.model_routes_json = json.dumps(model_routes, ensure_ascii=False)
        if cost_per_image_cents is not None:
            row.cost_per_image_cents = cost_per_image_cents
        if cost_currency is not None:
            row.cost_currency = cost_currency
        row.enabled = bool(payload.get("enabled", True))
        row.priority = max(0, min(10000, int(payload.get("priority", row.priority or 100))))
        if api_key:
            if not credential_cipher.enabled():
                raise ImageStudioError("未配置 CREDENTIAL_KEY，无法保存渠道密钥。", "IMAGE_KEY_UNAVAILABLE")
            row.api_key_ciphertext = credential_cipher.encrypt(api_key)
            row.api_key_updated_at = now()
        row.updated_at = now()
        session.flush()
        _save_model_category_overrides(session, model_overrides)
        _sync_logical_models(session)
        return _channel_dict(row, model_overrides=model_overrides)


def _safe_channel_path(value: object) -> str:
    path = _safe_text(value, 500).strip()
    if not path:
        return ""
    if path.startswith(("http://", "https://")) or ".." in path or not re.fullmatch(r"[A-Za-z0-9._~!$&'()*+,;=:@%/-]+", path):
        raise ImageStudioError("接口路径只能填写相对路径，且不能包含查询串。", "IMAGE_CHANNEL_PATH_INVALID")
    return path.lstrip("/")


def delete_channel(channel_id: str) -> bool:
    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id)
        if not row:
            return False
        session.delete(row)
        session.flush()
        _sync_logical_models(session)
        return True


def set_channel_enabled(channel_id: str, enabled: bool) -> dict:
    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id)
        if not row:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        model_overrides = _model_category_overrides(session)
        row.enabled = bool(enabled)
        row.updated_at = now()
        _sync_logical_models(session)
        return _channel_dict(row, model_overrides=model_overrides)


def _channel_auth_headers(api_key: str, auth_mode: str = "bearer", auth_header: str = "", auth_prefix: str = "") -> dict[str, str]:
    if auth_mode not in {"bearer", "x-api-key", "custom", "none"}:
        raise ImageStudioError("鉴权方式无效。", "IMAGE_AUTH_MODE_INVALID")
    if not api_key or auth_mode == "none":
        return {}
    if auth_mode == "x-api-key":
        return {"X-API-Key": api_key}
    if auth_mode == "custom":
        if not re.fullmatch(r"[A-Za-z0-9-]{1,120}", auth_header or ""):
            raise ImageStudioError("自定义鉴权请求头无效。", "IMAGE_AUTH_HEADER_INVALID")
        prefix = auth_prefix.strip()
        return {auth_header: f"{prefix} {api_key}".strip()}
    prefix = (auth_prefix or "Bearer").strip()
    return {"Authorization": f"{prefix} {api_key}".strip()}


def _upstream_request_headers(accept: str = "application/json") -> dict[str, str]:
    return {
        "Accept": accept,
        "Accept-Language": UPSTREAM_ACCEPT_LANGUAGE,
        "User-Agent": UPSTREAM_USER_AGENT,
        "Connection": "close",
    }


def _channel_endpoint(base_url: str, configured_path: str, fallback: str) -> str:
    configured = _safe_text(configured_path, 500).strip()
    suffix = configured or fallback
    return base_url.rstrip("/") + "/" + suffix.lstrip("/")


def discover_channel_models(
    base_url: str,
    api_key: str = "",
    protocol: str = "openai",
    auth_mode: str = "bearer",
    auth_header: str = "",
    auth_prefix: str = "",
) -> dict:
    if protocol not in {"openai", "sub2api", "stable-diffusion", "compatible"}:
        raise ImageStudioError("接口协议无效。", "IMAGE_PROTOCOL_INVALID")
    raw = _safe_text(base_url, 1024).rstrip("/")
    api_key = str(api_key or "").strip()
    if len(api_key) > 4096 or "\r" in api_key or "\n" in api_key:
        raise ImageStudioError("API Key 格式无效。", "IMAGE_API_KEY_INVALID")
    try:
        parsed = urlsplit(raw)
        port = parsed.port or (80 if parsed.scheme == "http" else 443)
    except ValueError as exc:
        raise ImageStudioError("Base URL 格式无效。", "IMAGE_CHANNEL_URL_INVALID") from exc
    allowed_schemes = {"http", "https"} if protocol == "stable-diffusion" else {"https"}
    if parsed.scheme not in allowed_schemes or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or parsed.query:
        message = "Stable Diffusion 地址格式无效。" if protocol == "stable-diffusion" else "模型探测只允许 HTTPS 公网 Base URL。"
        raise ImageStudioError(message, "IMAGE_CHANNEL_URL_INVALID")
    base_path = parsed.path.rstrip("/")
    if protocol == "stable-diffusion":
        endpoint_path = f"{base_path}/sdapi/v1/sd-models"
    else:
        endpoint_path = f"{base_path}/models" if base_path.endswith("/v1") else f"{base_path}/v1/models"
    request_target = urlunsplit(("", "", endpoint_path or "/v1/models", parsed.query, ""))
    addresses = _resolved_addresses(parsed.hostname, port) if protocol == "stable-diffusion" else _public_addresses(parsed.hostname, port)
    connection_error: Optional[Exception] = None

    for address in addresses:
        connection_type = _PinnedHTTPConnection if parsed.scheme == "http" else _PinnedHTTPSConnection
        connection = connection_type(parsed.hostname, port, address, 15)
        try:
            headers = _upstream_request_headers()
            headers.update(_channel_auth_headers(api_key, auth_mode, auth_header, auth_prefix))
            connection.request("GET", request_target, headers=headers)
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                raise ImageStudioError("模型目录接口返回重定向，已拒绝跟随。", "IMAGE_MODEL_DISCOVERY_REDIRECT")
            if response.status < 200 or response.status >= 300:
                raise ImageStudioError(f"上游模型目录请求失败（HTTP {response.status}）。", "IMAGE_MODEL_DISCOVERY_FAILED")
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ImageStudioError("上游模型目录响应超过大小限制。", "IMAGE_MODEL_DISCOVERY_TOO_LARGE")
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ImageStudioError("上游模型目录响应不是有效 JSON。", "IMAGE_MODEL_DISCOVERY_INVALID") from exc
            items = data if protocol == "stable-diffusion" else data.get("data", []) if isinstance(data, dict) else []
            model_key = "title" if protocol == "stable-diffusion" else "id"
            models = list(dict.fromkeys(
                _safe_text(item.get(model_key), 200)
                for item in items
                if isinstance(item, dict) and _safe_text(item.get(model_key), 200)
            )) if isinstance(items, list) else []
            return {"models": models[:100], "count": min(len(models), 100), "endpoint": endpoint_path}
        except ImageStudioError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            connection_error = exc
        finally:
            connection.close()

    logger.warning("生图渠道模型目录探测失败：%s", type(connection_error).__name__ if connection_error else "unknown")
    raise ImageStudioError("连接上游模型目录失败。", "IMAGE_MODEL_DISCOVERY_FAILED") from connection_error


def probe_channel_models(channel_id: str, sync_models: bool = False) -> dict:
    with SessionLocal() as session:
        row = session.get(ImageChannel, channel_id)
        if row is None:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        base_url = row.base_url or ""
        protocol = row.protocol or "openai"
        provider = row.provider
        current_models = _channel_models(row)
        auth_mode = row.auth_mode or "bearer"
        auth_header = row.auth_header or ""
        auth_prefix = row.auth_prefix or ""
        try:
            api_key = credential_cipher.decrypt(row.api_key_ciphertext) if row.api_key_ciphertext else ""
        except credential_cipher.CredentialError as exc:
            raise ImageStudioError("渠道密钥无法解密，请重新保存密钥。", "IMAGE_CHANNEL_KEY_INVALID") from exc

    if provider == "fake":
        result = {"models": current_models, "count": len(current_models), "endpoint": "local"}
        message = f"本地模拟渠道可用，当前配置 {len(current_models)} 个模型。"
        probe_ok = True
    else:
        try:
            result = discover_channel_models(base_url, api_key, protocol, auth_mode, auth_header, auth_prefix)
            message = f"模型目录连接正常，发现 {result['count']} 个模型。"
            probe_ok = True
        except ImageStudioError as exc:
            result = {"models": [], "count": 0, "endpoint": ""}
            message = f"模型目录探测失败：{exc} 已配置的模型仍可用于生图。"
            probe_ok = False

    with SessionLocal.begin() as session:
        row = session.get(ImageChannel, channel_id)
        if row is None:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        model_overrides = _model_category_overrides(session)
        row.last_probe_at = now()
        row.last_probe_ok = probe_ok
        row.last_probe_message = message[:500]
        if probe_ok and sync_models and provider != "fake" and result["models"]:
            default_model = row.model if row.model in result["models"] else result["models"][0]
            row.model = default_model
            ordered_models = [default_model, *(model for model in result["models"] if model != default_model)]
            row.models_json = json.dumps(ordered_models, ensure_ascii=False)
        row.updated_at = now()
        _sync_logical_models(session)
        channel = _channel_dict(row, model_overrides=model_overrides)
    return {"ok": probe_ok, "message": message, "models": channel["models"], "channel": channel}


def _choose_channel(session, model: str = "") -> ImageChannel:
    _refresh_expired_channel_cooldowns(session)
    overrides = _model_category_overrides(session)
    rows = session.query(ImageChannel).filter(
        ImageChannel.enabled.is_(True),
        ImageChannel.health_status.in_(("healthy", "degraded")),
    ).order_by(ImageChannel.priority, ImageChannel.created_at).all()
    eligible: list[tuple[ImageChannel, list[str]]] = []
    for row in rows:
        categories, _ = _channel_model_categories(row, overrides)
        image_models = [
            name for name, meta in categories.items()
            if meta.get("category") == "image"
        ]
        if image_models:
            eligible.append((row, image_models))
    if not eligible:
        raise ImageStudioError("管理员尚未配置生图渠道。", "IMAGE_CHANNEL_UNAVAILABLE")
    if model:
        for row, image_models in eligible:
            if model in image_models:
                return row
        raise ImageStudioError("所选模型未绑定到已启用的渠道。", "IMAGE_MODEL_UNAVAILABLE")
    return next(
        (row for row, image_models in eligible if row.model in image_models),
        eligible[0][0],
    )


def _model_supports_request(model: ImageLogicalModel, params: dict) -> bool:
    capabilities = _json(model.capabilities_json, {})
    if params.get("references") and capabilities.get("supports_reference_image") is False:
        return False
    if params.get("mask_upload_id") and capabilities.get("supports_mask") is False:
        return False
    max_count = capabilities.get("max_images_per_job")
    if max_count is not None and int(params.get("count", 1)) > int(max_count):
        return False
    for field, parameter in (("sizes", "size"), ("qualities", "quality"), ("output_formats", "output_format")):
        allowed = capabilities.get(field)
        if isinstance(allowed, list) and allowed and params.get(parameter) not in allowed:
            return False
    return True


def _choose_logical_route(session, requested_model: str, params: dict) -> tuple[ImageChannel, str, Optional[str], Optional[str]]:
    _refresh_expired_channel_cooldowns(session)
    requested = session.get(ImageLogicalModel, requested_model) if requested_model else session.scalar(
        select(ImageLogicalModel).where(ImageLogicalModel.is_default.is_(True), ImageLogicalModel.enabled.is_(True))
    )
    if requested is None:
        channel = _choose_channel(session, requested_model)
        if requested_model:
            model_name = requested_model
        else:
            categories, _ = _channel_model_categories(
                channel,
                _model_category_overrides(session),
            )
            image_models = [
                name for name, meta in categories.items()
                if meta.get("category") == "image"
            ]
            model_name = channel.model if channel.model in image_models else image_models[0]
        return channel, model_name, None, None

    pending = [requested.id]
    visited: set[str] = set()
    last_capability_error = False
    while pending:
        model_id = pending.pop(0)
        if model_id in visited:
            continue
        visited.add(model_id)
        model = session.get(ImageLogicalModel, model_id)
        if model is None:
            continue
        if model.enabled:
            if not _model_supports_request(model, params):
                last_capability_error = True
            else:
                bindings = _logical_bindings(model)
                channel_ids = list(dict.fromkeys(item.get("channel_id") for item in bindings if item.get("channel_id")))
                channels = {channel.id: channel for channel in session.scalars(select(ImageChannel).where(
                    ImageChannel.id.in_(channel_ids),
                    ImageChannel.enabled.is_(True),
                    ImageChannel.health_status.in_(("healthy", "degraded")),
                )).all()} if channel_ids else {}
                candidates = [
                    (binding, channels[binding["channel_id"]])
                    for binding in bindings
                    if binding.get("enabled", True)
                    and binding.get("channel_id") in channels
                    and binding.get("upstream_model") in _channel_models(channels[binding["channel_id"]])
                ]
                if candidates:
                    first_priority = min(int(binding.get("priority", 100)) for binding, _ in candidates)
                    first_tier = [(binding, channel) for binding, channel in candidates if int(binding.get("priority", 100)) == first_priority]
                    binding, channel = random.choices(first_tier, weights=[int(item[0].get("weight", 1)) for item in first_tier], k=1)[0]
                    return channel, binding["upstream_model"], requested.id, model.id
        if len(visited) == 1 or model.id != requested.id:
            pending.extend(item for item in _json(model.fallback_chain_json, []) if isinstance(item, str))

    if last_capability_error:
        raise ImageStudioError("所选逻辑模型能力不支持当前图片参数。", "IMAGE_MODEL_CAPABILITY_UNSUPPORTED")
    raise ImageStudioError("所选逻辑模型及其备用链当前没有可用渠道。", "IMAGE_MODEL_UNAVAILABLE")


def _apply_logical_route(session, params: dict) -> tuple[ImageChannel, Optional[str]]:
    selected_model = _safe_text(params.get("model"), 200)
    channel, upstream_model, requested_id, actual_id = _choose_logical_route(session, selected_model, params)
    if requested_id:
        requested = session.get(ImageLogicalModel, requested_id)
        actual = session.get(ImageLogicalModel, actual_id) if actual_id else requested
        params["requested_logical_model_id"] = requested_id
        params["actual_logical_model_id"] = actual_id
        params["logical_model_name"] = requested.nickname or requested.id if requested else requested_id
        params["actual_logical_model_name"] = actual.nickname or actual.id if actual else actual_id
        params["fallback_used"] = bool(actual_id and actual_id != requested_id)
        params["model"] = upstream_model
        params["channel_name"] = channel.name
        params["channel_cost_per_image_cents"] = int(channel.cost_per_image_cents or 0)
        params["channel_cost_currency"] = channel.cost_currency or "USD"
        if not params.get("model"):
            raise ImageStudioError("逻辑模型没有可用的上游模型绑定。", "IMAGE_MODEL_UNAVAILABLE")
        return channel, requested_id
    params["model"] = upstream_model
    params["channel_name"] = channel.name
    params["channel_cost_per_image_cents"] = int(channel.cost_per_image_cents or 0)
    params["channel_cost_currency"] = channel.cost_currency or "USD"
    return channel, None


def _job_dict(session, row: ImageJob) -> dict:
    assets = session.query(ImageAsset).filter(ImageAsset.job_id == row.id, ImageAsset.deleted_at.is_(None)).order_by(ImageAsset.sort_order).all()
    outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id).order_by(ImageJobOutput.request_index)).all()
    previews = session.scalars(
        select(ImageJobPreview)
        .where(ImageJobPreview.job_id == row.id)
        .order_by(ImageJobPreview.request_index)
    ).all() if row.status == "running" else []
    output_by_index = {output.request_index: output for output in outputs}
    asset_by_index = {asset.sort_order: asset for asset in assets}
    active_asset_ids = {asset.id for asset in assets}
    assets_cleaned = not assets and any(
        output.status == "succeeded" and output.asset_id and output.asset_id not in active_asset_ids
        for output in outputs
    )
    output_slots = []
    for index in range(row.requested_images or 1):
        output = output_by_index.get(index)
        asset = asset_by_index.get(index)
        if output:
            output_slots.append({
                "request_index": index,
                "status": output.status,
                "asset_id": output.asset_id if output.asset_id in active_asset_ids else None,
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
        "logical_model_id": row.logical_model_id,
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
        "assets_cleaned": assets_cleaned,
        "outputs": output_slots,
        "assets": [
            {
                "id": asset.id,
                "url": f"/api/images/{asset.id}",
                "thumbnail_url": f"/api/images/{asset.id}/thumbnail?v={IMAGE_THUMBNAIL_VERSION}",
                "mime": asset.mime,
                "bytes": asset.bytes,
                "width": asset.width,
                "height": asset.height,
                "sort_order": asset.sort_order,
                "actual_params": _json(asset.actual_params_json, {}),
                "revised_prompt": asset.revised_prompt,
            }
            for asset in assets
        ],
        "preview_images": [
            {
                "request_index": preview.request_index,
                "url": (
                    f"/api/image-jobs/{row.id}/previews/{preview.request_index}"
                    f"?v={int(preview.updated_at.timestamp() * 1000)}"
                    if preview.updated_at else f"/api/image-jobs/{row.id}/previews/{preview.request_index}"
                ),
                "mime": preview.mime,
                "width": preview.width,
                "height": preview.height,
                "updated_at": preview.updated_at.isoformat() if preview.updated_at else None,
            }
            for preview in previews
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
        "params": _json(batch.params_json, {}),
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
        if batch.status == "active" and batch.next_index >= len(prompts) and batch.completed_jobs >= len(prompts):
            batch.status, batch.finished_at, batch.updated_at = "completed", now(), now()
        return None
    index = batch.next_index
    params = _json(batch.params_json, {})
    workflow_mode = _safe_text(params.get("ecom_workflow_mode"), 16)
    params["prompt"] = prompts[index]
    params["count"] = counts[index] if index < len(counts) else params.get("count", 1)
    ecom_project_id = params.get("ecom_project_id")
    if workflow_mode in {"step", "auto"} and ecom_project_id:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == str(ecom_project_id),
            ImageEcomProject.owner_id == batch.owner_id,
            ImageEcomProject.deleted_at.is_(None),
        ).with_for_update())
        project_params = _json(project.params_json, {}) if project else {}
        workflow = project_params.get("workflow") if isinstance(project_params, dict) else {}
        if (
            not isinstance(workflow, dict)
            or workflow.get("state") != "ready"
            or workflow.get("pause_requested") is True
        ):
            return None
    ecom_slot = None
    ecom_plan: dict = {}
    if ecom_project_id:
        ecom_slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == str(ecom_project_id),
            ImageEcomSlot.owner_id == batch.owner_id,
            ImageEcomSlot.order_index == index,
        ))
        if ecom_slot is None:
            raise ImageStudioError("电商套图槽位不存在，无法创建生图任务。", "IMAGE_ECOM_SLOT_MISSING")
        params["prompt"] = ecom_slot.compiled_prompt
        params["negative_prompt"] = ecom_slot.negative_prompt
        params["size"] = ecom_slot.size
        params["count"] = ecom_slot.candidate_count
        overlay = _json(ecom_slot.render_json, {})
        ecom_plan = overlay.get("visual_plan") if isinstance(overlay, dict) else {}
        ecom_plan = ecom_plan if isinstance(ecom_plan, dict) else {}
        if not ecom_slot.use_reference:
            params["references"] = []
        else:
            all_references = list(params.get("references") or [])
            selected_indexes = ecom_plan.get("reference_indexes")
            if isinstance(selected_indexes, list) and all_references:
                selected_references = []
                for raw_index in selected_indexes:
                    try:
                        number = int(raw_index)
                    except (TypeError, ValueError):
                        continue
                    if 1 <= number <= len(all_references):
                        selected_references.append(all_references[number - 1])
                if selected_references:
                    params["references"] = list(dict.fromkeys(selected_references))
    normalized = normalize_request(params)
    channel, logical_model_id = _apply_logical_route(session, normalized)
    job_id = uuid.uuid4().hex
    _reserve_image_points(session, batch.owner_id, job_id, normalized, logical_model_id)
    normalized.update({"batch_id": batch.id, "batch_index": index + 1, "batch_size": len(prompts)})
    if ecom_slot is not None:
        overlay = _json(ecom_slot.render_json, {})
        if isinstance(overlay, dict) and (
            overlay.get("mode") == "fixed_overlay" or overlay.get("brand_assets")
        ):
            normalized["ecom_overlay"] = overlay
            if overlay.get("brand_assets"):
                normalized["brand_asset_owner_id"] = batch.owner_id
        normalized.update({
            "ecom_project_id": ecom_slot.project_id,
            "ecom_slot_id": ecom_slot.id,
            "ecom_slot_key": ecom_slot.slot_key,
            "ecom_template_id": ecom_slot.template_id,
            "ecom_template_version": ecom_slot.template_version,
        })
        ecom_slot.job_id = job_id
        ecom_slot.updated_at = now()
        if workflow_mode in {"step", "auto"}:
            from app.services import image_ecom

            normalized["ecom_workflow_mode"] = workflow_mode
            image_ecom.mark_workflow_generating(session, ecom_slot, job_id)
    job_created_at = now() if workflow_mode in {"step", "auto"} else batch.created_at
    session.add(ImageJob(
        id=job_id,
        owner_id=batch.owner_id,
        request_key=f"batch:{batch.id}:{index}",
        prompt=normalized["prompt"],
        negative_prompt=normalized["negative_prompt"],
        params_json=json.dumps(normalized, ensure_ascii=False),
        provider=channel.provider,
        channel_id=channel.id,
        logical_model_id=logical_model_id,
        model=normalized["model"] or channel.model,
        requested_images=normalized["count"],
        progress=0,
        created_at=job_created_at,
        updated_at=job_created_at,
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
    if batch.status == "active" and batch.next_index >= len(prompts) and batch.completed_jobs >= len(prompts):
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
        batch = session.scalar(select(ImageJobBatch).where(
            ImageJobBatch.id == batch_id,
            ImageJobBatch.status == "active",
        ).with_for_update())
        if batch is None:
            continue
        batch_params = _json(batch.params_json, {})
        workflow_mode = _safe_text(batch_params.get("ecom_workflow_mode"), 16)
        while _active_job_count(session, owner_id) < IMAGE_ACTIVE_JOB_LIMIT:
            try:
                job_id = _create_next_batch_job(session, batch)
            except ImageStudioError as exc:
                batch.status, batch.last_error, batch.finished_at, batch.updated_at = "failed", str(exc)[:500], now(), now()
                break
            if not job_id:
                break
            scheduled_job_ids.append(job_id)
            session.flush()
            if workflow_mode in {"step", "auto"}:
                break
        if _active_job_count(session, owner_id) >= IMAGE_ACTIVE_JOB_LIMIT:
            break
    return scheduled_job_ids


def schedule_pending_for_owner(owner_id: int) -> list[str]:
    with SessionLocal.begin() as session:
        scheduled_job_ids = _schedule_pending_batches(session, int(owner_id))
    _wake_jobs(scheduled_job_ids)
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


def _schedule_poll_wakeup(job_id: str, delay: float) -> None:
    if IMAGE_WORKER_ENABLED and REDIS_URL:
        return
    timer = threading.Timer(max(0.1, delay), _spawn, args=(job_id,))
    timer.daemon = True
    timer.start()


def _record_async_submission(job_id: str, attempt_id: str, task_id: str, status: str) -> None:
    due_at = now() + timedelta(seconds=IMAGE_POLL_DELAY_SECONDS)
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        attempt = session.scalar(select(ImageJobAttempt).where(ImageJobAttempt.id == attempt_id).with_for_update())
        if not row or row.deleted_at or row.status != "running" or not attempt or attempt.status != "running":
            return
        attempt.provider_task_id = task_id
        attempt.last_upstream_status = status[:64] or "pending"
        attempt.next_poll_at = due_at
        attempt.updated_at = now()
        row.progress = max(int(row.progress or 0), 25)
        row.next_run_at = due_at
        row.updated_at = now()


def _schedule_image_poll(job_id: str, attempt_id: str, status: str) -> bool:
    due_at = now() + timedelta(seconds=IMAGE_POLL_DELAY_SECONDS)
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        attempt = session.scalar(select(ImageJobAttempt).where(ImageJobAttempt.id == attempt_id).with_for_update())
        if not row or row.deleted_at or row.status != "running" or not attempt or attempt.status != "running" or not attempt.provider_task_id:
            return False
        attempt.last_upstream_status = status[:64] or "pending"
        attempt.next_poll_at = due_at
        attempt.updated_at = now()
        row.progress = max(int(row.progress or 0), 25)
        row.next_run_at = due_at
        row.worker_id = None
        row.lease_until = None
        row.updated_at = now()
        return True


def _mark_async_needs_review(job_id: str, attempt_id: str, task_id: str, reason: str, status: str) -> None:
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        attempt = session.scalar(select(ImageJobAttempt).where(ImageJobAttempt.id == attempt_id).with_for_update())
        if not row or row.deleted_at or row.status != "running":
            return
        row.status, row.progress = "needs_review", 95
        row.error_code, row.error_message = "IMAGE_QUERY_PATH_MISSING", reason[:500]
        row.finished_at, row.updated_at = None, now()
        row.worker_id, row.lease_until, row.next_run_at = None, None, None
        if attempt:
            attempt.status = "needs_review"
            attempt.provider_task_id = task_id or attempt.provider_task_id
            attempt.last_upstream_status = status[:64] or "unknown"
            attempt.error_code, attempt.error_message = row.error_code, row.error_message
            attempt.next_poll_at = None
            attempt.finished_at, attempt.updated_at = None, now()
        params = _json(row.params_json, {})
        batch_id = params.get("batch_id")
        batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
        if batch and batch.status == "active":
            batch.status, batch.last_error, batch.updated_at = "paused", f"任务 {row.id} 等待人工核对。", now()


def _store_async_partial_outputs(job_id: str, outputs: list[Optional[tuple[str, bytes]]]) -> None:
    with SessionLocal() as session:
        snapshot = session.get(ImageJob, job_id)
        if not snapshot or snapshot.deleted_at:
            return
        owner_id = snapshot.owner_id
        params = _json(snapshot.params_json, {})
        existing = {
            item.request_index: item.status
            for item in session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == job_id)).all()
        }
        candidates = [
            (index, output)
            for index, output in enumerate(outputs)
            if output is not None and existing.get(index, "pending") == "pending"
        ]

    staged: list[tuple[int, str, str, bytes, int | None, int | None]] = []
    for index, output in candidates:
        output = _postprocess_image_output(params, output)
        mime, content = output
        if mime not in IMAGE_ALLOWED_MIME or not content or len(content) > IMAGE_RESULT_MAX_BYTES or _sniff_image_mime(content) != mime:
            continue
        key = image_storage.object_key("results", IMAGE_MIME_SUFFIX[mime])
        path = image_storage.put_bytes(key, content, mime)
        width, height = _read_png_size(content)
        staged.append((index, path, mime, content, width, height))

    saved_paths = set()
    try:
        with SessionLocal.begin() as session:
            _lock_owner(session, owner_id)
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not row or row.deleted_at or row.status != "running":
                for _, path, *_ in staged:
                    try:
                        image_storage.delete(path)
                    except OSError:
                        logger.warning("无法清理已取消任务的异步生图对象。")
                return
            outputs_by_index = {
                item.request_index: item
                for item in session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == job_id).with_for_update()).all()
            }
            for index, path, mime, content, width, height in staged:
                output = outputs_by_index.get(index)
                if output and output.status == "succeeded":
                    continue
                asset_id = uuid.uuid4().hex
                session.add(ImageAsset(
                    id=asset_id,
                    owner_id=owner_id,
                    job_id=job_id,
                    storage_key=path,
                    mime=mime,
                    bytes=len(content),
                    width=width,
                    height=height,
                    actual_params_json=json.dumps(params, ensure_ascii=False),
                    sort_order=index,
                ))
                if output:
                    output.status, output.asset_id, output.error_message, output.updated_at = "succeeded", asset_id, None, now()
                else:
                    session.add(ImageJobOutput(id=uuid.uuid4().hex, job_id=job_id, request_index=index, status="succeeded", asset_id=asset_id))
                used_bytes += len(content)
                saved_paths.add(path)
    except Exception:
        for _, path, *_ in staged:
            try:
                image_storage.delete(path)
            except OSError:
                logger.warning("无法清理未登记的异步生图结果对象。")
        raise
    for _, path, *_ in staged:
        if path not in saved_paths:
            try:
                image_storage.delete(path)
            except OSError:
                logger.warning("无法清理重复的异步生图结果对象。")


def _render_image_stream_preview(content: bytes) -> tuple[bytes, int, int]:
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(content)) as source:
            image = ImageOps.exif_transpose(source)
            has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
            image = image.convert("RGBA" if has_alpha else "RGB")
            image.thumbnail(
                (IMAGE_PREVIEW_MAX_SIZE, IMAGE_PREVIEW_MAX_SIZE),
                Image.Resampling.LANCZOS,
            )
            output = io.BytesIO()
            image.save(output, format="WEBP", quality=IMAGE_PREVIEW_QUALITY, method=4)
            return output.getvalue(), image.width, image.height
    except Exception as exc:  # noqa: BLE001 - Pillow exposes multiple decoder exceptions
        raise ImageStudioError("上游流式预览不是有效图片。", "IMAGE_STREAM_INVALID") from exc


def _store_job_preview(
    job_id: str,
    request_index: int,
    partial_index: Optional[int],
    mime: str,
    content: bytes,
) -> None:
    if mime not in IMAGE_ALLOWED_MIME or not content or len(content) > IMAGE_RESULT_MAX_BYTES:
        return
    preview_bytes, width, height = _render_image_stream_preview(content)
    if len(preview_bytes) > IMAGE_RESULT_MAX_BYTES:
        return
    key = image_storage.object_key("previews", "webp")
    stored_key = image_storage.put_bytes(key, preview_bytes, "image/webp")
    previous_key = ""
    saved = False
    try:
        with SessionLocal.begin() as session:
            job = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not job or job.deleted_at or job.status != "running":
                return
            row = session.scalar(select(ImageJobPreview).where(
                ImageJobPreview.job_id == job_id,
                ImageJobPreview.request_index == request_index,
            ).with_for_update())
            if (
                row
                and row.partial_index is not None
                and partial_index is not None
                and partial_index < row.partial_index
            ):
                return
            moment = now()
            if row is None:
                session.add(ImageJobPreview(
                    id=uuid.uuid4().hex,
                    job_id=job_id,
                    owner_id=job.owner_id,
                    request_index=request_index,
                    storage_key=stored_key,
                    mime="image/webp",
                    bytes=len(preview_bytes),
                    width=width,
                    height=height,
                    partial_index=partial_index,
                    created_at=moment,
                    updated_at=moment,
                ))
            else:
                previous_key = row.storage_key
                row.storage_key = stored_key
                row.mime = "image/webp"
                row.bytes = len(preview_bytes)
                row.width, row.height = width, height
                row.partial_index = partial_index
                row.updated_at = moment
            preview_progress = 25 + min(max(0, partial_index or 0), 4) * 10
            job.progress = max(int(job.progress or 0), min(75, preview_progress))
            job.updated_at = moment
            saved = True
    finally:
        if not saved:
            try:
                image_storage.delete(stored_key)
            except OSError:
                logger.warning("无法清理未登记的流式预览对象。")
    if previous_key and previous_key != stored_key:
        try:
            image_storage.delete(previous_key)
        except OSError:
            logger.warning("无法清理被替换的流式预览对象。")


def get_job_preview(job_id: str, request_index: int, owner_id: int) -> Optional[dict]:
    with SessionLocal() as session:
        job = session.get(ImageJob, job_id)
        if (
            not job
            or job.deleted_at
            or job.owner_id != int(owner_id)
            or job.status != "running"
        ):
            return None
        row = session.scalar(select(ImageJobPreview).where(
            ImageJobPreview.job_id == job_id,
            ImageJobPreview.owner_id == int(owner_id),
            ImageJobPreview.request_index == request_index,
        ))
        if row is None:
            return None
        return {
            "storage_key": row.storage_key,
            "mime": row.mime,
            "bytes": row.bytes,
        }


def get_job_preview_content(job_id: str, request_index: int, owner_id: int) -> Optional[tuple[str, bytes]]:
    item = get_job_preview(job_id, request_index, owner_id)
    if item is None:
        return None
    try:
        return item["mime"], image_storage.read_bytes(item["storage_key"])
    except Exception:  # noqa: BLE001 - 预览对象可能已被清理或存储暂时不可用
        logger.warning("读取生图预览对象失败：%s/%s", job_id, request_index)
        return None


def _cleanup_job_previews(job_id: str) -> None:
    keys: list[str] = []
    try:
        with SessionLocal.begin() as session:
            rows = session.scalars(select(ImageJobPreview).where(ImageJobPreview.job_id == job_id)).all()
            keys = [row.storage_key for row in rows]
            for row in rows:
                session.delete(row)
    except Exception:  # noqa: BLE001 - 预览清理失败不能覆盖任务最终状态
        logger.warning("清理生图预览记录失败：%s", job_id, exc_info=True)
        return
    for key in keys:
        try:
            image_storage.delete(key)
        except OSError:
            logger.warning("清理生图预览对象失败：%s", job_id)


def _ensure_job_outputs(session, job: ImageJob) -> None:
    existing = set(session.scalars(select(ImageJobOutput.request_index).where(ImageJobOutput.job_id == job.id)).all())
    for request_index in range(job.requested_images or 1):
        if request_index not in existing:
            session.add(ImageJobOutput(id=uuid.uuid4().hex, job_id=job.id, request_index=request_index))


def _cancel_job_row(session, job: ImageJob) -> None:
    job.status, job.progress, job.finished_at, job.updated_at = "cancelled", 100, now(), now()
    job.worker_id, job.lease_until, job.next_run_at = None, None, None
    attempts = session.scalars(select(ImageJobAttempt).where(ImageJobAttempt.job_id == job.id, ImageJobAttempt.status.in_(("running", "needs_review")))).all()
    for attempt in attempts:
        attempt.status, attempt.last_upstream_status, attempt.finished_at, attempt.updated_at = "cancelled", "cancelled", now(), now()
        attempt.next_poll_at = None
    outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == job.id, ImageJobOutput.status == "pending")).all()
    for output in outputs:
        output.status, output.error_message, output.updated_at = "cancelled", "任务已取消。", now()


def create_batch(owner_id: int, payload: dict, request_key: str = "") -> dict:
    prompts = payload.get("prompts")
    if not isinstance(prompts, list):
        raise ImageStudioError("批量提示词格式无效。", "IMAGE_BATCH_INVALID")
    prompts = [_safe_text(item, IMAGE_PROMPT_MAX) for item in prompts]
    prompts = [item for item in prompts if item]
    batch_limit = IMAGE_ECOM_SLOT_MAX if payload.get("ecom_project_id") else IMAGE_BATCH_MAX
    if not prompts or len(prompts) > batch_limit:
        raise ImageStudioError(f"批量提示词必须为 1–{batch_limit} 条。", "IMAGE_BATCH_INVALID")
    counts = payload.get("prompt_counts") or [payload.get("count", 1)] * len(prompts)
    if not isinstance(counts, list) or len(counts) != len(prompts):
        raise ImageStudioError("批量张数与提示词数量不一致。", "IMAGE_BATCH_INVALID")
    common = {key: value for key, value in payload.items() if key not in {"prompts", "prompt_counts", "prompt"}}
    normalized_requests = [normalize_request({**common, "prompt": prompt, "count": count}) for prompt, count in zip(prompts, counts)]
    prompt_counts = [item["count"] for item in normalized_requests]
    normalized = dict(normalized_requests[0])
    normalized.pop("prompt")
    normalized.pop("count")
    ecom_project_id = _safe_text(payload.get("ecom_project_id"), 64)
    if ecom_project_id:
        normalized["ecom_project_id"] = ecom_project_id
    workflow_mode = _safe_text(payload.get("ecom_workflow_mode"), 16)
    if workflow_mode in {"step", "auto"}:
        normalized["ecom_workflow_mode"] = workflow_mode
    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        if request_key:
            previous = session.scalar(select(ImageJobBatch).where(ImageJobBatch.owner_id == int(owner_id), ImageJobBatch.request_key == request_key))
            if previous:
                return _batch_dict(session, previous)
        _check_submission_limits(session, owner_id, active_jobs=0)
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
        cancelled_job_ids: list[str] = []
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
                cancelled_job_ids.append(job.id)
            scheduled_job_ids = _schedule_pending_batches(session, owner_id)
            batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id, ImageJobBatch.owner_id == int(owner_id)))
            result = _batch_dict(session, batch)
        for job_id in cancelled_job_ids:
            _cleanup_job_previews(job_id)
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


def get_admin_job(job_id: str) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at:
            return None
        item = _job_dict(session, row)
        item["owner_id"] = row.owner_id
        for asset in item["assets"]:
            asset["url"] = f"/api/admin/image/assets/{asset['id']}/file"
        item["username"] = session.scalar(select(User.username).where(User.id == row.owner_id)) or f"用户 {row.owner_id}"
        item["worker_id"] = row.worker_id
        item["lease_until"] = row.lease_until.isoformat() if row.lease_until else None
        attempts = session.scalars(
            select(ImageJobAttempt).where(ImageJobAttempt.job_id == row.id)
            .order_by(ImageJobAttempt.attempt_no)
        ).all()
        item["attempts"] = [{
            "id": attempt.id,
            "attempt_no": attempt.attempt_no,
            "status": attempt.status,
            "provider": attempt.provider,
            "model": attempt.model,
            "worker_id": attempt.worker_id,
            "provider_task_id": attempt.provider_task_id,
            "next_poll_at": attempt.next_poll_at.isoformat() if attempt.next_poll_at else None,
            "last_upstream_status": attempt.last_upstream_status,
            "error_code": attempt.error_code,
            "error_message": attempt.error_message,
            "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
            "finished_at": attempt.finished_at.isoformat() if attempt.finished_at else None,
        } for attempt in attempts]
        return item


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


def list_admin_jobs(query: str = "", status: str = "", page: int = 1, page_size: int = 50) -> dict:
    statement = select(ImageJob, User.username).outerjoin(User, User.id == ImageJob.owner_id).where(
        ImageJob.deleted_at.is_(None),
    )
    if status:
        statement = statement.where(ImageJob.status == status)
    if query:
        like = f"%{query.strip()}%"
        statement = statement.where(or_(
            ImageJob.id.like(like),
            ImageJob.prompt.like(like),
            ImageJob.model.like(like),
            ImageJob.provider.like(like),
            User.username.like(like),
        ))
    bounded_page = max(1, int(page))
    bounded_page_size = max(1, min(int(page_size), 100))
    with SessionLocal() as session:
        counts = {
            state: int(count)
            for state, count in session.execute(
                select(ImageJob.status, func.count()).where(ImageJob.deleted_at.is_(None)).group_by(ImageJob.status)
            ).all()
        }
        total = int(session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        rows = session.execute(
            statement.order_by(ImageJob.created_at.desc(), ImageJob.id.desc())
            .offset((bounded_page - 1) * bounded_page_size)
            .limit(bounded_page_size)
        ).all()
        items = []
        for row, username in rows:
            item = _job_dict(session, row)
            for asset in item["assets"]:
                asset["url"] = f"/api/admin/image/assets/{asset['id']}/file"
            item["username"] = username or f"用户 {row.owner_id}"
            item["owner_id"] = row.owner_id
            item["worker_id"] = row.worker_id
            item["lease_until"] = row.lease_until.isoformat() if row.lease_until else None
            latest_attempt = session.scalar(
                select(ImageJobAttempt).where(ImageJobAttempt.job_id == row.id)
                .order_by(ImageJobAttempt.attempt_no.desc()).limit(1)
            )
            item["latest_attempt"] = {
                "id": latest_attempt.id,
                "attempt_no": latest_attempt.attempt_no,
                "status": latest_attempt.status,
                "worker_id": latest_attempt.worker_id,
                "provider_task_id": latest_attempt.provider_task_id,
                "next_poll_at": latest_attempt.next_poll_at.isoformat() if latest_attempt.next_poll_at else None,
                "last_upstream_status": latest_attempt.last_upstream_status,
                "error_code": latest_attempt.error_code,
                "error_message": latest_attempt.error_message,
                "started_at": latest_attempt.started_at.isoformat() if latest_attempt.started_at else None,
                "finished_at": latest_attempt.finished_at.isoformat() if latest_attempt.finished_at else None,
            } if latest_attempt else None
            items.append(item)
        return {
            "items": items,
            "total": total,
            "counts": counts,
            "page": bounded_page,
            "page_size": bounded_page_size,
            "pages": (total + bounded_page_size - 1) // bounded_page_size,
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
        assets_by_job: dict[str, list[dict]] = {}
        job_ids = list({job.id for _, job, _ in rows})
        if job_ids:
            assets = session.scalars(
                select(ImageAsset).where(ImageAsset.job_id.in_(job_ids), ImageAsset.deleted_at.is_(None))
                .order_by(ImageAsset.job_id, ImageAsset.sort_order)
            ).all()
            for asset in assets:
                assets_by_job.setdefault(asset.job_id, []).append({
                    "id": asset.id,
                    "url": f"/api/admin/image/assets/{asset.id}/file",
                    "mime": asset.mime,
                    "bytes": asset.bytes,
                    "width": asset.width,
                    "height": asset.height,
                    "sort_order": asset.sort_order,
                })
        return {
            "items": [
                {
                    "id": attempt.id,
                    "job_id": attempt.job_id,
                    "job_status": job.status,
                    "prompt": job.prompt,
                    "owner_id": job.owner_id,
                    "username": username or "",
                    "assets": assets_by_job.get(job.id, []),
                    "attempt_no": attempt.attempt_no,
                    "status": attempt.status,
                    "provider": attempt.provider,
                    "channel_id": attempt.channel_id,
                    "model": attempt.model,
                    "provider_task_id": attempt.provider_task_id,
                    "next_poll_at": attempt.next_poll_at.isoformat() if attempt.next_poll_at else None,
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


def create_job(
    owner_id: int,
    payload: dict,
    request_key: str = "",
    retry_of_id: Optional[str] = None,
    retry_mode: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> dict:
    normalized = normalize_request(payload)
    overlay = payload.get("ecom_overlay")
    if isinstance(overlay, dict) and (
        overlay.get("mode") == "fixed_overlay" or overlay.get("brand_assets")
    ):
        normalized["ecom_overlay"] = overlay
        if overlay.get("brand_assets"):
            normalized["brand_asset_owner_id"] = owner_id
    if retry_mode == "failed":
        normalized["retryMode"] = "failed"
    if metadata:
        for key in ("ecom_project_id", "ecom_slot_id", "ecom_slot_key", "ecom_template_id", "ecom_template_version", "ecom_workflow_mode"):
            value = _safe_text(metadata.get(key), 160)
            if value:
                normalized[key] = value
        overlay = metadata.get("ecom_overlay")
        if isinstance(overlay, dict) and (
            overlay.get("mode") == "fixed_overlay" or overlay.get("brand_assets")
        ):
            normalized["ecom_overlay"] = overlay
            if overlay.get("brand_assets"):
                normalized["brand_asset_owner_id"] = owner_id
    with SessionLocal.begin() as session:
        _lock_owner(session, owner_id)
        if request_key:
            existing = session.query(ImageJob).filter(ImageJob.owner_id == owner_id, ImageJob.request_key == request_key, ImageJob.deleted_at.is_(None)).first()
            if existing:
                return _job_dict(session, existing)
        _check_submission_limits(session, owner_id, active_jobs=1)
        channel, logical_model_id = _apply_logical_route(session, normalized)
        job_id = uuid.uuid4().hex
        _reserve_image_points(session, owner_id, job_id, normalized, logical_model_id)
        job = ImageJob(
            id=job_id,
            owner_id=int(owner_id),
            request_key=request_key[:160],
            prompt=normalized["prompt"],
            negative_prompt=normalized["negative_prompt"],
            params_json=json.dumps(normalized, ensure_ascii=False),
            provider=channel.provider,
            channel_id=channel.id,
            logical_model_id=logical_model_id,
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


def _enqueue_ecom_quality_check(job_id: str, params: dict) -> None:
    if not params.get("ecom_project_id"):
        return
    try:
        from app.services import image_ecom_quality

        image_ecom_quality.enqueue_job(job_id)
    except Exception:  # noqa: BLE001 - 自动质检失败不影响正式生图任务
        logger.warning("无法启动电商成图自动质检：%s", job_id, exc_info=True)
        if params.get("ecom_workflow_mode") in {"step", "auto"}:
            try:
                from app.services import image_ecom

                image_ecom.handle_adaptive_job_review(job_id)
            except Exception as exc:  # noqa: BLE001 - 自适应流程不得静默停在生成中
                logger.warning("电商逐张流程补偿推进失败：%s (%s)", job_id, type(exc).__name__)


def _run_job(job_id: str, claimed: bool = False) -> None:
    attempt_id: str | None = None
    scheduled_batch_job_ids: list[str] = []
    poll_task_id = ""
    poll_delay: Optional[float] = None
    terminal_failure_message = ""
    terminal_upstream_status = ""
    notify_adaptive_failure = False
    try:
        with SessionLocal.begin() as session:
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not row or row.deleted_at or row.status == "cancelled":
                return
            if row.status not in {"queued", "running"}:
                return
            if claimed and row.status != "running" or not claimed and row.status not in {"queued", "running"}:
                return
            next_run_at = _as_utc(row.next_run_at)
            if not claimed and row.status == "running" and next_run_at and next_run_at > now():
                return
            if not claimed and row.status == "queued":
                row.status, row.progress, row.started_at, row.updated_at = "running", 10, row.started_at or now(), now()
            _ensure_job_outputs(session, row)
            channel = session.get(ImageChannel, row.channel_id) if row.channel_id else None
            params = _json(row.params_json, {})
            previous_attempt = session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == row.id).order_by(ImageJobAttempt.attempt_no.desc()).first()
            if row.status == "running" and previous_attempt and previous_attempt.status == "running" and previous_attempt.provider_task_id:
                attempt_id = previous_attempt.id
                poll_task_id = previous_attempt.provider_task_id
            elif row.status == "running" and previous_attempt and previous_attempt.status == "running":
                row.status, row.progress = "needs_review", 95
                row.error_code = "IMAGE_WORKER_INTERRUPTED"
                row.error_message = "Worker 在提交阶段中断，无法确认上游是否已创建任务，需要管理员核对。"
                row.finished_at, row.updated_at = None, now()
                row.worker_id, row.lease_until, row.next_run_at = None, None, None
                previous_attempt.status = "needs_review"
                previous_attempt.error_code, previous_attempt.error_message = row.error_code, row.error_message
                previous_attempt.last_upstream_status = "unknown"
                previous_attempt.finished_at, previous_attempt.updated_at = None, now()
                batch_id = params.get("batch_id")
                batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
                if batch and batch.status == "active":
                    batch.status, batch.last_error, batch.updated_at = "paused", f"任务 {row.id} 等待人工核对。", now()
                return
            else:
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
        if poll_task_id:
            started_at = row.started_at or row.created_at
            elapsed = (now() - (_as_utc(started_at) or now())).total_seconds() if started_at else 0
            if elapsed >= IMAGE_TIMEOUT_SECONDS:
                terminal_failure_message = "上游生图任务超时，未返回剩余图片。"
                terminal_upstream_status = "timed_out"
                outputs = [None] * int(params.get("count") or row.requested_images or 1)
            else:
                try:
                    poll_result = _poll_openai_task(channel, params, poll_task_id)
                except Exception as poll_error:  # noqa: BLE001 - 查询不会重建上游任务，可安全退避重试
                    logger.exception("异步上游查询异常，任务继续等待轮询：%s", job_id)
                    poll_result = {
                        "state": "retry",
                        "status": "query_unavailable",
                        "message": type(poll_error).__name__,
                    }
                terminal_upstream_status = poll_result.get("status", "unknown")
                if poll_result["state"] == "review":
                    _mark_async_needs_review(job_id, attempt_id, poll_task_id, poll_result["message"], terminal_upstream_status)
                    return
                if poll_result["state"] in {"pending", "retry"}:
                    try:
                        _store_async_partial_outputs(job_id, poll_result.get("outputs", []))
                    except Exception:  # noqa: BLE001 - task id 已持久化，后续查询仍可取回结果
                        logger.exception("保存异步生图中间结果失败：%s", job_id)
                    if _schedule_image_poll(job_id, attempt_id, terminal_upstream_status):
                        poll_delay = IMAGE_POLL_DELAY_SECONDS
                    return
                outputs = poll_result.get("outputs", [])
                if poll_result["state"] == "failed":
                    terminal_failure_message = poll_result.get("message", "上游生图任务失败。")
                    if not any(outputs):
                        with SessionLocal() as session:
                            has_saved_outputs = session.scalar(select(func.count()).select_from(ImageJobOutput).where(
                                ImageJobOutput.job_id == job_id,
                                ImageJobOutput.status == "succeeded",
                            )) or 0
                        if not has_saved_outputs:
                            raise ImageStudioError(terminal_failure_message, "IMAGE_UPSTREAM_FAILED")
                        outputs = [None] * int(params.get("count") or row.requested_images or 1)
                if terminal_failure_message:
                    _store_async_partial_outputs(job_id, outputs)
                    outputs = [None] * int(params.get("count") or row.requested_images or 1)
        elif channel.provider == "fake":
            outputs = [("image/png", _fake_png(*_dimensions(params.get("size", "1:1")), params.get("prompt", ""), index)) for index in range(int(params.get("count", 1)))]
        else:
            references, mask = _load_job_images(row.owner_id, params)
            route = next(
                (item for item in _channel_routes(channel) if item.get("model") == params.get("model")),
                {},
            )
            route_protocol = route.get("protocol") or getattr(channel, "protocol", "openai") or "openai"
            auto_stream_model = (
                not route
                and str(params.get("model") or "").lower().startswith("gpt-image-")
            )
            if (
                (route.get("stream_previews") or auto_stream_model)
                and route.get("api_format", "openai") == "openai"
                and route_protocol == "openai"
            ):
                provider_outputs = _openai_outputs(
                    channel,
                    params,
                    references,
                    mask,
                    on_partial_image=lambda request_index, partial_index, mime, content: _store_job_preview(
                        job_id,
                        request_index,
                        partial_index,
                        mime,
                        content,
                    ),
                )
            else:
                provider_outputs = _openai_outputs(channel, params, references, mask)
            provider_task_id = getattr(provider_outputs, "provider_task_id", "")
            provider_status = getattr(provider_outputs, "upstream_status", "succeeded")
            outputs = list(provider_outputs)
            pending_statuses = {"queued", "pending", "waiting", "starting", "submitted", "processing", "running", "in_progress", "generating"}
            if provider_task_id and provider_status in pending_statuses:
                route = next((item for item in _channel_routes(channel) if item.get("model") == params.get("model")), {})
                route_protocol = route.get("protocol") or channel.protocol or "openai"
                try:
                    query_path = _effective_query_path(channel, params.get("model", ""))
                except ImageStudioError:
                    query_path = ""
                if query_path.count(":task_id") != 1 or route_protocol == "stable-diffusion":
                    _mark_async_needs_review(job_id, attempt_id, provider_task_id, "上游已返回任务 ID，但渠道没有可用的异步查询路径，需要管理员核对。", provider_status)
                    return
                _record_async_submission(job_id, attempt_id, provider_task_id, provider_status)
                try:
                    _store_async_partial_outputs(job_id, outputs)
                except Exception:  # noqa: BLE001 - 保留 task id，后续 poll 可继续取回结果
                    logger.exception("保存异步生图首批结果失败：%s", job_id)
                if _schedule_image_poll(job_id, attempt_id, provider_status):
                    poll_delay = IMAGE_POLL_DELAY_SECONDS
                return
            if provider_task_id and provider_status in {"failed", "error", "cancelled", "canceled", "rejected", "failure"}:
                terminal_failure_message = "上游生图任务提交后返回失败状态。"
                terminal_upstream_status = provider_status
            if not any(outputs) and not terminal_failure_message:
                raise ImageStudioError("上游没有返回图片。", "IMAGE_UPSTREAM_EMPTY")
        if not any(outputs) and not terminal_failure_message:
            raise ImageStudioError("上游没有返回图片。", "IMAGE_UPSTREAM_EMPTY")
        if terminal_failure_message and not any(outputs):
            with SessionLocal() as session:
                saved_outputs = int(session.scalar(select(func.count()).select_from(ImageAsset).where(
                    ImageAsset.job_id == job_id,
                    ImageAsset.deleted_at.is_(None),
                )) or 0)
            if not saved_outputs:
                error_code = "IMAGE_TIMEOUT" if terminal_upstream_status == "timed_out" else "IMAGE_UPSTREAM_FAILED"
                raise ImageStudioError(terminal_failure_message, error_code)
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
            saved_count = int(session.scalar(select(func.count()).select_from(ImageAsset).where(
                ImageAsset.job_id == row.id,
                ImageAsset.deleted_at.is_(None),
            )) or 0)
            for index, output_data in enumerate(outputs[:row.requested_images]):
                output = session.scalar(select(ImageJobOutput).where(
                    ImageJobOutput.job_id == row.id,
                    ImageJobOutput.request_index == index,
                ).with_for_update())
                if output and output.status == "succeeded":
                    continue
                if output_data is None:
                    if output and output.status == "pending":
                        output.status, output.error_message, output.updated_at = "failed", "上游未返回该图片。", now()
                    continue
                if output and output.status in {"failed", "cancelled"}:
                    continue
                output_data = _postprocess_image_output(params, output_data)
                mime, content = output_data
                asset_id = uuid.uuid4().hex
                suffix = mime.split("/")[-1].replace("jpeg", "jpg")
                path = image_storage.put_bytes(image_storage.object_key("results", suffix), content, mime)
                saved_count += 1
                width, height = _read_png_size(content)
                session.add(ImageAsset(id=asset_id, owner_id=row.owner_id, job_id=row.id, storage_key=path, mime=mime, bytes=len(content), width=width, height=height, actual_params_json=json.dumps(params, ensure_ascii=False), sort_order=index))
                if output:
                    output.status, output.asset_id, output.updated_at = "succeeded", asset_id, now()
            session.flush()
            pending_outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.status == "pending")).all()
            for output in pending_outputs:
                output.status, output.error_message, output.updated_at = "failed", "上游未返回该图片。", now()
            row.status, row.progress = "succeeded", 100
            if terminal_failure_message and saved_count:
                row.error_code = "IMAGE_TIMEOUT_PARTIAL" if terminal_upstream_status == "timed_out" else "IMAGE_UPSTREAM_PARTIAL"
                row.error_message = terminal_failure_message[:500]
            row.finished_at, row.updated_at, row.worker_id, row.lease_until, row.next_run_at = now(), now(), None, None, None
            channel_row = session.get(ImageChannel, row.channel_id) if row.channel_id else None
            if channel_row and not terminal_failure_message:
                channel_row.health_status, channel_row.consecutive_failures, channel_row.cooldown_until = "healthy", 0, None
                channel_row.last_error, channel_row.updated_at = None, now()
            elif channel_row:
                channel_row.consecutive_failures = int(channel_row.consecutive_failures or 0) + 1
                channel_row.last_error = terminal_failure_message[:500]
                channel_row.health_status = "cooling" if channel_row.consecutive_failures >= 3 else "degraded"
                channel_row.cooldown_until = now() + timedelta(minutes=5) if channel_row.consecutive_failures >= 3 else None
                channel_row.updated_at = now()
                _sync_logical_models(session)
            if attempt_id:
                attempt = session.get(ImageJobAttempt, attempt_id)
                if attempt:
                    attempt.status, attempt.finished_at, attempt.updated_at = "succeeded", now(), now()
                    attempt.last_upstream_status = terminal_upstream_status or "succeeded"
                    attempt.next_poll_at = None
                    if terminal_failure_message:
                        attempt.error_code = row.error_code
                        attempt.error_message = terminal_failure_message[:500]
            _settle_image_points(session, row, saved_count, "生图结果部分缺失，按成功图片数结算。")
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
        if saved_count:
            _enqueue_ecom_quality_check(job_id, params)
    except Exception as exc:  # noqa: BLE001 - task failures are persisted for the user
        logger.exception("image job failed: %s", job_id)
        with SessionLocal.begin() as session:
            owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
            if owner_id is None:
                return
            _lock_owner(session, owner_id)
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            needs_review = getattr(exc, "code", "") == "IMAGE_UPSTREAM_UNCERTAIN"
            timed_out = getattr(exc, "code", "") == "IMAGE_TIMEOUT"
            should_cool_channel = getattr(exc, "code", "") in {"IMAGE_UPSTREAM_FAILED", "IMAGE_UPSTREAM_EMPTY", "IMAGE_RESULT_FETCH_FAILED", "IMAGE_UPSTREAM_UNCERTAIN", "IMAGE_RESULT_INVALID"}
            channel_row = session.get(ImageChannel, row.channel_id) if row and row.channel_id else None
            if channel_row and should_cool_channel:
                channel_row.consecutive_failures = int(channel_row.consecutive_failures or 0) + 1
                channel_row.last_error = str(exc)[:500]
                if channel_row.consecutive_failures >= 3:
                    channel_row.health_status = "cooling"
                    channel_row.cooldown_until = now() + timedelta(minutes=5)
                else:
                    channel_row.health_status = "degraded"
                channel_row.updated_at = now()
                _sync_logical_models(session)
            if row and not row.deleted_at and row.status != "cancelled":
                row.status = "needs_review" if needs_review else "timed_out" if timed_out else "failed"
                row.progress = 95 if needs_review else 100
                row.error_code, row.error_message = getattr(exc, "code", "IMAGE_FAILED"), str(exc)[:500]
                row.finished_at = None if needs_review else now()
                row.updated_at, row.worker_id, row.lease_until, row.next_run_at = now(), None, None, None
                if needs_review:
                    params = _json(row.params_json, {})
                    batch_id = params.get("batch_id")
                    batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
                    if batch and batch.status == "active":
                        batch.status, batch.last_error, batch.updated_at = "paused", f"任务 {row.id} 等待人工核对。", now()
                else:
                    saved_count = int(session.scalar(select(func.count()).select_from(ImageAsset).where(
                        ImageAsset.job_id == row.id,
                        ImageAsset.deleted_at.is_(None),
                    )) or 0)
                    _settle_image_points(session, row, saved_count, "生图失败，未生成图片的积分已退回。")
                    _advance_batch_after_job(session, row)
            if attempt_id:
                attempt = session.get(ImageJobAttempt, attempt_id)
                if attempt and attempt.status == "running":
                    attempt.status = "needs_review" if needs_review else "timed_out" if timed_out else "failed"
                    attempt.error_code, attempt.error_message = getattr(exc, "code", "IMAGE_FAILED"), str(exc)[:500]
                    attempt.last_upstream_status = "unknown" if needs_review else "failed"
                    attempt.next_poll_at = None
                    attempt.finished_at = None if needs_review else now()
                    attempt.updated_at = now()
            if row and not row.deleted_at:
                pending_outputs = session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == row.id, ImageJobOutput.status == "pending")).all()
                if not needs_review:
                    for output in pending_outputs:
                        output.status, output.error_message, output.updated_at = "failed", str(exc)[:500], now()
                    scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
                    notify_adaptive_failure = True
        if notify_adaptive_failure:
            try:
                from app.services import image_ecom

                image_ecom.handle_adaptive_job_failed(job_id)
            except Exception as exc:  # noqa: BLE001 - 失败记录已落库，流程状态同步失败不覆盖任务结果
                logger.warning("无法同步电商逐张失败状态：%s (%s)", job_id, type(exc).__name__)
    finally:
        try:
            with SessionLocal() as session:
                current_status = session.scalar(select(ImageJob.status).where(ImageJob.id == job_id))
            if current_status and current_status not in {"queued", "running"}:
                _cleanup_job_previews(job_id)
        except Exception:  # noqa: BLE001 - 预览仅是临时对象
            logger.warning("检查生图预览清理状态失败：%s", job_id, exc_info=True)
        with _JOB_LOCK:
            _RUNNING.discard(job_id)
        if poll_delay is not None:
            _schedule_poll_wakeup(job_id, poll_delay)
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


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, address: str, timeout: int) -> None:
        self._address = address
        super().__init__(host, port, timeout=timeout)

    def connect(self) -> None:
        self.sock = socket.create_connection((self._address, self.port), timeout=self.timeout)


def _postprocess_image_output(
    params: dict,
    output: Optional[tuple[str, bytes]],
) -> Optional[tuple[str, bytes]]:
    spec = params.get("ecom_overlay")
    if not output or not isinstance(spec, dict) or not (
        spec.get("mode") == "fixed_overlay" or spec.get("brand_assets")
    ):
        return output
    mime, content = output
    try:
        from app.services import image_brand_assets, image_ecom_overlay

        assets = image_brand_assets.load_render_assets(
            params.get("brand_asset_owner_id"),
            spec.get("brand_assets"),
        )
        rendered = content
        if spec.get("mode") == "fixed_overlay":
            rendered = image_ecom_overlay.apply_overlay_bytes(
                rendered,
                mime,
                spec,
                font_bytes=assets.get("font_bytes") if isinstance(assets.get("font_bytes"), bytes) else None,
            )
        if isinstance(assets.get("logo_bytes"), bytes):
            rendered = image_ecom_overlay.apply_brand_logo_bytes(rendered, mime, spec, assets["logo_bytes"])
        if _sniff_image_mime(rendered) != mime:
            raise ImageStudioError("固定排版后的图片格式无效。", "IMAGE_OVERLAY_INVALID")
        return mime, rendered
    except Exception as exc:  # noqa: BLE001 - 叠字失败时保留原始生图结果
        logger.exception("电商固定排版叠字失败，保留无字原图：%s", type(exc).__name__)
        return output


def _multipart_body(
    params: dict,
    references: list[dict],
    mask: Optional[dict],
    stream_previews: bool = False,
) -> tuple[str, bytes]:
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
    if stream_previews:
        fields.update({"stream": "true", "partial_images": "2"})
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


def _extract_result_field(payload: object, path: str) -> object:
    tokens = re.findall(r"([A-Za-z_][A-Za-z0-9_]*)|\[(\d+|\*)\]", path)
    def read(current: object, position: int) -> object:
        if position >= len(tokens):
            return current
        key, index = tokens[position]
        if key:
            if not isinstance(current, dict) or key not in current:
                return None
            return read(current[key], position + 1)
        if not isinstance(current, list):
            return None
        if index == "*":
            return [read(item, position + 1) for item in current]
        offset = int(index)
        return read(current[offset], position + 1) if offset < len(current) else None

    return read(payload, 0)


def _nested_string(value: object, keys: tuple[str, ...], depth: int = 0) -> str:
    if depth > 6:
        return ""
    if isinstance(value, dict):
        for key in keys:
            candidate = value.get(key)
            if isinstance(candidate, (str, int)) and str(candidate).strip():
                return str(candidate).strip()
        for key in ("data", "result", "task", "job", "response", "output"):
            found = _nested_string(value.get(key), keys, depth + 1)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _nested_string(item, keys, depth + 1)
            if found:
                return found
    return ""


def _upstream_task_id(payload: object) -> str:
    return _nested_string(payload, ("task_id", "taskId", "provider_task_id", "providerTaskId"))[:200]


def _upstream_task_status(payload: object) -> str:
    return _nested_string(payload, ("status", "state", "task_status", "taskStatus")).lower()[:64]


def _upstream_task_error(payload: object) -> str:
    if isinstance(payload, dict):
        raw_error = payload.get("error")
        if isinstance(raw_error, dict):
            message = _nested_string(raw_error, ("message", "detail", "error"))
            if message:
                return message[:500]
        message = _nested_string(payload, ("error_message", "errorMessage", "message", "detail"))
        if message:
            return message[:500]
    return ""


def _upstream_image_items(payload: object, result_field: str = "") -> list[object]:
    if result_field:
        extracted = _extract_result_field(payload, result_field)
        values = extracted if isinstance(extracted, list) else [extracted]
        values = [value for value in values if value is not None]
        if result_field.lower().endswith((".b64_json", ".base64", ".image_base64")):
            return [value if isinstance(value, dict) else {"b64_json": value} for value in values]
        if result_field.lower().endswith((".url", ".image_url", ".result_url", ".download_url")):
            return [value if isinstance(value, dict) else {"url": value} for value in values]
        return values

    items: list[object] = []

    def visit(value: object, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, list):
            for item in value:
                visit(item, depth + 1)
            return
        if not isinstance(value, dict):
            return
        has_image = any(
            isinstance(value.get(key), str) and value[key].strip()
            for key in (
                "b64_json", "b64", "base64", "image_base64", "imageBase64",
                "url", "result_url", "resultUrl", "image_url", "imageUrl",
                "output_url", "outputUrl", "download_url", "downloadUrl",
            )
        )
        if has_image:
            items.append(value)
            return
        for key in ("data", "images", "result", "results", "output", "outputs", "task", "response", "content"):
            if key in value:
                visit(value[key], depth + 1)

    visit(payload)
    return items


def _decode_upstream_images(items: list[object], count: int, result_field: str = "") -> list[Optional[tuple[str, bytes]]]:
    outputs: list[Optional[tuple[str, bytes]]] = [None] * max(1, count)
    next_index = 0
    result_field = result_field or ""
    base64_field = result_field.lower().endswith((".b64_json", ".base64", ".image_base64"))
    for item in items[: len(outputs)]:
        request_index = None
        if isinstance(item, dict):
            for key in ("request_index", "requestIndex", "index"):
                value = item.get(key)
                if isinstance(value, int) and 0 <= value < len(outputs):
                    request_index = value
                    break
        if request_index is None:
            while next_index < len(outputs) and outputs[next_index] is not None:
                next_index += 1
            if next_index >= len(outputs):
                break
            request_index = next_index

        encoded = ""
        url = ""
        if isinstance(item, dict):
            encoded = _safe_text(
                item.get("b64_json") or item.get("b64") or item.get("base64")
                or item.get("image_base64") or item.get("imageBase64"),
                IMAGE_RESULT_MAX_BYTES * 2,
            )
            url = _safe_text(
                item.get("url") or item.get("result_url") or item.get("resultUrl")
                or item.get("image_url") or item.get("imageUrl") or item.get("output_url")
                or item.get("outputUrl") or item.get("download_url") or item.get("downloadUrl"),
                4096,
            )
        elif isinstance(item, str):
            if base64_field:
                encoded = item
            else:
                url = item

        if encoded.startswith("data:image/") and ";base64," in encoded:
            encoded = encoded.split(";base64,", 1)[1]
        if encoded:
            try:
                content = base64.b64decode(encoded, validate=True)
                mime = _sniff_image_mime(content)
                if mime and content and len(content) <= IMAGE_RESULT_MAX_BYTES:
                    outputs[request_index] = (mime, content)
            except (ValueError, base64.binascii.Error):
                pass
        elif url:
            try:
                outputs[request_index] = _download_result_url(url)
            except (ImageStudioError, OSError, http.client.HTTPException):
                logger.warning("异步上游结果下载失败，序号=%s", request_index + 1)
    return outputs


def _effective_query_path(channel: ImageChannel, model: str) -> str:
    route = next((item for item in _channel_routes(channel) if item.get("model") == model), {})
    return _safe_channel_path(route.get("query_path") or channel.query_path or "")


def _poll_openai_task(channel: ImageChannel, params: dict, task_id: str) -> dict:
    query_path = _effective_query_path(channel, _safe_text(params.get("model"), 200))
    if not query_path or ":task_id" not in query_path or not channel.base_url:
        return {"state": "review", "status": "query_path_missing", "message": "渠道没有可用的异步查询路径。"}

    route = next((item for item in _channel_routes(channel) if item.get("model") == params.get("model")), {})
    protocol = route.get("protocol") or channel.protocol or "openai"
    if protocol == "stable-diffusion":
        return {"state": "review", "status": "query_path_unsupported", "message": "Stable Diffusion 渠道不支持此异步查询协议。"}

    encoded_task_id = quote(task_id, safe="")
    endpoint = _channel_endpoint(channel.base_url, query_path.replace(":task_id", encoded_task_id), "")
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        return {"state": "failed", "status": "invalid_query_url", "message": "异步查询地址无效。"}
    port = parsed.port or 443
    try:
        addresses = _public_addresses(parsed.hostname, port)
    except ImageStudioError as exc:
        return {"state": "retry", "status": "query_unavailable", "message": str(exc)}

    request_target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    key = credential_cipher.decrypt(channel.api_key_ciphertext) if channel.api_key_ciphertext else ""
    headers = _upstream_request_headers()
    headers.update(_channel_auth_headers(key, channel.auth_mode or "bearer", channel.auth_header or "", channel.auth_prefix or ""))
    connection_error: Optional[Exception] = None
    payload: object = None
    http_status = 0
    for address in addresses:
        connection = _PinnedHTTPSConnection(parsed.hostname, port, address, 30)
        try:
            connection.request("GET", request_target, headers=headers)
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                return {"state": "failed", "status": "redirect_rejected", "message": "异步查询接口返回重定向，已拒绝跟随。"}
            http_status = response.status
            body = response.read(IMAGE_QUERY_RESPONSE_MAX_BYTES + 1)
            if len(body) > IMAGE_QUERY_RESPONSE_MAX_BYTES:
                return {"state": "failed", "status": "response_too_large", "message": "异步查询响应超过大小限制。"}
            if 200 <= response.status < 300:
                try:
                    payload = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return {"state": "retry", "status": "invalid_json", "message": "异步查询响应不是有效 JSON。"}
            else:
                detail = _safe_text(body.decode("utf-8", errors="replace"), 300)
                if response.status == 429 or response.status >= 500:
                    return {"state": "retry", "status": f"http_{response.status}", "message": detail or f"异步查询返回 HTTP {response.status}。"}
                return {"state": "failed", "status": f"http_{response.status}", "message": detail or f"异步查询返回 HTTP {response.status}。"}
            break
        except (OSError, http.client.HTTPException) as exc:
            connection_error = exc
        finally:
            connection.close()
    if payload is None:
        logger.warning("异步查询请求失败，HTTP=%s 错误=%s", http_status or "none", type(connection_error).__name__ if connection_error else "invalid")
        return {"state": "retry", "status": "query_unavailable", "message": "连接上游异步查询接口失败。"}
    if not isinstance(payload, (dict, list)):
        return {"state": "retry", "status": "invalid_response", "message": "异步查询响应格式无效。"}

    status = _upstream_task_status(payload) or "unknown"
    error = _upstream_task_error(payload)
    result_field = _safe_text(route.get("result_field"), 200)
    items = _upstream_image_items(payload, result_field)
    outputs = _decode_upstream_images(items, int(params.get("count") or 1), result_field)
    if status in {"failed", "error", "cancelled", "canceled", "rejected", "failure"}:
        return {"state": "failed", "status": status, "outputs": outputs, "message": error or f"上游任务状态为 {status}。"}
    if any(outputs) and (status not in {"queued", "pending", "waiting", "starting", "submitted", "processing", "running", "in_progress", "generating"}):
        return {"state": "succeeded", "status": status, "outputs": outputs, "message": error}
    if status in {"succeeded", "success", "completed", "complete", "finished", "done"}:
        if any(outputs):
            return {"state": "succeeded", "status": status, "outputs": outputs, "message": ""}
        return {"state": "failed", "status": status, "outputs": outputs, "message": "上游任务已完成，但没有返回可识别的图片。"}
    return {"state": "pending", "status": status, "outputs": outputs, "message": error}


def _template_request_body(template: str, params: dict, references: list[dict], mask: Optional[dict]) -> bytes:
    image_urls = [
        f"data:{item['mime']};base64,{base64.b64encode(item['bytes']).decode('ascii')}"
        for item in references
    ]
    mask_url = f"data:{mask['mime']};base64,{base64.b64encode(mask['bytes']).decode('ascii')}" if mask else ""
    values = {
        "model": params.get("model", ""),
        "prompt": params.get("prompt", ""),
        "negativePrompt": params.get("negative_prompt", ""),
        "size": params.get("size", "1:1"),
        "quality": params.get("quality", "auto"),
        "count": params.get("count", 1),
        "outputFormat": params.get("output_format", "png"),
        "image_urls": image_urls,
        "image_url": image_urls[0] if image_urls else "",
        "mask_url": mask_url,
    }
    rendered = template
    for name, value in values.items():
        placeholder = "{{" + name + "}}"
        if name == "image_urls":
            replacement = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, str):
            replacement = json.dumps(value, ensure_ascii=False)[1:-1]
        else:
            replacement = json.dumps(value)
        rendered = rendered.replace(placeholder, replacement)
    try:
        return json.dumps(json.loads(rendered), ensure_ascii=False).encode("utf-8")
    except json.JSONDecodeError as exc:
        raise ImageStudioError("模型级请求模板不是有效 JSON。", "IMAGE_MODEL_TEMPLATE_INVALID") from exc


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


def _resolved_addresses(host: str, port: int, resolver=None) -> list[str]:
    resolve = resolver or socket.getaddrinfo
    try:
        records = resolve(host, port, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(record[4][0] for record in records))
        for address in addresses:
            ipaddress.ip_address(address)
        if not addresses:
            raise ValueError("no addresses")
        return addresses
    except (OSError, TypeError, ValueError) as exc:
        raise ImageStudioError("Stable Diffusion 地址无法解析。", "IMAGE_CHANNEL_URL_INVALID") from exc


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
                connection.request("GET", request_target, headers=_upstream_request_headers("image/png,image/jpeg,image/webp"))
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


def _stream_event_int(value: object, keys: tuple[str, ...], depth: int = 0) -> Optional[int]:
    if depth > 5:
        return None
    if isinstance(value, dict):
        for key in keys:
            candidate = value.get(key)
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                return candidate
        for key in ("data", "response", "output", "item", "result"):
            found = _stream_event_int(value.get(key), keys, depth + 1)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _stream_event_int(item, keys, depth + 1)
            if found is not None:
                return found
    return None


def _stream_event_image_content(encoded: str) -> Optional[tuple[str, bytes]]:
    raw = encoded.strip()
    if raw.startswith("data:image/") and ";base64," in raw:
        raw = raw.split(";base64,", 1)[1]
    if not raw:
        return None
    try:
        content = base64.b64decode(raw, validate=True)
    except (ValueError, base64.binascii.Error):
        return None
    mime = _sniff_image_mime(content)
    if not mime or not content or len(content) > IMAGE_RESULT_MAX_BYTES:
        return None
    return mime, content


def _stream_final_image_items(value: object, depth: int = 0) -> list[object]:
    """提取流式结束事件中的最终图片，忽略 partial 帧。"""
    if depth > 7:
        return []
    if isinstance(value, list):
        items: list[object] = []
        for item in value:
            items.extend(_stream_final_image_items(item, depth + 1))
        return items
    if not isinstance(value, dict):
        return []
    event_type = str(value.get("type") or "").lower()
    if "partial_image" in event_type:
        return []
    item_type = str(value.get("type") or "").lower()
    if item_type in {"image_generation_call", "image_edit_call"} and isinstance(value.get("result"), str):
        return [{"b64_json": value["result"]}]
    encoded = next((
        str(value.get(key)).strip()
        for key in ("b64_json", "image_base64", "imageBase64")
        if isinstance(value.get(key), str) and str(value.get(key)).strip()
    ), "")
    url = next((
        str(value.get(key)).strip()
        for key in ("url", "result_url", "image_url")
        if isinstance(value.get(key), str) and str(value.get(key)).strip()
    ), "")
    if encoded:
        return [{"b64_json": encoded}]
    if url:
        return [{"url": url}]
    items = []
    for key in ("data", "response", "output", "item", "result", "results", "images"):
        if key in value:
            items.extend(_stream_final_image_items(value[key], depth + 1))
    return items


def _read_openai_image_stream(
    response,
    count: int,
    on_partial_image: Callable[[int, Optional[int], str, bytes], None],
) -> list[Optional[tuple[str, bytes]]]:
    data_lines: list[str] = []
    completed_events: list[object] = []
    stream_error = ""
    total_bytes = 0

    def process_event(block: list[str]) -> None:
        nonlocal stream_error
        event_name = next(
            (
                line[6:].strip()
                for line in block
                if line.startswith("event:") and line[6:].strip()
            ),
            "",
        )
        data = "\n".join(line[5:].lstrip() for line in block if line.startswith("data:"))
        if not data or data == "[DONE]":
            return
        try:
            event = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ImageStudioError("上游返回了无效的流式事件。", "IMAGE_STREAM_INVALID") from exc
        if not isinstance(event, dict):
            return
        if event_name and not event.get("type"):
            event["type"] = event_name
        event_type = str(event.get("type") or "").lower()
        if event_type == "error" or event_type.endswith(".failed"):
            stream_error = _upstream_task_error(event) or "上游流式生图失败。"
            return
        if event_type.endswith(".partial_image"):
            encoded = _nested_string(event, ("partial_image_b64", "b64_json"))
            decoded = _stream_event_image_content(encoded)
            if decoded is None:
                return
            mime, content = decoded
            request_index = max(
                0,
                min(
                    count - 1,
                    _stream_event_int(event, ("output_index", "image_index", "request_index")) or 0,
                ),
            )
            partial_index = _stream_event_int(event, ("partial_image_index", "partial_index"))
            try:
                on_partial_image(request_index, partial_index, mime, content)
            except Exception:  # noqa: BLE001 - 临时预览失败不能中断正式结果
                logger.warning("保存生图中间预览失败，继续接收正式结果。", exc_info=True)
            return
        if (
            event_type.endswith(".completed")
            or event_type == "response.output_item.done"
            or str(event.get("object") or "") in {"image.generation.result", "image.edit.result"}
        ):
            completed_events.append(event)

    while True:
        raw = response.readline(IMAGE_UPSTREAM_RESPONSE_MAX_BYTES + 1)
        if not raw:
            break
        total_bytes += len(raw)
        if len(raw) > IMAGE_UPSTREAM_RESPONSE_MAX_BYTES or total_bytes > IMAGE_UPSTREAM_RESPONSE_MAX_BYTES:
            raise ImageStudioError("上游流式生图响应超过大小限制。", "IMAGE_UPSTREAM_TOO_LARGE")
        try:
            line = raw.decode("utf-8").rstrip("\r\n")
        except UnicodeDecodeError as exc:
            raise ImageStudioError("上游流式事件编码无效。", "IMAGE_STREAM_INVALID") from exc
        if not line:
            if data_lines:
                process_event(data_lines)
                data_lines = []
            continue
        if line.startswith("data:") or line.startswith("event:"):
            data_lines.append(line)
    if data_lines:
        process_event(data_lines)
    if stream_error:
        raise ImageStudioError(stream_error[:500], "IMAGE_UPSTREAM_FAILED")

    items: list[object] = []
    for event in completed_events:
        items.extend(_stream_final_image_items(event))
    outputs = _decode_upstream_images(items, max(1, count))
    if not any(outputs):
        raise ImageStudioError("流式接口没有返回最终图片。", "IMAGE_STREAM_EMPTY")
    return outputs


def _openai_outputs(
    channel: ImageChannel,
    params: dict,
    references: Optional[list[dict]] = None,
    mask: Optional[dict] = None,
    on_partial_image: Optional[Callable[[int, Optional[int], str, bytes], None]] = None,
) -> list[Optional[tuple[str, bytes]]]:
    if not channel.base_url:
        raise ImageStudioError("渠道未配置 Base URL。", "IMAGE_CHANNEL_INVALID")
    key = ""
    if channel.api_key_ciphertext:
        key = credential_cipher.decrypt(channel.api_key_ciphertext)
    request_params = {**params, "model": params.get("model") or channel.model}
    references = references or []
    is_edit = bool(references or mask)
    route = next((item for item in _channel_routes(channel) if item.get("model") == request_params["model"]), {})
    protocol = route.get("protocol") or getattr(channel, "protocol", "openai") or "openai"
    if is_edit and not route.get("supports_reference_image", True):
        raise ImageStudioError("所选模型不支持参考图或遮罩。", "IMAGE_REFERENCE_UNSUPPORTED")
    api_format = route.get("api_format", "openai")
    auto_stream_model = (
        not route
        and str(request_params["model"]).lower().startswith("gpt-image-")
    )
    if protocol == "stable-diffusion":
        fallback_path = "sdapi/v1/img2img" if is_edit else "sdapi/v1/txt2img"
    else:
        fallback_path = "images/edits" if is_edit else "images/generations"
    configured_path = route.get("edit_path" if is_edit else "create_path") or getattr(channel, "edit_path" if is_edit else "create_path", None)
    endpoint = _channel_endpoint(channel.base_url, configured_path or "", fallback_path)
    headers = _upstream_request_headers()
    headers.update(_channel_auth_headers(key, getattr(channel, "auth_mode", "bearer") or "bearer", getattr(channel, "auth_header", "") or "", getattr(channel, "auth_prefix", "") or ""))
    submission_task_id = ""
    submission_status = "succeeded"

    def request_once(
        request_params: dict,
        allow_stream: bool = True,
    ) -> list[Optional[tuple[str, bytes]]]:
        nonlocal submission_task_id, submission_status
        request_headers = dict(headers)
        use_stream = bool(
            allow_stream
            and on_partial_image is not None
            and (bool(route.get("stream_previews")) or auto_stream_model)
            and protocol == "openai"
            and api_format == "openai"
        )
        if use_stream:
            request_headers["Accept"] = "text/event-stream, application/json"
        if route.get("request_template"):
            body = _template_request_body(route["request_template"], request_params, references, mask)
            if use_stream:
                try:
                    templated = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    templated = None
                if isinstance(templated, dict):
                    templated["stream"] = True
                    templated["partial_images"] = 2
                    body = json.dumps(templated, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        elif protocol == "stable-diffusion":
            width, height = _dimensions(request_params["size"])
            body = json.dumps({
                "prompt": request_params["prompt"],
                "negative_prompt": request_params.get("negative_prompt", ""),
                "steps": 20,
                "width": width,
                "height": height,
                "batch_size": request_params["count"],
                "override_settings": {"sd_model_checkpoint": request_params["model"]} if request_params["model"] else {},
                **({"init_images": [base64.b64encode(item["bytes"]).decode("ascii") for item in references]} if references else {}),
                **({"mask": base64.b64encode(mask["bytes"]).decode("ascii"), "inpainting_fill": 1} if mask else {}),
            }).encode()
            request_headers["Content-Type"] = "application/json"
        elif protocol == "sub2api" or api_format == "compatible":
            body = json.dumps({
                "model": request_params["model"],
                "prompt": request_params["prompt"],
                "n": request_params["count"],
                "size": request_params["size"],
                "quality": request_params["quality"],
                "output_format": request_params["output_format"],
                **({"image_urls": [f'data:{item["mime"]};base64,{base64.b64encode(item["bytes"]).decode("ascii")}' for item in references]} if references else {}),
                **({"mask_url": f'data:{mask["mime"]};base64,{base64.b64encode(mask["bytes"]).decode("ascii")}' } if mask else {}),
            }).encode()
            request_headers["Content-Type"] = "application/json"
        elif is_edit:
            boundary, body = _multipart_body(request_params, references, mask, use_stream)
            request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            body = json.dumps({
                "model": request_params["model"],
                "prompt": request_params["prompt"],
                "n": request_params["count"],
                "size": request_params["size"],
                "quality": request_params["quality"],
                "output_format": request_params["output_format"],
                **({"stream": True, "partial_images": 2} if use_stream else {}),
            }).encode()
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(endpoint, data=body, headers=request_headers, method="POST")
        try:
            opener = urllib.request.build_opener(_NoRedirectHandler())
            with opener.open(request, timeout=120) as response:
                response_headers = getattr(response, "headers", None)
                content_type = (
                    response_headers.get("Content-Type") or ""
                    if response_headers is not None else ""
                ).lower()
                if use_stream and "text/event-stream" in content_type:
                    return _read_openai_image_stream(
                        response,
                        int(request_params["count"]),
                        on_partial_image,
                    )
                payload_body = response.read(IMAGE_UPSTREAM_RESPONSE_MAX_BYTES + 1)
            if len(payload_body) > IMAGE_UPSTREAM_RESPONSE_MAX_BYTES:
                raise ImageStudioError("上游生图响应超过大小限制。", "IMAGE_UPSTREAM_TOO_LARGE")
            payload = json.loads(payload_body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if use_stream and exc.code in {400, 415, 422}:
                exc.close()
                return request_once(request_params, allow_stream=False)
            raise ImageStudioError(f"上游生图服务返回 HTTP {exc.code}。", "IMAGE_UPSTREAM_FAILED") from exc
        except ImageStudioError:
            raise
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise ImageStudioError(
                "上游可能已接收请求，但本地没有取得确定响应，需要管理员核对。",
                "IMAGE_UPSTREAM_UNCERTAIN",
            ) from exc
        task_id = _upstream_task_id(payload)
        task_status = _upstream_task_status(payload)
        if task_id:
            submission_task_id = task_id
            submission_status = task_status or "pending"
        elif task_status:
            submission_status = task_status
        outputs: list[Optional[tuple[str, bytes]]] = []
        if protocol == "stable-diffusion" and isinstance(payload, dict):
            encoded_images = payload.get("images", [])
            data_items = [{"b64_json": item} for item in encoded_images] if isinstance(encoded_images, list) else []
        else:
            data_items = _upstream_image_items(payload, route.get("result_field") or "")
        result_field = route.get("result_field")
        if result_field and protocol == "stable-diffusion":
            extracted = _extract_result_field(payload, result_field)
            if not isinstance(extracted, list):
                extracted = [extracted] if extracted is not None else []
            field_name = "b64_json" if result_field.endswith("b64_json") else "url"
            data_items = [{field_name: item} for item in extracted]
        if protocol != "stable-diffusion":
            return _decode_upstream_images(data_items, int(request_params["count"]), result_field)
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
    stream_preview_enabled = bool(
        on_partial_image is not None
        and (route.get("stream_previews") or auto_stream_model)
        and protocol == "openai"
        and api_format == "openai"
    )
    if stream_preview_enabled and target_count > 1:
        outputs: list[Optional[tuple[str, bytes]]] = [None] * target_count
        errors: dict[int, Exception] = {}

        def request_single_stream(index: int) -> tuple[int, Optional[tuple[str, bytes]], Optional[Exception]]:
            def forward_partial(
                _request_index: int,
                partial_index: Optional[int],
                mime: str,
                content: bytes,
            ) -> None:
                on_partial_image(index, partial_index, mime, content)

            try:
                single = _openai_outputs(
                    channel,
                    {**params, "count": 1},
                    references,
                    mask,
                    on_partial_image=forward_partial,
                )
                return index, single[0] if single else None, None
            except Exception as exc:  # noqa: BLE001 - 单张失败不能丢弃其它已完成预览和结果
                return index, None, exc

        with ThreadPoolExecutor(
            max_workers=min(4, target_count),
            thread_name_prefix="image-stream",
        ) as executor:
            futures = [executor.submit(request_single_stream, index) for index in range(target_count)]
            for future in as_completed(futures):
                index, output, error = future.result()
                outputs[index] = output
                if error is not None:
                    errors[index] = error
                    logger.warning("多图流式请求第 %s 张失败：%s", index + 1, type(error).__name__)
        if any(outputs):
            return ImageProviderOutputs(
                outputs,
                "",
                "succeeded" if all(output is not None for output in outputs) else "partial",
            )
        uncertain = next((
            error for error in errors.values()
            if isinstance(error, ImageStudioError) and error.code == "IMAGE_UPSTREAM_UNCERTAIN"
        ), None)
        if uncertain is not None:
            raise uncertain
        first_error = next(iter(errors.values()), None)
        if isinstance(first_error, ImageStudioError):
            raise first_error
        raise ImageStudioError("上游没有返回图片。", "IMAGE_UPSTREAM_EMPTY") from first_error

    outputs = request_once({**request_params, "count": target_count})[:target_count]
    pending_statuses = {"queued", "pending", "waiting", "starting", "submitted", "processing", "running", "in_progress", "generating"}
    terminal_failure_statuses = {"failed", "error", "cancelled", "canceled", "rejected", "failure"}
    terminal_success_statuses = {"succeeded", "success", "completed", "complete", "finished", "done"}
    if submission_task_id and submission_status in pending_statuses:
        return ImageProviderOutputs(outputs, submission_task_id, submission_status)
    if submission_task_id and submission_status in terminal_failure_statuses and not any(outputs):
        raise ImageStudioError("上游生图任务提交后返回失败状态。", "IMAGE_UPSTREAM_FAILED")
    if submission_task_id and not any(outputs) and submission_status not in terminal_success_statuses:
        return ImageProviderOutputs(outputs, submission_task_id, "pending")
    if submission_task_id:
        return ImageProviderOutputs(outputs, submission_task_id, submission_status)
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
    return ImageProviderOutputs(outputs, submission_task_id, submission_status)


def _complete_needs_review_job(job_id: str, outputs: list[Optional[tuple[str, bytes]]], resolution: str, note: str = "", provider_task_id: str = "") -> dict:
    if not outputs or not any(outputs):
        raise ImageStudioError("至少需要一张有效结果图片。", "IMAGE_REVIEW_RESULT_INVALID")
    with SessionLocal() as session:
        snapshot = session.get(ImageJob, job_id)
        if not snapshot or snapshot.deleted_at:
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if snapshot.status != "needs_review":
            params = _json(snapshot.params_json, {})
            if params.get("review_resolution") == resolution:
                return get_admin_job(job_id) or _job_dict(session, snapshot)
            raise ImageStudioError("任务当前状态不需要人工核对。", "IMAGE_REVIEW_INVALID")
        owner_id = snapshot.owner_id
        requested_images = int(snapshot.requested_images or 1)
        params = _json(snapshot.params_json, {})
        channel_id = snapshot.channel_id
    normalized_outputs = (outputs + [None] * requested_images)[:requested_images]
    staged: list[tuple[int, str, str, bytes, int | None, int | None]] = []
    try:
        for index, output in enumerate(normalized_outputs):
            if output is None:
                continue
            output = _postprocess_image_output(params, output)
            mime, content = output
            if mime not in IMAGE_ALLOWED_MIME or not content or len(content) > IMAGE_RESULT_MAX_BYTES or _sniff_image_mime(content) != mime:
                raise ImageStudioError("人工核对图片格式或大小无效。", "IMAGE_REVIEW_RESULT_INVALID")
            suffix = IMAGE_MIME_SUFFIX[mime]
            key = image_storage.object_key("manual-results", suffix)
            storage_key = image_storage.put_bytes(key, content, mime)
            width, height = _read_png_size(content)
            staged.append((index, storage_key, mime, content, width, height))

        with SessionLocal.begin() as session:
            _lock_owner(session, owner_id)
            row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
            if not row or row.deleted_at or row.status != "needs_review":
                raise ImageStudioError("任务已被其他操作处理，请刷新任务状态。", "IMAGE_REVIEW_CONFLICT")
            outputs_by_index = {
                item.request_index: item
                for item in session.scalars(select(ImageJobOutput).where(ImageJobOutput.job_id == job_id).with_for_update()).all()
            }
            for index in range(requested_images):
                output = outputs_by_index.get(index)
                if output is None:
                    output = ImageJobOutput(id=uuid.uuid4().hex, job_id=job_id, request_index=index)
                    session.add(output)
                    outputs_by_index[index] = output
            staged_by_index = {index: (storage_key, mime, content, width, height) for index, storage_key, mime, content, width, height in staged}
            for index in range(requested_images):
                output = outputs_by_index[index]
                staged_output = staged_by_index.get(index)
                if staged_output is None:
                    output.status, output.asset_id = "failed", None
                    output.error_message = f"管理员核对时未提供第 {index + 1} 张结果。"
                    output.updated_at = now()
                    continue
                storage_key, mime, content, width, height = staged_output
                asset_id = uuid.uuid4().hex
                session.add(ImageAsset(
                    id=asset_id,
                    owner_id=owner_id,
                    job_id=job_id,
                    storage_key=storage_key,
                    mime=mime,
                    bytes=len(content),
                    width=width,
                    height=height,
                    actual_params_json=json.dumps(params, ensure_ascii=False),
                    sort_order=index,
                ))
                output.status, output.asset_id, output.error_message, output.updated_at = "succeeded", asset_id, None, now()

            row.status, row.progress = "succeeded", 100
            row.error_code = None
            row.error_message = f"部分结果由管理员核对补录。{_safe_text(note, 300)}".strip() if len(staged) < requested_images else None
            row.finished_at, row.updated_at, row.worker_id, row.lease_until = now(), now(), None, None
            resolved_params = _json(row.params_json, {})
            resolved_params["review_resolution"] = resolution
            resolved_params["review_resolved_at"] = now().isoformat()
            if note:
                resolved_params["review_note"] = _safe_text(note, 300)
            row.params_json = json.dumps(resolved_params, ensure_ascii=False)

            latest_attempt = session.scalar(select(ImageJobAttempt).where(
                ImageJobAttempt.job_id == job_id,
            ).order_by(ImageJobAttempt.attempt_no.desc()).with_for_update())
            if latest_attempt:
                latest_attempt.status = "succeeded"
                latest_attempt.last_upstream_status = "succeeded_after_review"
                latest_attempt.provider_task_id = provider_task_id or latest_attempt.provider_task_id
                latest_attempt.error_code = None
                latest_attempt.error_message = None
                latest_attempt.finished_at, latest_attempt.updated_at = now(), now()

            batch_id = resolved_params.get("batch_id")
            batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
            if batch and batch.status == "paused" and batch.last_error and job_id in batch.last_error:
                batch.status, batch.last_error, batch.updated_at = "active", None, now()
            _settle_image_points(session, row, len(staged), "管理员补录结果后按保存图片数结算。")
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, owner_id)
            result = _job_dict(session, row)
    except Exception:
        for _, storage_key, *_ in staged:
            try:
                image_storage.delete(storage_key)
            except OSError:
                logger.warning("无法清理未登记的人工核对结果对象：%s", storage_key)
        raise
    _enqueue_ecom_quality_check(job_id, params)
    _cleanup_job_previews(job_id)
    _wake_jobs(scheduled_batch_job_ids)
    return result


def provide_review_results(job_id: str, urls: list[str], note: str = "") -> dict:
    normalized_urls = [_safe_text(value, 4096) for value in urls if _safe_text(value, 4096)]
    if not normalized_urls or len(normalized_urls) > IMAGE_COUNT_MAX:
        raise ImageStudioError(f"请提供 1 到 {IMAGE_COUNT_MAX} 个结果图片地址。", "IMAGE_REVIEW_RESULT_INVALID")
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at:
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if row.status != "needs_review":
            params = _json(row.params_json, {})
            if params.get("review_resolution") == "provided_result":
                return get_admin_job(job_id) or _job_dict(session, row)
            raise ImageStudioError("任务当前状态不需要人工核对。", "IMAGE_REVIEW_INVALID")
        if len(normalized_urls) > int(row.requested_images or 1):
            raise ImageStudioError("补录图片数量不能超过任务请求张数。", "IMAGE_REVIEW_RESULT_INVALID")
    outputs: list[Optional[tuple[str, bytes]]] = []
    for url in normalized_urls:
        outputs.append(_download_result_url(url))
    return _complete_needs_review_job(job_id, outputs, "provided_result", note)


def confirm_review_failed(job_id: str, reason: str) -> dict:
    reason = _safe_text(reason, 300)
    if not reason:
        raise ImageStudioError("请填写核对失败原因。", "IMAGE_REVIEW_REASON_REQUIRED")
    scheduled_batch_job_ids: list[str] = []
    with SessionLocal.begin() as session:
        owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
        if owner_id is None:
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        _lock_owner(session, owner_id)
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        if not row or row.deleted_at:
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        params = _json(row.params_json, {})
        if row.status == "failed" and params.get("review_resolution") == "confirmed_failed":
            return _job_dict(session, row)
        if row.status != "needs_review":
            raise ImageStudioError("任务当前状态不需要人工核对。", "IMAGE_REVIEW_INVALID")
        row.status, row.progress = "failed", 100
        row.error_code, row.error_message = "IMAGE_ADMIN_CONFIRMED_FAILED", reason
        row.finished_at, row.updated_at, row.worker_id, row.lease_until = now(), now(), None, None
        params["review_resolution"] = "confirmed_failed"
        params["review_resolved_at"] = now().isoformat()
        params["review_note"] = reason
        row.params_json = json.dumps(params, ensure_ascii=False)
        outputs = session.scalars(select(ImageJobOutput).where(
            ImageJobOutput.job_id == job_id, ImageJobOutput.status == "pending",
        ).with_for_update()).all()
        for output in outputs:
            output.status, output.error_message, output.updated_at = "failed", reason, now()
        latest_attempt = session.scalar(select(ImageJobAttempt).where(
            ImageJobAttempt.job_id == job_id,
        ).order_by(ImageJobAttempt.attempt_no.desc()).with_for_update())
        if latest_attempt:
            latest_attempt.status, latest_attempt.error_code, latest_attempt.error_message = "failed", row.error_code, reason
            latest_attempt.last_upstream_status = "admin_confirmed_failed"
            latest_attempt.finished_at, latest_attempt.updated_at = now(), now()
        _settle_image_points(session, row, 0, "管理员确认上游未创建，积分已退回。")
        batch_id = params.get("batch_id")
        batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
        if batch and batch.status == "paused" and batch.last_error and job_id in batch.last_error:
            batch.status, batch.last_error, batch.updated_at = "active", None, now()
        _advance_batch_after_job(session, row)
        scheduled_batch_job_ids = _schedule_pending_batches(session, owner_id)
        result = _job_dict(session, row)
    if result["status"] not in {"queued", "running"}:
        _cleanup_job_previews(job_id)
    try:
        from app.services import image_ecom

        image_ecom.handle_adaptive_job_failed(job_id)
    except Exception as exc:  # noqa: BLE001 - 人工核对失败已在任务表落库
        logger.warning("无法同步电商逐张失败状态：%s (%s)", job_id, type(exc).__name__)
    _wake_jobs(scheduled_batch_job_ids)
    return result


def resume_review_query(job_id: str, provider_task_id: str = "") -> dict:
    provider_task_id = _safe_text(provider_task_id, 200)
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at:
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if row.status != "needs_review":
            raise ImageStudioError("任务当前状态不需要人工核对。", "IMAGE_REVIEW_INVALID")
        channel = session.get(ImageChannel, row.channel_id) if row.channel_id else None
        params = _json(row.params_json, {})
        route = next((item for item in _channel_routes(channel) if item.get("model") == row.model), {}) if channel else {}
        query_path = route.get("query_path") or (getattr(channel, "query_path", None) if channel else None)
        if not query_path or not channel or not channel.base_url:
            raise ImageStudioError("该渠道没有配置异步查询路径，无法继续查询。", "IMAGE_REVIEW_QUERY_UNAVAILABLE")
        attempt = session.scalar(select(ImageJobAttempt).where(
            ImageJobAttempt.job_id == job_id,
        ).order_by(ImageJobAttempt.attempt_no.desc()))
        api_key = credential_cipher.decrypt(channel.api_key_ciphertext) if channel.api_key_ciphertext else ""
        protocol = route.get("protocol") or channel.protocol or "openai"
        auth_mode, auth_header, auth_prefix = channel.auth_mode, channel.auth_header or "", channel.auth_prefix or ""
        task_id = provider_task_id or (attempt.provider_task_id if attempt else "")
        owner_id = row.owner_id
        requested_images = int(row.requested_images or 1)
        result_field = route.get("result_field") or ""
    if not task_id:
        raise ImageStudioError("请输入上游任务 ID 后继续查询。", "IMAGE_REVIEW_TASK_ID_REQUIRED")
    endpoint_path = _safe_channel_path(query_path)
    encoded_task_id = quote(task_id, safe="")
    endpoint_path = endpoint_path.replace(":task_id", encoded_task_id)
    endpoint = _channel_endpoint(channel.base_url, endpoint_path, "")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in ({"http", "https"} if protocol == "stable-diffusion" else {"https"}) or not parsed.hostname:
        raise ImageStudioError("异步查询地址无效。", "IMAGE_CHANNEL_URL_INVALID")
    port = parsed.port or (80 if parsed.scheme == "http" else 443)
    addresses = _resolved_addresses(parsed.hostname, port) if protocol == "stable-diffusion" else _public_addresses(parsed.hostname, port)
    request_target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    response_payload: dict = {}
    connection_error: Optional[Exception] = None
    for address in addresses:
        connection_type = _PinnedHTTPConnection if parsed.scheme == "http" else _PinnedHTTPSConnection
        connection = connection_type(parsed.hostname, port, address, 30)
        try:
            headers = _upstream_request_headers()
            headers.update(_channel_auth_headers(api_key, auth_mode, auth_header, auth_prefix))
            connection.request("GET", request_target, headers=headers)
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                raise ImageStudioError("异步查询接口返回重定向，已拒绝跟随。", "IMAGE_REVIEW_QUERY_REDIRECT")
            if response.status < 200 or response.status >= 300:
                raise ImageStudioError(f"异步查询接口返回 HTTP {response.status}。", "IMAGE_REVIEW_QUERY_FAILED")
            body = response.read(4 * 1024 * 1024 + 1)
            if len(body) > 4 * 1024 * 1024:
                raise ImageStudioError("异步查询响应超过大小限制。", "IMAGE_REVIEW_QUERY_TOO_LARGE")
            try:
                decoded = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ImageStudioError("异步查询响应不是有效 JSON。", "IMAGE_REVIEW_QUERY_INVALID") from exc
            if not isinstance(decoded, dict):
                raise ImageStudioError("异步查询响应格式无效。", "IMAGE_REVIEW_QUERY_INVALID")
            response_payload = decoded
            break
        except ImageStudioError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            connection_error = exc
        finally:
            connection.close()
    if not response_payload:
        raise ImageStudioError("连接上游查询接口失败。", "IMAGE_REVIEW_QUERY_FAILED") from connection_error

    status_value = _safe_text(response_payload.get("status") or response_payload.get("state") or response_payload.get("task_status"), 40).lower()
    with SessionLocal.begin() as session:
        attempt = session.scalar(select(ImageJobAttempt).where(
            ImageJobAttempt.job_id == job_id,
        ).order_by(ImageJobAttempt.attempt_no.desc()).with_for_update())
        if attempt:
            attempt.provider_task_id = task_id
            attempt.last_upstream_status = status_value or "unknown"
            attempt.updated_at = now()
    if status_value in {"queued", "pending", "processing", "running", "in_progress", "submitted"}:
        return {"status": "needs_review", "message": "上游任务仍在处理中，请稍后再次查询。", "provider_task_id": task_id}
    if status_value in {"failed", "error", "cancelled", "canceled", "rejected"}:
        reason = _safe_text(response_payload.get("error") or response_payload.get("message"), 300) or f"上游任务终态为 {status_value}。"
        result = confirm_review_failed(job_id, reason)
        return {"status": result["status"], "job": result, "message": reason}
    if status_value not in {"succeeded", "success", "completed", "complete", "finished", "done"}:
        return {"status": "needs_review", "message": "上游返回了无法识别的状态，请管理员核对后再处理。", "provider_task_id": task_id, "upstream_status": status_value or "unknown"}

    extracted = _extract_result_field(response_payload, result_field) if result_field else None
    if extracted is None:
        extracted = response_payload.get("data") or response_payload.get("images") or response_payload.get("output")
    if not isinstance(extracted, list):
        extracted = [extracted] if extracted is not None else []
    outputs: list[Optional[tuple[str, bytes]]] = []
    for item in extracted[:requested_images]:
        if isinstance(item, dict) and item.get("b64_json"):
            try:
                content = base64.b64decode(item["b64_json"], validate=True)
            except (ValueError, base64.binascii.Error) as exc:
                raise ImageStudioError("上游结果图片编码无效。", "IMAGE_REVIEW_RESULT_INVALID") from exc
            mime = _sniff_image_mime(content)
            if not mime or len(content) > IMAGE_RESULT_MAX_BYTES:
                raise ImageStudioError("上游结果图片格式或大小无效。", "IMAGE_REVIEW_RESULT_INVALID")
            outputs.append((mime, content))
        else:
            url = item.get("url") if isinstance(item, dict) else item if isinstance(item, str) else ""
            outputs.append(_download_result_url(str(url)) if url else None)
    outputs.extend([None] * max(0, requested_images - len(outputs)))
    if not any(outputs):
        raise ImageStudioError("上游已完成，但响应中没有可用图片。", "IMAGE_REVIEW_RESULT_INVALID")
    result = _complete_needs_review_job(job_id, outputs, "resumed_query", "", task_id)
    return {"status": result["status"], "job": result, "message": "已继续查询并转存上游结果。"}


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
        if row.status in {"queued", "running"} or row.status == "needs_review" and owner_id is None:
            _cancel_job_row(session, row)
            saved_images = int(session.scalar(select(func.count()).select_from(ImageAsset).where(
                ImageAsset.job_id == row.id, ImageAsset.deleted_at.is_(None),
            )) or 0)
            _settle_image_points(session, row, saved_images, "任务取消，未完成部分积分已退回。")
            params = _json(row.params_json, {})
            batch_id = params.get("batch_id")
            batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
            if batch and batch.status == "paused" and batch.last_error and row.id in batch.last_error:
                batch.status, batch.last_error, batch.updated_at = "active", None, now()
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
        result = _job_dict(session, row)
    if result["status"] not in {"queued", "running"}:
        _cleanup_job_previews(job_id)
    _wake_jobs(scheduled_batch_job_ids)
    return result


def retry_job(job_id: str, owner_id: Optional[int] = None, mode: str = "all") -> dict:
    if not isinstance(mode, str) or mode not in {"all", "failed"}:
        raise ImageStudioError("重试模式无效。", "IMAGE_RETRY_MODE_INVALID")
    with SessionLocal() as session:
        row = session.get(ImageJob, job_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            raise ImageStudioError("生图任务不存在。", "IMAGE_JOB_NOT_FOUND")
        if mode == "failed":
            if row.status != "succeeded":
                raise ImageStudioError("只有部分成功的任务可以补生成失败图片。", "IMAGE_RETRY_INVALID")
            failed_count = int(session.scalar(select(func.count()).select_from(ImageJobOutput).where(
                ImageJobOutput.job_id == row.id,
                ImageJobOutput.status == "failed",
            )) or 0)
            if failed_count == 0:
                raise ImageStudioError("这个任务没有失败的图片需要补生成。", "IMAGE_RETRY_INVALID")
        elif row.status not in {"failed", "cancelled", "timed_out"}:
            raise ImageStudioError("当前任务状态不能重试。", "IMAGE_RETRY_INVALID")
        payload = _json(row.params_json, {})
        payload["model"] = payload.get("requested_logical_model_id") or payload.get("model") or row.model
        if mode == "failed":
            payload["count"] = failed_count
    payload.pop("batch_id", None)
    payload.pop("batch_index", None)
    payload.pop("batch_size", None)
    return create_job(int(row.owner_id), payload, retry_of_id=row.id, retry_mode=mode if mode == "failed" else None)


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
        if row.status == "needs_review":
            raise ImageStudioError("待人工核对任务处理前不能删除。", "IMAGE_REVIEW_DELETE_BLOCKED")
        if row.status in {"queued", "running"}:
            _cancel_job_row(session, row)
            _advance_batch_after_job(session, row)
            scheduled_batch_job_ids = _schedule_pending_batches(session, row.owner_id)
        row.deleted_at, row.updated_at = now(), now()
        assets = session.query(ImageAsset).filter(ImageAsset.job_id == row.id).all()
        backup_configured = image_storage.admin_configuration()["backup"]["configured"]
        for asset in assets:
            asset.deleted_at = now()
            try:
                image_storage.delete(asset.storage_key)
            except OSError:
                logger.warning("无法删除生图结果：%s", asset.storage_key)
            delete_asset_thumbnail_cache(asset.id)
            if backup_configured:
                try:
                    image_storage.delete_backup_object(asset.id, asset.mime)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("无法删除备份生图结果 %s：%s", asset.id, type(exc).__name__)
    _cleanup_job_previews(job_id)
    _wake_jobs(scheduled_batch_job_ids)
    return True


def bulk_delete_jobs(job_ids: list[str], owner_id: int) -> dict:
    if not isinstance(job_ids, list):
        raise ImageStudioError("批量删除任务列表无效。", "IMAGE_JOB_BULK_DELETE_INVALID")
    ids = list(dict.fromkeys(item.strip() for item in job_ids if isinstance(item, str) and item.strip()))
    if not ids or len(ids) > IMAGE_JOB_BULK_DELETE_MAX:
        raise ImageStudioError(f"批量删除任务数量必须为 1–{IMAGE_JOB_BULK_DELETE_MAX}。", "IMAGE_JOB_BULK_DELETE_INVALID")
    deleted = 0
    failures = []
    for job_id in ids:
        try:
            if delete_job(job_id, owner_id):
                deleted += 1
            else:
                failures.append({"id": job_id, "message": "任务不存在或无权删除。"})
        except ImageStudioError as exc:
            failures.append({"id": job_id, "message": str(exc)})
    return {"deleted": deleted, "failed": len(failures), "failures": failures}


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
        return {"path": row.storage_key, "url": image_storage.url(row.storage_key, row.mime), "mime": row.mime, "bytes": row.bytes, "filename": row.filename}


def delete_upload(upload_id: str, owner_id: int) -> bool:
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageUpload).where(
            ImageUpload.id == upload_id,
            ImageUpload.owner_id == int(owner_id),
        ).with_for_update())
        if row is None:
            return False
        storage_key = row.storage_key
        session.delete(row)
    try:
        image_storage.delete(storage_key)
    except Exception as exc:
        logger.warning("清理生图临时上传失败 upload_id=%s error=%s", upload_id, type(exc).__name__)
    return True


def export_image_gallery(owner_id: int, job_ids: Optional[list[str]] = None, cursor: Optional[dict] = None) -> dict:
    selected_ids = list(dict.fromkeys(item.strip() for item in job_ids or [] if isinstance(item, str) and item.strip()))
    if selected_ids and (len(selected_ids) > IMAGE_GALLERY_MAX_JOBS or any(len(item) > 120 for item in selected_ids)):
        raise ImageStudioError(f"单次最多导出 {IMAGE_GALLERY_MAX_JOBS} 个任务。", "IMAGE_GALLERY_SELECTION_INVALID")
    if selected_ids and cursor:
        raise ImageStudioError("按任务导出时不能同时使用分卷游标。", "IMAGE_GALLERY_CURSOR_INVALID")

    with SessionLocal() as session:
        statement = select(ImageJob).where(ImageJob.owner_id == int(owner_id), ImageJob.deleted_at.is_(None))
        if selected_ids:
            statement = statement.where(ImageJob.id.in_(selected_ids))
        else:
            if cursor:
                try:
                    created_at = datetime.fromisoformat(str(cursor.get("createdAt", "")).replace("Z", "+00:00"))
                    cursor_id = str(cursor.get("id", "")).strip()
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                    if not cursor_id or len(cursor_id) > 120:
                        raise ValueError
                except (TypeError, ValueError) as exc:
                    raise ImageStudioError("图库分卷游标无效，请重新开始导出。", "IMAGE_GALLERY_CURSOR_INVALID") from exc
                statement = statement.where(or_(ImageJob.created_at < created_at, and_(ImageJob.created_at == created_at, ImageJob.id < cursor_id)))
            statement = statement.order_by(ImageJob.created_at.desc(), ImageJob.id.desc()).limit(IMAGE_GALLERY_MAX_JOBS + 1)
        jobs = list(session.scalars(statement).all())
        if selected_ids and len(jobs) != len(selected_ids):
            raise ImageStudioError("部分所选任务已删除或不可访问，请刷新后重试。", "IMAGE_GALLERY_SELECTION_UNAVAILABLE")

        candidates = jobs if selected_ids else jobs[:IMAGE_GALLERY_MAX_JOBS]
        candidate_ids = [job.id for job in candidates]
        assets = session.scalars(select(ImageAsset).where(
            ImageAsset.owner_id == int(owner_id),
            ImageAsset.job_id.in_(candidate_ids) if candidate_ids else ImageAsset.job_id == "",
            ImageAsset.deleted_at.is_(None),
        ).order_by(ImageAsset.job_id, ImageAsset.sort_order, ImageAsset.id)).all()
        assets_by_job: dict[str, list[ImageAsset]] = {}
        for asset in assets:
            assets_by_job.setdefault(asset.job_id, []).append(asset)

        chosen_jobs: list[ImageJob] = []
        file_rows: list[dict] = []
        asset_count = 0
        last_scanned: Optional[ImageJob] = None
        truncated = not selected_ids and len(jobs) > IMAGE_GALLERY_MAX_JOBS
        for job in candidates:
            job_assets = assets_by_job.get(job.id, [])
            if asset_count + len(job_assets) > IMAGE_GALLERY_MAX_ASSETS:
                if selected_ids:
                    raise ImageStudioError(f"所选任务超过 {IMAGE_GALLERY_MAX_ASSETS} 张图片，请减少选择后重试。", "IMAGE_GALLERY_SELECTION_TOO_LARGE")
                truncated = True
                break
            last_scanned = job
            if not job_assets:
                continue
            asset_count += len(job_assets)
            chosen_jobs.append(job)
            for asset in job_assets:
                extension = IMAGE_MIME_SUFFIX.get(asset.mime, "png")
                file_rows.append({
                    "assetId": asset.id,
                    "url": f"/api/images/{asset.id}",
                    "fileName": f"images/{job.id}/{asset.sort_order}-{asset.id}.{extension}",
                })

        next_cursor = None
        if not selected_ids and truncated and last_scanned:
            next_cursor = {"createdAt": last_scanned.created_at.isoformat(), "id": last_scanned.id}
        if not chosen_jobs and next_cursor is None:
            raise ImageStudioError("当前没有可导出的图片。", "IMAGE_GALLERY_EMPTY")

        file_by_asset = {item["assetId"]: item["fileName"] for item in file_rows}
        manifest = {
            "format": IMAGE_GALLERY_FORMAT,
            "archiveId": uuid.uuid4().hex,
            "exportedAt": now().isoformat(),
            "jobs": [],
        }
        for job in chosen_jobs:
            params = _json(job.params_json, {})
            manifest["jobs"].append({
                "sourceJobId": job.id,
                "prompt": job.prompt,
                "negativePrompt": job.negative_prompt or None,
                "model": job.model,
                "size": params.get("size", "1:1"),
                "quality": params.get("quality", "auto"),
                "outputFormat": params.get("output_format", "png"),
                "count": job.requested_images,
                "createdAt": job.created_at.isoformat(),
                "favoriteCollectionNames": [],
                "assets": [
                    {
                        "sourceAssetId": asset.id,
                        "file": file_by_asset[asset.id],
                        "mime": asset.mime,
                        "width": asset.width,
                        "height": asset.height,
                        "revisedPrompt": asset.revised_prompt,
                        "sortOrder": asset.sort_order,
                    }
                    for asset in assets_by_job[job.id]
                ],
            })
        return {"manifest": manifest, "files": file_rows, "truncated": truncated, "nextCursor": next_cursor}


def _validate_image_gallery_manifest(value: object) -> dict:
    def invalid(message: str):
        raise ImageStudioError(message, "IMAGE_GALLERY_MANIFEST_INVALID")

    if not isinstance(value, dict) or value.get("format") != IMAGE_GALLERY_FORMAT:
        invalid("不是受支持的图库备份格式。")
    archive_id = str(value.get("archiveId", "")).strip()
    try:
        exported_at = datetime.fromisoformat(str(value.get("exportedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        invalid("备份导出时间无效。")
    jobs = value.get("jobs")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,120}", archive_id) or not isinstance(jobs, list) or not jobs or len(jobs) > IMAGE_GALLERY_MAX_JOBS:
        invalid("备份标识或任务数量无效。")
    normalized_jobs = []
    source_ids: set[str] = set()
    file_names: set[str] = set()
    total_assets = 0
    for item in jobs:
        if not isinstance(item, dict):
            invalid("任务记录格式无效。")
        source_id = str(item.get("sourceJobId", "")).strip()
        prompt = _safe_text(item.get("prompt"), IMAGE_PROMPT_MAX)
        model = _safe_text(item.get("model"), 200)
        if not source_id or len(source_id) > 120 or source_id in source_ids or not prompt or not model:
            invalid("任务标识、提示词或模型无效。")
        source_ids.add(source_id)
        size = _normalize_size(item.get("size"))
        quality = item.get("quality")
        output_format = item.get("outputFormat")
        count = item.get("count")
        if quality not in {"auto", "low", "medium", "high"} or output_format not in IMAGE_FORMAT_MIME or not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= IMAGE_COUNT_MAX:
            invalid("任务参数无效。")
        try:
            created_at = datetime.fromisoformat(str(item.get("createdAt", "")).replace("Z", "+00:00"))
        except ValueError:
            invalid("任务创建时间无效。")
        raw_assets = item.get("assets")
        if not isinstance(raw_assets, list) or not raw_assets:
            invalid("备份任务没有图片记录。")
        normalized_assets = []
        sort_orders: set[int] = set()
        for raw_asset in raw_assets:
            if not isinstance(raw_asset, dict):
                invalid("图片记录格式无效。")
            file_name = raw_asset.get("file")
            asset_id = str(raw_asset.get("sourceAssetId", "")).strip()
            mime = raw_asset.get("mime")
            sort_order = raw_asset.get("sortOrder")
            if not isinstance(file_name, str) or not file_name.startswith("images/") or ".." in file_name or "\\" in file_name or len(file_name) > 300 or file_name in file_names:
                invalid("备份图片路径无效。")
            if not asset_id or len(asset_id) > 120 or mime not in IMAGE_ALLOWED_MIME or not isinstance(sort_order, int) or isinstance(sort_order, bool) or not 0 <= sort_order < count or sort_order in sort_orders:
                invalid("备份图片类型或顺序无效。")
            file_names.add(file_name)
            sort_orders.add(sort_order)
            total_assets += 1
            if total_assets > IMAGE_GALLERY_MAX_ASSETS:
                invalid(f"单个备份最多包含 {IMAGE_GALLERY_MAX_ASSETS} 张图片。")
            width, height = raw_asset.get("width"), raw_asset.get("height")
            if any(dimension is not None and (not isinstance(dimension, int) or isinstance(dimension, bool) or not 1 <= dimension <= 20000) for dimension in (width, height)):
                invalid("图片尺寸无效。")
            normalized_assets.append({
                "sourceAssetId": asset_id,
                "file": file_name,
                "mime": mime,
                "width": width,
                "height": height,
                "revisedPrompt": _safe_text(raw_asset.get("revisedPrompt"), 4000) or None,
                "sortOrder": sort_order,
            })
        normalized_assets.sort(key=lambda asset: asset["sortOrder"])
        normalized_jobs.append({
            "sourceJobId": source_id,
            "prompt": prompt,
            "negativePrompt": _safe_text(item.get("negativePrompt"), 8000),
            "model": model,
            "size": size,
            "quality": quality,
            "outputFormat": output_format,
            "count": count,
            "createdAt": created_at,
            "assets": normalized_assets,
        })
    if not archive_id or not exported_at:
        invalid("备份导出信息无效。")
    return {"archiveId": archive_id, "jobs": normalized_jobs, "files": file_names}


def import_image_gallery(owner_id: int, manifest_value: object, files: object) -> dict:
    manifest = _validate_image_gallery_manifest(manifest_value)
    if not isinstance(files, list):
        raise ImageStudioError("备份图片与清单不一致。", "IMAGE_GALLERY_FILES_INCOMPLETE")
    upload_map: dict[str, str] = {}
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("file"), str) or not isinstance(item.get("uploadId"), str):
            continue
        if item["file"] in upload_map:
            raise ImageStudioError("备份图片文件重复。", "IMAGE_GALLERY_FILES_INCOMPLETE")
        upload_map[item["file"]] = item["uploadId"]
    if set(upload_map) != manifest["files"]:
        raise ImageStudioError("备份图片与清单不一致，请重新选择完整 ZIP。", "IMAGE_GALLERY_FILES_INCOMPLETE")

    uploads = {}
    for file_name, upload_id in upload_map.items():
        upload = get_upload(upload_id, owner_id)
        if not upload or upload["bytes"] <= 0 or upload["bytes"] > IMAGE_GALLERY_MAX_IMAGE_BYTES:
            raise ImageStudioError(f"图片 {file_name} 的上传记录无效。", "IMAGE_GALLERY_UPLOAD_INVALID")
        uploads[file_name] = (upload_id, upload)

    created_keys: list[str] = []
    upload_ids = [upload_id for upload_id, _upload in uploads.values()]
    imported_jobs = skipped_jobs = imported_assets = 0
    try:
        with SessionLocal.begin() as session:
            _lock_owner(session, owner_id)
            for job_data in manifest["jobs"]:
                request_key = f"gallery-import:{job_data['sourceJobId']}"[:160]
                existing = session.scalar(select(ImageJob.id).where(
                    ImageJob.owner_id == int(owner_id), ImageJob.request_key == request_key, ImageJob.deleted_at.is_(None),
                ))
                if existing:
                    skipped_jobs += 1
                    continue
                params = {
                    "prompt": job_data["prompt"],
                    "negative_prompt": job_data["negativePrompt"],
                    "model": job_data["model"],
                    "size": job_data["size"],
                    "quality": job_data["quality"],
                    "output_format": job_data["outputFormat"],
                    "count": job_data["count"],
                    "references": [],
                    "mask_upload_id": None,
                }
                job_id = uuid.uuid4().hex
                staged_assets = []
                for asset_data in job_data["assets"]:
                    _upload_id, upload = uploads[asset_data["file"]]
                    if upload["mime"] != asset_data["mime"]:
                        raise ImageStudioError(f"图片 {asset_data['file']} 的类型与清单不一致。", "IMAGE_GALLERY_MIME_MISMATCH")
                    content = image_storage.read_bytes(upload["path"])
                    if not content or len(content) > IMAGE_GALLERY_MAX_IMAGE_BYTES or _sniff_image_mime(content) != asset_data["mime"]:
                        raise ImageStudioError(f"图片 {asset_data['file']} 内容无效。", "IMAGE_GALLERY_IMAGE_INVALID")
                    asset_id = uuid.uuid4().hex
                    suffix = IMAGE_MIME_SUFFIX[asset_data["mime"]]
                    key = image_storage.object_key("results", suffix)
                    stored_key = image_storage.put_bytes(key, content, asset_data["mime"])
                    created_keys.append(stored_key)
                    staged_assets.append((asset_data, asset_id, stored_key, len(content)))

                created_at = job_data["createdAt"]
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
                session.add(ImageJob(
                    id=job_id,
                    owner_id=int(owner_id),
                    request_key=request_key,
                    status="succeeded",
                    prompt=job_data["prompt"],
                    negative_prompt=job_data["negativePrompt"] or "",
                    params_json=json.dumps(params, ensure_ascii=False),
                    provider="gallery-import",
                    model=job_data["model"],
                    requested_images=job_data["count"],
                    progress=100,
                    started_at=created_at,
                    finished_at=created_at,
                    created_at=created_at,
                    updated_at=created_at,
                ))
                session.flush()
                assets_by_order = {asset_data["sortOrder"]: (asset_data, asset_id, key, size) for asset_data, asset_id, key, size in staged_assets}
                for index in range(job_data["count"]):
                    output_data = assets_by_order.get(index)
                    output = ImageJobOutput(
                        id=uuid.uuid4().hex,
                        job_id=job_id,
                        request_index=index,
                        status="succeeded" if output_data else "failed",
                        asset_id=output_data[1] if output_data else None,
                        error_message=None if output_data else "备份中缺少这张图片。",
                    )
                    session.add(output)
                for asset_data, asset_id, key, size in staged_assets:
                    session.add(ImageAsset(
                        id=asset_id,
                        owner_id=int(owner_id),
                        job_id=job_id,
                        storage_key=key,
                        mime=asset_data["mime"],
                        bytes=size,
                        width=asset_data["width"],
                        height=asset_data["height"],
                        actual_params_json=json.dumps(params, ensure_ascii=False),
                        revised_prompt=asset_data["revisedPrompt"],
                        sort_order=asset_data["sortOrder"],
                    ))
                    imported_assets += 1
                imported_jobs += 1
    except Exception:
        for key in created_keys:
            try:
                image_storage.delete(key)
            except Exception:
                logger.warning("无法清理未登记的图库导入对象。")
        raise
    for upload_id in upload_ids:
        delete_upload(upload_id, owner_id)
    return {"importedJobs": imported_jobs, "skippedJobs": skipped_jobs, "importedAssets": imported_assets, "favoriteWarning": None, "cleanupWarning": None}


def _material_dict(row: ImageMaterial) -> dict:
    return {
        "id": row.id,
        "source_asset_id": row.source_asset_id,
        "source_job_id": row.source_job_id,
        "url": f"/api/image-materials/{row.id}/file",
        "mime": row.mime,
        "bytes": row.bytes,
        "width": row.width,
        "height": row.height,
        "filename": row.filename,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_materials(owner_id: int, sort: str = "recent", limit: int = IMAGE_MATERIAL_MAX_ITEMS) -> dict:
    order = ImageMaterial.last_used_at.desc().nullslast() if sort == "used" else ImageMaterial.created_at.desc()
    with SessionLocal() as session:
        count = session.scalar(select(func.count()).select_from(ImageMaterial).where(
            ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        )) or 0
        rows = session.scalars(
            select(ImageMaterial).where(
                ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
            ).order_by(order, ImageMaterial.id.desc()).limit(max(1, min(int(limit), IMAGE_MATERIAL_MAX_ITEMS)))
        ).all()
        total_bytes = session.scalar(select(func.coalesce(func.sum(ImageMaterial.bytes), 0)).where(
            ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        )) or 0
        return {
            "items": [_material_dict(row) for row in rows],
            "total": int(count),
            "total_bytes": int(total_bytes),
            "limit": IMAGE_MATERIAL_MAX_ITEMS,
            "sort": "used" if sort == "used" else "recent",
        }


def get_material(material_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageMaterial, material_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            return None
        return {**_material_dict(row), "path": row.storage_key, "storage_url": image_storage.url(row.storage_key, row.mime)}


def upload_material(owner_id: int, content: bytes, filename: str, mime: str) -> dict:
    if mime not in IMAGE_ALLOWED_MIME or not content or len(content) > IMAGE_UPLOAD_MAX_BYTES or _sniff_image_mime(content) != mime:
        raise ImageStudioError("素材格式或大小不受支持。", "IMAGE_UPLOAD_INVALID")
    with SessionLocal() as session:
        count = session.scalar(select(func.count()).select_from(ImageMaterial).where(
            ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        )) or 0
        if count >= IMAGE_MATERIAL_MAX_ITEMS:
            raise ImageStudioError("素材库已达到 500 张上限。", "IMAGE_MATERIAL_LIMIT")
    suffix = IMAGE_MIME_SUFFIX[mime]
    material_id = uuid.uuid4().hex
    key = image_storage.object_key("materials", suffix)
    path = image_storage.put_upload(key, content, mime)
    try:
        with SessionLocal.begin() as session:
            session.add(ImageMaterial(
                id=material_id,
                owner_id=int(owner_id),
                storage_key=str(path),
                mime=mime,
                bytes=len(content),
                filename=_safe_text(filename, 255) or f"material.{suffix}",
                created_at=now(),
            ))
    except Exception:
        image_storage.delete(str(path))
        raise
    saved = get_material(material_id, owner_id)
    if not saved:
        raise ImageStudioError("素材保存失败。", "IMAGE_MATERIAL_SAVE_FAILED")
    return {key: value for key, value in saved.items() if key != "path" and key != "storage_url"}


def save_assets_as_materials(owner_id: int, asset_ids: list[str]) -> dict:
    ids = list(dict.fromkeys(str(item) for item in asset_ids if str(item)))
    if not ids or len(ids) > IMAGE_MATERIAL_BATCH_MAX:
        raise ImageStudioError("请选择 1 到 100 张生成结果。", "IMAGE_MATERIAL_SELECTION_INVALID")
    with SessionLocal() as session:
        assets = session.scalars(select(ImageAsset).where(
            ImageAsset.id.in_(ids), ImageAsset.owner_id == int(owner_id), ImageAsset.deleted_at.is_(None),
        )).all()
        if len(assets) != len(ids):
            raise ImageStudioError("部分生成结果不存在或无权访问。", "IMAGE_MATERIAL_ASSET_INVALID")
        existing = session.scalars(select(ImageMaterial).where(
            ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None), ImageMaterial.source_asset_id.in_(ids),
        )).all()
        existing_by_asset = {row.source_asset_id: row for row in existing}
        needed = [asset for asset in assets if asset.id not in existing_by_asset]
        count = session.scalar(select(func.count()).select_from(ImageMaterial).where(
            ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        )) or 0
        if count + len(needed) > IMAGE_MATERIAL_MAX_ITEMS:
            raise ImageStudioError("素材库空间不足，最多保存 500 张。", "IMAGE_MATERIAL_LIMIT")
        source_data = [(asset.id, asset.storage_key, asset.mime, asset.bytes, asset.width, asset.height, asset.job_id) for asset in needed]

    staged: list[tuple[str, str, str, int, Optional[int], Optional[int], str, str]] = []
    try:
        for asset_id, source_key, mime, size, width, height, job_id in source_data:
            content = image_storage.read_bytes(source_key)
            actual_mime = _sniff_image_mime(content)
            if actual_mime != mime or len(content) > IMAGE_UPLOAD_MAX_BYTES:
                raise ImageStudioError("生成结果格式或大小不受支持，无法加入素材库。", "IMAGE_MATERIAL_ASSET_INVALID")
            suffix = IMAGE_MIME_SUFFIX[actual_mime]
            storage_key = image_storage.put_upload(image_storage.object_key("materials", suffix), content, actual_mime)
            staged.append((asset_id, storage_key, actual_mime, len(content), width, height, job_id, Path(source_key).name))
        with SessionLocal.begin() as session:
            for asset_id, storage_key, mime, size, width, height, job_id, filename in staged:
                session.add(ImageMaterial(
                    id=uuid.uuid4().hex,
                    owner_id=int(owner_id),
                    storage_key=storage_key,
                    source_asset_id=asset_id,
                    source_job_id=job_id,
                    mime=mime,
                    bytes=size,
                    width=width,
                    height=height,
                    filename=filename,
                    created_at=now(),
                ))
    except Exception:
        for _, storage_key, *_ in staged:
            try:
                image_storage.delete(storage_key)
            except OSError:
                logger.warning("无法清理未登记的生图素材对象：%s", storage_key)
        raise
    result = list_materials(owner_id)
    saved = len(staged)
    return {"items": [row for row in result["items"] if row["source_asset_id"] in ids], "saved": saved}


def mark_materials_used(owner_id: int, material_ids: list[str]) -> int:
    ids = list(dict.fromkeys(str(item) for item in material_ids if str(item)))
    if not ids or len(ids) > IMAGE_REFERENCE_MAX:
        raise ImageStudioError("素材选择数量无效。", "IMAGE_MATERIAL_SELECTION_INVALID")
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageMaterial).where(
            ImageMaterial.id.in_(ids), ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        )).all()
        if len(rows) != len(ids):
            raise ImageStudioError("部分素材不存在或无权访问。", "IMAGE_MATERIAL_INVALID")
        for row in rows:
            row.last_used_at = now()
    return len(rows)


def delete_materials(owner_id: int, material_ids: list[str]) -> int:
    ids = list(dict.fromkeys(str(item) for item in material_ids if str(item)))
    if not ids or len(ids) > IMAGE_MATERIAL_MAX_ITEMS:
        raise ImageStudioError("素材删除列表无效。", "IMAGE_MATERIAL_SELECTION_INVALID")
    storage_keys: list[str] = []
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageMaterial).where(
            ImageMaterial.id.in_(ids), ImageMaterial.owner_id == int(owner_id), ImageMaterial.deleted_at.is_(None),
        ).with_for_update()).all()
        for row in rows:
            row.deleted_at = now()
            storage_keys.append(row.storage_key)
    for storage_key in storage_keys:
        image_storage.delete(storage_key)
    return len(storage_keys)


def _thumbnail_cache_path(asset_id: str) -> Path:
    digest = hashlib.sha256(asset_id.encode("utf-8")).hexdigest()
    return IMAGE_THUMBNAILS_DIR / f"{digest}.v{IMAGE_THUMBNAIL_VERSION}.webp"


def delete_asset_thumbnail_cache(asset_id: str) -> None:
    try:
        _thumbnail_cache_path(asset_id).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("清理生图缩略图缓存失败：%s (%s)", asset_id, type(exc).__name__)


def _render_image_thumbnail(content: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(content)) as source:
        source.load()
        image = ImageOps.exif_transpose(source)
        image.thumbnail((IMAGE_THUMBNAIL_MAX_SIZE, IMAGE_THUMBNAIL_MAX_SIZE), Image.Resampling.LANCZOS)
        has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
        if has_alpha and image.mode != "RGBA":
            image = image.convert("RGBA")
        elif not has_alpha and image.mode != "RGB":
            image = image.convert("RGB")
        output = io.BytesIO()
        image.save(output, format="WEBP", quality=IMAGE_THUMBNAIL_QUALITY, method=4)
        return output.getvalue()


def get_asset(asset_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.get(ImageAsset, asset_id)
        if not row or row.deleted_at or owner_id is not None and row.owner_id != int(owner_id):
            return None
        return {
            "path": row.storage_key,
            "url": image_storage.url(row.storage_key, row.mime),
            "mime": row.mime,
            "filename": Path(row.storage_key).name,
            "bytes": int(row.bytes or 0),
            "width": row.width,
            "height": row.height,
        }


def get_asset_thumbnail(asset_id: str, owner_id: Optional[int] = None) -> Optional[bytes]:
    item = get_asset(asset_id, owner_id)
    if not item:
        return None
    cache_path = _thumbnail_cache_path(asset_id)
    try:
        return cache_path.read_bytes()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("读取生图缩略图缓存失败：%s (%s)", asset_id, type(exc).__name__)
    try:
        content = image_storage.read_bytes(item["path"])
        thumbnail = _render_image_thumbnail(content)
    except Exception as exc:  # noqa: BLE001 - 图片解码和存储后端异常统一转为业务错误
        logger.warning("生图缩略图生成失败：%s (%s)", asset_id, type(exc).__name__)
        raise ImageStudioError("生图结果暂时无法生成缩略图。", "IMAGE_THUMBNAIL_FAILED") from exc
    temporary_path = cache_path.with_name(f"{cache_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path.write_bytes(thumbnail)
        os.replace(temporary_path, cache_path)
    except OSError as exc:
        logger.warning("写入生图缩略图缓存失败：%s (%s)", asset_id, type(exc).__name__)
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            logger.warning("清理生图缩略图临时文件失败：%s (%s)", asset_id, type(cleanup_exc).__name__)
    return thumbnail


def read_asset_bytes(item: dict) -> bytes:
    try:
        return image_storage.read_bytes(item["path"])
    except Exception as exc:  # noqa: BLE001 - 存储后端异常转为统一业务错误
        logger.warning("读取生图结果失败：%s (%s)", item.get("filename", ""), type(exc).__name__)
        raise ImageStudioError("生图结果内容暂时无法读取。", "IMAGE_ASSET_UNAVAILABLE") from exc


def list_assets(limit: int = 100, offset: int = 0, query: str = "") -> dict:
    with SessionLocal() as session:
        statement = select(ImageAsset).join(ImageJob, ImageJob.id == ImageAsset.job_id).outerjoin(User, User.id == ImageAsset.owner_id).where(
            ImageAsset.deleted_at.is_(None), ImageJob.deleted_at.is_(None),
        )
        if query.strip():
            like = f"%{query.strip()}%"
            statement = statement.where(or_(
                ImageAsset.id.like(like),
                ImageAsset.job_id.like(like),
                ImageJob.prompt.like(like),
                ImageJob.model.like(like),
                User.username.like(like),
            ))
        total = int(session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        total_bytes_query = select(func.coalesce(func.sum(ImageAsset.bytes), 0)).join(
            ImageJob, ImageJob.id == ImageAsset.job_id,
        ).outerjoin(User, User.id == ImageAsset.owner_id).where(ImageAsset.deleted_at.is_(None), ImageJob.deleted_at.is_(None))
        if query.strip():
            like = f"%{query.strip()}%"
            total_bytes_query = total_bytes_query.where(or_(
                ImageAsset.id.like(like), ImageAsset.job_id.like(like), ImageJob.prompt.like(like),
                ImageJob.model.like(like), User.username.like(like),
            ))
        total_bytes = int(session.scalar(total_bytes_query) or 0)
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))
        rows = session.scalars(
            statement.order_by(ImageAsset.created_at.desc(), ImageAsset.id.desc())
            .offset(bounded_offset).limit(bounded_limit)
        ).all()
        items = []
        for row in rows:
            exists = image_storage.exists(row.storage_key)
            items.append({
                "id": row.id,
                "url": f"/api/admin/image/assets/{row.id}/file",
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
        return {
            "items": items,
            "total": total,
            "total_bytes": total_bytes,
            "limit": bounded_limit,
            "offset": bounded_offset,
            "storage_mode": IMAGE_STORAGE_MODE,
        }


def delete_admin_assets(asset_ids: list[str]) -> dict:
    ids = list(dict.fromkeys(_safe_text(item, 64) for item in asset_ids if _safe_text(item, 64)))
    if not ids or len(ids) > 200:
        raise ImageStudioError("请选择 1 到 200 个结果对象。", "IMAGE_ASSET_DELETE_INVALID")
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageAsset).where(
            ImageAsset.id.in_(ids), ImageAsset.deleted_at.is_(None),
        ).with_for_update()).all()
        staged = [(row.id, row.storage_key, row.mime) for row in rows]
        for row in rows:
            row.deleted_at = now()
    errors = []
    backup_configured = image_storage.admin_configuration()["backup"]["configured"]
    for asset_id, storage_key, mime in staged:
        try:
            image_storage.delete(storage_key)
        except Exception as exc:  # noqa: BLE001 - 继续逐项清理并向后台返回失败资产
            errors.append({"id": asset_id, "storage": "primary", "error": type(exc).__name__})
            logger.warning("删除主生图对象失败：%s (%s)", asset_id, type(exc).__name__)
        delete_asset_thumbnail_cache(asset_id)
        if backup_configured:
            try:
                image_storage.delete_backup_object(asset_id, mime)
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": asset_id, "storage": "backup", "error": type(exc).__name__})
                logger.warning("删除备份生图对象失败：%s (%s)", asset_id, type(exc).__name__)
    return {"deleted": len(staged), "requested": len(ids), "missing": len(ids) - len(staged), "errors": errors}


def cleanup_expired_image_assets(
    retention_days: int,
    batch_size: int = IMAGE_RETENTION_BATCH_SIZE,
    max_batches: int = IMAGE_RETENTION_MAX_BATCHES,
) -> dict:
    if isinstance(retention_days, bool):
        raise ImageStudioError("图片保留周期必须是整数。", "IMAGE_SETTINGS_RETENTION_INVALID")
    try:
        parsed_retention_days = int(retention_days)
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("图片保留周期必须是整数。", "IMAGE_SETTINGS_RETENTION_INVALID") from exc
    if not 1 <= parsed_retention_days <= IMAGE_RETENTION_MAX_DAYS:
        raise ImageStudioError(
            f"图片保留周期必须在 1–{IMAGE_RETENTION_MAX_DAYS} 天之间。",
            "IMAGE_SETTINGS_RETENTION_INVALID",
        )
    retention_days = parsed_retention_days
    batch_size = max(1, int(batch_size))
    max_batches = max(1, int(max_batches))
    cutoff = now() - timedelta(days=retention_days)
    backup_configured = image_storage.admin_configuration()["backup"]["configured"]
    failed_ids: set[str] = set()
    errors: list[dict] = []
    deleted_assets = 0
    deleted_backups = 0
    freed_bytes = 0
    truncated = False

    for _batch_index in range(max_batches):
        with SessionLocal() as session:
            statement = (
                select(ImageAsset)
                .join(ImageJob, ImageJob.id == ImageAsset.job_id)
                .where(
                    ImageAsset.deleted_at.is_(None),
                    ImageAsset.created_at <= cutoff,
                    ImageJob.status.notin_(("queued", "running", "needs_review")),
                )
                .order_by(ImageAsset.created_at.asc(), ImageAsset.id.asc())
            )
            if failed_ids:
                statement = statement.where(ImageAsset.id.notin_(failed_ids))
            candidates = [
                (row.id, row.storage_key, row.mime, int(row.bytes or 0))
                for row in session.scalars(statement.limit(batch_size)).all()
            ]
        if not candidates:
            break

        ready: list[tuple[str, int]] = []
        for asset_id, storage_key, mime, size_bytes in candidates:
            try:
                image_storage.delete(storage_key)
            except Exception as exc:  # noqa: BLE001 - 单个对象清理失败时保留记录，下次继续重试
                failed_ids.add(asset_id)
                errors.append({"id": asset_id, "storage": "primary", "error": type(exc).__name__})
                logger.warning("自动清理生图对象失败：%s (%s)", asset_id, type(exc).__name__)
                continue
            delete_asset_thumbnail_cache(asset_id)
            if backup_configured:
                try:
                    image_storage.delete_backup_object(asset_id, mime)
                    deleted_backups += 1
                except Exception as exc:  # noqa: BLE001 - 主对象已清理，备份清理错误单独记录
                    errors.append({"id": asset_id, "storage": "backup", "error": type(exc).__name__})
                    logger.warning("自动清理生图备份失败：%s (%s)", asset_id, type(exc).__name__)
            ready.append((asset_id, size_bytes))

        if ready:
            ready_ids = [asset_id for asset_id, _size in ready]
            size_by_id = dict(ready)
            deleted_at = now()
            with SessionLocal.begin() as session:
                rows = session.scalars(select(ImageAsset).where(
                    ImageAsset.id.in_(ready_ids),
                    ImageAsset.deleted_at.is_(None),
                ).with_for_update()).all()
                for row in rows:
                    row.deleted_at = deleted_at
                updated_ids = [row.id for row in rows]
            deleted_assets += len(updated_ids)
            freed_bytes += sum(size_by_id[asset_id] for asset_id in updated_ids)

        if len(candidates) < batch_size:
            break
    else:
        truncated = True

    result = {
        "deleted_assets": deleted_assets,
        "deleted_backups": deleted_backups,
        "freed_bytes": freed_bytes,
        "failed": len(errors),
        "errors": errors[:50],
        "retention_days": retention_days,
        "cutoff": cutoff.isoformat(),
        "truncated": truncated,
    }
    if deleted_assets or errors:
        logger.info(
            "Image retention cleanup finished: deleted=%s backups=%s freed_bytes=%s failed=%s truncated=%s",
            deleted_assets, deleted_backups, freed_bytes, len(errors), truncated,
        )
    return result


def image_storage_overview() -> dict:
    return image_storage.admin_configuration()


def scan_image_backup(limit: int = 5000) -> dict:
    maximum = max(1, min(int(limit), 5000))
    configuration = image_storage.admin_configuration()
    with SessionLocal() as session:
        total = int(session.scalar(select(func.count()).select_from(ImageAsset).where(ImageAsset.deleted_at.is_(None))) or 0)
        rows = session.scalars(select(ImageAsset).where(ImageAsset.deleted_at.is_(None)).order_by(ImageAsset.created_at.desc(), ImageAsset.id.desc()).limit(maximum)).all()
        items = [{
            "id": row.id,
            "job_id": row.job_id,
            "owner_id": row.owner_id,
            "storage_key": row.storage_key,
            "mime": row.mime,
            "bytes": int(row.bytes or 0),
            "width": row.width,
            "height": row.height,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        } for row in rows]

    primary_objects = image_storage.list_primary_objects(maximum)
    primary_keys = {item["key"] for item in primary_objects}
    backup_configured = bool(configuration["backup"]["configured"])
    backup_objects = image_storage.list_backup_objects(maximum) if backup_configured else []
    backup_keys = {item["key"] for item in backup_objects}
    active_primary_keys = {item["storage_key"] for item in items}
    active_backup_keys = {image_storage.backup_key(item["id"], item["mime"]) for item in items} if backup_configured else set()
    scanned = []
    for item in items:
        backup_key = image_storage.backup_key(item["id"], item["mime"]) if backup_configured else ""
        scanned.append({
            **item,
            "primary_exists": item["storage_key"] in primary_keys,
            "backup_exists": backup_key in backup_keys if backup_configured else False,
            "backup_key": backup_key or None,
        })
    truncated = total > len(items)
    primary_objects_truncated = len(primary_objects) >= maximum
    backup_objects_truncated = backup_configured and len(backup_objects) >= maximum
    return {
        "items": scanned,
        "total_assets": total,
        "scanned_assets": len(items),
        "truncated": total > len(items),
        "primary_objects_truncated": primary_objects_truncated,
        "backup_objects_truncated": bool(backup_objects_truncated),
        "orphan_scan_complete": not truncated and not primary_objects_truncated and not backup_objects_truncated,
        "primary_missing": sum(not item["primary_exists"] for item in scanned),
        "backup_missing": sum(not item["backup_exists"] for item in scanned) if backup_configured else None,
        "primary_orphans": [] if truncated else [item for item in primary_objects if item["key"] not in active_primary_keys],
        "backup_orphans": [] if truncated else [item for item in backup_objects if item["key"] not in active_backup_keys],
        "backup_configured": backup_configured,
        "limit": maximum,
        "storage_mode": IMAGE_STORAGE_MODE,
    }


def backup_image_asset(asset_id: str) -> dict:
    item = get_asset(asset_id)
    if not item:
        raise ImageStudioError("生图结果不存在。", "IMAGE_ASSET_NOT_FOUND")
    try:
        content = image_storage.read_bytes(item["path"])
    except OSError as exc:
        raise ImageStudioError("主存储对象无法读取。", "IMAGE_PRIMARY_OBJECT_MISSING") from exc
    mime = _sniff_image_mime(content)
    if mime != item["mime"] or len(content) != int(item.get("bytes") or 0):
        raise ImageStudioError("主存储对象未通过大小或图片格式校验。", "IMAGE_PRIMARY_OBJECT_INVALID")
    try:
        key = image_storage.put_backup_bytes(asset_id, content, mime)
    except image_storage.ImageStorageError as exc:
        raise ImageStudioError(str(exc), "IMAGE_BACKUP_WRITE_FAILED") from exc
    return {"id": asset_id, "backup_key": key, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def backup_missing_image_assets(limit: int = 20) -> dict:
    maximum = max(1, min(int(limit), 20))
    if not image_storage.admin_configuration()["backup"]["configured"]:
        return {"configured": False, "checked": 0, "backed_up": 0, "failed": 0, "errors": []}
    with SessionLocal() as session:
        rows = session.scalars(select(ImageAsset).where(ImageAsset.deleted_at.is_(None)).order_by(
            ImageAsset.created_at.desc(), ImageAsset.id.desc(),
        ).limit(maximum)).all()
        candidates = [(row.id, row.mime, row.storage_key) for row in rows]
    try:
        backup_presence = image_storage.backup_presence([(asset_id, mime) for asset_id, mime, _ in candidates])
    except image_storage.ImageStorageError as exc:
        return {"configured": True, "checked": len(candidates), "backed_up": 0, "failed": 1, "errors": [{"error": str(exc)}]}
    missing = [
        (asset_id, storage_key)
        for asset_id, mime, storage_key in candidates
        if not backup_presence.get(asset_id, False)
    ]
    errors = []
    backed_up = 0
    for asset_id, _ in missing[:maximum]:
        try:
            backup_image_asset(asset_id)
            backed_up += 1
        except ImageStudioError as exc:
            errors.append({"id": asset_id, "error": exc.code})
        except image_storage.ImageStorageError as exc:
            errors.append({"id": asset_id, "error": str(exc)[:160]})
    return {
        "configured": True,
        "checked": len(candidates),
        "missing": len(missing),
        "backed_up": backed_up,
        "failed": len(errors),
        "errors": errors[:20],
    }


def restore_image_asset(asset_id: str) -> dict:
    item = get_asset(asset_id)
    if not item:
        raise ImageStudioError("生图结果不存在。", "IMAGE_ASSET_NOT_FOUND")
    try:
        content = image_storage.read_backup_bytes(asset_id, item["mime"])
    except image_storage.ImageStorageError as exc:
        raise ImageStudioError(str(exc), "IMAGE_BACKUP_READ_FAILED") from exc
    mime = _sniff_image_mime(content)
    if mime != item["mime"] or len(content) != int(item.get("bytes") or 0):
        raise ImageStudioError("备份对象未通过大小或图片格式校验。", "IMAGE_BACKUP_OBJECT_INVALID")
    try:
        image_storage.restore_primary_bytes(item["path"], content, mime)
    except image_storage.ImageStorageError as exc:
        raise ImageStudioError(str(exc), "IMAGE_RESTORE_FAILED") from exc
    if not image_storage.exists(item["path"]):
        raise ImageStudioError("恢复后主存储 HEAD 校验失败。", "IMAGE_RESTORE_VERIFY_FAILED")
    return {"id": asset_id, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(), "restored": True}


def image_billing(period: str = "") -> dict:
    selected_period = _safe_text(period, 7)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", selected_period):
        today = now().astimezone(ZoneInfo("Asia/Shanghai"))
        selected_period = f"{today.year:04d}-{today.month:02d}"
    year, month = (int(part) for part in selected_period.split("-"))
    local_zone = ZoneInfo("Asia/Shanghai")
    start_local = datetime(year, month, 1, tzinfo=local_zone)
    end_local = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=local_zone)
    start_utc, end_utc = start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)

    with SessionLocal() as session:
        rows = session.execute(
            select(ImageAsset, ImageJob).join(ImageJob, ImageJob.id == ImageAsset.job_id).where(
                ImageJob.deleted_at.is_(None),
                ImageAsset.created_at >= start_utc, ImageAsset.created_at < end_utc,
            )
        ).all()
        channels = {row.id: row for row in session.scalars(select(ImageChannel)).all()}
        totals: dict[tuple[str, str], dict] = {}
        for asset, job in rows:
            params = _json(asset.actual_params_json or job.params_json, {})
            channel_id = str(job.channel_id or "")
            channel = channels.get(channel_id)
            currency = _safe_text(params.get("channel_cost_currency") or (channel.cost_currency if channel else "USD"), 3).upper() or "USD"
            rate = int(params.get("channel_cost_per_image_cents", channel.cost_per_image_cents if channel else 0) or 0)
            channel_name = _safe_text(params.get("channel_name") or (channel.name if channel else "已删除渠道"), 120)
            key = (channel_id, currency)
            current = totals.setdefault(key, {
                "channel_id": channel_id or None,
                "channel_name": channel_name,
                "currency": currency,
                "image_count": 0,
                "estimated_cost_cents": 0,
                "actual_cost_cents": 0,
            })
            current["image_count"] += 1
            current["estimated_cost_cents"] += max(0, rate)

        entries = session.scalars(select(ImageBillingEntry).where(
            ImageBillingEntry.period == selected_period,
        ).order_by(ImageBillingEntry.created_at.desc(), ImageBillingEntry.id)).all()
        for entry in entries:
            key = (str(entry.channel_id or ""), entry.currency)
            current = totals.setdefault(key, {
                "channel_id": entry.channel_id,
                "channel_name": entry.channel_name or "渠道账单",
                "currency": entry.currency,
                "image_count": 0,
                "estimated_cost_cents": 0,
                "actual_cost_cents": 0,
            })
            current["actual_cost_cents"] += int(entry.amount_cents)
        channel_totals = []
        for item in totals.values():
            item["difference_cents"] = item["actual_cost_cents"] - item["estimated_cost_cents"]
            channel_totals.append(item)
        channel_totals.sort(key=lambda item: (item["channel_name"].casefold(), item["currency"]))
        by_currency: dict[str, dict] = {}
        for item in channel_totals:
            summary = by_currency.setdefault(item["currency"], {
                "currency": item["currency"],
                "estimated_cost_cents": 0,
                "actual_cost_cents": 0,
            })
            summary["estimated_cost_cents"] += item["estimated_cost_cents"]
            summary["actual_cost_cents"] += item["actual_cost_cents"]
        currency_totals = []
        for item in by_currency.values():
            item["difference_cents"] = item["actual_cost_cents"] - item["estimated_cost_cents"]
            currency_totals.append(item)
        return {
            "period": selected_period,
            "totals_by_currency": sorted(currency_totals, key=lambda item: item["currency"]),
            "image_count": sum(item["image_count"] for item in channel_totals),
            "channels": channel_totals,
            "entries": [{
                "id": row.id,
                "period": row.period,
                "channel_id": row.channel_id,
                "channel_name": row.channel_name,
                "currency": row.currency,
                "amount_cents": row.amount_cents,
                "reference": row.reference,
                "created_by": row.created_by,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            } for row in entries],
        }


def add_image_billing_entry(admin_id: int, payload: dict) -> dict:
    period = _safe_text(payload.get("period"), 7)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        raise ImageStudioError("账单月份格式无效。", "IMAGE_BILLING_INVALID")
    channel_id = _safe_text(payload.get("channel_id"), 64)
    currency = _safe_text(payload.get("currency"), 3).upper()
    reference = _safe_text(payload.get("reference"), 240)
    try:
        amount_cents = int(payload.get("amount_cents"))
    except (TypeError, ValueError) as exc:
        raise ImageStudioError("账单金额无效。", "IMAGE_BILLING_INVALID") from exc
    if not re.fullmatch(r"[A-Z]{3}", currency) or not 1 <= amount_cents <= 100_000_000_000 or not reference:
        raise ImageStudioError("账单币种、金额或参考说明无效。", "IMAGE_BILLING_INVALID")
    with SessionLocal.begin() as session:
        channel = session.get(ImageChannel, channel_id)
        if not channel:
            raise ImageStudioError("生图渠道不存在。", "IMAGE_CHANNEL_NOT_FOUND")
        row = ImageBillingEntry(
            id=uuid.uuid4().hex,
            period=period,
            channel_id=channel.id,
            channel_name=channel.name,
            currency=currency,
            amount_cents=amount_cents,
            reference=reference,
            created_by=int(admin_id),
            created_at=now(),
        )
        session.add(row)
        session.flush()
        return {
            "id": row.id,
            "period": row.period,
            "channel_id": row.channel_id,
            "channel_name": row.channel_name,
            "currency": row.currency,
            "amount_cents": row.amount_cents,
            "reference": row.reference,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(),
        }


def delete_image_billing_entry(entry_id: str) -> bool:
    with SessionLocal.begin() as session:
        row = session.get(ImageBillingEntry, entry_id)
        if row is None:
            return False
        session.delete(row)
        return True


def resume_queued_jobs() -> None:
    """服务重启后继续执行未完成任务。"""
    job_ids: list[str] = []
    preview_cleanup_ids: list[str] = []
    poll_jobs: dict[str, float] = {}
    current_time = now()
    with SessionLocal.begin() as session:
        rows = session.query(ImageJob).filter(ImageJob.deleted_at.is_(None), ImageJob.status.in_(("queued", "running"))).all()
        for row in rows:
            if row.status == "running":
                started_at = _as_utc(row.started_at or row.created_at)
                if started_at and (current_time - started_at).total_seconds() > IMAGE_TIMEOUT_SECONDS:
                    saved_count = int(session.scalar(select(func.count()).select_from(ImageAsset).where(
                        ImageAsset.job_id == row.id,
                        ImageAsset.deleted_at.is_(None),
                    )) or 0)
                    if saved_count:
                        row.status, row.progress = "succeeded", 100
                        row.error_code, row.error_message = "IMAGE_TIMEOUT_PARTIAL", "上游生图任务超时，已保留已完成图片。"
                    else:
                        row.status, row.progress = "timed_out", 100
                        row.error_code, row.error_message = "IMAGE_TIMEOUT", "生图任务执行超时。"
                    row.finished_at, row.updated_at = current_time, current_time
                    row.worker_id, row.lease_until, row.next_run_at = None, None, None
                    preview_cleanup_ids.append(row.id)
                    _settle_image_points(session, row, saved_count, "生图任务超时，未生成图片的积分已退回。")
                    pending_outputs = session.scalars(select(ImageJobOutput).where(
                        ImageJobOutput.job_id == row.id, ImageJobOutput.status == "pending",
                    ).with_for_update()).all()
                    for output in pending_outputs:
                        output.status, output.error_message, output.updated_at = "failed", row.error_message, current_time
                    attempts = session.scalars(select(ImageJobAttempt).where(
                        ImageJobAttempt.job_id == row.id, ImageJobAttempt.status == "running",
                    ).with_for_update()).all()
                    for attempt in attempts:
                        attempt.status = "succeeded" if saved_count else "timed_out"
                        attempt.error_code, attempt.error_message = row.error_code, row.error_message
                        attempt.last_upstream_status = "timed_out"
                        attempt.next_poll_at = None
                        attempt.finished_at, attempt.updated_at = current_time, current_time
                    _advance_batch_after_job(session, row)
                    continue

                lease_until = _as_utc(row.lease_until)
                if lease_until and lease_until > current_time:
                    continue
                attempt = session.scalar(select(ImageJobAttempt).where(
                    ImageJobAttempt.job_id == row.id,
                ).order_by(ImageJobAttempt.attempt_no.desc()).limit(1).with_for_update())
                if attempt and attempt.status == "running" and attempt.provider_task_id:
                    due_at = _as_utc(attempt.next_poll_at) or _as_utc(row.next_run_at) or current_time
                    attempt.next_poll_at = due_at
                    attempt.updated_at = current_time
                    row.next_run_at = due_at
                    row.worker_id, row.lease_until, row.updated_at = None, None, current_time
                    poll_jobs[row.id] = max(0.0, (due_at - current_time).total_seconds())
                elif attempt is None:
                    row.status, row.progress = "queued", max(int(row.progress or 0), 10)
                    row.worker_id, row.lease_until, row.next_run_at = None, None, None
                    preview_cleanup_ids.append(row.id)
                    row.updated_at = current_time
                    job_ids.append(row.id)
                else:
                    row.status, row.progress = "needs_review", 95
                    row.error_code = "IMAGE_WORKER_INTERRUPTED"
                    row.error_message = "Worker 在提交阶段中断，无法确认上游是否已创建任务，需要管理员核对。"
                    row.finished_at, row.updated_at = None, current_time
                    row.worker_id, row.lease_until, row.next_run_at = None, None, None
                    attempt.status = "needs_review"
                    attempt.error_code, attempt.error_message = row.error_code, row.error_message
                    attempt.last_upstream_status = "unknown"
                    attempt.next_poll_at = None
                    attempt.finished_at, attempt.updated_at = None, current_time
                    params = _json(row.params_json, {})
                    batch_id = params.get("batch_id")
                    batch = session.scalar(select(ImageJobBatch).where(ImageJobBatch.id == batch_id).with_for_update()) if batch_id else None
                    if batch and batch.status == "active":
                        batch.status, batch.last_error, batch.updated_at = "paused", f"任务 {row.id} 等待人工核对。", current_time
            if row.status == "queued":
                job_ids.append(row.id)
    for job_id in preview_cleanup_ids:
        _cleanup_job_previews(job_id)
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
    try:
        from app.services import image_ecom_quality

        image_ecom_quality.resume_pending_checks()
    except Exception:  # noqa: BLE001 - 自动质检恢复失败不阻断服务启动
        logger.warning("恢复电商成图自动质检失败", exc_info=True)
    for job_id, delay in poll_jobs.items():
        _schedule_poll_wakeup(job_id, delay)
