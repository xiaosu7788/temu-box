from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.config import (
    AUTH_SECRET,
    FEISHU_APP_ID,
    FEISHU_APP_SECRET,
    FEISHU_OAUTH_REDIRECT_URI,
    FEISHU_REFRESH_TOKEN,
    FEISHU_TOKEN_FILE,
    FEISHU_USER_ACCESS_TOKEN,
)
from app.database import AppSetting, SYSTEM_COMPANY_ID, db_session
from app.services import credential_cipher


SETTING_KEY = "feishu_inventory_credentials"
COLUMN_ORDER_KEY = "feishu_inventory_column_order"
COLUMN_WIDTHS_KEY = "feishu_inventory_column_widths"
SECRET_FIELDS = ("app_secret", "user_access_token", "refresh_token")
FEISHU_AUTHORIZATION_URL = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
FEISHU_TOKEN_URL = "https://accounts.feishu.cn/oauth/v3/token"
OAUTH_SCOPES = ("bitable:app:readonly", "wiki:wiki:readonly", "offline_access")
OAUTH_STATE_TTL_SECONDS = 600


class FeishuSettingsError(ValueError):
    pass


def _load_stored() -> dict:
    with db_session() as session:
        row = session.scalars(
            select(AppSetting).where(
                AppSetting.company_id == SYSTEM_COMPANY_ID,
                AppSetting.key == SETTING_KEY,
            )
        ).first()
        if not row:
            return {}
        try:
            value = json.loads(row.value)
        except (json.JSONDecodeError, TypeError):
            return {}
        return value if isinstance(value, dict) else {}


def _write_stored(value: dict) -> None:
    with db_session() as session:
        row = session.scalars(
            select(AppSetting).where(
                AppSetting.company_id == SYSTEM_COMPANY_ID,
                AppSetting.key == SETTING_KEY,
            )
        ).first()
        encoded = json.dumps(value, ensure_ascii=False)
        if row:
            row.value = encoded
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key=SETTING_KEY, value=encoded))


def _load_system_value(key: str, default: Any) -> Any:
    with db_session() as session:
        row = session.scalars(
            select(AppSetting).where(
                AppSetting.company_id == SYSTEM_COMPANY_ID,
                AppSetting.key == key,
            )
        ).first()
        if not row:
            return default
        try:
            return json.loads(row.value)
        except (json.JSONDecodeError, TypeError):
            return default


def _write_system_value(key: str, value: Any) -> None:
    with db_session() as session:
        row = session.scalars(
            select(AppSetting).where(
                AppSetting.company_id == SYSTEM_COMPANY_ID,
                AppSetting.key == key,
            )
        ).first()
        encoded = json.dumps(value, ensure_ascii=False)
        if row:
            row.value = encoded
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key=key, value=encoded))


def get_column_order(key: str = COLUMN_ORDER_KEY) -> list[str]:
    value = _load_system_value(key, [])
    if not isinstance(value, list):
        return []
    return [str(column) for column in value if str(column)]


def save_column_order(columns: list[str], *, key: str = COLUMN_ORDER_KEY) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for column in columns:
        name = str(column).strip()
        if not name or name in seen:
            continue
        if len(name) > 255:
            raise FeishuSettingsError("飞书列名长度不能超过 255")
        seen.add(name)
        normalized.append(name)
    if len(normalized) > 1000:
        raise FeishuSettingsError("飞书列数量不能超过 1000")
    _write_system_value(key, normalized)
    return normalized


def get_column_widths(key: str = COLUMN_WIDTHS_KEY) -> dict[str, int]:
    value = _load_system_value(key, {})
    if not isinstance(value, dict):
        return {}
    widths: dict[str, int] = {}
    for column, width in value.items():
        try:
            number = int(width)
        except (TypeError, ValueError):
            continue
        if 40 <= number <= 1000:
            widths[str(column)] = number
    return widths


def save_column_widths(widths: dict[str, int], *, key: str = COLUMN_WIDTHS_KEY) -> dict[str, int]:
    normalized: dict[str, int] = {}
    for column, width in widths.items():
        name = str(column).strip()
        if not name:
            continue
        try:
            number = int(width)
        except (TypeError, ValueError) as exc:
            raise FeishuSettingsError(f"列宽无效：{name}") from exc
        if not 40 <= number <= 1000:
            raise FeishuSettingsError(f"列宽必须在 40-1000 之间：{name}")
        normalized[name] = number
    if len(normalized) > 1000:
        raise FeishuSettingsError("飞书列宽配置不能超过 1000 列")
    _write_system_value(key, normalized)
    return normalized


