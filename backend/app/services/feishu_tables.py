"""公司级飞书多数据表配置、同步与查询。"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.config import FEISHU_INVENTORY_SOURCE_NAME, FEISHU_WIKI_URL
from app.database import (
    create_feishu_table_source,
    delete_feishu_table_snapshot,
    delete_feishu_table_source,
    ensure_feishu_primary_table_source,
    get_feishu_inventory_snapshot,
    get_feishu_table_snapshot,
    get_feishu_table_source,
    list_feishu_inventory_company_ids,
    list_feishu_table_sources,
    load_feishu_table_records,
    mark_feishu_table_source_error,
    mark_feishu_table_source_synced,
    save_feishu_table_snapshot,
    update_feishu_table_source,
)
from app.services import feishu_inventory


class FeishuTableError(ValueError):
    pass


_SYNC_STATE_LOCK = threading.Lock()
_SYNC_STATES: dict[int, dict] = {}


def is_syncing(source_id: int) -> bool:
    with _SYNC_STATE_LOCK:
        state = _SYNC_STATES.get(int(source_id))
        return bool(state and state.get("running"))


def _sync_state_view(source_id: int) -> dict:
    with _SYNC_STATE_LOCK:
        state = _SYNC_STATES.get(int(source_id)) or {}
        return {
            "running": bool(state.get("running")),
            "started_at": str(state.get("started_at") or ""),
            "finished_at": str(state.get("finished_at") or ""),
            "error": str(state.get("error") or ""),
        }


def _format_synced_at(value: object) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _source_view(source: dict) -> dict:
    company_id = int(source.get("company_id") or 0)
    sync_state = _sync_state_view(int(source["id"]))
    if source.get("is_primary"):
        snapshot = get_feishu_inventory_snapshot(company_id)
    else:
        snapshot = get_feishu_table_snapshot(int(source["id"]))
    raw_synced = source.get("last_synced_at") or (snapshot or {}).get("synced_at") or ""
    columns = (snapshot or {}).get("columns") or []
    return {
        **source,
        "last_synced_at": raw_synced,
        "synced_at": _format_synced_at(raw_synced),
        "record_count": int((snapshot or {}).get("record_count") or 0),
        "column_count": len(columns),
        "configured": bool(source.get("wiki_url")) and feishu_inventory.credentials_configured(),
        "syncing": sync_state["running"],
        "sync_started_at": sync_state["started_at"],
    }


def ensure_primary_sources() -> None:
    for company_id in list_feishu_inventory_company_ids():
        ensure_feishu_primary_table_source(
            company_id,
            FEISHU_WIKI_URL,
            FEISHU_INVENTORY_SOURCE_NAME,
        )


def list_tables(company_id: int, *, include_disabled: bool = False) -> list[dict]:
    ensure_primary_sources()
    sources = list_feishu_table_sources(company_id, include_disabled=include_disabled)
    return [_source_view(source) for source in sources]


def list_enabled_sources() -> list[dict]:
    ensure_primary_sources()
    sources = list_feishu_table_sources(None, include_disabled=False)
    return [_source_view(source) for source in sources]


def _require_source(company_id: int, source_id: int) -> dict:
    source = get_feishu_table_source(source_id)
    if not source or int(source.get("company_id") or 0) != int(company_id):
        raise FeishuTableError("飞书数据表不存在")
    return source


def _column_order_key(source_id: int) -> str:
    return f"feishu_table_column_order:{int(source_id)}"


def _column_widths_key(source_id: int) -> str:
    return f"feishu_table_column_widths:{int(source_id)}"


def get_column_settings(company_id: int, source_id: int) -> dict:
    _require_source(company_id, source_id)
    from app.services import feishu_settings

    return {
        "columns": feishu_settings.get_column_order(key=_column_order_key(source_id)),
        "widths": feishu_settings.get_column_widths(key=_column_widths_key(source_id)),
    }


def save_column_order(company_id: int, source_id: int, columns: list[str]) -> list[str]:
    _require_source(company_id, source_id)
    from app.services import feishu_settings

    try:
        return feishu_settings.save_column_order(columns, key=_column_order_key(source_id))
    except feishu_settings.FeishuSettingsError as exc:
        raise FeishuTableError(str(exc)) from exc


def save_column_widths(company_id: int, source_id: int, widths: dict[str, int]) -> dict[str, int]:
    _require_source(company_id, source_id)
    from app.services import feishu_settings

    try:
        return feishu_settings.save_column_widths(widths, key=_column_widths_key(source_id))
    except feishu_settings.FeishuSettingsError as exc:
        raise FeishuTableError(str(exc)) from exc


def _validate_name(value: object) -> str:
    name = str(value or "").strip()
    if not name or len(name) > 255:
        raise FeishuTableError("数据表名称不能为空且不能超过255个字符")
    return name


def _validate_url(value: object) -> str:
    url = str(value or "").strip()
    if not url:
        raise FeishuTableError("请输入飞书 Wiki 链接")
    try:
        feishu_inventory.parse_wiki_url(url)
    except feishu_inventory.FeishuInventoryError as exc:
        raise FeishuTableError(str(exc).replace("FEISHU_WIKI_URL", "Wiki 链接")) from exc
    return url


def _ensure_unique_url(company_id: int, wiki_url: str, *, exclude_id: Optional[int] = None) -> None:
    for source in list_feishu_table_sources(company_id):
        if exclude_id is not None and int(source["id"]) == int(exclude_id):
            continue
        if str(source.get("wiki_url") or "").strip() == wiki_url:
            raise FeishuTableError("该飞书数据表已经接入")


def create_table(company_id: int, name: str, wiki_url: str, *, enabled: bool = True) -> dict:
    ensure_primary_sources()
    normalized_name = _validate_name(name)
    normalized_url = _validate_url(wiki_url)
    _ensure_unique_url(int(company_id), normalized_url)
    source = create_feishu_table_source(
        int(company_id),
        normalized_name,
        normalized_url,
        enabled=enabled,
    )
    return _source_view(source)


def update_table(
    company_id: int,
    source_id: int,
    *,
    name: object,
    wiki_url: object,
    enabled: Optional[bool] = None,
) -> dict:
    source = _require_source(company_id, source_id)
    normalized_name = _validate_name(name)
    normalized_url = _validate_url(wiki_url)
    if source.get("is_primary") and enabled is False:
        raise FeishuTableError("库存主表不能停用")
    _ensure_unique_url(int(company_id), normalized_url, exclude_id=int(source_id))
    url_changed = normalized_url != str(source.get("wiki_url") or "").strip()
    fields: dict = {"name": normalized_name, "wiki_url": normalized_url}
    if enabled is not None and not source.get("is_primary"):
        fields["enabled"] = bool(enabled)
    if url_changed:
        fields["last_synced_at"] = None
        fields["last_error"] = ""
    updated = update_feishu_table_source(int(source_id), **fields)
    if not updated:
        raise FeishuTableError("飞书数据表不存在")
    if url_changed:
        if source.get("is_primary"):
            feishu_inventory.invalidate_cache(int(company_id))
        else:
            delete_feishu_table_snapshot(int(source_id))
    return _source_view(updated)


def delete_table(company_id: int, source_id: int) -> None:
    source = _require_source(company_id, source_id)
    if source.get("is_primary"):
        raise FeishuTableError("库存主表不能删除")
    if not delete_feishu_table_source(int(source_id)):
        raise FeishuTableError("飞书数据表不存在")


def _generic_records(raw_records: list[dict]) -> list[dict]:
    records = []
    for index, raw in enumerate(raw_records):
        record_id = str(raw.get("record_id") or raw.get("id") or f"row-{index + 1}")
        records.append({
            "record_id": record_id,
            "fields": feishu_inventory.flatten_record_fields(raw),
        })
    return records


def sync_source(source_id: int, *, company_id: Optional[int] = None, force: bool = True) -> dict:
    source = get_feishu_table_source(source_id)
    if not source or (company_id is not None and int(source.get("company_id") or 0) != int(company_id)):
        raise FeishuTableError("飞书数据表不存在")
    cid = int(source["company_id"])
    if source.get("is_primary"):
        try:
            catalog = feishu_inventory.load_catalog(cid, force=force)
            mark_feishu_table_source_synced(int(source_id))
            current = get_feishu_table_source(int(source_id)) or source
            return {**_source_view(current), "sku_count": len(catalog)}
        except Exception as exc:
            mark_feishu_table_source_error(int(source_id), str(exc))
            raise

    try:
        if not str(source.get("wiki_url") or "").strip():
            raise FeishuTableError("未配置飞书表格链接")
        raw_records, node_title = feishu_inventory.fetch_raw_records(
            str(source["wiki_url"]),
            use_view=False,
            page_size=20,
            page_timeout=45,
        )
        records = _generic_records(raw_records)
        columns = feishu_inventory.order_columns(feishu_inventory.collect_columns(raw_records))
        save_feishu_table_snapshot(
            int(source_id),
            cid,
            records,
            columns,
            node_title=node_title,
            record_count=len(raw_records),
        )
        mark_feishu_table_source_synced(int(source_id))
        current = get_feishu_table_source(int(source_id)) or source
        return _source_view(current)
    except Exception as exc:
        mark_feishu_table_source_error(int(source_id), str(exc))
        raise


def _run_source_sync(source_id: int, company_id: int) -> None:
    error = ""
    try:
        sync_source(source_id, company_id=company_id, force=True)
    except Exception as exc:  # noqa: BLE001 - 后台任务需要把失败状态留在源记录上
        error = str(exc)
    finally:
        with _SYNC_STATE_LOCK:
            state = _SYNC_STATES.get(int(source_id))
            if state is not None:
                state["running"] = False
                state["finished_at"] = datetime.now(timezone.utc).isoformat()
                state["error"] = error


def start_sync(source_id: int, *, company_id: Optional[int] = None) -> dict:
    source = get_feishu_table_source(source_id)
    if not source or (company_id is not None and int(source.get("company_id") or 0) != int(company_id)):
        raise FeishuTableError("飞书数据表不存在")
    sid = int(source_id)
    cid = int(source["company_id"])
    with _SYNC_STATE_LOCK:
        state = _SYNC_STATES.get(sid)
        started = not bool(state and state.get("running"))
        if started:
            _SYNC_STATES[sid] = {
                "running": True,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": "",
                "error": "",
            }
    if started:
        threading.Thread(
            target=_run_source_sync,
            args=(sid, cid),
            name=f"feishu-table-sync-{sid}",
            daemon=True,
        ).start()
    current = get_feishu_table_source(sid) or source
    return {"started": started, "table": _source_view(current)}


def get_records(
    company_id: int,
    source_id: int,
    *,
    query: str = "",
    page: int = 1,
    page_size: int = 10,
) -> dict:
    source = _require_source(company_id, source_id)
    if not source.get("enabled"):
        raise FeishuTableError("飞书数据表已停用")
    if source.get("is_primary"):
        snapshot, catalog = feishu_inventory.load_snapshot_catalog(int(company_id))
        columns = (snapshot or {}).get("columns") or []
        records = [
            {
                "record_id": str(sku),
                "fields": item.get("fields") if isinstance(item.get("fields"), dict) else {},
            }
            for sku, item in catalog.items()
        ]
    else:
        snapshot = get_feishu_table_snapshot(int(source_id))
        columns = (snapshot or {}).get("columns") or []
        records = load_feishu_table_records(int(source_id))

    keyword = str(query or "").strip().casefold()
    if keyword:
        def matches(record: dict) -> bool:
            if keyword in str(record.get("record_id") or "").casefold():
                return True
            fields = record.get("fields") if isinstance(record.get("fields"), dict) else {}
            return any(keyword in str(value or "").casefold() for value in fields.values())

        records = [record for record in records if matches(record)]

    total = len(records)
    safe_size = max(10, min(int(page_size or 10), 200))
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    safe_page = max(1, min(int(page or 1), total_pages))
    start = (safe_page - 1) * safe_size
    items = []
    for record in records[start:start + safe_size]:
        fields = record.get("fields") if isinstance(record.get("fields"), dict) else {}
        first_value = next((str(value) for value in fields.values() if str(value).strip()), "")
        items.append({
            "sku": str(record.get("record_id") or ""),
            "found": True,
            "fields": fields,
            "product_name": first_value[:255] or str(record.get("record_id") or ""),
        })
    return {
        "source": _source_view(source),
        "columns": columns,
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
        "items": items,
    }


def source_due(source: dict, interval_hours: int) -> bool:
    raw = source.get("last_synced_at") or source.get("synced_at")
    if not raw:
        return True
    try:
        synced_at = datetime.fromisoformat(str(raw))
    except ValueError:
        return True
    if synced_at.tzinfo is None:
        synced_at = synced_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - synced_at >= timedelta(hours=max(1, int(interval_hours)))
