from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from app.config import (
    COMPANIES_DIR,
    DATA_DIR,
    FEISHU_INVENTORY_SOURCE_NAME,
    FEISHU_MAX_RECORDS,
    FEISHU_TOKEN_FILE,
    FEISHU_USER_TOKEN_EXPIRES_AT,
    FEISHU_WIKI_URL,
)
from app.database import (
    delete_feishu_inventory_snapshot,
    ensure_feishu_primary_table_source,
    get_feishu_inventory_snapshot,
    get_feishu_primary_table_source,
    list_feishu_inventory_company_ids,
    list_feishu_table_sources,
    load_feishu_inventory,
    mark_feishu_table_source_error,
    mark_feishu_table_source_synced,
    save_feishu_inventory_snapshot,
    update_feishu_table_source,
)


API_ROOT = "https://open.feishu.cn/open-apis"
TOKEN_URL = "https://accounts.feishu.cn/oauth/v3/token"
TOKEN_REFRESH_MARGIN_SECONDS = 60
SOURCE_TYPE = "feishu"
PROFILE_KEY = "FEISHU"
BITABLE_DATA_NOT_READY_CODE = 1254607
FEISHU_RETRY_DELAYS = (2, 5, 10, 20)
FEISHU_RECORD_PAGE_SIZE = 500
FEISHU_FIELD_PAGE_SIZE = 100
FEISHU_TIMEZONE = timezone(timedelta(hours=8))
FIELD_TYPE_TEXT = 1
FIELD_TYPE_NUMBER = 2
FIELD_TYPE_SINGLE_SELECT = 3
FIELD_TYPE_MULTI_SELECT = 4
FIELD_TYPE_DATE = 5
FIELD_TYPE_CHECKBOX = 7
FIELD_TYPE_USER = 11
FIELD_TYPE_URL = 15
FIELD_TYPE_ATTACHMENT = 17
FIELD_TYPE_LOOKUP = 19
FIELD_TYPE_FORMULA = 20
FIELD_TYPE_CREATED_TIME = 1001
FIELD_TYPE_MODIFIED_TIME = 1002
FIELD_TYPE_CREATED_USER = 1003
FIELD_TYPE_MODIFIED_USER = 1004
MEDIA_CACHE_DIR = DATA_DIR / "cache" / "feishu-media"
MEDIA_CACHE_TTL_SECONDS = 7 * 24 * 3600
MEDIA_CACHE_MAX_BYTES = 256 * 1024 * 1024
PREFERRED_COLUMN_ORDER = (
    "子SKU编码",
    "成本核算-德国-海外仓履约（自动）",
    "成本核算-英国-海外仓履约（自动）",
    "子SKU产品名",
    "供应商",
    "发货地",
)
_TOKEN_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: dict[int, tuple[str, dict]] = {}
_MEDIA_PRUNE_LOCK = threading.Lock()
_MEDIA_PRUNE_AT = 0.0
_PRICE_RE = re.compile(r"^\s*[￥¥$€]?\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:元|块)?\s*$")
LogFn = Optional[Callable[[str], None]]
ProgressFn = Optional[Callable[[int, int], None]]


class FeishuInventoryError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: Optional[Any] = None,
        http_status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def _log(log: LogFn, message: str) -> None:
    if log:
        log(message)


def _request_json(
    url: str,
    *,
    method: str = "GET",
    body: Optional[dict] = None,
    access_token: Optional[str] = None,
    timeout: int = 60,
) -> dict:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept-Encoding": "gzip",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    encoded_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=encoded_body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw_body = response.read()
            response_headers = getattr(response, "headers", None)
            content_encoding = ""
            if response_headers is not None:
                getter = getattr(response_headers, "get", None)
                if callable(getter):
                    content_encoding = str(
                        getter("Content-Encoding") or getter("content-encoding") or ""
                    )
    except urllib.error.HTTPError as error:
        response_text = error.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError:
            payload = {}
        code = payload.get("code", error.code)
        message = payload.get("msg") or payload.get("error_description") or error.reason
        raise FeishuInventoryError(
            f"飞书接口请求失败，HTTP {error.code}，错误码 {code}: {message}",
            code=payload.get("code"),
            http_status=error.code,
        ) from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        if isinstance(error, (TimeoutError, socket.timeout)) or isinstance(
            getattr(error, "reason", None), (TimeoutError, socket.timeout)
        ):
            raise FeishuInventoryError(
                "请求飞书接口超时，请稍后重试",
                http_status=504,
            ) from error
        raise FeishuInventoryError(f"请求飞书接口失败: {error}") from error

    if "gzip" in content_encoding.lower():
        try:
            raw_body = gzip.decompress(raw_body)
        except OSError as error:
            raise FeishuInventoryError("飞书接口返回的 gzip 数据无法解压") from error
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FeishuInventoryError("飞书接口返回了无法解析的数据") from error

    if payload.get("code", 0) != 0:
        raise FeishuInventoryError(
            f"飞书接口请求失败，错误码 {payload.get('code')}: {payload.get('msg', '未知错误')}",
            code=payload.get("code"),
        )
    return payload


def _request_form_json(url: str, form: dict, timeout: int = 30) -> dict:
    body = urllib.parse.urlencode(form).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        response_text = error.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError:
            payload = {}
        code = payload.get("code", error.code)
        message = payload.get("msg") or payload.get("error_description") or error.reason
        if code == 20064 or "refresh token has been revoked" in str(message).lower():
            message = "refresh_token 已失效，请在后台「飞书设置 → 用户授权」重新点击「跳转飞书授权」"
        raise FeishuInventoryError(
            f"飞书 OAuth 请求失败，HTTP {error.code}，错误码 {code}: {message}",
            code=code,
            http_status=error.code,
        ) from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        if isinstance(error, (TimeoutError, socket.timeout)) or isinstance(
            getattr(error, "reason", None), (TimeoutError, socket.timeout)
        ):
            raise FeishuInventoryError(
                "请求飞书 OAuth 超时，请稍后重试",
                http_status=504,
            ) from error
        raise FeishuInventoryError(f"请求飞书 OAuth 失败: {error}") from error

    if payload.get("error"):
        raise FeishuInventoryError(
            f"飞书 OAuth 请求失败，错误码 {payload.get('error')}: "
            f"{payload.get('error_description') or payload.get('msg') or '未知错误'}"
        )
    if payload.get("code", 0) != 0:
        raise FeishuInventoryError(
            f"飞书 OAuth 请求失败，错误码 {payload.get('code')}: "
            f"{payload.get('msg') or payload.get('error_description') or '未知错误'}"
        )
    return payload