def _decrypt(value: Any, label: str) -> str:
    if not value:
        return ""
    if not credential_cipher.enabled():
        raise FeishuSettingsError(
            f"后台保存的飞书 {label} 已加密，但当前未配置 CREDENTIAL_KEY，无法解密"
        )
    try:
        return credential_cipher.decrypt(str(value))
    except credential_cipher.CredentialError as exc:
        raise FeishuSettingsError(f"飞书 {label} 解密失败: {exc}") from exc


def get_effective_credentials() -> dict:
    stored = _load_stored()
    return {
        "app_id": str(stored.get("app_id") or FEISHU_APP_ID or "").strip(),
        "app_secret": _decrypt(stored.get("app_secret"), "App Secret")
        if stored.get("app_secret")
        else FEISHU_APP_SECRET,
        "user_access_token": _decrypt(stored.get("user_access_token"), "user_access_token")
        if stored.get("user_access_token")
        else FEISHU_USER_ACCESS_TOKEN,
        "refresh_token": _decrypt(stored.get("refresh_token"), "refresh_token")
        if stored.get("refresh_token")
        else FEISHU_REFRESH_TOKEN,
        "user_access_token_expires_at": int(
            stored.get("user_access_token_expires_at", 0) or 0
        ),
        "app_id_from_db": bool(stored.get("app_id")),
        "app_secret_from_db": bool(stored.get("app_secret")),
        "user_access_token_from_db": bool(stored.get("user_access_token")),
        "refresh_token_from_db": bool(stored.get("refresh_token")),
    }


def get_admin_view() -> dict:
    stored = _load_stored()
    error = ""
    try:
        effective = get_effective_credentials()
    except FeishuSettingsError as exc:
        error = str(exc)
        effective = {
            "app_id": str(stored.get("app_id") or FEISHU_APP_ID or "").strip(),
            "app_secret": "",
            "user_access_token": "",
            "refresh_token": "",
        }

    token_file_keys: set[str] = set()
    try:
        token_file = json.loads(FEISHU_TOKEN_FILE.read_text(encoding="utf-8"))
        if isinstance(token_file, dict):
            token_file_keys = {key for key, value in token_file.items() if value}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        pass

    def source(stored_key: str, env_value: str, file_key: str = "") -> str:
        if stored.get(stored_key):
            return "database"
        if env_value:
            return "environment"
        return "token_file" if file_key and file_key in token_file_keys else "none"

    return {
        "app_id": effective["app_id"],
        "app_id_source": source("app_id", FEISHU_APP_ID),
        "app_secret_configured": bool(stored.get("app_secret") or FEISHU_APP_SECRET),
        "app_secret_source": source("app_secret", FEISHU_APP_SECRET),
        "user_access_token_configured": bool(
            stored.get("user_access_token")
            or FEISHU_USER_ACCESS_TOKEN
            or "access_token" in token_file_keys
        ),
        "user_access_token_source": source(
            "user_access_token", FEISHU_USER_ACCESS_TOKEN, "access_token"
        ),
        "refresh_token_configured": bool(
            stored.get("refresh_token")
            or FEISHU_REFRESH_TOKEN
            or "refresh_token" in token_file_keys
        ),
        "refresh_token_source": source(
            "refresh_token", FEISHU_REFRESH_TOKEN, "refresh_token"
        ),
        "credential_key_available": credential_cipher.enabled(),
        "oauth_redirect_uri": FEISHU_OAUTH_REDIRECT_URI,
        "updated_at": str(stored.get("updated_at") or ""),
        "error": error,
    }


