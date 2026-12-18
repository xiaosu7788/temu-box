from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from app.database import Region, RegionConfig, SessionLocal, _company_or_default, get_activity_skc_rules
from app.services.activity import normalize_parse_config
from app.services.business_profiles import BusinessProfileNotConfigured, business_profile_defaults, company_business_profile
from app.services.settings import validate_settings

REGION_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,15}$")
ORDER_STRATEGIES = {"standard_order_v1"}
ACTIVITY_STRATEGIES = {"standard_activity_v1"}
REGION_MODULES = ("orders", "activities")
REGION_MODULE_LABELS = {"orders": "订单计算", "activities": "批量活动"}


def normalize_region_modules(value, fallback=None) -> list[str]:
    if value is None:
        return list(REGION_MODULES if fallback is None else fallback)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("区域业务范围格式不正确") from exc
    if not isinstance(value, list):
        raise ValueError("区域业务范围必须是列表")
    selected: set[str] = set()
    for item in value:
        module = str(item or "").strip().lower()
        if module not in REGION_MODULES:
            raise ValueError("区域业务仅支持订单计算（orders）和批量活动（activities）")
        selected.add(module)
    if not selected:
        raise ValueError("区域至少需要启用订单计算或批量活动中的一项")
    return [module for module in REGION_MODULES if module in selected]


def _region_modules(region: Region) -> list[str]:
    try:
        return normalize_region_modules(getattr(region, "enabled_modules_json", None))
    except ValueError:
        return list(REGION_MODULES)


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
        "enabled_modules": _region_modules(region),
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