def _token_file_path() -> Path:
    return FEISHU_TOKEN_FILE


def _load_token_file() -> dict:
    path = _token_file_path()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as error:
        raise FeishuInventoryError(f"飞书 token 文件无法读取: {error}") from error
    return value if isinstance(value, dict) else {}


def _save_token_file(token: dict) -> None:
    path = _token_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(token, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _credentials() -> dict:
    from app.services import feishu_settings

    try:
        return feishu_settings.get_effective_credentials()
    except feishu_settings.FeishuSettingsError as exc:
        raise FeishuInventoryError(str(exc)) from exc


def _refresh_user_token(
    refresh_token: str,
    previous: Optional[dict] = None,
    *,
    app_id: str = "",
    app_secret: str = "",
    persist_db: bool = False,
) -> dict:
    if not app_id or not app_secret:
        raise FeishuInventoryError(
            "飞书 user_access_token 已过期，且未配置 App ID / App Secret，无法自动刷新"
        )
    payload = _request_form_json(
        TOKEN_URL,
        {
            "grant_type": "refresh_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "refresh_token": refresh_token,
        },
    )
    if not payload.get("access_token"):
        raise FeishuInventoryError("飞书 OAuth 刷新响应缺少 access_token")
    now = int(time.time())
    token = dict(previous or {})
    token.update(
        access_token=payload["access_token"],
        obtained_at=now,
        expires_at=now + int(payload.get("expires_in", 0)),
        scope=payload.get("scope", token.get("scope", "")),
    )
    if payload.get("refresh_token"):
        token["refresh_token"] = payload["refresh_token"]
        token["refresh_token_obtained_at"] = now
        if payload.get("refresh_token_expires_in") is not None:
            token["refresh_token_expires_at"] = now + int(payload["refresh_token_expires_in"])
    if persist_db:
        from app.services import feishu_settings

        try:
            feishu_settings.update_tokens(
                token["access_token"],
                str(token.get("refresh_token") or ""),
                int(token.get("expires_at", 0) or 0),
            )
        except feishu_settings.FeishuSettingsError as exc:
            raise FeishuInventoryError(str(exc)) from exc
    else:
        _save_token_file(token)
    return token


def get_user_access_token(force_refresh: bool = False) -> str:
    with _TOKEN_LOCK:
        credentials = _credentials()
        token_file = _load_token_file()
        now = int(time.time())
        db_access_token = (
            str(credentials.get("user_access_token") or "")
            if credentials.get("user_access_token_from_db")
            else ""
        )
        file_access_token = str(token_file.get("access_token") or "")
        file_expires_at = int(token_file.get("expires_at", 0) or 0)
        env_access_token = (
            str(credentials.get("user_access_token") or "")
            if not credentials.get("user_access_token_from_db")
            else ""
        )
        env_expires_at = FEISHU_USER_TOKEN_EXPIRES_AT
        db_access_expires_at = int(credentials.get("user_access_token_expires_at", 0) or 0)
        file_refresh_token = str(token_file.get("refresh_token") or "")
        db_refresh_token = (
            str(credentials.get("refresh_token") or "")
            if credentials.get("refresh_token_from_db")
            else ""
        )
        env_refresh_token = (
            str(credentials.get("refresh_token") or "")
            if not credentials.get("refresh_token_from_db")
            else ""
        )

        if db_access_token and not force_refresh and (
            not db_access_expires_at
            or db_access_expires_at > now + TOKEN_REFRESH_MARGIN_SECONDS
        ):
            return db_access_token
        if db_refresh_token:
            refreshed = _refresh_user_token(
                db_refresh_token,
                token_file,
                app_id=str(credentials.get("app_id") or ""),
                app_secret=str(credentials.get("app_secret") or ""),
                persist_db=True,
            )
            return refreshed["access_token"]

        if file_access_token and not force_refresh and (
            not file_expires_at
            or file_expires_at > now + TOKEN_REFRESH_MARGIN_SECONDS
        ):
            return file_access_token
        if env_access_token and not force_refresh and (
            not env_expires_at
            or env_expires_at > now + TOKEN_REFRESH_MARGIN_SECONDS
        ):
            return env_access_token
        refresh_token = file_refresh_token or env_refresh_token
        if refresh_token:
            refreshed = _refresh_user_token(
                refresh_token,
                token_file,
                app_id=str(credentials.get("app_id") or ""),
                app_secret=str(credentials.get("app_secret") or ""),
            )
            return refreshed["access_token"]
        if db_access_token:
            return db_access_token
        if file_access_token and not force_refresh:
            return file_access_token
        if env_access_token and not force_refresh:
            return env_access_token
        raise FeishuInventoryError(
            "未配置飞书用户凭证，请在后台填写 user_access_token / refresh_token，或配置 FEISHU_TOKEN_FILE"
        )


_AUTH_ERROR_CODES = {99991661, 99991663, 99991668, 99991671}


def _is_auth_error(error: FeishuInventoryError) -> bool:
    return error.http_status == 401 or error.code in _AUTH_ERROR_CODES


def _request_with_token(url: str, **kwargs: Any) -> dict:
    access_token = get_user_access_token()
    try:
        return _request_json(url, access_token=access_token, **kwargs)
    except FeishuInventoryError as error:
        if not _is_auth_error(error):
            raise
        refreshed = get_user_access_token(force_refresh=True)
        return _request_json(url, access_token=refreshed, **kwargs)


def _is_retryable_feishu_error(error: FeishuInventoryError) -> bool:
    return (
        error.code == BITABLE_DATA_NOT_READY_CODE
        or "data not ready" in str(error).lower()
    )


def _request_with_retry(url: str, log: LogFn = None, **kwargs: Any) -> dict:
    for attempt in range(len(FEISHU_RETRY_DELAYS) + 1):
        try:
            return _request_with_token(url, **kwargs)
        except FeishuInventoryError as error:
            if not _is_retryable_feishu_error(error):
                raise
            if attempt >= len(FEISHU_RETRY_DELAYS):
                if error.code == BITABLE_DATA_NOT_READY_CODE or "data not ready" in str(error).lower():
                    raise FeishuInventoryError(
                        "飞书表格数据尚未就绪，已自动重试，请稍后再同步一次",
                        code=error.code,
                        http_status=error.http_status,
                    ) from error
                raise
            delay = FEISHU_RETRY_DELAYS[attempt]
            _log(log, f"飞书接口暂时不可用，{delay} 秒后重试（第 {attempt + 1} 次）")
            time.sleep(delay)
    raise AssertionError("unreachable")


def _request_bytes(url: str, *, access_token: str, timeout: int = 60) -> tuple[bytes, str]:
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type") or "application/octet-stream"
            return response.read(), content_type
    except urllib.error.HTTPError as error:
        response_text = error.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError:
            payload = {}
        code = payload.get("code", error.code)
        message = payload.get("msg") or payload.get("error_description") or error.reason
        raise FeishuInventoryError(
            f"下载飞书图片失败，HTTP {error.code}，错误码 {code}: {message}",
            code=payload.get("code"),
            http_status=error.code,
        ) from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise FeishuInventoryError(
            "下载飞书图片超时，请稍后重试",
            http_status=504,
        ) from error


def _media_cache_key(token: str, extra: str) -> str:
    return hashlib.sha256(f"{token}\n{extra}".encode("utf-8")).hexdigest()


def _guess_media_type(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "application/octet-stream"


def _read_media_cache(cache_key: str) -> Optional[tuple[bytes, str]]:
    path = MEDIA_CACHE_DIR / f"{cache_key}.bin"
    try:
        if time.time() - path.stat().st_mtime > MEDIA_CACHE_TTL_SECONDS:
            return None
        content = path.read_bytes()
    except OSError:
        return None
    content_type = ""
    try:
        meta = json.loads((MEDIA_CACHE_DIR / f"{cache_key}.json").read_text(encoding="utf-8"))
        if isinstance(meta, dict):
            content_type = str(meta.get("content_type") or "")
    except (OSError, json.JSONDecodeError, TypeError):
        content_type = ""
    return content, content_type or _guess_media_type(content)


def _prune_media_cache() -> None:
    global _MEDIA_PRUNE_AT
    now = time.time()
    with _MEDIA_PRUNE_LOCK:
        if now - _MEDIA_PRUNE_AT < 60:
            return
        _MEDIA_PRUNE_AT = now
    try:
        entries = []
        total = 0
        for path in MEDIA_CACHE_DIR.glob("*.bin"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, path))
            total += stat.st_size
        if total <= MEDIA_CACHE_MAX_BYTES:
            return
        for _, size, path in sorted(entries):
            try:
                path.unlink(missing_ok=True)
                path.with_suffix(".json").unlink(missing_ok=True)
            except OSError:
                continue
            total -= size
            if total <= MEDIA_CACHE_MAX_BYTES:
                break
    except OSError:
        return


def _write_media_cache(cache_key: str, content: bytes, content_type: str) -> None:
    try:
        MEDIA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = MEDIA_CACHE_DIR / f"{cache_key}.bin"
        temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        temp.write_bytes(content)
        os.replace(temp, path)
        meta_path = MEDIA_CACHE_DIR / f"{cache_key}.json"
        meta_temp = meta_path.with_name(f"{meta_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        meta_temp.write_text(
            json.dumps({"content_type": content_type, "cached_at": int(time.time())}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(meta_temp, meta_path)
    except OSError:
        return
    _prune_media_cache()


def download_media(file_token: str, extra: str = "") -> tuple[bytes, str]:
    token = str(file_token or "").strip()
    if not token:
        raise FeishuInventoryError("飞书图片缺少 token")
    cache_key = _media_cache_key(token, str(extra or ""))
    cached = _read_media_cache(cache_key)
    if cached is not None:
        return cached
    encoded_token = urllib.parse.quote(token, safe="")
    url = f"{API_ROOT}/drive/v1/medias/{encoded_token}/download"
    if extra:
        url += "?" + urllib.parse.urlencode({"extra": str(extra)})

    def fetch(access_token: str) -> tuple[bytes, str]:
        return _request_bytes(url, access_token=access_token, timeout=60)

    access_token = get_user_access_token()
    try:
        content, content_type = fetch(access_token)
    except FeishuInventoryError as error:
        if not _is_auth_error(error):
            raise
        content, content_type = fetch(get_user_access_token(force_refresh=True))
    content_type = content_type or _guess_media_type(content)
    _write_media_cache(cache_key, content, content_type)
    return content, content_type


def parse_wiki_url(value: str) -> tuple[str, str, str]:
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"}:
        raise FeishuInventoryError("FEISHU_WIKI_URL 必须是完整的飞书 Wiki 链接")
    parts = [part for part in parsed.path.split("/") if part]
    try:
        wiki_index = parts.index("wiki")
        node_token = urllib.parse.unquote(parts[wiki_index + 1])
    except (ValueError, IndexError) as error:
        raise FeishuInventoryError("FEISHU_WIKI_URL 缺少 /wiki/<node_token>") from error
    query = urllib.parse.parse_qs(parsed.query)
    table_id = query.get("table", [""])[0]
    view_id = query.get("view", [""])[0]
    if not table_id:
        raise FeishuInventoryError("FEISHU_WIKI_URL 缺少 table 参数")
    return node_token, table_id, view_id


def _flatten_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return ", ".join(part for part in (_flatten_value(item) for item in value) if part)
    if isinstance(value, dict):
        media_url = _media_proxy_url(value)
        if media_url:
            return media_url
        for key in ("link", "url", "text", "name", "value"):
            if value.get(key) not in (None, ""):
                return _flatten_value(value[key])
        if not value:
            return ""
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _media_proxy_url(value: dict) -> str:
    token = value.get("attachmentToken") or value.get("file_token")
    if not token:
        return ""
    if not any(
        key in value
        for key in ("attachmentToken", "tmp_url", "mimeType", "name", "type")
    ):
        return ""
    params = {"token": str(token)}
    extra = value.get("extra")
    if extra not in (None, ""):
        params["extra"] = str(extra)
    return "/api/feishu-media?" + urllib.parse.urlencode(params)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_field_options(options: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if not isinstance(options, list):
        return mapping
    for option in options:
        if not isinstance(option, dict):
            continue
        option_id = str(option.get("id") or "").strip()
        if not option_id:
            continue
        name = option.get("name")
        mapping[option_id] = "" if name is None else str(name)
    return mapping


def _make_field_spec(
    type_code: int,
    ui_type: str = "",
    options: Optional[dict[str, str]] = None,
    date_formatter: Any = "",
    formatter: Any = "",
    currency_code: Any = "",
) -> dict:
    return {
        "type": int(type_code or 0),
        "ui_type": str(ui_type or ""),
        "options": dict(options or {}),
        "date_formatter": str(date_formatter or ""),
        "formatter": str(formatter or ""),
        "currency_code": str(currency_code or ""),
    }


def _lookup_target_table(property_value: dict) -> str:
    filter_info = property_value.get("filter_info")
    if isinstance(filter_info, dict):
        target = filter_info.get("target_table")
        if target:
            return str(target)
    for key in ("target_table", "table_id", "link_table_id"):
        target = property_value.get(key)
        if target:
            return str(target)
    return ""


def _options_from_field_item(item: dict) -> dict[str, str]:
    property_value = item.get("property")
    if not isinstance(property_value, dict):
        return {}
    options = property_value.get("options")
    if not options and isinstance(property_value.get("type"), dict):
        ui_property = property_value["type"].get("ui_property")
        if isinstance(ui_property, dict):
            options = ui_property.get("options")
    return _normalize_field_options(options)


class _FieldSchemaResolver:
    def __init__(self, app_token: str, log: LogFn = None) -> None:
        self.app_token = str(app_token or "")
        self.log = log
        self._fields_by_table: dict[str, dict[str, dict]] = {}
        self._spec_cache: dict[tuple[str, str], dict] = {}
        self._option_cache: dict[tuple[str, ...], dict[str, str]] = {}

    def _fetch_table_fields(self, table_id: str) -> dict[str, dict]:
        target_table = str(table_id or "").strip()
        if not target_table:
            return {}
        if not self.app_token:
            return {}
        items: list[dict] = []
        page_token = ""
        try:
            for _ in range(100):
                params = {"page_size": FEISHU_FIELD_PAGE_SIZE}
                if page_token:
                    params["page_token"] = page_token
                url = (
                    f"{API_ROOT}/bitable/v1/apps/{urllib.parse.quote(self.app_token, safe='')}"
                    f"/tables/{urllib.parse.quote(target_table, safe='')}/fields?"
                    f"{urllib.parse.urlencode(params)}"
                )
                payload = _request_with_retry(url, log=self.log, timeout=30)
                data = payload.get("data") or {}
                items.extend(data.get("items") or [])
                if not data.get("has_more"):
                    break
                next_token = str(data.get("page_token") or "")
                if not next_token:
                    break
                page_token = next_token
        except Exception as exc:  # noqa: BLE001 - 字段定义只用于展示格式化，失败时保留原始值
            if self.log:
                self.log(f"读取飞书字段定义失败，保留原始显示值：{exc}")
            return {}
        return {
            str(item.get("field_id") or ""): item
            for item in items
            if isinstance(item, dict) and item.get("field_id")
        }

    def _fields_for(self, table_id: str) -> dict[str, dict]:
        target_table = str(table_id or "").strip()
        if not target_table:
            return {}
        cached = self._fields_by_table.get(target_table)
        if cached is not None:
            return cached
        fields = self._fetch_table_fields(target_table)
        self._fields_by_table[target_table] = fields
        return fields

    def _referenced_tables(self, property_value: dict) -> list[str]:
        expression = property_value.get("formula_expression") or property_value.get("formula") or ""
        if not isinstance(expression, str):
            return []
        return list(dict.fromkeys(re.findall(r"bitable::\$table\[([^\]]+)\]", expression)))

    def _related_tables_for_item(self, item: dict) -> list[str]:
        field_type = _safe_int(item.get("type"))
        property_value = item.get("property") if isinstance(item.get("property"), dict) else {}
        if field_type == FIELD_TYPE_LOOKUP:
            target_table = _lookup_target_table(property_value)
            return [target_table] if target_table else []
        if field_type != FIELD_TYPE_FORMULA:
            return []
        formula_type = property_value.get("type") if isinstance(property_value.get("type"), dict) else {}
        data_type = _safe_int(formula_type.get("data_type"))
        ui_property = (
            formula_type.get("ui_property")
            if isinstance(formula_type.get("ui_property"), dict)
            else {}
        )
        if data_type not in (FIELD_TYPE_SINGLE_SELECT, FIELD_TYPE_MULTI_SELECT):
            return []
        if ui_property.get("options"):
            return []
        return self._referenced_tables(property_value)

    def _prefetch_related(self, table_id: str) -> None:
        frontier = {str(table_id)} if table_id else set()
        seen: set[str] = set()
        for _ in range(4):
            frontier = {table for table in frontier if table and table not in seen}
            if not frontier:
                return
            seen.update(frontier)
            missing = [table for table in sorted(frontier) if table not in self._fields_by_table]
            if missing:
                workers = min(4, len(missing))
                if workers <= 1:
                    for target_table in missing:
                        self._fields_by_table[target_table] = self._fetch_table_fields(target_table)
                else:
                    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="feishu-fields") as pool:
                        results = list(pool.map(self._fetch_table_fields, missing))
                    for target_table, fields in zip(missing, results):
                        self._fields_by_table[target_table] = fields
            next_frontier: set[str] = set()
            for target_table in frontier:
                for item in self._fields_by_table.get(target_table, {}).values():
                    next_frontier.update(self._related_tables_for_item(item))
            frontier = next_frontier

    def _options_for_tables(self, table_ids: Iterable[str]) -> dict[str, str]:
        key = tuple(sorted({str(table_id) for table_id in table_ids if table_id}))
        if not key:
            return {}
        if key in self._option_cache:
            return self._option_cache[key]
        mapping: dict[str, str] = {}
        for table_id in key:
            for item in self._fields_for(table_id).values():
                for option_id, option_name in _options_from_field_item(item).items():
                    if option_id not in mapping:
                        mapping[option_id] = option_name
        self._option_cache[key] = mapping
        return mapping

    def _resolve_item(
        self,
        table_id: str,
        item: dict,
        visited: frozenset[tuple[str, str]] = frozenset(),
    ) -> dict:
        field_id = str(item.get("field_id") or "")
        cache_key = (str(table_id), field_id)
        cached = self._spec_cache.get(cache_key)
        if cached is not None:
            return cached
        if not field_id or cache_key in visited:
            return {}
        next_visited = visited | {cache_key}
        field_type = _safe_int(item.get("type"))
        property_value = item.get("property") if isinstance(item.get("property"), dict) else {}

        if field_type == FIELD_TYPE_LOOKUP:
            target_table = _lookup_target_table(property_value)
            target_field_id = str(property_value.get("target_field") or "")
            target_item = (
                self._fields_for(target_table).get(target_field_id)
                if target_table and target_field_id
                else None
            )
            if target_item:
                target_spec = self._resolve_item(target_table, target_item, next_visited)
                if target_spec:
                    self._spec_cache[cache_key] = target_spec
                    return target_spec
            fallback = _make_field_spec(field_type, str(item.get("ui_type") or ""))
            self._spec_cache[cache_key] = fallback
            return fallback

        if field_type == FIELD_TYPE_FORMULA:
            formula_type = property_value.get("type") if isinstance(property_value.get("type"), dict) else {}
            data_type = _safe_int(formula_type.get("data_type"))
            ui_property = (
                formula_type.get("ui_property")
                if isinstance(formula_type.get("ui_property"), dict)
                else {}
            )
            options = _normalize_field_options(ui_property.get("options"))
            if data_type in (FIELD_TYPE_SINGLE_SELECT, FIELD_TYPE_MULTI_SELECT) and not options:
                options = self._options_for_tables(self._referenced_tables(property_value))
            spec = _make_field_spec(
                data_type or field_type,
                str(formula_type.get("ui_type") or ""),
                options,
                ui_property.get("date_formatter") or property_value.get("date_formatter"),
                ui_property.get("formatter") or property_value.get("formatter"),
                ui_property.get("currency_code") or property_value.get("currency_code"),
            )
            self._spec_cache[cache_key] = spec
            return spec

        spec = _make_field_spec(
            field_type,
            str(item.get("ui_type") or ""),
            _normalize_field_options(property_value.get("options")),
            property_value.get("date_formatter"),
            property_value.get("formatter"),
            property_value.get("currency_code"),
        )
        self._spec_cache[cache_key] = spec
        return spec

    def table_schema(self, table_id: str) -> dict[str, dict]:
        self._prefetch_related(str(table_id))
        schema: dict[str, dict] = {}
        for item in self._fields_for(str(table_id)).values():
            field_name = str(item.get("field_name") or "")
            if not field_name:
                continue
            spec = self._resolve_item(str(table_id), item)
            if spec:
                schema[field_name] = spec
        return schema


def _load_table_field_schema(app_token: str, table_id: str, log: LogFn = None) -> dict[str, dict]:
    try:
        return _FieldSchemaResolver(app_token, log).table_schema(table_id)
    except Exception as exc:  # noqa: BLE001 - 字段定义读取失败不阻断同步
        _log(log, f"读取飞书字段定义失败，保留原始显示值：{exc}")
        return {}


def _format_text_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        if not value:
            return ""
        if all(
            isinstance(item, dict) and ("text" in item or "type" in item or "link" in item)
            for item in value
        ):
            parts: list[str] = []
            for item in value:
                if item.get("text") is not None:
                    parts.append(str(item.get("text") or ""))
                elif item.get("link") is not None:
                    parts.append(str(item.get("link") or ""))
                elif item.get("name") is not None:
                    parts.append(str(item.get("name") or ""))
            return "".join(parts).strip()
        if all(isinstance(item, str) for item in value):
            return ", ".join(item.strip() for item in value if item.strip())
        parts = [_format_text_value(item) for item in value]
        return "\n".join(part for part in parts if part).strip()
    if isinstance(value, dict):
        if value.get("text") is not None:
            return str(value.get("text") or "").strip()
        for key in ("link", "url", "name", "value"):
            if value.get(key) not in (None, ""):
                return _format_text_value(value[key])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _format_select_value(value: Any, options: dict[str, str]) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = _format_select_value(item, options)
            if text and text not in parts:
                parts.append(text)
        return "、".join(parts)
    if isinstance(value, dict):
        if value.get("text") is not None:
            value = value.get("text")
        elif value.get("name") is not None:
            value = value.get("name")
        elif value.get("value") is not None:
            value = value.get("value")
        else:
            return _flatten_value(value)
    if isinstance(value, str):
        text = options.get(value, value).strip()
        return text
    return _flatten_value(value)


def _format_user_value(value: Any) -> str:
    names: list[str] = []

    def collect(current: Any) -> None:
        if current is None:
            return
        if isinstance(current, dict):
            if isinstance(current.get("users"), list):
                collect(current["users"])
                return
            name = current.get("name") or current.get("en_name") or current.get("enName")
            if name:
                text = str(name).strip()
                if text and text not in names:
                    names.append(text)
                return
            for key in ("value", "text"):
                if current.get(key) not in (None, ""):
                    collect(current[key])
                    return
            return
        if isinstance(current, list):
            for item in current:
                collect(item)
            return
        text = str(current).strip()
        if text and text not in names:
            names.append(text)

    collect(value)
    return "、".join(names)


def _format_datetime_pattern(moment: datetime, formatter: str) -> str:
    pattern = (formatter or "yyyy/MM/dd").strip() or "yyyy/MM/dd"
    tokens = {
        "yyyy": f"{moment.year:04d}",
        "yy": f"{moment.year % 100:02d}",
        "MM": f"{moment.month:02d}",
        "M": str(moment.month),
        "dd": f"{moment.day:02d}",
        "d": str(moment.day),
        "HH": f"{moment.hour:02d}",
        "H": str(moment.hour),
        "mm": f"{moment.minute:02d}",
        "m": str(moment.minute),
        "ss": f"{moment.second:02d}",
        "s": str(moment.second),
    }
    return re.sub(
        r"yyyy|yy|MM|M|dd|d|HH|H|mm|m|ss|s",
        lambda match: tokens[match.group(0)],
        pattern,
    )


def _format_date_value(value: Any, formatter: str) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = _format_date_value(item, formatter)
            if text and text not in parts:
                parts.append(text)
        return "、".join(parts)
    if isinstance(value, dict):
        for key in ("value", "timestamp", "time"):
            if value.get(key) not in (None, ""):
                return _format_date_value(value.get(key), formatter)
        return _flatten_value(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
            return text
        numeric = float(text)
    elif isinstance(value, (int, float)):
        numeric = float(value)
    else:
        return _flatten_value(value)
    if not math.isfinite(numeric) or numeric <= 0:
        return ""
    seconds = numeric / 1000 if abs(numeric) > 1e11 else numeric
    try:
        moment = datetime.fromtimestamp(seconds, tz=FEISHU_TIMEZONE)
    except (OverflowError, OSError, ValueError):
        return str(value)
    return _format_datetime_pattern(moment, formatter)


def _format_number_value(value: Any, formatter: str) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", text):
            return text
        try:
            numeric = float(text.replace(",", ""))
        except ValueError:
            return text
    elif isinstance(value, (int, float)):
        numeric = float(value)
    else:
        return _flatten_value(value)
    if not math.isfinite(numeric):
        return str(value)
    pattern = str(formatter or "").strip()
    decimals: Optional[int] = None
    if "%" in pattern:
        return format(numeric, ".15g")
    match = re.search(r"\.(0+|#+)$", pattern)
    if match:
        decimals = len(match.group(1))
    elif pattern and re.fullmatch(r"[#0,]+", pattern):
        decimals = 0
    if decimals is None:
        if numeric.is_integer():
            return str(int(numeric))
        return format(numeric, ".15g")
    quantum = Decimal(1).scaleb(-decimals)
    rounded = Decimal(str(numeric)).quantize(quantum, rounding=ROUND_HALF_UP)
    return f"{rounded:,.{decimals}f}" if "," in pattern else f"{rounded:.{decimals}f}"


def _format_checkbox_value(value: Any) -> str:
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = _format_checkbox_value(item)
            if text and text not in parts:
                parts.append(text)
        return "、".join(parts)
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return "是" if value else "否"
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in ("true", "1", "是"):
            return "是"
        if normalized in ("false", "0", "否"):
            return "否"
        return value
    return _flatten_value(value)


def _format_field_value(value: Any, spec: dict) -> str:
    field_type = _safe_int(spec.get("type"))
    if field_type == FIELD_TYPE_TEXT:
        return _format_text_value(value)
    if field_type in (FIELD_TYPE_SINGLE_SELECT, FIELD_TYPE_MULTI_SELECT):
        return _format_select_value(value, spec.get("options") or {})
    if field_type in (FIELD_TYPE_DATE, FIELD_TYPE_CREATED_TIME, FIELD_TYPE_MODIFIED_TIME):
        return _format_date_value(value, str(spec.get("date_formatter") or ""))
    if field_type == FIELD_TYPE_CHECKBOX:
        return _format_checkbox_value(value)
    if field_type in (FIELD_TYPE_USER, FIELD_TYPE_CREATED_USER, FIELD_TYPE_MODIFIED_USER):
        return _format_user_value(value)
    if field_type == FIELD_TYPE_NUMBER or (
        field_type == FIELD_TYPE_FORMULA
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    ):
        return _format_number_value(value, str(spec.get("formatter") or ""))
    return _flatten_value(value)


def format_record_fields(record: dict, schema: dict[str, dict]) -> dict:
    fields = record.get("fields")
    if not isinstance(fields, dict):
        return record
    formatted: dict[str, str] = {}
    for name, value in fields.items():
        field_name = str(name)
        spec = schema.get(field_name)
        formatted[field_name] = (
            _format_field_value(value, spec) if spec else _flatten_value(value)
        )
    return {**record, "fields": formatted}


def _field_value(fields: dict, *names: str) -> Any:
    for name in names:
        if name in fields and fields[name] not in (None, "", []):
            return fields[name]
    return None


def flatten_record_fields(record: dict) -> dict[str, str]:
    fields = record.get("fields") or {}
    if not isinstance(fields, dict):
        return {}
    return {str(name): _flatten_value(value) for name, value in fields.items()}


def _parse_price(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if float(value) >= 0 else None
    match = _PRICE_RE.fullmatch(str(value).replace("\u00a0", ""))
    if not match:
        return None
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    return number if number >= 0 else None


def _map_record(record: dict, index: int) -> Optional[dict]:
    fields = record.get("fields") or {}
    display_fields = flatten_record_fields(record)
    sku = _field_value(display_fields, "子SKU编码", "SKU编码", "SKU", "sku")
    sku = _flatten_value(sku).strip().upper()
    if not sku:
        return None
    price = _parse_price(_field_value(fields, "不含税采购价", "采购价", "货值", "采购成本"))
    set_type = _flatten_value(_field_value(display_fields, "套装类型", "商品类型")).strip() or "单品"
    selected_fields = {
        "product_name": _flatten_value(_field_value(display_fields, "子SKU产品名", "产品名称", "商品名称")),
        "parent_sku": _flatten_value(_field_value(display_fields, "父SKU编码", "父SKU")),
        "supplier": _flatten_value(_field_value(display_fields, "供应商")),
        "brand": _flatten_value(_field_value(display_fields, "品牌(印刷)", "品牌")),
        "model": _flatten_value(_field_value(display_fields, "型号")),
        "product_status": _flatten_value(_field_value(display_fields, "产品状态")),
        "product_stage": _flatten_value(_field_value(display_fields, "开发阶段")),
        "material": _flatten_value(_field_value(display_fields, "中文材质", "英文材质")),
        "de_price": _flatten_value(_field_value(display_fields, "DE链接价格")),
        "cn_hs_code": _flatten_value(_field_value(display_fields, "HS编码-CN")),
        "record_id": record.get("record_id") or record.get("id") or "",
    }
    return {
        "sku": sku,
        "price": price,
        "set_type": set_type,
        "source_sheet": FEISHU_INVENTORY_SOURCE_NAME,
        "source_row": index + 1,
        "source_column": None,
        "manual_combo": False,
        "fields": display_fields,
        **selected_fields,
    }


def map_records(records: list[dict]) -> tuple[dict[str, dict], int]:
    catalog: dict[str, dict] = {}
    skipped = 0
    for index, record in enumerate(records):
        item = _map_record(record, index)
        if item is None:
            skipped += 1
            continue
        previous = catalog.get(item["sku"])
        if previous is None:
            catalog[item["sku"]] = item
            continue
        merged = dict(previous)
        for key, value in item.items():
            if key == "fields" and isinstance(value, dict):
                merged_fields = dict(merged.get("fields") or {})
                for field_name, field_value in value.items():
                    if field_value not in (None, "") and merged_fields.get(field_name) in (None, ""):
                        merged_fields[field_name] = field_value
                merged["fields"] = merged_fields
            elif key == "price":
                if value is not None and (
                    merged.get("price") is None or value < merged["price"]
                ):
                    merged["price"] = value
            elif value not in (None, "") and merged.get(key) in (None, ""):
                merged[key] = value
        catalog[item["sku"]] = merged
    return catalog, skipped


def collect_columns(records: Iterable[dict]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for record in records:
        for name in (record.get("fields") or {}):
            column = str(name)
            if column and column not in seen:
                seen.add(column)
                columns.append(column)
    return columns


def order_columns(columns: Iterable[str]) -> list[str]:
    from app.services import feishu_settings

    unique = [str(column) for column in columns if str(column)]
    unique_set = set(unique)
    try:
        preferred_order = feishu_settings.get_column_order()
    except Exception:
        preferred_order = []
    if not preferred_order:
        preferred_order = list(PREFERRED_COLUMN_ORDER)
    ordered = [column for column in preferred_order if column in unique_set]
    ordered_set = set(ordered)
    return ordered + [column for column in unique if column not in ordered_set]


def available_columns() -> list[str]:
    for company_id in list_feishu_inventory_company_ids():
        snapshot = get_feishu_inventory_snapshot(company_id)
        if snapshot and snapshot.get("columns"):
            return order_columns(snapshot["columns"])
    return order_columns(PREFERRED_COLUMN_ORDER)


def _cache_path(company_id: Optional[int]) -> Path:
    if company_id is None:
        directory = DATA_DIR / "inventories"
    else:
        directory = COMPANIES_DIR / str(int(company_id)) / "inventories"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "SKU基础信息表.feishu.json"


def _read_legacy_cache_payload(company_id: Optional[int]) -> Optional[dict]:
    path = _cache_path(company_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) and isinstance(payload.get("catalog"), dict) else None


def _catalog_cache_id(snapshot: dict) -> int:
    return int(snapshot.get("company_id") or 0)


def _catalog_cache_key(snapshot: dict) -> str:
    return "|".join(
        [
            str(snapshot.get("synced_at") or ""),
            str(snapshot.get("sku_count") or 0),
            str(snapshot.get("record_count") or 0),
        ]
    )


def _remember_catalog(snapshot: Optional[dict], catalog: dict) -> None:
    if not snapshot:
        return
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE[_catalog_cache_id(snapshot)] = (_catalog_cache_key(snapshot), dict(catalog))


def load_snapshot_catalog(company_id: Optional[int]) -> tuple[Optional[dict], dict]:
    snapshot = get_feishu_inventory_snapshot(company_id)
    if snapshot is None:
        return None, {}
    cache_id = _catalog_cache_id(snapshot)
    cache_key = _catalog_cache_key(snapshot)
    with _CATALOG_CACHE_LOCK:
        cached = _CATALOG_CACHE.get(cache_id)
        if cached and cached[0] == cache_key:
            return snapshot, dict(cached[1])
    loaded_snapshot, catalog = load_feishu_inventory(company_id)
    if loaded_snapshot is None:
        return None, {}
    _remember_catalog(loaded_snapshot, catalog)
    return loaded_snapshot, dict(catalog)


def _import_legacy_cache(company_id: Optional[int]) -> Optional[dict]:
    payload = _read_legacy_cache_payload(company_id)
    if not payload:
        return None
    catalog = payload.get("catalog")
    if not isinstance(catalog, dict) or not catalog:
        return None
    columns = order_columns(
        payload.get("columns")
        or collect_columns(
            {"fields": item.get("fields") or {}}
            for item in catalog.values()
            if isinstance(item, dict)
        )
    )
    snapshot = save_feishu_inventory_snapshot(
        company_id,
        catalog,
        columns,
        source_name=FEISHU_INVENTORY_SOURCE_NAME,
        node_title=str(payload.get("node_title") or ""),
        record_count=int(payload.get("record_count") or len(catalog)),
    )
    _remember_catalog(snapshot, catalog)
    return catalog


def fetch_raw_records(
    wiki_url: str,
    log: LogFn = None,
    *,
    use_view: bool = True,
    page_size: int = FEISHU_RECORD_PAGE_SIZE,
    page_timeout: int = 60,
    progress: ProgressFn = None,
    format_fields: bool = False,
) -> tuple[list[dict], str]:
    if not (wiki_url or "").strip():
        raise FeishuInventoryError("未配置飞书表格链接")
    node_token, table_id, view_id = parse_wiki_url(wiki_url)
    node_query = urllib.parse.urlencode({"token": node_token})
    node_payload = _request_with_retry(
        f"{API_ROOT}/wiki/v2/spaces/get_node?{node_query}",
        log=log,
    )
    node = node_payload.get("data", {}).get("node") or {}
    if node.get("obj_type") != "bitable" or not node.get("obj_token"):
        raise FeishuInventoryError(
            f"Wiki 节点不是多维表格，节点类型为 {node.get('obj_type') or '未知'}"
        )
    raw_app_token = str(node["obj_token"])
    app_token = urllib.parse.quote(raw_app_token, safe="")
    encoded_table_id = urllib.parse.quote(table_id, safe="")
    params = {"page_size": max(1, min(int(page_size), FEISHU_RECORD_PAGE_SIZE))}
    if view_id and use_view:
        params["view_id"] = view_id
    records: list[dict] = []
    page_count = 0
    while True:
        payload = _request_with_retry(
            f"{API_ROOT}/bitable/v1/apps/{app_token}/tables/{encoded_table_id}/records?"
            f"{urllib.parse.urlencode(params)}",
            log=log,
            timeout=page_timeout,
        )
        data = payload.get("data") or {}
        records.extend(data.get("items") or [])
        page_count += 1
        if progress:
            progress(page_count, len(records))
        if len(records) > FEISHU_MAX_RECORDS:
            raise FeishuInventoryError(
                f"飞书库存记录超过 FEISHU_MAX_RECORDS={FEISHU_MAX_RECORDS}，请先配置筛选视图"
            )
        if not data.get("has_more"):
            break
        page_token = data.get("page_token")
        if not page_token:
            raise FeishuInventoryError("飞书库存接口返回 has_more，但缺少 page_token")
        params["page_token"] = page_token
    if format_fields and records:
        schema = _load_table_field_schema(raw_app_token, table_id, log)
        if schema:
            records = [format_record_fields(record, schema) for record in records]
    return records, str(node.get("title") or "")


def _resolve_primary_source(company_id: Optional[int]) -> Optional[dict]:
    if company_id is None:
        return None
    source = get_feishu_primary_table_source(company_id)
    if source is None:
        if FEISHU_WIKI_URL:
            source = ensure_feishu_primary_table_source(
                company_id,
                FEISHU_WIKI_URL,
                FEISHU_INVENTORY_SOURCE_NAME,
            )
    elif not source.get("wiki_url") and FEISHU_WIKI_URL:
        source = update_feishu_table_source(source["id"], wiki_url=FEISHU_WIKI_URL) or source
    return source


def _fetch_catalog(
    company_id: Optional[int],
    log: LogFn = None,
    *,
    use_view: Optional[bool] = None,
    progress: ProgressFn = None,
) -> dict:
    source = _resolve_primary_source(company_id)
    wiki_url = (source.get("wiki_url") if source else "") or FEISHU_WIKI_URL
    source_name = (source.get("name") if source else "") or FEISHU_INVENTORY_SOURCE_NAME
    if use_view is None:
        effective_use_view = bool(source.get("use_view")) if source and "use_view" in source else True
    else:
        effective_use_view = bool(use_view)
    records, node_title = fetch_raw_records(
        wiki_url,
        log,
        use_view=effective_use_view,
        progress=progress,
        format_fields=True,
    )

    catalog, skipped = map_records(records)
    snapshot = save_feishu_inventory_snapshot(
        company_id,
        catalog,
        order_columns(collect_columns(records)),
        source_name=source_name,
        node_title=node_title,
        record_count=len(records),
    )
    _remember_catalog(snapshot, catalog)
    if source:
        mark_feishu_table_source_synced(source["id"])
    _log(log, f"飞书库存同步完成并已写入数据库，共读取 {len(records)} 条，提取 {len(catalog)} 个 SKU")
    return catalog


def load_catalog(
    company_id: Optional[int],
    *,
    force: bool = False,
    log: LogFn = None,
    use_view: Optional[bool] = None,
    progress: ProgressFn = None,
) -> dict:
    if not force:
        snapshot, cached = load_snapshot_catalog(company_id)
        if snapshot is not None:
            _log(log, f"使用数据库飞书库存快照，共 {len(cached)} 个 SKU")
            return cached
        imported = _import_legacy_cache(company_id)
        if imported is not None:
            _log(log, f"已将旧飞书库存缓存导入数据库，共 {len(imported)} 个 SKU")
            return imported
    with _CACHE_LOCK:
        if not force:
            snapshot, cached = load_snapshot_catalog(company_id)
            if snapshot is not None:
                _log(log, f"使用数据库飞书库存快照，共 {len(cached)} 个 SKU")
                return cached
        try:
            return _fetch_catalog(
                company_id,
                log,
                use_view=use_view,
                progress=progress,
            )
        except Exception as exc:
            if company_id is not None:
                source = get_feishu_primary_table_source(company_id)
                if source:
                    mark_feishu_table_source_error(source["id"], str(exc))
            raise


def invalidate_cache(company_id: Optional[int]) -> None:
    delete_feishu_inventory_snapshot(company_id)
    with _CATALOG_CACHE_LOCK:
        if company_id is None:
            _CATALOG_CACHE.clear()
        else:
            _CATALOG_CACHE.pop(int(company_id), None)
    _cache_path(company_id).unlink(missing_ok=True)


def invalidate_all_caches() -> int:
    removed = delete_feishu_inventory_snapshot(None)
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE.clear()
    paths = list((DATA_DIR / "inventories").glob("SKU基础信息表.feishu.json"))
    if COMPANIES_DIR.exists():
        paths.extend(COMPANIES_DIR.glob("*/inventories/SKU基础信息表.feishu.json"))
    for path in paths:
        if path.exists():
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def credentials_configured() -> bool:
    try:
        credentials = _credentials()
    except FeishuInventoryError:
        return False
    return bool(
        credentials.get("user_access_token")
        or credentials.get("refresh_token")
        or FEISHU_TOKEN_FILE.exists()
    )


def _has_any_table_source() -> bool:
    try:
        return any(
            bool(source.get("enabled")) and bool(str(source.get("wiki_url") or "").strip())
            for source in list_feishu_table_sources()
        )
    except Exception:
        return False


def is_configured() -> bool:
    return credentials_configured() and (bool(FEISHU_WIKI_URL) or _has_any_table_source())


def configuration_message() -> str:
    if not FEISHU_WIKI_URL and not _has_any_table_source():
        return "未配置飞书数据表链接"
    if not credentials_configured():
        return "未配置飞书用户凭证，请完成 OAuth 授权或在后台填写凭证"
    return ""


def source_available(company_id: Optional[int]) -> bool:
    source = get_feishu_primary_table_source(company_id) if company_id is not None else None
    has_url = bool((source or {}).get("wiki_url") or FEISHU_WIKI_URL)
    return get_feishu_inventory_snapshot(company_id) is not None or (has_url and credentials_configured())


def _column_widths() -> dict[str, int]:
    from app.services import feishu_settings

    try:
        return feishu_settings.get_column_widths()
    except Exception:
        return {}


def _format_synced_at(value: Any) -> Optional[str]:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def status(company_id: Optional[int]) -> dict:
    source = get_feishu_primary_table_source(company_id) if company_id is not None else None
    source_name = (source.get("name") if source else "") or FEISHU_INVENTORY_SOURCE_NAME
    primary_url = (source.get("wiki_url") if source else "") or FEISHU_WIKI_URL
    configured = bool(primary_url) and credentials_configured()
    column_widths = _column_widths()
    snapshot = get_feishu_inventory_snapshot(company_id)
    if snapshot is None:
        _import_legacy_cache(company_id)
        snapshot = get_feishu_inventory_snapshot(company_id)
    if snapshot is None:
        return {
            "source_type": SOURCE_TYPE,
            "source_name": source_name,
            "read_only": True,
            "configured": configured,
            "exists": False,
            "cache_exists": False,
            "cache_valid": False,
            "sku_count": 0,
            "size": None,
            "modified_at": None,
            "columns": [],
            "column_widths": column_widths,
            "message": (
                "飞书库存尚未同步"
                if configured
                else (
                    "未配置飞书表格链接"
                    if not primary_url
                    else configuration_message() or "未配置飞书用户凭证，请完成 OAuth 授权或在后台填写凭证"
                )
            ),
        }
    columns = order_columns(snapshot.get("columns") or [])
    if not columns:
        _snapshot, catalog = load_snapshot_catalog(company_id)
        columns = order_columns(
            collect_columns(
                {"fields": item.get("fields") or {}}
                for item in catalog.values()
                if isinstance(item, dict)
            )
        )
    return {
        "source_type": SOURCE_TYPE,
        "source_name": (source.get("name") if source else "") or snapshot.get("source_name") or FEISHU_INVENTORY_SOURCE_NAME,
        "read_only": True,
        "configured": configured,
        "exists": True,
        "cache_exists": True,
        "cache_valid": True,
        "sku_count": int(snapshot.get("sku_count") or 0),
        "size": None,
        "modified_at": _format_synced_at(snapshot.get("synced_at")),
        "columns": columns,
        "column_widths": column_widths,
        "message": "飞书库存已配置" if configured else "飞书凭证未配置，当前显示数据库快照",
    }