def save_admin(payload: dict) -> dict:
    stored = _load_stored()
    next_value = dict(stored)
    next_value["app_id"] = str(payload.get("app_id") or "").strip()

    for field in SECRET_FIELDS:
        value = str(payload.get(field) or "").strip()
        if not value:
            continue
        if not credential_cipher.enabled():
            raise FeishuSettingsError("未配置 CREDENTIAL_KEY，无法在后台保存飞书密钥")
        next_value[field] = credential_cipher.encrypt(value)
        if field == "user_access_token":
            next_value.pop("user_access_token_expires_at", None)

    next_value["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_stored(next_value)
    return get_admin_view()


def update_tokens(access_token: str, refresh_token: str = "", expires_at: int = 0) -> None:
    stored = _load_stored() or {}
    if not credential_cipher.enabled():
        raise FeishuSettingsError("未配置 CREDENTIAL_KEY，无法保存刷新后的飞书凭证")
    if access_token:
        stored["user_access_token"] = credential_cipher.encrypt(access_token)
    if refresh_token:
        stored["refresh_token"] = credential_cipher.encrypt(refresh_token)
    if expires_at:
        stored["user_access_token_expires_at"] = int(expires_at)
    stored["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_stored(stored)


def _oauth_state_signature(payload: str) -> str:
    return hmac.new(
        AUTH_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_oauth_state() -> str:
    payload = f"{int(time.time())}.{secrets.token_urlsafe(24)}"
    return f"{payload}.{_oauth_state_signature(payload)}"


def verify_oauth_state(state: str) -> None:
    try:
        payload, signature = str(state).rsplit(".", 1)
        issued_at = int(payload.split(".", 1)[0])
    except (ValueError, TypeError) as exc:
        raise FeishuSettingsError("OAuth state 无效，请重新发起授权") from exc
    expected = _oauth_state_signature(payload)
    if not hmac.compare_digest(signature, expected):
        raise FeishuSettingsError("OAuth state 校验失败，请重新发起授权")
    now = int(time.time())
    if issued_at > now + 60 or now - issued_at > OAUTH_STATE_TTL_SECONDS:
        raise FeishuSettingsError("OAuth state 已过期，请重新发起授权")


def _oauth_post_form(url: str, form: dict, timeout: int = 30) -> dict:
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
        raise FeishuSettingsError(
            f"飞书 OAuth 请求失败，HTTP {error.code}，错误码 {code}: {message}"
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise FeishuSettingsError(f"请求飞书 OAuth 失败: {error}") from error
    if payload.get("error"):
        raise FeishuSettingsError(
            f"飞书 OAuth 请求失败，错误码 {payload.get('error')}: "
            f"{payload.get('error_description') or payload.get('msg') or '未知错误'}"
        )
    if payload.get("code", 0) != 0:
        raise FeishuSettingsError(
            f"飞书 OAuth 请求失败，错误码 {payload.get('code')}: "
            f"{payload.get('msg') or '未知错误'}"
        )
    return payload


def oauth_authorization_url() -> str:
    credentials = get_effective_credentials()
    if not credentials["app_id"] or not credentials["app_secret"]:
        raise FeishuSettingsError("请先配置 App ID 和 App Secret，再发起飞书授权")
    query = urllib.parse.urlencode(
        {
            "client_id": credentials["app_id"],
            "response_type": "code",
            "redirect_uri": FEISHU_OAUTH_REDIRECT_URI,
            "scope": " ".join(OAUTH_SCOPES),
            "state": create_oauth_state(),
        }
    )
    return f"{FEISHU_AUTHORIZATION_URL}?{query}"


def complete_oauth(code: str, state: str) -> dict:
    if not code:
        raise FeishuSettingsError("飞书授权回调缺少 code")
    verify_oauth_state(state)
    credentials = get_effective_credentials()
    if not credentials["app_id"] or not credentials["app_secret"]:
        raise FeishuSettingsError("请先配置 App ID 和 App Secret")
    payload = _oauth_post_form(
        FEISHU_TOKEN_URL,
        {
            "grant_type": "authorization_code",
            "client_id": credentials["app_id"],
            "client_secret": credentials["app_secret"],
            "code": code,
            "redirect_uri": FEISHU_OAUTH_REDIRECT_URI,
        },
    )
    access_token = str(payload.get("access_token") or "")
    if not access_token:
        raise FeishuSettingsError("飞书 OAuth 响应缺少 access_token")
    expires_in = int(payload.get("expires_in", 0) or 0)
    update_tokens(
        access_token,
        str(payload.get("refresh_token") or ""),
        int(time.time()) + expires_in if expires_in else 0,
    )
    return get_admin_view()
