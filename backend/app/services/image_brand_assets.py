"""电商生图品牌资产库。"""
from __future__ import annotations

import io
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageFont
from sqlalchemy import select

from app.database import ImageBrandAsset, SessionLocal
from app.services import image_storage, image_studio


ASSET_KINDS = {"logo", "font", "icon"}
IMAGE_MAX_BYTES = 5 * 1024 * 1024
FONT_MAX_BYTES = 8 * 1024 * 1024
IMAGE_MAX_PIXELS = 16_000_000
IMAGE_FORMATS = {"PNG": ("image/png", "png"), "JPEG": ("image/jpeg", "jpg"), "WEBP": ("image/webp", "webp")}


def _asset_error(message: str, code: str = "IMAGE_BRAND_ASSET_INVALID") -> image_studio.ImageStudioError:
    return image_studio.ImageStudioError(message, code)


def _clean_name(value: object, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _json(value: str) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _serialize(row: ImageBrandAsset) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "name": row.name,
        "filename": row.filename,
        "mime": row.mime,
        "bytes": row.bytes,
        "metadata": _json(row.metadata_json),
        "url": f"/api/image/brand-assets/{row.id}/file",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _inspect_image(content: bytes, filename: str) -> tuple[str, str, dict]:
    if len(content) > IMAGE_MAX_BYTES:
        raise _asset_error("品牌图片不能超过 5 MB。", "IMAGE_BRAND_ASSET_TOO_LARGE")
    try:
        with Image.open(io.BytesIO(content)) as image:
            image_format = str(image.format or "").upper()
            width, height = image.size
            if image_format not in IMAGE_FORMATS:
                raise _asset_error("仅支持 PNG、JPEG、WEBP 品牌图片。", "IMAGE_BRAND_ASSET_FORMAT")
            if width < 8 or height < 8 or width * height > IMAGE_MAX_PIXELS:
                raise _asset_error("品牌图片尺寸无效或像素过大。", "IMAGE_BRAND_ASSET_DIMENSIONS")
            image.verify()
    except image_studio.ImageStudioError:
        raise
    except Exception as exc:
        raise _asset_error("品牌图片无法解析。", "IMAGE_BRAND_ASSET_CORRUPT") from exc
    mime, extension = IMAGE_FORMATS[image_format]
    return mime, extension, {"width": width, "height": height, "format": image_format, "filename": filename}


def _inspect_font(content: bytes, filename: str) -> tuple[str, str, dict]:
    if len(content) > FONT_MAX_BYTES:
        raise _asset_error("品牌字体不能超过 8 MB。", "IMAGE_BRAND_ASSET_TOO_LARGE")
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in {"ttf", "otf"}:
        raise _asset_error("仅支持 TTF、OTF 字体文件。", "IMAGE_BRAND_ASSET_FORMAT")
    try:
        font = ImageFont.truetype(io.BytesIO(content), 24)
        family, style = font.getname()
    except Exception as exc:
        raise _asset_error("品牌字体无法解析。", "IMAGE_BRAND_ASSET_CORRUPT") from exc
    mime = "font/otf" if extension == "otf" else "font/ttf"
    return mime, extension, {
        "family": _clean_name(family, 100),
        "style": _clean_name(style, 80),
        "filename": filename,
    }


def upload_asset(owner_id: int, kind: str, name: str, filename: str, content: bytes) -> dict:
    normalized_kind = _clean_name(kind, 16).lower()
    if normalized_kind not in ASSET_KINDS:
        raise _asset_error("品牌资产类型无效。")
    if not content:
        raise _asset_error("上传文件为空。")
    raw_filename = Path(filename or "").name[:255]
    if not raw_filename:
        raw_filename = "asset"
    if normalized_kind == "font":
        mime, extension, metadata = _inspect_font(content, raw_filename)
    else:
        mime, extension, metadata = _inspect_image(content, raw_filename)
    display_name = _clean_name(name) or Path(raw_filename).stem[:120] or "未命名资产"
    storage_key = image_storage.object_key(f"brand-assets/{int(owner_id)}", extension)
    stored_key = image_storage.put_upload(storage_key, content, mime)
    asset_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    row = ImageBrandAsset(
        id=asset_id,
        owner_id=int(owner_id),
        kind=normalized_kind,
        name=display_name,
        filename=raw_filename,
        storage_key=stored_key,
        mime=mime,
        bytes=len(content),
        metadata_json=json.dumps(metadata, ensure_ascii=False),
        created_at=now,
    )
    with SessionLocal.begin() as session:
        session.add(row)
        session.flush()
        result = _serialize(row)
    return result


def list_assets(owner_id: int, kind: str = "") -> list[dict]:
    statement = select(ImageBrandAsset).where(
        ImageBrandAsset.owner_id == int(owner_id),
        ImageBrandAsset.deleted_at.is_(None),
    )
    normalized_kind = _clean_name(kind, 16).lower()
    if normalized_kind:
        if normalized_kind not in ASSET_KINDS:
            raise _asset_error("品牌资产类型无效。")
        statement = statement.where(ImageBrandAsset.kind == normalized_kind)
    with SessionLocal() as session:
        rows = session.scalars(statement.order_by(ImageBrandAsset.created_at.desc())).all()
        return [_serialize(row) for row in rows]


def rename_asset(owner_id: int, asset_id: str, name: str) -> dict:
    display_name = _clean_name(name)
    if not display_name:
        raise _asset_error("请填写资产名称。")
    with SessionLocal.begin() as session:
        row = session.get(ImageBrandAsset, asset_id)
        if not row or row.owner_id != int(owner_id) or row.deleted_at is not None:
            raise _asset_error("品牌资产不存在。", "IMAGE_BRAND_ASSET_NOT_FOUND")
        row.name = display_name
        session.flush()
        result = _serialize(row)
    return result


def delete_asset(owner_id: int, asset_id: str) -> None:
    with SessionLocal.begin() as session:
        row = session.get(ImageBrandAsset, asset_id)
        if not row or row.owner_id != int(owner_id) or row.deleted_at is not None:
            raise _asset_error("品牌资产不存在。", "IMAGE_BRAND_ASSET_NOT_FOUND")
        row.deleted_at = datetime.now(timezone.utc)
        storage_key = row.storage_key
    try:
        image_storage.delete(storage_key)
    except Exception:
        # 数据库标记已删除，避免因对象存储暂时不可用而暴露资产。
        pass


def read_asset(owner_id: int, asset_id: str) -> tuple[dict, bytes]:
    with SessionLocal() as session:
        row = session.get(ImageBrandAsset, asset_id)
        if not row or row.owner_id != int(owner_id) or row.deleted_at is not None:
            raise _asset_error("品牌资产不存在。", "IMAGE_BRAND_ASSET_NOT_FOUND")
        data = _serialize(row)
        key = row.storage_key
    try:
        return data, image_storage.read_bytes(key)
    except Exception as exc:
        raise _asset_error("品牌资产文件不可用。", "IMAGE_BRAND_ASSET_MISSING") from exc


def normalize_selection(owner_id: int | None, value: object) -> dict:
    raw = value if isinstance(value, dict) else {}
    selected = {
        "logo_id": _clean_name(raw.get("logo_id"), 64),
        "font_id": _clean_name(raw.get("font_id"), 64),
        "icon_ids": list(dict.fromkeys(
            asset_id
            for item in (raw.get("icon_ids") if isinstance(raw.get("icon_ids"), list) else [])[:8]
            if (asset_id := _clean_name(item, 64))
        )),
    }
    if owner_id is None:
        return {
            **selected,
            "logo_name": "",
            "font_name": "",
            "font_family": "",
            "icon_names": [],
        }
    ids = [item for item in (selected["logo_id"], selected["font_id"], *selected["icon_ids"]) if item]
    if not ids:
        return normalize_selection(None, selected)
    with SessionLocal() as session:
        rows = session.scalars(
            select(ImageBrandAsset).where(
                ImageBrandAsset.owner_id == int(owner_id),
                ImageBrandAsset.id.in_(ids),
                ImageBrandAsset.deleted_at.is_(None),
            )
        ).all()
    by_id = {row.id: row for row in rows}
    logo = by_id.get(selected["logo_id"])
    font = by_id.get(selected["font_id"])
    icons = [by_id[item] for item in selected["icon_ids"] if item in by_id and by_id[item].kind == "icon"]
    if logo and logo.kind != "logo":
        logo = None
    if font and font.kind != "font":
        font = None
    font_metadata = _json(font.metadata_json) if font else {}
    return {
        "logo_id": logo.id if logo else "",
        "logo_name": logo.name if logo else "",
        "font_id": font.id if font else "",
        "font_name": font.name if font else "",
        "font_family": _clean_name(font_metadata.get("family"), 100),
        "icon_ids": [item.id for item in icons],
        "icon_names": [item.name for item in icons],
    }


def load_render_assets(owner_id: int | None, selection: object) -> dict:
    if owner_id is None or not isinstance(selection, dict):
        return {}
    result: dict[str, object] = {}
    for key, field in (("logo_bytes", "logo_id"), ("font_bytes", "font_id")):
        asset_id = _clean_name(selection.get(field), 64)
        if not asset_id:
            continue
        try:
            _, content = read_asset(owner_id, asset_id)
            result[key] = content
        except image_studio.ImageStudioError:
            continue
    return result
