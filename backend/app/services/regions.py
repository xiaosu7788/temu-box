from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from app.database import Region, RegionConfig, SessionLocal, _company_or_default, get_activity_skc_rules
from app.services.activity import normalize_parse_config
from app.services.business_profiles import business_profile_defaults, company_business_profile
from app.services.settings import validate_settings

REGION_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,15}$")
ORDER_STRATEGIES = {"standard_order_v1"}
ACTIVITY_STRATEGIES = {"standard_activity_v1"}


def _config_value(row: RegionConfig | None, fallback: dict) -> dict:
    if not row:
        return deepcopy(fallback)
    try:
        value = json.loads(row.config_json)
    except json.JSONDecodeError:
        return deepcopy(fallback)
    return value if isinstance(value, dict) else deepcopy(fallback)


def _region_dict(region: Region) -> dict:
    return {
        "id": region.id,
        "company_id": int(region.company_id or 0),
        "code": region.code,
        "name": region.name,
        "currency": region.currency,
        "enabled": region.enabled,
        "is_default": region.is_default,
        "sort_order": region.sort_order,
    }


def _company_skc_rules(company_id: int, profile: dict) -> dict:
    try:
        value = get_activity_skc_rules(company_id=company_id)
        rules = normalize_parse_config(value, allowed_pieces=profile["set_keys"])
    except (ValueError, TypeError):
        rules = None
    if rules is None:
        defaults = business_profile_defaults(profile["profile"], profile["set_types"])
        rules = normalize_parse_config(defaults["activity"]["default_skc_rules"], allowed_pieces=profile["set_keys"])
    return rules


def _profile(session, region: Region, company_profile: dict) -> dict:
    rows = {
        row.module: row
        for row in session.scalars(
            select(RegionConfig).where(
                RegionConfig.company_id == int(region.company_id or 0),
                RegionConfig.region_id == region.id,
            )
        ).all()
    }
    defaults = business_profile_defaults(company_profile["profile"], company_profile["set_types"])
    order_config = _config_value(rows.get("order"), defaults["order"])
    activity_config = _config_value(rows.get("activity"), defaults["activity"])
    activity_config.pop("default_skc_rules", None)
    try:
        settings = validate_settings(
            {"order": order_config, "activity": activity_config},
            business_profile=company_profile["profile"],
            set_types=company_profile["set_types"],
        )
    except ValueError:
        settings = deepcopy(defaults)
    settings["activity"]["default_skc_rules"] = _company_skc_rules(int(region.company_id or 0), company_profile)
    order_row = rows.get("order")
    activity_row = rows.get("activity")
    return {
        **_region_dict(region),
        "business_profile": company_profile,
        "order_strategy": order_row.strategy if order_row else "standard_order_v1",
        "activity_strategy": activity_row.strategy if activity_row else "standard_activity_v1",
        "order_version": order_row.version if order_row else 1,
        "activity_version": activity_row.version if activity_row else 1,
        "settings": settings,
    }


def list_regions(include_disabled: bool = False, company_id: Optional[int] = None) -> list[dict]:
    with SessionLocal() as session:
        cid = _company_or_default(session, company_id)
        statement = select(Region).where(Region.company_id == cid)
        if not include_disabled:
            statement = statement.where(Region.enabled.is_(True))
        rows = session.scalars(statement.order_by(Region.sort_order, Region.id)).all()
        return [_region_dict(row) for row in rows]


def get_region_profile(code: str | None = None, include_disabled: bool = False, company_id: Optional[int] = None) -> dict:
    normalized = (code or "").strip().upper()
    profile = company_business_profile(company_id)
    with SessionLocal() as session:
        cid = _company_or_default(session, company_id)
        statement = select(Region).where(Region.company_id == cid)
        if normalized:
            statement = statement.where(Region.code == normalized)
        else:
            statement = statement.where(Region.is_default.is_(True))
        if not include_disabled:
            statement = statement.where(Region.enabled.is_(True))
        region = session.scalar(statement.order_by(Region.sort_order, Region.id))
        if not region and not normalized:
            fallback = select(Region).where(Region.company_id == cid)
            if not include_disabled:
                fallback = fallback.where(Region.enabled.is_(True))
            region = session.scalar(fallback.order_by(Region.sort_order, Region.id))
        if not region:
            raise ValueError("区域不存在或已停用")
        return _profile(session, region, profile)


def region_snapshot(code: str | None = None, include_disabled: bool = False, company_id: Optional[int] = None) -> dict:
    profile = get_region_profile(code, include_disabled=include_disabled, company_id=company_id)
    return {
        "company_id": profile["company_id"],
        "region": {key: profile[key] for key in ("id", "code", "name", "currency")},
        "business_profile": profile["business_profile"],
        "strategies": {"order": profile["order_strategy"], "activity": profile["activity_strategy"]},
        "versions": {"order": profile["order_version"], "activity": profile["activity_version"]},
        "settings": deepcopy(profile["settings"]),
    }


