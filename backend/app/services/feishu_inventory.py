from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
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
    get_feishu_inventory_snapshot,
    list_feishu_inventory_company_ids,
    load_feishu_inventory,
    save_feishu_inventory_snapshot,
)


API_ROOT = "https://open.feishu.cn/open-apis"
TOKEN_URL = "https://accounts.feishu.cn/oauth/v3/token"
TOKEN_REFRESH_MARGIN_SECONDS = 60
SOURCE_TYPE = "feishu"
PROFILE_KEY = "FEISHU"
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
_PRICE_RE = re.compile(r"^\s*[￥¥$€]?\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:元|块)?\s*$")
LogFn = Optional[Callable[[str], None]]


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
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    encoded_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=encoded_body, headers=headers, method=method)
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
        raise FeishuInventoryError(
            f"飞书接口请求失败，HTTP {error.code}，错误码 {code}: {message}",
            code=payload.get("code"),
            http_status=error.code,
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise FeishuInventoryError(f"请求飞书接口失败: {error}") from error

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
        raise FeishuInventoryError(
            f"飞书 OAuth 请求失败，HTTP {error.code}，错误码 {code}: {message}"
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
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
        for key in ("link", "url", "text", "name", "value"):
            if value.get(key) not in (None, ""):
                return _flatten_value(value[key])
        if not value:
            return ""
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _field_value(fields: dict, *names: str) -> Any:
    for name in names:
        if name in fields and fields[name] not in (None, "", []):
            return fields[name]
    return None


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
    display_fields = {str(name): _flatten_value(value) for name, value in fields.items()}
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
    save_feishu_inventory_snapshot(
        company_id,
        catalog,
        columns,
        source_name=FEISHU_INVENTORY_SOURCE_NAME,
        node_title=str(payload.get("node_title") or ""),
        record_count=int(payload.get("record_count") or len(catalog)),
    )
    return catalog


def _fetch_catalog(company_id: Optional[int], log: LogFn = None) -> dict:
    if not FEISHU_WIKI_URL:
        raise FeishuInventoryError("未配置 FEISHU_WIKI_URL")
    node_token, table_id, view_id = parse_wiki_url(FEISHU_WIKI_URL)
    node_query = urllib.parse.urlencode({"token": node_token})
    node_payload = _request_with_token(
        f"{API_ROOT}/wiki/v2/spaces/get_node?{node_query}",
    )
    node = node_payload.get("data", {}).get("node") or {}
    if node.get("obj_type") != "bitable" or not node.get("obj_token"):
        raise FeishuInventoryError(
            f"Wiki 节点不是多维表格，节点类型为 {node.get('obj_type') or '未知'}"
        )
    app_token = urllib.parse.quote(str(node["obj_token"]), safe="")
    encoded_table_id = urllib.parse.quote(table_id, safe="")
    params = {"page_size": 500}
    if view_id:
        params["view_id"] = view_id
    records: list[dict] = []
    while True:
        payload = _request_with_token(
            f"{API_ROOT}/bitable/v1/apps/{app_token}/tables/{encoded_table_id}/records?"
            f"{urllib.parse.urlencode(params)}",
        )
        data = payload.get("data") or {}
        records.extend(data.get("items") or [])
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

    catalog, skipped = map_records(records)
    save_feishu_inventory_snapshot(
        company_id,
        catalog,
        order_columns(collect_columns(records)),
        source_name=FEISHU_INVENTORY_SOURCE_NAME,
        node_title=str(node.get("title") or ""),
        record_count=len(records),
    )
    _log(log, f"飞书库存同步完成并已写入数据库，共读取 {len(records)} 条，提取 {len(catalog)} 个 SKU")
    return catalog


def load_catalog(
    company_id: Optional[int],
    *,
    force: bool = False,
    log: LogFn = None,
) -> dict:
    if not force:
        snapshot, cached = load_feishu_inventory(company_id)
        if snapshot is not None:
            _log(log, f"使用数据库飞书库存快照，共 {len(cached)} 个 SKU")
            return cached
        imported = _import_legacy_cache(company_id)
        if imported is not None:
            _log(log, f"已将旧飞书库存缓存导入数据库，共 {len(imported)} 个 SKU")
            return imported
    with _CACHE_LOCK:
        if not force:
            snapshot, cached = load_feishu_inventory(company_id)
            if snapshot is not None:
                _log(log, f"使用数据库飞书库存快照，共 {len(cached)} 个 SKU")
                return cached
        return _fetch_catalog(company_id, log)


def invalidate_cache(company_id: Optional[int]) -> None:
    delete_feishu_inventory_snapshot(company_id)
    _cache_path(company_id).unlink(missing_ok=True)


def invalidate_all_caches() -> int:
    removed = delete_feishu_inventory_snapshot(None)
    paths = list((DATA_DIR / "inventories").glob("SKU基础信息表.feishu.json"))
    if COMPANIES_DIR.exists():
        paths.extend(COMPANIES_DIR.glob("*/inventories/SKU基础信息表.feishu.json"))
    for path in paths:
        if path.exists():
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def is_configured() -> bool:
    if not FEISHU_WIKI_URL:
        return False
    try:
        credentials = _credentials()
    except FeishuInventoryError:
        return False
    return bool(
        credentials.get("user_access_token")
        or credentials.get("refresh_token")
        or FEISHU_TOKEN_FILE.exists()
    )


def configuration_message() -> str:
    if not FEISHU_WIKI_URL:
        return "未配置 FEISHU_WIKI_URL"
    try:
        credentials = _credentials()
    except FeishuInventoryError as exc:
        return str(exc)
    if not (
        credentials.get("user_access_token")
        or credentials.get("refresh_token")
        or FEISHU_TOKEN_FILE.exists()
    ):
        return "未配置飞书用户凭证，请完成 OAuth 授权或在后台填写凭证"
    return ""


def source_available(company_id: Optional[int]) -> bool:
    return get_feishu_inventory_snapshot(company_id) is not None or is_configured()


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
    configured = is_configured()
    column_widths = _column_widths()
    snapshot = get_feishu_inventory_snapshot(company_id)
    if snapshot is None:
        _import_legacy_cache(company_id)
        snapshot = get_feishu_inventory_snapshot(company_id)
    if snapshot is None:
        return {
            "source_type": SOURCE_TYPE,
            "source_name": FEISHU_INVENTORY_SOURCE_NAME,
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
                else configuration_message()
            ),
        }
    columns = order_columns(snapshot.get("columns") or [])
    if not columns:
        _snapshot, catalog = load_feishu_inventory(company_id)
        columns = order_columns(
            collect_columns(
                {"fields": item.get("fields") or {}}
                for item in catalog.values()
                if isinstance(item, dict)
            )
        )
    return {
        "source_type": SOURCE_TYPE,
        "source_name": snapshot.get("source_name") or FEISHU_INVENTORY_SOURCE_NAME,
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