def _profile(session, region: Region, company_profile: Optional[dict]) -> dict:
    rows = {
        row.module: row
        for row in session.scalars(
            select(RegionConfig).where(
                RegionConfig.company_id == int(region.company_id or 0),
                RegionConfig.region_id == region.id,
            )
        ).all()
    }
    if company_profile is None:
        order_row = rows.get("order")
        activity_row = rows.get("activity")
        return {
            **_region_dict(region),
            "business_profile": None,
            "order_strategy": order_row.strategy if order_row else "standard_order_v1",
            "activity_strategy": activity_row.strategy if activity_row else "standard_activity_v1",
            "order_version": order_row.version if order_row else 0,
            "activity_version": activity_row.version if activity_row else 0,
            "settings": None,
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


def get_region_profile(
    code: str | None = None,
    include_disabled: bool = False,
    company_id: Optional[int] = None,
    required_module: str | None = None,
    allow_missing_profile: bool = False,
) -> dict:
    normalized = (code or "").strip().upper()
    if required_module is not None and required_module not in REGION_MODULES:
        raise ValueError("区域业务类型无效")
    try:
        profile = company_business_profile(company_id)
    except BusinessProfileNotConfigured:
        if not allow_missing_profile:
            raise
        profile = None
    with SessionLocal() as session:
        cid = _company_or_default(session, company_id)
        statement = select(Region).where(Region.company_id == cid).order_by(Region.sort_order, Region.id)
        if not include_disabled:
            statement = statement.where(Region.enabled.is_(True))
        regions = session.scalars(statement).all()
        if normalized:
            region = next((row for row in regions if row.code == normalized), None)
            if region and required_module and required_module not in _region_modules(region):
                label = REGION_MODULE_LABELS[required_module]
                raise ValueError(f"区域「{region.name}」未启用{label}")
        elif required_module:
            enabled_regions = [row for row in regions if row.enabled and required_module in _region_modules(row)]
            region = next((row for row in enabled_regions if row.is_default), None)
            region = region or (enabled_regions[0] if enabled_regions else None)
            if region is None:
                label = REGION_MODULE_LABELS[required_module]
                raise ValueError(f"当前公司还没有启用{label}的区域，请先绑定主区域并配置区域业务")
        else:
            enabled_regions = [row for row in regions if row.enabled]
            region = next((row for row in enabled_regions if row.is_default), None)
            region = region or (enabled_regions[0] if enabled_regions else None)
            region = region or (regions[0] if regions else None)
        if not region:
            raise ValueError("区域不存在或已停用")
        return _profile(session, region, profile)


def region_snapshot(
    code: str | None = None,
    include_disabled: bool = False,
    company_id: Optional[int] = None,
    required_module: str | None = None,
) -> dict:
    profile = get_region_profile(
        code,
        include_disabled=include_disabled,
        company_id=company_id,
        required_module=required_module,
    )
    return {
        "company_id": profile["company_id"],
        "region": {key: profile[key] for key in ("id", "code", "name", "currency", "is_default", "enabled_modules")},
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
    requested_modules = normalize_region_modules(payload.get("enabled_modules")) if payload.get("enabled_modules") is not None else None
    if not REGION_CODE_RE.fullmatch(code):
        raise ValueError("区域代码需为2-16位大写字母、数字、下划线或短横线")
    if not name or len(name) > 80:
        raise ValueError("区域名称不能为空且不能超过80个字符")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("币种代码必须是3位大写字母")
    try:
        profile = company_business_profile(company_id)
        defaults = business_profile_defaults(profile["profile"], profile["set_types"])
    except BusinessProfileNotConfigured:
        profile = None
        defaults = None
    with SessionLocal.begin() as session:
        cid = _company_or_default(session, company_id)
        if session.scalar(select(Region).where(Region.company_id == cid, Region.code == code)):
            raise ValueError("区域代码已存在")
        source_id = None
        source = None
        if copy_from:
            source = session.scalar(select(Region).where(Region.company_id == cid, Region.code == copy_from))
            if not source:
                raise ValueError("复制的源区域不存在")
            source_id = source.id
        modules = requested_modules if requested_modules is not None else (_region_modules(source) if source else list(REGION_MODULES))
        first_region = session.scalar(select(Region.id).where(Region.company_id == cid).limit(1)) is None
        region = Region(
            company_id=cid,
            code=code,
            name=name,
            currency=currency,
            enabled=True,
            is_default=first_region,
            enabled_modules_json=json.dumps(modules, ensure_ascii=False),
            sort_order=int(payload.get("sort_order", 100)),
        )
        session.add(region)
        session.flush()
        if defaults is not None or source_id is not None:
            for module in ("order", "activity"):
                source_row = None
                if source_id is not None:
                    source_row = session.scalar(select(RegionConfig).where(
                        RegionConfig.company_id == cid,
                        RegionConfig.region_id == source_id,
                        RegionConfig.module == module,
                    ))
                if source_row:
                    try:
                        config = json.loads(source_row.config_json)
                    except json.JSONDecodeError:
                        config = deepcopy(defaults[module]) if defaults is not None else {}
                    if not isinstance(config, dict):
                        config = deepcopy(defaults[module]) if defaults is not None else {}
                elif defaults is not None:
                    config = deepcopy(defaults[module])
                else:
                    continue
                session.add(RegionConfig(
                    company_id=cid,
                    region_id=region.id,
                    module=module,
                    strategy="standard_order_v1" if module == "order" else "standard_activity_v1",
                    config_json=json.dumps(config, ensure_ascii=False),
                    version=1,
                    updated_by=updated_by,
                ))
    return get_region_profile(code, include_disabled=True, company_id=company_id, allow_missing_profile=profile is None)


def update_region(code: str, payload: dict, updated_by: int | None = None, company_id: Optional[int] = None) -> dict:
    normalized = code.strip().upper()
    requested_modules = normalize_region_modules(payload.get("enabled_modules")) if payload.get("enabled_modules") is not None else None
    try:
        profile = company_business_profile(company_id)
    except BusinessProfileNotConfigured:
        profile = None
    if profile is not None:
        if payload.get("settings") is None:
            raise ValueError("区域成本参数不能为空")
        settings = validate_settings(payload.get("settings", {}), business_profile=profile["profile"], set_types=profile["set_types"])
        order_strategy = str(payload.get("order_strategy", "standard_order_v1"))
        activity_strategy = str(payload.get("activity_strategy", "standard_activity_v1"))
        if order_strategy not in ORDER_STRATEGIES or activity_strategy not in ACTIVITY_STRATEGIES:
            raise ValueError("计算策略不受支持")
    else:
        settings = None
        order_strategy = ""
        activity_strategy = ""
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
        if requested_modules is not None:
            region.enabled_modules_json = json.dumps(requested_modules, ensure_ascii=False)
        region.sort_order = int(payload.get("sort_order", region.sort_order))
        region.updated_at = datetime.now(timezone.utc)
        if profile is not None and settings is not None:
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
    return get_region_profile(normalized, include_disabled=True, company_id=company_id, allow_missing_profile=profile is None)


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