def create_region(payload: dict, updated_by: int | None = None, company_id: Optional[int] = None) -> dict:
    code = str(payload.get("code", "")).strip().upper()
    name = str(payload.get("name", "")).strip()
    currency = str(payload.get("currency", "CNY")).strip().upper()
    copy_from = str(payload.get("copy_from", "")).strip().upper() or None
    if not REGION_CODE_RE.fullmatch(code):
        raise ValueError("区域代码需为2-16位大写字母、数字、下划线或短横线")
    if not name or len(name) > 80:
        raise ValueError("区域名称不能为空且不能超过80个字符")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("币种代码必须是3位大写字母")
    profile = company_business_profile(company_id)
    defaults = business_profile_defaults(profile["profile"], profile["set_types"])
    with SessionLocal.begin() as session:
        cid = _company_or_default(session, company_id)
        if session.scalar(select(Region).where(Region.company_id == cid, Region.code == code)):
            raise ValueError("区域代码已存在")
        source_id = None
        if copy_from:
            source = session.scalar(select(Region).where(Region.company_id == cid, Region.code == copy_from))
            if not source:
                raise ValueError("复制的源区域不存在")
            source_id = source.id
        region = Region(company_id=cid, code=code, name=name, currency=currency, enabled=True, is_default=False, sort_order=int(payload.get("sort_order", 100)))
        session.add(region)
        session.flush()
        for module, default_config in (("order", defaults["order"]), ("activity", defaults["activity"])):
            config = default_config
            source_row = None
            if source_id is not None:
                source_row = session.scalar(select(RegionConfig).where(
                    RegionConfig.company_id == cid,
                    RegionConfig.region_id == source_id,
                    RegionConfig.module == module,
                ))
            if source_row:
                try:
                    value = json.loads(source_row.config_json)
                    if isinstance(value, dict):
                        config = value
                except json.JSONDecodeError:
                    pass
            session.add(RegionConfig(
                company_id=cid,
                region_id=region.id,
                module=module,
                strategy="standard_order_v1" if module == "order" else "standard_activity_v1",
                config_json=json.dumps(config, ensure_ascii=False),
                version=1,
                updated_by=updated_by,
            ))
    return get_region_profile(code, include_disabled=True, company_id=company_id)


def update_region(code: str, payload: dict, updated_by: int | None = None, company_id: Optional[int] = None) -> dict:
    normalized = code.strip().upper()
    profile = company_business_profile(company_id)
    settings = validate_settings(payload.get("settings", {}), business_profile=profile["profile"], set_types=profile["set_types"])
    order_strategy = str(payload.get("order_strategy", "standard_order_v1"))
    activity_strategy = str(payload.get("activity_strategy", "standard_activity_v1"))
    if order_strategy not in ORDER_STRATEGIES or activity_strategy not in ACTIVITY_STRATEGIES:
        raise ValueError("计算策略不受支持")
    name = str(payload.get("name", "")).strip()
    currency = str(payload.get("currency", "CNY")).strip().upper()
    if not name or len(name) > 80:
        raise ValueError("区域名称不能为空且不能超过80个字符")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("币种代码必须是3位大写字母")
    enabled = bool(payload.get("enabled", True))
    make_default = bool(payload.get("is_default", False))
    if make_default and not enabled:
        raise ValueError("默认区域不能停用")
    with SessionLocal.begin() as session:
        cid = _company_or_default(session, company_id)
        region = session.scalar(select(Region).where(Region.company_id == cid, Region.code == normalized))
        if not region:
            raise ValueError("区域不存在")
        if region.is_default and not enabled:
            raise ValueError("默认区域不能停用")
        if make_default:
            for row in session.scalars(select(Region).where(Region.company_id == cid, Region.is_default.is_(True))).all():
                row.is_default = False
        region.name = name
        region.currency = currency
        region.enabled = enabled
        region.is_default = make_default or region.is_default
        region.sort_order = int(payload.get("sort_order", region.sort_order))
        region.updated_at = datetime.now(timezone.utc)
        rows = {row.module: row for row in session.scalars(select(RegionConfig).where(RegionConfig.company_id == cid, RegionConfig.region_id == region.id)).all()}
        for module, strategy in (("order", order_strategy), ("activity", activity_strategy)):
            row = rows.get(module)
            encoded = json.dumps(settings[module], ensure_ascii=False)
            if row:
                changed = row.strategy != strategy or row.config_json != encoded
                row.strategy = strategy
                row.config_json = encoded
                if changed:
                    row.version += 1
                row.updated_by = updated_by
                row.updated_at = datetime.now(timezone.utc)
            else:
                session.add(RegionConfig(company_id=cid, region_id=region.id, module=module, strategy=strategy, config_json=encoded, version=1, updated_by=updated_by))
    return get_region_profile(normalized, include_disabled=True, company_id=company_id)


def delete_region(code: str, company_id: Optional[int] = None) -> None:
    normalized = code.strip().upper()
    with SessionLocal.begin() as session:
        cid = _company_or_default(session, company_id)
        region = session.scalar(select(Region).where(Region.company_id == cid, Region.code == normalized))
        if not region:
            raise ValueError("区域不存在")
        if region.is_default:
            raise ValueError("默认区域不能删除")
        session.query(RegionConfig).filter(RegionConfig.region_id == region.id).delete()
        session.delete(region)
