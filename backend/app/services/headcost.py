"""公司级头程名单聚合接口。"""
from __future__ import annotations

from app.database import (
    count_half_entries,
    count_weight_entries,
    delete_half_entry,
    delete_weight_entry,
    load_half_entries,
    load_weight_entries,
    merge_half_entries,
    merge_weight_entries,
    upsert_half_entry,
    upsert_weight_entry,
)
from app.services.half_headcost import load_entries as load_seeded_half_entries
from app.services.weight_headcost import headcost_for_weight


def list_half(company_id: int) -> dict[str, str]:
    return load_seeded_half_entries(company_id)


def save_half(company_id: int, sku: str, set_type: str) -> dict:
    return upsert_half_entry(company_id, sku, set_type)


def delete_half(company_id: int, sku: str) -> bool:
    return delete_half_entry(company_id, sku)


def import_half(company_id: int, entries: dict[str, str]) -> tuple[int, int]:
    return merge_half_entries(company_id, entries)


def list_weight(company_id: int) -> dict[str, float]:
    return load_weight_entries(company_id)


def save_weight(company_id: int, sku: str, weight_g: float) -> dict:
    return upsert_weight_entry(company_id, sku, weight_g)


def delete_weight(company_id: int, sku: str) -> bool:
    return delete_weight_entry(company_id, sku)


def import_weight(company_id: int, entries: dict[str, float]) -> tuple[int, int]:
    return merge_weight_entries(company_id, entries)
