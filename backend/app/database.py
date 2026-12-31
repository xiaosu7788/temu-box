"""Database access and one-time migration from the original JSON files."""
from __future__ import annotations

import json
import logging
import os
import shutil
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import or_, BigInteger, Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint, create_engine, func, inspect as sa_inspect, select, text, true as sa_true, false as sa_false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import DATA_DIR, DATABASE_URL, DB_CONNECT_TIMEOUT, DB_STATEMENT_TIMEOUT_MS, HALF_HEADCOST_PATH, INVENTORY_PATH, PRICE_CACHE_PATH, TASKS_DIR

logger = logging.getLogger("temubox.database")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgres://") :]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgresql://") :]

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {
    "connect_timeout": DB_CONNECT_TIMEOUT,
    "options": f"-c statement_timeout={DB_STATEMENT_TIMEOUT_MS}",
}
engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    pool_timeout=DB_CONNECT_TIMEOUT,
)
DATA_DIR.mkdir(parents=True, exist_ok=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


DEFAULT_REGION_MODULES_JSON = '["orders","activities"]'


class InventoryVersion(Base):
    __tablename__ = "inventory_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 所属公司：每家公司一份库存表，版本的「当前」状态也按公司独立
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", index=True)
    source_path: Mapped[str] = mapped_column(String(1024))
    file_size: Mapped[int] = mapped_column(Integer)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    parser_version: Mapped[int] = mapped_column(Integer)
    sku_count: Mapped[int] = mapped_column(Integer, default=0)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class InventoryItem(Base):
    __tablename__ = "inventory_items"
    # 主键含 company_id：不同公司的同名 SKU 互不覆盖
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1", index=True)
    sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    set_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    source_sheet: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source_row: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_column: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    inventory_version_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 手动组合：订单成本直接用库存货值（不加头程），导出时货值列显示 /
    manual_combo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class FeishuInventorySnapshot(Base):
    __tablename__ = "feishu_inventory_snapshots"
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(255), default="SKU基础信息表", server_default="")
    node_title: Mapped[str] = mapped_column(String(255), default="", server_default="")
    columns_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    record_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class FeishuInventoryItem(Base):
    __tablename__ = "feishu_inventory_items"
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    payload_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class FeishuTableSource(Base):
    __tablename__ = "feishu_table_sources"
    __table_args__ = (UniqueConstraint("company_id", "wiki_url", name="uq_feishu_table_source_url"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    wiki_url: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    table_role: Mapped[str] = mapped_column(String(32), nullable=False, default="custom", server_default="custom")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    use_view: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class FeishuTableSnapshot(Base):
    __tablename__ = "feishu_table_snapshots"
    source_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    node_title: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    columns_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    record_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class FeishuTableRecord(Base):
    __tablename__ = "feishu_table_records"
    source_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class InventoryExclusion(Base):
    __tablename__ = "inventory_exclusions"
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1", index=True)
    sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class HalfHeadcostSku(Base):
    __tablename__ = "half_headcost_skus"
    # 名单按公司统一维护，不随库存解析档案或历史业务品类拆分。
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1", index=True)
    sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    set_type: Mapped[str] = mapped_column(String(64), default="单品")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class WeightHeadcostSku(Base):
    """按克重计算头程的公司 SKU 名单（头程 = 克重 × 0.017）。"""

    __tablename__ = "weight_headcost_skus"
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1", index=True)
    sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    weight_g: Mapped[float] = mapped_column(Float, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TaskRecord(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    # 创建任务的公司：后台任务列表按公司过滤，切公司后看不到别家的任务
    company_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Region(Base):
    __tablename__ = "regions"
    # 区域按公司定义：每家公司可以自己维护一套（code 只在公司内唯一）
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_regions_company_code"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", index=True)
    code: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(80))
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled_modules_json: Mapped[str] = mapped_column(Text, nullable=False, default=DEFAULT_REGION_MODULES_JSON, server_default=DEFAULT_REGION_MODULES_JSON)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ToolConfig(Base):
    """工具参数（按公司隔离）。

    工具的默认名称/说明/分类/图标是代码里的静态目录；公司自定义标题存 AppSetting，
    这里只保存可调整参数，这样新增工具不用建表，改标题和参数又不用发版。
    """

    __tablename__ = "tool_configs"
    __table_args__ = (UniqueConstraint("company_id", "tool_code", name="uq_tool_config_company_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", index=True)
    tool_code: Mapped[str] = mapped_column(String(64), index=True)
    config_json: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class RegionConfig(Base):
    __tablename__ = "region_configs"
    # 成本配置按公司 + 区域；业务类别不再参与配置键。
    __table_args__ = (
        UniqueConstraint("company_id", "region_id", "module", name="uq_region_config_company_region_module"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", index=True)
    region_id: Mapped[int] = mapped_column(Integer, index=True)
    module: Mapped[str] = mapped_column(String(20))
    strategy: Mapped[str] = mapped_column(String(64))
    config_json: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ActivityJob(Base):
    __tablename__ = "activity_jobs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    company_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    filename: Mapped[str] = mapped_column(String(255))
    output_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    stats: Mapped[str] = mapped_column(Text, default="{}")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(String(255), default="")
    logs: Mapped[str] = mapped_column(Text, default="[]")
    region_code: Mapped[str] = mapped_column(String(16), default="US")
    region_name: Mapped[str] = mapped_column(String(80), default="美国区")
    config_version: Mapped[int] = mapped_column(Integer, default=1)
    config_snapshot: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ActivityProfitPreset(Base):
    """用户自己保存的「ID 利润条件」预设，报活动时可一键套用。

    按 (公司, 用户) 隔离：预设跟着人走，换公司后不会串到别的公司。
    同一用户下名称唯一，重复保存同名会覆盖（前端会先确认）。
    """

    __tablename__ = "activity_profit_presets"
    __table_args__ = (UniqueConstraint("company_id", "user_id", "name", name="uq_activity_profit_preset_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60))
    rules_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageChannel(Base):
    """生图上游渠道配置；API Key 只保存密文，列表接口不返回原值。"""

    __tablename__ = "image_channels"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(32), default="fake", server_default="fake")
    base_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    model: Mapped[str] = mapped_column(String(200), default="temu-box-demo", server_default="temu-box-demo")
    models_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    protocol: Mapped[str] = mapped_column(String(24), default="openai", server_default="openai")
    auth_mode: Mapped[str] = mapped_column(String(24), default="bearer", server_default="bearer")
    auth_header: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    auth_prefix: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    create_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    edit_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    query_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    model_routes_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    api_key_ciphertext: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_key_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_per_image_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    health_status: Mapped[str] = mapped_column(String(20), default="healthy", server_default="healthy")
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    last_probe_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_probe_ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    last_probe_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageLogicalModel(Base):
    """站内逻辑模型及其可用上游绑定。主键沿用模型名，兼容旧客户端。"""

    __tablename__ = "image_logical_models"

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    nickname: Mapped[str] = mapped_column(String(120), default="", server_default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    bindings_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    capabilities_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    fallback_chain_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    base_points: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageBillingEntry(Base):
    """管理员人工录入的生图供应商月账单。"""

    __tablename__ = "image_billing_entries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    channel_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    channel_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    reference: Mapped[str] = mapped_column(String(240), default="", server_default="")
    created_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImagePointsRule(Base):
    """生图积分开关、默认积分与画质倍率。"""

    __tablename__ = "image_points_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    default_base_points: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    quality_multipliers_json: Mapped[str] = mapped_column(Text, default='{"auto":100,"low":50,"medium":100,"high":200}', server_default='{"auto":100,"low":50,"medium":100,"high":200}')
    updated_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImagePointAccount(Base):
    """用户生图积分余额。"""

    __tablename__ = "image_point_accounts"

    owner_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    balance: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImagePointTransaction(Base):
    """生图积分的预扣、退款和人工赠送账本。"""

    __tablename__ = "image_point_transactions"
    __table_args__ = (UniqueConstraint("transaction_key", name="uq_image_point_transaction_key"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transaction_key: Mapped[str] = mapped_column(String(160), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", server_default="")
    created_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImagePreset(Base):
    """用户保存的生图参数模板，不保存历史图片。"""

    __tablename__ = "image_presets"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_image_preset_owner_name"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    negative_prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    model: Mapped[str] = mapped_column(String(200), default="", server_default="")
    size: Mapped[str] = mapped_column(String(32), default="1:1", server_default="1:1")
    quality: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")
    output_format: Mapped[str] = mapped_column(String(8), default="png", server_default="png")
    count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageJob(Base):
    """用户可见的生图任务；实际执行由 image_studio 的后台线程完成。"""

    __tablename__ = "image_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(160), default="", server_default="", index=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", server_default="queued", index=True)
    prompt: Mapped[str] = mapped_column(Text)
    negative_prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    params_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    provider: Mapped[str] = mapped_column(String(32), default="fake", server_default="fake")
    channel_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    logical_model_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    model: Mapped[str] = mapped_column(String(200), default="temu-box-demo", server_default="temu-box-demo")
    requested_images: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    progress: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    lease_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    retry_of_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImageAsset(Base):
    """已转存到本地数据目录的生图结果。"""

    __tablename__ = "image_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(1024), unique=True)
    mime: Mapped[str] = mapped_column(String(64), default="image/png", server_default="image/png")
    bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actual_params_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    revised_prompt: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImageUpload(Base):
    """用户上传的参考图 / 遮罩临时对象。"""

    __tablename__ = "image_uploads"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(1024), unique=True)
    mime: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    filename: Mapped[str] = mapped_column(String(255), default="reference.png", server_default="reference.png")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImageMaterial(Base):
    """用户的持久化生图素材，生成结果会复制到独立对象。"""

    __tablename__ = "image_materials"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(1024), unique=True)
    source_asset_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    source_job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    mime: Mapped[str] = mapped_column(String(64), default="image/png", server_default="image/png")
    bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    filename: Mapped[str] = mapped_column(String(255), default="material.png", server_default="material.png")
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImageJobAttempt(Base):
    """一次真实上游调用的不可覆盖记录。"""

    __tablename__ = "image_job_attempts"
    __table_args__ = (UniqueConstraint("job_id", "attempt_no", name="uq_image_job_attempt_no"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="running", server_default="running", index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    channel_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    provider_task_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    next_poll_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    request_fingerprint: Mapped[str] = mapped_column(String(128), default="", server_default="")
    last_upstream_status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageJobOutput(Base):
    """单次请求中的图片槽位，用于记录逐张执行状态和部分成功。"""

    __tablename__ = "image_job_outputs"
    __table_args__ = (UniqueConstraint("job_id", "request_index", name="uq_image_job_output_slot"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    request_index: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", server_default="pending", index=True)
    asset_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageJobPreview(Base):
    """运行中任务的临时生成预览；任务结束后不保留。"""

    __tablename__ = "image_job_previews"
    __table_args__ = (UniqueConstraint("job_id", "request_index", name="uq_image_job_preview_slot"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    request_index: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime: Mapped[str] = mapped_column(String(64), default="image/webp", server_default="image/webp")
    bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    partial_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageJobBatch(Base):
    """持久化多提示词批次。"""

    __tablename__ = "image_job_batches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(160), default="", server_default="")
    status: Mapped[str] = mapped_column(String(24), default="active", server_default="active", index=True)
    prompts_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    params_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    prompt_counts_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    next_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_jobs: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    completed_jobs: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageEcomProject(Base):
    """电商套图项目：保存商品、风格锁和整套生成快照。"""

    __tablename__ = "image_ecom_projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(160), default="", server_default="", index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    platform: Mapped[str] = mapped_column(String(40), default="", server_default="")
    category: Mapped[str] = mapped_column(String(80), default="", server_default="")
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    product_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    style_lock_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    style_lock_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    package_key: Mapped[str] = mapped_column(String(64), default="", server_default="")
    params_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    status: Mapped[str] = mapped_column(String(24), default="creating", server_default="creating", index=True)
    batch_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class ImageEcomSlot(Base):
    """电商套图的单个图片槽位，绑定到一个普通生图任务。"""

    __tablename__ = "image_ecom_slots"
    __table_args__ = (UniqueConstraint("project_id", "slot_key", name="uq_image_ecom_slot_project_key"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    slot_key: Mapped[str] = mapped_column(String(80), nullable=False)
    section: Mapped[str] = mapped_column(String(24), default="hero", server_default="hero")
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    template_id: Mapped[str] = mapped_column(String(80), nullable=False)
    template_name: Mapped[str] = mapped_column(String(160), nullable=False)
    template_version: Mapped[str] = mapped_column(String(32), default="", server_default="")
    variant: Mapped[str] = mapped_column(String(80), default="", server_default="")
    size: Mapped[str] = mapped_column(String(32), default="1:1", server_default="1:1")
    candidate_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    use_reference: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    compiled_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    negative_prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    render_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    selected_asset_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImageEcomStylePreset(Base):
    """可跨项目复用的 Campaign Style Lock。"""

    __tablename__ = "image_ecom_style_presets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    style_lock_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ImageEcomProductArchive(Base):
    """可复用的商品资料档案；参考图仍按上传对象归属校验。"""

    __tablename__ = "image_ecom_product_archives"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    platform: Mapped[str] = mapped_column(String(40), default="", server_default="")
    category: Mapped[str] = mapped_column(String(80), default="", server_default="")
    copy_language: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")
    product_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    references_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ImageBrandAsset(Base):
    """用户级品牌资产：Logo、字体与图标素材。"""

    __tablename__ = "image_brand_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), default="", server_default="")
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime: Mapped[str] = mapped_column(String(64), nullable=False)
    bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ImageEcomAssistTask(Base):
    """电商 AI 商品识别 / 套图策划后台任务。"""

    __tablename__ = "image_ecom_assist_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued", index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="", server_default="")
    error_code: Mapped[str] = mapped_column(String(80), default="", server_default="")
    error_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class PermissionGroup(Base):
    """全局共享的权限组快照；套用时复制到用户，不建立实时绑定。"""

    __tablename__ = "permission_groups"
    __table_args__ = (UniqueConstraint("name", name="uq_permission_groups_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(240), default="", server_default="")
    permissions_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    created_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Company(Base):
    """公司分组（数据域）。

    用户绑定公司后只能访问本公司的业务数据；业务配置（品类 / 区域 / 成本参数）
    与业务数据（库存 / 任务 / 头程名单）都将按 `company_id` 隔离。
    当前阶段只建立公司与用户绑定关系，业务表关联在后续阶段接入。
    """

    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 英文短码：用于未来按公司分目录存文件，也便于日志与排障
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    # active = 可用；disabled = 停用（停用后其下用户无法访问业务数据）
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    # 新账号默认归属的公司（同一时间只有一家为 True）。
    # 注意与「升级锚点」区分：锚点是 code=default 那家，承载升级前的历史数据，
    # 代号被锁定；默认公司只决定新账号落到哪家，管理员可以随时改。
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    # 公司库存解析档案；NULL = 尚未启用（如壹珅的新库存逻辑）。
    inventory_profile: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, default=None, server_default=None)
    # 当前仅升级锚点公司（淼龙）已确定业务档案；空字符串表示规则待定。
    business_profile: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    business_set_types: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


# 默认公司：升级时把既有数据全部归到这里，保证行为与升级前一致
DEFAULT_COMPANY_CODE = "default"
DEFAULT_COMPANY_NAME = "默认公司"
# 系统级设置（运维开关、一次性标记）统一挂在这个虚拟公司下：
# 它们不属于任何一家公司，也不随公司切换而变。
SYSTEM_COMPANY_ID = 0


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    role: Mapped[str] = mapped_column(String(20), default="user")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # 所属公司（数据域）：普通用户只能访问本公司的业务数据；NULL = 未分配（业务数据为空）
    company_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    # 店铺管理模块准入（管理员逐个开启；关闭时前端隐藏入口且接口 403）
    store_access: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    # 一级模块权限（JSON 数组）：orders/inventory/activities/tasks/store
    modules: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # 店铺管理下的二级模块（JSON 数组）：goods/create/kefu/actions
    store_modules: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # 后台管理权限（JSON 数组）：monitoring/tasks/inventory/...，见 permissions.ADMIN_MODULES。
    # 空数组 = 没有任何后台权限（后台默认只属于 role=admin，不能给默认值兜底）。
    admin_modules: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TemuSession(Base):
    """用户与 Temu 店铺的一对一会话绑定（一用户一店铺，退出即解绑）。"""

    __tablename__ = "temu_sessions"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 账号原文（用于重新登录与 bridge 调用；密码永不入库，除非用户勾选「记住密码」）
    account: Mapped[str] = mapped_column(String(160), default="")
    # sha1(小写账号) 前 16 位：用于"同一账号全系统只能有一个活跃会话"的唯一校验
    account_hash: Mapped[str] = mapped_column(String(40), index=True, default="")
    account_masked: Mapped[str] = mapped_column(String(120), default="")
    mall_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    mall_name: Mapped[str] = mapped_column(String(120), default="")
    # 登录时抓到的店铺列表（JSON），前端多店铺时用于选择
    mall_list: Mapped[str] = mapped_column(Text, default="[]")
    # logged_out | logging_in | active | invalid | cooldown
    status: Mapped[str] = mapped_column(String(24), default="logged_out", server_default="logged_out")
    remember: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str] = mapped_column(String(40), default="")
    last_error: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TemuStoreAccount(Base):
    """用户保存的店铺账号库（可多个）。

    与 `temu_sessions` 的区别：sessions 是「此刻正在操作的唯一店铺」，
    这里是「记住的账号密码清单」，切换店铺时从这里取凭据重新登录。
    """

    __tablename__ = "temu_store_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    account: Mapped[str] = mapped_column(String(160), default="")
    account_hash: Mapped[str] = mapped_column(String(40), index=True, default="")
    account_masked: Mapped[str] = mapped_column(String(120), default="")
    label: Mapped[str] = mapped_column(String(120), default="")
    mall_name: Mapped[str] = mapped_column(String(120), default="")
    ciphertext: Mapped[str] = mapped_column(Text, default="")
    key_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TemuCredential(Base):
    """勾选「记住密码」时保存的 Temu 账号凭据（AES-GCM 密文，密钥来自 CREDENTIAL_KEY）。"""

    __tablename__ = "temu_credentials"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account: Mapped[str] = mapped_column(String(160), default="")
    ciphertext: Mapped[str] = mapped_column(Text, default="")
    key_version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TemuLoginLog(Base):
    """店铺登录/退出/失效事件（用户自助排障 + 管理员审计）。"""

    __tablename__ = "temu_login_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    account_masked: Mapped[str] = mapped_column(String(120), default="")
    action: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(40), default="")
    message: Mapped[str] = mapped_column(String(255), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class TemuKefuBatch(Base):
    """客服写操作的批量任务：一批编号、一个工具、一次确认。

    执行在后台线程里串行进行（每个编号 = 查商品 + 拦截检查 + 提交），
    前端轮询本表与关联的 temu_kefu_actions 取进度。
    """

    __tablename__ = "temu_kefu_batches"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    account_masked: Mapped[str] = mapped_column(String(120), default="")
    tool_id: Mapped[str] = mapped_column(String(32), default="")
    tool_name: Mapped[str] = mapped_column(String(80), default="")
    data_type_name: Mapped[str] = mapped_column(String(8), default="SKC")
    reason_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reason_detail: Mapped[str] = mapped_column(String(255), default="")
    # queued | running | done | cancelled | failed
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    succeeded: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TemuKefuAction(Base):
    """客服写操作的事务记录：预览（preview）→ 确认（sent）→ 回执（replied）。

    核心不变量：**拦截检查（preIntercept）有状态，同一商品只能成功一次**。
    所以创建时一次性完成 queryProduct + preIntercept + 组装 content，全部落库；
    确认阶段只发送已存的 request_body，绝不重新拦截。
    """

    __tablename__ = "temu_kefu_actions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    # 批量执行的归属（单条操作为 NULL）
    batch_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    account_masked: Mapped[str] = mapped_column(String(120), default="")
    tool_id: Mapped[str] = mapped_column(String(32), default="")
    tool_name: Mapped[str] = mapped_column(String(80), default="")
    # 1=SKC 2=SKU 5=SPU
    data_type: Mapped[int] = mapped_column(Integer, default=1)
    data_type_name: Mapped[str] = mapped_column(String(8), default="SKC")
    data_id: Mapped[str] = mapped_column(String(64), default="")
    reason_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reason_detail: Mapped[str] = mapped_column(String(255), default="")
    # preview | sent | accepted | replied | failed | rejected | retry_pending | unknown
    stage: Mapped[str] = mapped_column(String(20), default="preview", index=True)
    preview: Mapped[str] = mapped_column(Text, default="")
    product_snapshot: Mapped[str] = mapped_column(Text, default="")
    parent_msg_id: Mapped[str] = mapped_column(String(32), default="")
    intercept_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    intercept_message: Mapped[str] = mapped_column(String(255), default="")
    request_body: Mapped[str] = mapped_column(Text, default="")
    response: Mapped[str] = mapped_column(Text, default="")
    msg_id: Mapped[str] = mapped_column(String(32), default="")
    robot_reply: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # 失败自动重试（平台「系统忙碌」属于临时错误）
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class AppSetting(Base):
    """应用设置：成本参数 / 活动设置 / 系统设置 / 品类级 SKC 规则。

    主键是 (company_id, key)：每家公司各有一份自己的设置，互不覆盖。
    """

    __tablename__ = "app_settings"
    company_id: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1")
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    # 注：SQLite 的 BIGINT 主键不会自增，必须用 INTEGER
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    actor_username: Mapped[str] = mapped_column(String(80), default="")
    # 操作者所属公司：审计列表按公司过滤（记录的是「哪家公司的人做的」）
    company_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str] = mapped_column(String(32), default="")
    target_id: Mapped[str] = mapped_column(String(128), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


DEFAULT_SETTINGS = {
    "order": {
        "headcost": {"单品": 5, "4件套": 5, "5件套": 5, "6件套": 5, "8件套": 10, "10件套": 10, "12件套": 15},
        "operation_fee": 7,
        "extra_item_fee": 2,
        "tail_fee": 0,
        "shipping_subsidy": 0,
    },
    "activity": {
        "headcost": 5,
        "operation_fee": 7,
        "uplift_limit": 1,
        "set_prices": {"4": 42, "5": 45, "6": 48, "8": 71, "10": 75, "12": 92},
        "single_tiers": [{"min_price": 0, "profit": 0}],
        "id_profit_rules": [],
        "cost_profit_percent_min": 30,
        "cost_profit_percent_max": None,
        "default_skc_rules": {
            "set_keywords": ["piece", "件套", "套装"],
            "set_mappings": [],
            "single_rules": [{"mode": "last_segment", "delimiter": "-"}],
        },
    },
}


def _json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return default


def _json_value(value: str, default):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _merge_dict(default: dict, value: dict) -> dict:
    merged = deepcopy(default)
    for key, item in value.items():
        if isinstance(item, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dict(merged[key], item)
        else:
            merged[key] = item
    return merged


def _unset_non_anchor_business_profiles(connection) -> None:
    inspector = sa_inspect(connection)
    if not inspector.has_table("companies"):
        return
    archive = "legacy_company_business_profiles_20261214"
    if inspector.has_table(archive):
        return
    connection.execute(text(
        f"CREATE TABLE {archive} AS SELECT id,business_profile,business_set_types "
        "FROM companies WHERE code <> :anchor"
    ), {"anchor": DEFAULT_COMPANY_CODE})
    connection.execute(text(
        "UPDATE companies SET business_profile='',business_set_types='[]' WHERE code <> :anchor"
    ), {"anchor": DEFAULT_COMPANY_CODE})


def _ensure_category_schema() -> None:
    """本地 SQLite 旧库迁移：保留库存 parser profile，移除业务品类维度。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("companies"):
            return
        company_columns = {column["name"] for column in inspector.get_columns("companies")}
        for name, ddl in (
            ("inventory_profile", "VARCHAR(32)"),
            ("business_profile", "VARCHAR(20) NOT NULL DEFAULT ''"),
            ("business_set_types", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if name not in company_columns:
                connection.execute(text(f"ALTER TABLE companies ADD COLUMN {name} {ddl}"))
        _unset_non_anchor_business_profiles(connection)
        if not inspector.has_table("categories"):
            return
        category_columns = {column["name"] for column in inspector.get_columns("categories")}
        required_category_columns = {"company_id", "template_type", "is_default", "inventory_category"}
        if not required_category_columns.issubset(category_columns):
            logger.warning(
                "跳过不完整的历史 categories 表迁移；缺少列：%s",
                ", ".join(sorted(required_category_columns - category_columns)),
            )
            return
        # 旧表档案留存，避免本地测试/升级迁移折叠时丢掉非默认业务配置。
        if not inspector.has_table("legacy_business_categories_20261210"):
            connection.execute(text("CREATE TABLE legacy_business_categories_20261210 AS SELECT * FROM categories"))
        # 淼龙迁移已确定的业务档案；其他公司规则待定，旧配置由完整快照保留。
        connection.execute(text(
            "UPDATE companies SET business_profile=CASE WHEN companies.code='default' THEN COALESCE((SELECT template_type FROM categories c "
            "WHERE c.company_id=companies.id AND c.is_default=1 ORDER BY c.sort_order,c.id LIMIT 1),'set_based') "
            "ELSE '' END, "
            "business_set_types=CASE WHEN companies.code<>'default' THEN '[]' "
            "WHEN COALESCE((SELECT template_type FROM categories c "
            "WHERE c.company_id=companies.id AND c.is_default=1 ORDER BY c.sort_order,c.id LIMIT 1),'set_based')='custom_set' "
            "THEN COALESCE((SELECT NULLIF(set_types,'') FROM categories c WHERE c.company_id=companies.id AND c.is_default=1 "
            "ORDER BY c.sort_order,c.id LIMIT 1),'[]') "
            "WHEN COALESCE((SELECT template_type FROM categories c WHERE c.company_id=companies.id AND c.is_default=1 "
            "ORDER BY c.sort_order,c.id LIMIT 1),'set_based')='no_set' THEN '[]' "
            "ELSE '[4,5,6,8,10,12]' END, "
            "inventory_profile=COALESCE((SELECT NULLIF(inventory_category,'') FROM categories c "
            "WHERE c.company_id=companies.id AND c.is_default=1 ORDER BY c.sort_order,c.id LIMIT 1),inventory_profile)"
        ))
        if inspector.has_table("region_configs") and "category_id" in {c["name"] for c in inspector.get_columns("region_configs")}:
            if not inspector.has_table("legacy_region_configs_20261210"):
                connection.execute(text("CREATE TABLE legacy_region_configs_20261210 AS SELECT * FROM region_configs"))
            connection.execute(text("DROP INDEX IF EXISTS ix_region_configs_company_id"))
            connection.execute(text("DROP INDEX IF EXISTS ix_region_configs_region_id"))
            connection.execute(text("ALTER TABLE region_configs RENAME TO region_configs_legacy_business_category"))
            RegionConfig.__table__.create(connection)
            connection.execute(text(
                "INSERT OR REPLACE INTO region_configs (company_id,region_id,module,strategy,config_json,version,updated_by,updated_at) "
                "SELECT rc.company_id,rc.region_id,rc.module,rc.strategy,rc.config_json,rc.version,rc.updated_by,rc.updated_at "
                "FROM region_configs_legacy_business_category rc JOIN categories c ON c.id=rc.category_id "
                "WHERE c.is_default=1 AND c.company_id=(SELECT id FROM companies WHERE code='default') "
                "ORDER BY c.company_id,c.sort_order,c.id"
            ))
            connection.execute(text("DROP TABLE region_configs_legacy_business_category"))
        for table, model, value_column in (("half_headcost_skus", HalfHeadcostSku, "set_type"), ("weight_headcost_skus", WeightHeadcostSku, "weight_g")):
            if not inspector.has_table(table):
                continue
            cols = {c["name"] for c in inspector.get_columns(table)}
            if "category_id" not in cols:
                continue
            archive = f"legacy_{table}_20261210"
            if not inspector.has_table(archive):
                connection.execute(text(f"CREATE TABLE {archive} AS SELECT * FROM {table}"))
            variants = connection.execute(text(
                f"SELECT c.company_id,h.sku,(COUNT(DISTINCT h.{value_column}) + "
                f"MAX(CASE WHEN h.{value_column} IS NULL THEN 1 ELSE 0 END)) AS variants "
                f"FROM {table} h JOIN categories c ON c.id=h.category_id "
                "WHERE c.is_default=1 AND c.company_id=(SELECT id FROM companies WHERE code='default') GROUP BY c.company_id,h.sku "
                f"HAVING (COUNT(DISTINCT h.{value_column}) + "
                f"MAX(CASE WHEN h.{value_column} IS NULL THEN 1 ELSE 0 END)) > 1 LIMIT 20"
            )).all()
            if variants:
                detail = ", ".join(f"company={row[0]} sku={row[1]} ({row[2]} values)" for row in variants)
                raise RuntimeError(f"公司默认业务档案归并 {table} 检测到冲突，请先确认 SKU 值：{detail}")
            legacy = f"{table}_legacy_business_category"
            connection.execute(text(f"ALTER TABLE {table} RENAME TO {legacy}"))
            model.__table__.create(connection)
            connection.execute(text(
                f"INSERT OR REPLACE INTO {table} (company_id,sku,{value_column},updated_at) "
                f"SELECT c.company_id,h.sku,h.{value_column},h.updated_at FROM {legacy} h "
                "JOIN categories c ON c.id=h.category_id WHERE c.is_default=1 "
                "AND c.company_id=(SELECT id FROM companies WHERE code='default')"
            ))
            connection.execute(text(f"DROP TABLE {legacy}"))
        if inspector.has_table("users") and not inspector.has_table("legacy_users_category_scope_20261210"):
            connection.execute(text("CREATE TABLE legacy_users_category_scope_20261210 AS SELECT * FROM users"))
        if inspector.has_table("activity_jobs") and not inspector.has_table("legacy_activity_jobs_categories_20261210"):
            connection.execute(text("CREATE TABLE legacy_activity_jobs_categories_20261210 AS SELECT * FROM activity_jobs"))
        if inspector.has_table("users") and "categories" in {c["name"] for c in inspector.get_columns("users")}:
            connection.execute(text("ALTER TABLE users DROP COLUMN categories"))
        if inspector.has_table("activity_jobs"):
            columns = {c["name"] for c in inspector.get_columns("activity_jobs")}
            for name in ("category_code", "category_name"):
                if name in columns:
                    connection.execute(text(f"ALTER TABLE activity_jobs DROP COLUMN {name}"))
        if inspector.has_table("app_settings"):
            if not inspector.has_table("legacy_activity_skc_rules_20261214"):
                connection.execute(text(
                    "CREATE TABLE legacy_activity_skc_rules_20261214 AS "
                    "SELECT * FROM app_settings WHERE key LIKE 'activity_skc_rules:%'"
                ))
            connection.execute(text(
                "INSERT OR REPLACE INTO app_settings(company_id,key,value,updated_at) "
                "SELECT c.company_id,'activity_skc_rules',s.value,s.updated_at FROM categories c "
                "JOIN app_settings s ON s.company_id=c.company_id AND s.key=('activity_skc_rules:' || c.code) "
                "WHERE c.is_default=1 AND c.company_id=(SELECT id FROM companies WHERE code='default')"
            ))
            connection.execute(text("DELETE FROM app_settings WHERE key LIKE 'activity_skc_rules:%'"))
        if inspector.has_table("permission_groups") and not inspector.has_table("legacy_permission_groups_categories_20261210"):
            connection.execute(text("CREATE TABLE legacy_permission_groups_categories_20261210 AS SELECT * FROM permission_groups"))
            rows = connection.execute(text("SELECT id,permissions_json FROM permission_groups")).all()
            for row_id, raw in rows:
                try:
                    permissions = json.loads(raw or "{}")
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(permissions, dict) and "categories" in permissions:
                    permissions.pop("categories", None)
                    connection.execute(text("UPDATE permission_groups SET permissions_json=:value WHERE id=:id"), {"value": json.dumps(permissions, ensure_ascii=False), "id": row_id})
        connection.execute(text("DROP TABLE categories"))
        _unset_non_anchor_business_profiles(connection)


def _ensure_region_company_scope_schema(target_engine=None) -> None:
    """本地旧 SQLite：区域 code 从全局唯一迁移为公司内唯一。"""
    target = target_engine or engine
    if target.dialect.name != "sqlite":
        return
    with target.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("regions"):
            return
        indexes = inspector.get_indexes("regions") or []
        constraints = inspector.get_unique_constraints("regions") or []
        has_company_code_unique = any(
            set(item.get("column_names") or []) == {"company_id", "code"}
            for item in [*indexes, *constraints]
        )
        legacy_unique = next(
            (
                item for item in indexes
                if item.get("name") == "ix_regions_code" and item.get("unique")
            ),
            None,
        )
        if legacy_unique:
            connection.execute(text("DROP INDEX ix_regions_code"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_regions_code ON regions (code)"))
        if not has_company_code_unique:
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_regions_company_code "
                "ON regions (company_id, code)"
            ))


def _ensure_user_schema() -> None:
    """为本地 create_all 环境中的旧 SQLite users 表补列；生产由 Alembic 迁移负责。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("users"):
            return
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "note" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN note TEXT NOT NULL DEFAULT ''"))
        if "store_access" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN store_access BOOLEAN NOT NULL DEFAULT 0"))
        if "modules" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN modules TEXT NOT NULL DEFAULT '[]'"))
        if "store_modules" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN store_modules TEXT NOT NULL DEFAULT '[]'"))


def _ensure_inventory_item_schema() -> None:
    """为 inventory_items 补后加的列（本地 create_all 环境；生产由 Alembic 负责）。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("inventory_items"):
            return
        columns = {c["name"] for c in inspector.get_columns("inventory_items")}
        if "manual_combo" not in columns:
            connection.execute(text("ALTER TABLE inventory_items ADD COLUMN manual_combo TEXT NOT NULL DEFAULT ''"))


def _rebuild_table_if_pk_differs(
    table: str,
    create_sql: str,
    copy_columns: list[str],
    expected_pk: list[str],
    extra_columns: Optional[dict] = None,
) -> None:
    """主键变化时整表重建（SQLite 无法原地改主键）。

    `extra_columns` 用于给旧表补出新增列（如 company_id）后再复制。
    幂等：主键已符合预期时直接返回。生产由 Alembic 负责，这里是本地/测试库兜底。
    """
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table(table):
            return
        actual_columns = [c["name"] for c in inspector.get_columns(table)]
        actual_pk = list(inspector.get_pk_constraint(table).get("constrained_columns") or [])
        if actual_pk == expected_pk:
            return
        backup = f"{table}_legacy"
        connection.execute(text(f"DROP TABLE IF EXISTS {backup}"))
        connection.execute(text(f"ALTER TABLE {table} RENAME TO {backup}"))
        connection.execute(text(create_sql))
        # 旧表可能缺新增列：先补齐再按公共列复制，缺失的一律用默认值
        for name, ddl in (extra_columns or {}).items():
            if name not in actual_columns:
                connection.execute(text(f"ALTER TABLE {backup} ADD COLUMN {ddl}"))
        common = [c for c in copy_columns if c in actual_columns]
        columns = ", ".join(common)
        connection.execute(text(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {backup}"))
        connection.execute(text(f"DROP TABLE {backup}"))
        logger.info("已重建 %s（主键改为 %s）", table, ", ".join(expected_pk))


def _ensure_inventory_company_schema() -> None:
    """把库存三张表升级为按公司隔离的结构（本地/测试库兜底）。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if inspector.has_table("inventory_versions"):
            columns = {c["name"] for c in inspector.get_columns("inventory_versions")}
            if "company_id" not in columns:
                connection.execute(text("ALTER TABLE inventory_versions ADD COLUMN company_id INTEGER NOT NULL DEFAULT 1"))
                connection.execute(text("CREATE INDEX IF NOT EXISTS ix_inventory_versions_company_id ON inventory_versions (company_id)"))

    _rebuild_table_if_pk_differs(
        "inventory_items",
        "CREATE TABLE inventory_items ("
        "company_id INTEGER NOT NULL DEFAULT 1, "
        "sku VARCHAR(255) NOT NULL, "
        "price FLOAT, "
        "set_type VARCHAR(64), "
        "source_sheet VARCHAR(255), "
        "source_row INTEGER, "
        "source_column INTEGER, "
        "inventory_version_id INTEGER, "
        "manual_combo BOOLEAN NOT NULL DEFAULT 0, "
        "updated_at DATETIME, "
        "PRIMARY KEY (company_id, sku))",
        ["company_id", "sku", "price", "set_type", "source_sheet",
         "source_row", "source_column", "inventory_version_id", "manual_combo", "updated_at"],
        ["company_id", "sku"],
        extra_columns={"company_id": "INTEGER NOT NULL DEFAULT 1"},
    )

    _rebuild_table_if_pk_differs(
        "inventory_exclusions",
        "CREATE TABLE inventory_exclusions ("
        "company_id INTEGER NOT NULL DEFAULT 1, "
        "sku VARCHAR(255) NOT NULL, "
        "created_at DATETIME, "
        "PRIMARY KEY (company_id, sku))",
        ["company_id", "sku", "created_at"],
        ["company_id", "sku"],
        extra_columns={"company_id": "INTEGER NOT NULL DEFAULT 1"},
    )


def _ensure_inventory_business_profile_schema() -> None:
    """在 SQLite 中把库存 (company,sku,profile) 折叠为 (company,sku)。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("inventory_items"):
            return
        columns = {column["name"] for column in inspector.get_columns("inventory_items")}
        if "category" not in columns:
            return
        pk = inspector.get_pk_constraint("inventory_items").get("constrained_columns") or []
        if list(pk) == ["company_id", "sku"]:
            return
        if not inspector.has_table("legacy_inventory_items_20261210"):
            connection.execute(text("CREATE TABLE legacy_inventory_items_20261210 AS SELECT * FROM inventory_items"))
        rows = connection.execute(text(
            "SELECT i.company_id,i.sku,i.price,i.set_type,i.source_sheet,i.source_row,i.source_column,i.inventory_version_id,i.category,i.manual_combo,i.updated_at "
            "FROM inventory_items i LEFT JOIN companies c ON c.id=i.company_id "
            "WHERE i.category=COALESCE(NULLIF(c.inventory_profile,''),i.category) ORDER BY i.company_id,i.sku"
        )).all()
        chosen: dict[tuple[int, str], tuple] = {}
        conflicts: list[tuple[int, str]] = []
        for row in rows:
            key = (int(row[0]), str(row[1]))
            value = tuple(row[2:])
            if key in chosen and chosen[key][:5] != value[:5]:
                conflicts.append(key)
            else:
                chosen.setdefault(key, value)
        if conflicts:
            details = ", ".join(f"company={cid} sku={sku}" for cid, sku in conflicts[:20])
            raise RuntimeError(f"公司库存 profile 合并发现 SKU 冲突：{details}")
        connection.execute(text("DROP INDEX IF EXISTS ix_inventory_items_company_id"))
        connection.execute(text("DROP INDEX IF EXISTS ix_inventory_items_category"))
        connection.execute(text("ALTER TABLE inventory_items RENAME TO inventory_items_legacy_profile"))
        InventoryItem.__table__.create(connection)
        for (cid, sku), value in chosen.items():
            connection.execute(text(
                "INSERT INTO inventory_items (company_id,sku,price,set_type,source_sheet,source_row,source_column,inventory_version_id,manual_combo,updated_at) "
                "VALUES (:cid,:sku,:price,:set_type,:sheet,:row,:column,:version,:manual,:updated)"
            ), {"cid": cid, "sku": sku, "price": value[0], "set_type": value[1], "sheet": value[2], "row": value[3], "column": value[4], "version": value[5], "manual": value[7], "updated": value[8]})
        connection.execute(text("DROP TABLE inventory_items_legacy_profile"))


def _ensure_template_schema() -> None:
    """为 product_form_templates 补 account_hash（模板与店铺绑定）。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("product_form_templates"):
            return
        columns = {c["name"] for c in inspector.get_columns("product_form_templates")}
        if "account_hash" not in columns:
            connection.execute(text("ALTER TABLE product_form_templates ADD COLUMN account_hash VARCHAR(40) NOT NULL DEFAULT ''"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_product_form_templates_account_hash ON product_form_templates (account_hash)"))


def _ensure_temu_schema() -> None:
    """为本地 create_all 环境的旧 SQLite 补列；生产由 Alembic 负责。"""
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("temu_kefu_actions"):
            return
        columns = {column["name"] for column in inspector.get_columns("temu_kefu_actions")}
        if "batch_id" not in columns:
            connection.execute(text("ALTER TABLE temu_kefu_actions ADD COLUMN batch_id VARCHAR(64)"))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_temu_kefu_actions_batch_id ON temu_kefu_actions (batch_id)"
            ))
        if "retry_count" not in columns:
            connection.execute(text(
                "ALTER TABLE temu_kefu_actions ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0"
            ))
        if "next_retry_at" not in columns:
            connection.execute(text("ALTER TABLE temu_kefu_actions ADD COLUMN next_retry_at DATETIME"))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_temu_kefu_actions_next_retry_at ON temu_kefu_actions (next_retry_at)"
            ))


def _safe_add_column_sql(table_name: str, column) -> Optional[str]:
    """把一列翻译成可在 SQLite/PostgreSQL 上安全执行的 ADD COLUMN。

    只处理「新增普通列」；主键、唯一列、无默认值的 NOT NULL 一律跳过，
    这些属于结构性变更，交给 Alembic。
    """
    if column.primary_key or column.unique:
        return None
    try:
        type_sql = column.type.compile(engine.dialect)
    except Exception:  # noqa: BLE001 - 方言编译不了就不补
        return None

    default = column.server_default
    default_sql = ""
    if default is not None:
        arg = getattr(default, "arg", None)
        if isinstance(arg, str):
            value = arg.strip()
            if value.upper() in {"CURRENT_TIMESTAMP", "NULL"} or value.startswith(("'", '"')):
                default_sql = f"DEFAULT {value}"
            else:
                default_sql = "DEFAULT '" + arg.replace("'", "''") + "'"
        elif isinstance(arg, (int, float)):
            default_sql = f"DEFAULT {arg}"
        elif isinstance(arg, bool):
            default_sql = f"DEFAULT {int(arg)}"

    if not column.nullable:
        if not default_sql:
            # 没有默认值的 NOT NULL 无法直接加列，用类型兜底值
            fallback = {"TEXT": "''", "VARCHAR": "''", "BOOLEAN": "0", "INTEGER": "0", "FLOAT": "0"}
            for prefix, value in fallback.items():
                if type_sql.upper().startswith(prefix):
                    default_sql = f"DEFAULT {value}"
                    break
            else:
                return None      # DATETIME 之类没有安全兜底，跳过
        return f"ALTER TABLE {table_name} ADD COLUMN {column.name} {type_sql} {default_sql} NOT NULL".replace("  ", " ")

    parts = [f"ALTER TABLE {table_name} ADD COLUMN {column.name} {type_sql}"]
    if default_sql:
        parts.append(default_sql)
    return " ".join(parts)


def _ensure_all_columns() -> None:
    """通用补列器：对比模型与实际表结构，补齐 CREATE TABLE 之后新增的列。

    解决「create_all 不给已有表加列」这个反复踩的问题——
    以后给模型加字段不用再逐个写补列函数。

    只加不删、不改类型、不加约束；做不到的情况打日志跳过，交给 Alembic。
    """
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        existing = set(inspector.get_table_names())
        added = 0
        for table_name, table in Base.metadata.tables.items():
            if table_name not in existing:
                continue
            actual = {c["name"] for c in inspector.get_columns(table_name)}
            missing = [c for c in table.columns if c.name not in actual]
            for column in missing:
                ddl = _safe_add_column_sql(table_name, column)
                if not ddl:
                    logger.warning("跳过补列 %s.%s（需要 Alembic 处理）", table_name, column.name)
                    continue
                try:
                    connection.execute(text(ddl))
                    logger.info("已补列 %s.%s", table_name, column.name)
                    added += 1
                except Exception:  # noqa: BLE001 - 单列失败不影响其它列
                    logger.warning("补列失败 %s.%s", table_name, column.name, exc_info=True)
        if added:
            logger.info("本地补列完成：共 %s 列", added)


def _ensure_feishu_table_view_schema() -> None:
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if "feishu_table_sources" not in inspector.get_table_names():
            return
        existing = {column["name"] for column in inspector.get_columns("feishu_table_sources")}
        if "use_view" in existing:
            return
        ddl = _safe_add_column_sql("feishu_table_sources", FeishuTableSource.__table__.c.use_view)
        if not ddl:
            return
        connection.execute(text(ddl))
        connection.execute(
            FeishuTableSource.__table__.update()
            .where(FeishuTableSource.__table__.c.table_role == "inventory")
            .values(use_view=True)
        )


def init_database() -> None:
    """Schema ownership:
    - Production (Docker) sets TEMUBOX_AUTO_CREATE_TABLES=0: Alembic owns the
      schema exclusively (`alembic upgrade head` runs before the API starts).
    - Local dev / tests keep the default (create_all) so a fresh SQLite file
      works without running Alembic.
    The legacy JSON seeding below is idempotent and only fills empty tables.
    """
    if os.environ.get("TEMUBOX_AUTO_CREATE_TABLES", "1") != "0":
        Base.metadata.create_all(engine)
        _ensure_category_schema()
        _ensure_region_company_scope_schema()
        _ensure_user_schema()
        _ensure_inventory_item_schema()
        _ensure_template_schema()
        _ensure_temu_schema()
        # 库存表按公司隔离（主键含 company_id），本地旧库需要重建
        _ensure_inventory_company_schema()
        _ensure_inventory_business_profile_schema()
        _ensure_feishu_table_view_schema()
        # 兜底：模型里新加、但上面几个函数没覆盖到的列
        _ensure_all_columns()
    # 公司分组：确保默认公司存在，并让未绑定的老用户落到它（单公司时等同于不隔离）
    try:
        # companies.is_default：必须在 ensure_default_company 之前补好（它要写这一列）
        ensure_company_flag_schema()
        ensure_default_company()
        ensure_company_primary_regions()
        # app_settings 的主键升级依赖默认公司 id，放在其后
        _ensure_app_settings_schema()
        # 旧版全局业务文件（库存表/缓存/头程名单）迁到默认公司目录，幂等
        ensure_company_files()
        # 库存管理拆出两个细分权限：老授权补齐，幂等
        backfill_inventory_submodules()
    except Exception:  # noqa: BLE001 - 生产由 Alembic 建表，这里失败不阻断启动
        logger.warning("初始化默认公司失败，请确认 companies 表已由迁移创建", exc_info=True)
    with SessionLocal.begin() as session:
        # 首次建库的播种数据统一落在默认公司下
        cid = _company_or_default(session, None)
        if session.scalar(select(InventoryItem.sku).limit(1)) is None:
            cache = _json(PRICE_CACHE_PATH, {})
            catalog = cache.get("catalog", {}) if isinstance(cache, dict) else {}
            signature = cache.get("signature", {}) if isinstance(cache, dict) else {}
            if catalog:
                version = InventoryVersion(
                    source_path=str(signature.get("path", "legacy price_cache.json")),
                    file_size=int(signature.get("size", 0)),
                    mtime_ns=int(signature.get("mtime_ns", 0)),
                    parser_version=int(signature.get("parser_version", 0)),
                    sku_count=len(catalog),
                    is_current=True,
                )
                session.add(version)
                session.flush()
                for sku, item in catalog.items():
                    session.add(InventoryItem(inventory_version_id=version.id, sku=sku, **{
                        key: item.get(key) for key in ("price", "set_type", "source_sheet", "source_row", "source_column")
                    }))
        if session.scalar(select(HalfHeadcostSku.sku).limit(1)) is None:
            legacy = _json(HALF_HEADCOST_PATH, {})
            values = legacy.get("sku_types", legacy) if isinstance(legacy, dict) else {}
            if values:
                for sku, set_type in values.items():
                    session.add(HalfHeadcostSku(company_id=cid, sku=str(sku), set_type=str(set_type)))
        if session.scalar(select(TaskRecord.id).limit(1)) is None:
            for metadata_path in TASKS_DIR.glob("*/task.json"):
                payload = _json(metadata_path, None)
                if isinstance(payload, dict) and payload.get("id"):
                    session.add(TaskRecord(id=payload["id"], status=payload.get("status", "unknown"), created_at=payload.get("created_at", ""), payload=json.dumps(payload, ensure_ascii=False)))
        if session.scalar(select(AppSetting.key).where(AppSetting.company_id == cid).limit(1)) is None:
            for key, value in DEFAULT_SETTINGS.items():
                session.add(AppSetting(company_id=cid, key=key, value=json.dumps(value, ensure_ascii=False)))
        if _setting_row(session, cid, "activity_skc_rules") is None:
            activity_row = _setting_row(session, cid, "activity")
            activity_settings = _json_value(activity_row.value, {}) if activity_row else {}
            rules = activity_settings.get("default_skc_rules", DEFAULT_SETTINGS["activity"]["default_skc_rules"])
            session.add(AppSetting(company_id=cid, key="activity_skc_rules", value=json.dumps(rules, ensure_ascii=False)))
        profile = session.get(Company, cid)
        if profile and profile.code == DEFAULT_COMPANY_CODE and profile.business_profile:
            if session.scalar(select(Region.id).where(Region.company_id == cid).limit(1)) is None:
                persisted = deepcopy(DEFAULT_SETTINGS)
                for row in session.scalars(select(AppSetting).where(AppSetting.company_id == cid)).all():
                    try:
                        value = json.loads(row.value)
                        if isinstance(value, dict) and row.key in persisted:
                            persisted[row.key] = _merge_dict(persisted[row.key], value)
                    except json.JSONDecodeError:
                        pass
                region = Region(company_id=cid, code="US", name="美国区", currency="CNY", enabled=True, is_default=True, sort_order=10)
                session.add(region)
                session.flush()
                session.add_all([
                    RegionConfig(company_id=cid, region_id=region.id, module="order", strategy="standard_order_v1", config_json=json.dumps(persisted["order"], ensure_ascii=False), version=1),
                    RegionConfig(company_id=cid, region_id=region.id, module="activity", strategy="standard_activity_v1", config_json=json.dumps(persisted["activity"], ensure_ascii=False), version=1),
                ])


@contextmanager
def db_session() -> Iterator:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _category_key(category: Optional[str]) -> str:
    return (category or "A").strip().upper()


def inventory_signature_matches(signature: dict, category: Optional[str] = "A", company_id: Optional[int] = None) -> bool:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        version = session.scalar(select(InventoryVersion).where(InventoryVersion.company_id == cid, InventoryVersion.is_current.is_(True)).order_by(InventoryVersion.id.desc()))
        return bool(version and version.source_path == signature["path"] and version.file_size == signature["size"] and version.mtime_ns == signature["mtime_ns"] and version.parser_version == signature["parser_version"])


def current_inventory_metadata(category: Optional[str] = "A", company_id: Optional[int] = None) -> Optional[dict]:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        version = session.scalar(select(InventoryVersion).where(InventoryVersion.company_id == cid, InventoryVersion.is_current.is_(True)).order_by(InventoryVersion.id.desc()))
        if not version:
            return None
        return {
            "path": version.source_path,
            "size": version.file_size,
            "mtime_ns": version.mtime_ns,
            "parser_version": version.parser_version,
            "sku_count": version.sku_count,
            "created_at": version.created_at,
        }


def invalidate_inventory_catalog(category: Optional[str] = None, company_id: Optional[int] = None) -> None:
    """category 为 None 时清全部类目版本；否则只清该类目。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        statement = session.query(InventoryVersion).filter(InventoryVersion.company_id == cid)
        statement.update({InventoryVersion.is_current: False})


def get_inventory_catalog(category: Optional[str] = "A", company_id: Optional[int] = None) -> dict:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        excluded = set(session.scalars(select(InventoryExclusion.sku).where(InventoryExclusion.company_id == cid)).all())
        rows = session.scalars(select(InventoryItem).where(InventoryItem.company_id == cid)).all()
        return {row.sku: {key2: getattr(row, key2) for key2 in ("sku", "price", "set_type", "source_sheet", "source_row", "source_column", "manual_combo")} for row in rows if row.sku not in excluded}


def _inventory_item_values(row: InventoryItem) -> dict:
    return {key: getattr(row, key) for key in ("sku", "price", "set_type", "source_sheet", "source_row", "source_column", "manual_combo")}


def _update_current_inventory_count(session, category: Optional[str] = None, company_id: Optional[int] = None) -> None:
    session.flush()
    cid = _company_or_default(session, company_id)
    statement = select(InventoryVersion).where(InventoryVersion.company_id == cid, InventoryVersion.is_current.is_(True))
    version = session.scalar(statement.order_by(InventoryVersion.id.desc()))
    if version:
        count_statement = session.query(InventoryItem).filter(InventoryItem.company_id == cid)
        version.sku_count = count_statement.count()


def create_inventory_item(sku: str, price: Optional[float], set_type: str, category: Optional[str] = "A", manual_combo: bool = False, company_id: Optional[int] = None) -> dict:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        if session.get(InventoryItem, (cid, sku)):
            raise ValueError("库存 SKU 已存在")
        session.query(InventoryExclusion).filter(InventoryExclusion.company_id == cid, InventoryExclusion.sku == sku).delete()
        row = InventoryItem(company_id=cid, sku=sku, price=price, set_type=set_type, source_sheet="手动维护", manual_combo=bool(manual_combo))
        session.add(row)
        _update_current_inventory_count(session, key, cid)
        session.flush()
        return _inventory_item_values(row)


def update_inventory_item(old_sku: str, sku: str, price: Optional[float], set_type: str, category: Optional[str] = "A", manual_combo: Optional[bool] = None, company_id: Optional[int] = None) -> Optional[dict]:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(InventoryItem, (cid, old_sku))
        if not row:
            return None
        if sku != old_sku and session.get(InventoryItem, (cid, sku)):
            raise ValueError("库存 SKU 已存在")
        previous_combo = bool(row.manual_combo)
        if sku != old_sku:
            session.delete(row)
            session.flush()
            row = InventoryItem(company_id=cid, sku=sku, manual_combo=previous_combo)
            session.add(row)
        row.price = price
        row.set_type = set_type
        row.source_sheet = "手动维护"
        row.source_row = None
        row.source_column = None
        if manual_combo is not None:
            row.manual_combo = bool(manual_combo)
        row.category = key
        row.inventory_version_id = None
        session.query(InventoryExclusion).filter(InventoryExclusion.company_id == cid, InventoryExclusion.sku.in_([old_sku, sku])).delete(synchronize_session=False)
        _update_current_inventory_count(session, key, cid)
        session.flush()
        return _inventory_item_values(row)


def delete_inventory_item(sku: str, category: Optional[str] = "A", company_id: Optional[int] = None) -> bool:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(InventoryItem, (cid, sku))
        if not row:
            return False
        session.delete(row)
        if not session.get(InventoryExclusion, (cid, sku)):
            session.add(InventoryExclusion(company_id=cid, sku=sku))
        _update_current_inventory_count(session, key, cid)
        return True


def save_inventory_catalog(signature: dict, catalog: dict, category: Optional[str] = "A", company_id: Optional[int] = None) -> None:
    key = _category_key(category)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        session.query(InventoryVersion).filter(InventoryVersion.company_id == cid).update({InventoryVersion.is_current: False})
        # 公司仅有一套库存集：重新上传后清除排除项，再由当前数据重建。
        session.query(InventoryExclusion).filter(InventoryExclusion.company_id == cid).delete(synchronize_session=False)
        version = InventoryVersion(company_id=cid, source_path=signature["path"], file_size=signature["size"], mtime_ns=signature["mtime_ns"], parser_version=signature["parser_version"], sku_count=len(catalog), is_current=True)
        session.add(version)
        session.flush()
        kept_flags = {row.sku: row.manual_combo for row in session.query(InventoryItem.sku, InventoryItem.manual_combo).filter(InventoryItem.company_id == cid).all()}
        session.query(InventoryItem).filter(InventoryItem.company_id == cid).delete(synchronize_session=False)
        for sku, item in catalog.items():
            flag = item.get("manual_combo")
            session.add(InventoryItem(company_id=cid, inventory_version_id=version.id, sku=sku, manual_combo=bool(kept_flags.get(sku)) if flag is None else bool(flag), **{k: item.get(k) for k in ("price", "set_type", "source_sheet", "source_row", "source_column")}))


def _feishu_company_id(company_id: Optional[int]) -> int:
    return int(company_id or 0)


def _feishu_snapshot_dict(row: FeishuInventorySnapshot) -> dict:
    try:
        columns = json.loads(row.columns_json or "[]")
    except (json.JSONDecodeError, TypeError):
        columns = []
    if not isinstance(columns, list):
        columns = []
    return {
        "company_id": row.company_id,
        "source_name": row.source_name or "",
        "node_title": row.node_title or "",
        "columns": [str(column) for column in columns if str(column)],
        "record_count": int(row.record_count or 0),
        "sku_count": int(row.sku_count or 0),
        "synced_at": row.synced_at.isoformat() if row.synced_at else "",
    }


def save_feishu_inventory_snapshot(
    company_id: Optional[int],
    catalog: dict,
    columns: list[str],
    *,
    source_name: str = "SKU基础信息表",
    node_title: str = "",
    record_count: int = 0,
) -> dict:
    cid = _feishu_company_id(company_id)
    now = datetime.now(timezone.utc)
    with db_session() as session:
        snapshot = session.get(FeishuInventorySnapshot, cid)
        if snapshot is None:
            snapshot = FeishuInventorySnapshot(company_id=cid)
            session.add(snapshot)
        snapshot.source_name = source_name or "SKU基础信息表"
        snapshot.node_title = node_title or ""
        snapshot.columns_json = json.dumps(
            [str(column) for column in columns if str(column)],
            ensure_ascii=False,
        )
        snapshot.record_count = int(record_count or 0)
        snapshot.sku_count = len(catalog)
        snapshot.synced_at = now
        session.query(FeishuInventoryItem).filter(
            FeishuInventoryItem.company_id == cid
        ).delete(synchronize_session=False)
        for position, (sku, item) in enumerate(catalog.items()):
            session.add(
                FeishuInventoryItem(
                    company_id=cid,
                    sku=str(sku),
                    position=position,
                    payload_json=json.dumps(item, ensure_ascii=False),
                    updated_at=now,
                )
            )
        session.flush()
        return _feishu_snapshot_dict(snapshot)


def get_feishu_inventory_snapshot(company_id: Optional[int]) -> Optional[dict]:
    cid = _feishu_company_id(company_id)
    with db_session() as session:
        row = session.get(FeishuInventorySnapshot, cid)
        return _feishu_snapshot_dict(row) if row else None


def load_feishu_inventory(company_id: Optional[int]) -> tuple[Optional[dict], dict]:
    cid = _feishu_company_id(company_id)
    with db_session() as session:
        snapshot = session.get(FeishuInventorySnapshot, cid)
        if not snapshot:
            return None, {}
        rows = session.scalars(
            select(FeishuInventoryItem)
            .where(FeishuInventoryItem.company_id == cid)
            .order_by(FeishuInventoryItem.position, FeishuInventoryItem.sku)
        ).all()
        catalog: dict[str, dict] = {}
        for row in rows:
            try:
                item = json.loads(row.payload_json)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(item, dict):
                catalog[row.sku] = item
        return _feishu_snapshot_dict(snapshot), catalog


def delete_feishu_inventory_snapshot(company_id: Optional[int] = None) -> int:
    with db_session() as session:
        query = session.query(FeishuInventoryItem)
        snapshot_query = session.query(FeishuInventorySnapshot)
        if company_id is not None:
            cid = _feishu_company_id(company_id)
            query = query.filter(FeishuInventoryItem.company_id == cid)
            snapshot_query = snapshot_query.filter(FeishuInventorySnapshot.company_id == cid)
        removed = query.delete(synchronize_session=False)
        snapshot_query.delete(synchronize_session=False)
        return int(removed or 0)


def _feishu_table_source_dict(row: FeishuTableSource) -> dict:
    return {
        "id": int(row.id),
        "company_id": int(row.company_id or 0),
        "name": row.name or "",
        "wiki_url": row.wiki_url or "",
        "table_role": row.table_role or "custom",
        "is_primary": (row.table_role or "custom") == "inventory",
        "enabled": bool(row.enabled),
        "use_view": bool(row.use_view),
        "sort_order": int(row.sort_order or 0),
        "last_synced_at": row.last_synced_at.isoformat() if row.last_synced_at else "",
        "last_error": row.last_error or "",
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def list_feishu_table_sources(
    company_id: Optional[int] = None,
    *,
    include_disabled: bool = True,
) -> list[dict]:
    with db_session() as session:
        statement = select(FeishuTableSource).order_by(
            FeishuTableSource.sort_order,
            FeishuTableSource.id,
        )
        if company_id is not None:
            statement = statement.where(FeishuTableSource.company_id == int(company_id))
        if not include_disabled:
            statement = statement.where(FeishuTableSource.enabled.is_(True))
        return [_feishu_table_source_dict(row) for row in session.scalars(statement).all()]


def get_feishu_table_source(source_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(FeishuTableSource, int(source_id))
        return _feishu_table_source_dict(row) if row else None


def get_feishu_primary_table_source(company_id: Optional[int]) -> Optional[dict]:
    if company_id is None:
        return None
    with db_session() as session:
        row = session.scalars(
            select(FeishuTableSource)
            .where(
                FeishuTableSource.company_id == int(company_id),
                FeishuTableSource.table_role == "inventory",
            )
            .order_by(FeishuTableSource.id)
            .limit(1)
        ).first()
        return _feishu_table_source_dict(row) if row else None


def ensure_feishu_primary_table_source(
    company_id: Optional[int],
    wiki_url: str,
    source_name: str,
) -> Optional[dict]:
    if company_id is None:
        return None
    cid = int(company_id)
    now = datetime.now(timezone.utc)
    with db_session() as session:
        existing = session.scalars(
            select(FeishuTableSource)
            .where(
                FeishuTableSource.company_id == cid,
                FeishuTableSource.table_role == "inventory",
            )
            .order_by(FeishuTableSource.id)
            .limit(1)
        ).first()
        if existing:
            if not (existing.wiki_url or "").strip() and (wiki_url or "").strip():
                existing.wiki_url = wiki_url.strip()
                existing.updated_at = now
                session.flush()
            return _feishu_table_source_dict(existing)
        normalized_url = (wiki_url or "").strip()
        if normalized_url:
            same_url = session.scalars(
                select(FeishuTableSource).where(
                    FeishuTableSource.company_id == cid,
                    FeishuTableSource.wiki_url == normalized_url,
                )
            ).first()
            if same_url:
                same_url.table_role = "inventory"
                same_url.use_view = True
                same_url.sort_order = 0
                same_url.updated_at = now
                session.flush()
                return _feishu_table_source_dict(same_url)
        row = FeishuTableSource(
            company_id=cid,
            name=(source_name or "SKU基础信息表").strip() or "SKU基础信息表",
            wiki_url=normalized_url,
            table_role="inventory",
            enabled=True,
            use_view=True,
            sort_order=0,
            last_error="",
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return _feishu_table_source_dict(row)


def create_feishu_table_source(
    company_id: int,
    name: str,
    wiki_url: str,
    *,
    enabled: bool = True,
    use_view: bool = True,
) -> dict:
    cid = int(company_id)
    now = datetime.now(timezone.utc)
    with db_session() as session:
        max_sort = session.scalar(
            select(func.max(FeishuTableSource.sort_order)).where(FeishuTableSource.company_id == cid)
        )
        row = FeishuTableSource(
            company_id=cid,
            name=name,
            wiki_url=wiki_url,
            table_role="custom",
            enabled=bool(enabled),
            use_view=bool(use_view),
            sort_order=int(max_sort or 0) + 10,
            last_error="",
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return _feishu_table_source_dict(row)


def update_feishu_table_source(source_id: int, **fields) -> Optional[dict]:
    allowed = {"name", "wiki_url", "enabled", "use_view", "sort_order", "table_role", "last_synced_at", "last_error"}
    now = datetime.now(timezone.utc)
    with db_session() as session:
        row = session.get(FeishuTableSource, int(source_id))
        if not row:
            return None
        for key, value in fields.items():
            if key in allowed:
                setattr(row, key, value)
        row.updated_at = now
        session.flush()
        return _feishu_table_source_dict(row)


def mark_feishu_table_source_synced(source_id: int) -> None:
    with db_session() as session:
        row = session.get(FeishuTableSource, int(source_id))
        if not row:
            return
        now = datetime.now(timezone.utc)
        row.last_synced_at = now
        row.last_error = ""
        row.updated_at = now


def mark_feishu_table_source_error(source_id: int, error: str) -> None:
    with db_session() as session:
        row = session.get(FeishuTableSource, int(source_id))
        if not row:
            return
        row.last_error = str(error or "")[:2000]
        row.updated_at = datetime.now(timezone.utc)


def delete_feishu_table_source(source_id: int) -> bool:
    with db_session() as session:
        row = session.get(FeishuTableSource, int(source_id))
        if not row:
            return False
        session.query(FeishuTableRecord).filter(
            FeishuTableRecord.source_id == int(source_id)
        ).delete(synchronize_session=False)
        session.query(FeishuTableSnapshot).filter(
            FeishuTableSnapshot.source_id == int(source_id)
        ).delete(synchronize_session=False)
        session.delete(row)
        return True


def _feishu_table_snapshot_dict(row: FeishuTableSnapshot) -> dict:
    try:
        columns = json.loads(row.columns_json or "[]")
    except (json.JSONDecodeError, TypeError):
        columns = []
    if not isinstance(columns, list):
        columns = []
    return {
        "source_id": int(row.source_id),
        "company_id": int(row.company_id or 0),
        "node_title": row.node_title or "",
        "columns": [str(column) for column in columns if str(column)],
        "record_count": int(row.record_count or 0),
        "synced_at": row.synced_at.isoformat() if row.synced_at else "",
    }


def save_feishu_table_snapshot(
    source_id: int,
    company_id: int,
    records: list[dict],
    columns: list[str],
    *,
    node_title: str = "",
    record_count: int = 0,
) -> dict:
    sid = int(source_id)
    cid = int(company_id)
    now = datetime.now(timezone.utc)
    with db_session() as session:
        snapshot = session.get(FeishuTableSnapshot, sid)
        if snapshot is None:
            snapshot = FeishuTableSnapshot(source_id=sid, company_id=cid)
            session.add(snapshot)
        snapshot.company_id = cid
        snapshot.node_title = (node_title or "")[:255]
        snapshot.columns_json = json.dumps(
            [str(column) for column in columns if str(column)],
            ensure_ascii=False,
        )
        snapshot.record_count = int(record_count or len(records))
        snapshot.synced_at = now
        session.query(FeishuTableRecord).filter(
            FeishuTableRecord.source_id == sid
        ).delete(synchronize_session=False)
        for position, record in enumerate(records):
            record_id = str(record.get("record_id") or f"row-{position + 1}")[:255]
            session.add(
                FeishuTableRecord(
                    source_id=sid,
                    record_id=record_id,
                    position=position,
                    payload_json=json.dumps(record, ensure_ascii=False),
                    updated_at=now,
                )
            )
        session.flush()
        return _feishu_table_snapshot_dict(snapshot)


def get_feishu_table_snapshot(source_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(FeishuTableSnapshot, int(source_id))
        return _feishu_table_snapshot_dict(row) if row else None


def get_feishu_table_snapshots(source_ids: list[int]) -> dict[int, dict]:
    ids = [int(source_id) for source_id in source_ids]
    if not ids:
        return {}
    with db_session() as session:
        rows = session.scalars(
            select(FeishuTableSnapshot).where(FeishuTableSnapshot.source_id.in_(ids))
        ).all()
        return {
            int(row.source_id): _feishu_table_snapshot_dict(row)
            for row in rows
        }


def load_feishu_table_records(source_id: int) -> list[dict]:
    with db_session() as session:
        rows = session.scalars(
            select(FeishuTableRecord)
            .where(FeishuTableRecord.source_id == int(source_id))
            .order_by(FeishuTableRecord.position, FeishuTableRecord.record_id)
        ).all()
        records = []
        for row in rows:
            try:
                payload = json.loads(row.payload_json or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(payload, dict):
                payload.setdefault("record_id", row.record_id)
                records.append(payload)
        return records


def delete_feishu_table_snapshot(source_id: int) -> None:
    with db_session() as session:
        session.query(FeishuTableRecord).filter(
            FeishuTableRecord.source_id == int(source_id)
        ).delete(synchronize_session=False)
        session.query(FeishuTableSnapshot).filter(
            FeishuTableSnapshot.source_id == int(source_id)
        ).delete(synchronize_session=False)


def load_half_entries(company_id: int) -> dict:
    with db_session() as session:
        rows = session.scalars(select(HalfHeadcostSku).where(HalfHeadcostSku.company_id == int(company_id))).all()
        return {row.sku: row.set_type for row in rows}


def count_half_entries(inventory_category: Optional[str] = None, company_id: Optional[int] = None) -> int:
    with db_session() as session:
        statement = select(func.count()).select_from(HalfHeadcostSku)
        if company_id is not None:
            statement = statement.where(HalfHeadcostSku.company_id == int(company_id))
        return session.scalar(statement) or 0


def merge_half_entries(company_id: int, values: dict) -> tuple[int, int]:
    cid = int(company_id)
    with db_session() as session:
        before = {row.sku for row in session.scalars(select(HalfHeadcostSku).where(HalfHeadcostSku.company_id == cid)).all()}
        for sku, set_type in values.items():
            row = session.get(HalfHeadcostSku, (cid, sku))
            if row:
                row.set_type = set_type
                row.updated_at = datetime.now(timezone.utc)
            else:
                session.add(HalfHeadcostSku(company_id=cid, sku=sku, set_type=set_type))
        return len(set(values) - before), len(before | set(values))


def delete_half_entry(company_id: int, sku: str) -> bool:
    with db_session() as session:
        row = session.get(HalfHeadcostSku, (int(company_id), sku))
        if not row:
            return False
        session.delete(row)
        return True


def upsert_half_entry(company_id: int, sku: str, set_type: str) -> dict:
    with db_session() as session:
        row = session.get(HalfHeadcostSku, (int(company_id), sku))
        if row:
            row.set_type = set_type
            row.updated_at = datetime.now(timezone.utc)
        else:
            row = HalfHeadcostSku(company_id=int(company_id), sku=sku, set_type=set_type)
            session.add(row)
        session.flush()
        return {"sku": row.sku, "set_type": row.set_type, "company_id": row.company_id}


def load_weight_entries(company_id: int) -> dict:
    with db_session() as session:
        rows = session.scalars(select(WeightHeadcostSku).where(WeightHeadcostSku.company_id == int(company_id))).all()
        return {row.sku: float(row.weight_g or 0) for row in rows}


def count_weight_entries(inventory_category: Optional[str] = None, company_id: Optional[int] = None) -> int:
    with db_session() as session:
        statement = select(func.count()).select_from(WeightHeadcostSku)
        if company_id is not None:
            statement = statement.where(WeightHeadcostSku.company_id == int(company_id))
        return session.scalar(statement) or 0


def merge_weight_entries(company_id: int, values: dict) -> tuple[int, int]:
    cid = int(company_id)
    with db_session() as session:
        before = {row.sku for row in session.scalars(select(WeightHeadcostSku).where(WeightHeadcostSku.company_id == cid)).all()}
        for sku, weight_g in values.items():
            row = session.get(WeightHeadcostSku, (cid, sku))
            if row:
                row.weight_g = float(weight_g)
                row.updated_at = datetime.now(timezone.utc)
            else:
                session.add(WeightHeadcostSku(company_id=cid, sku=sku, weight_g=float(weight_g)))
        return len(set(values) - before), len(before | set(values))


def upsert_weight_entry(company_id: int, sku: str, weight_g: float) -> dict:
    with db_session() as session:
        row = session.get(WeightHeadcostSku, (int(company_id), sku))
        if row:
            row.weight_g = float(weight_g)
            row.updated_at = datetime.now(timezone.utc)
        else:
            row = WeightHeadcostSku(company_id=int(company_id), sku=sku, weight_g=float(weight_g))
            session.add(row)
        session.flush()
        return {"sku": row.sku, "weight_g": float(row.weight_g), "headcost": round(float(row.weight_g) * 0.017, 2), "company_id": row.company_id}


def delete_weight_entry(company_id: int, sku: str) -> bool:
    with db_session() as session:
        row = session.get(WeightHeadcostSku, (int(company_id), sku))
        if not row:
            return False
        session.delete(row)
        return True


def save_task_record(task: dict) -> None:
    with db_session() as session:
        row = session.get(TaskRecord, task["id"])
        values = {"owner_id": task.get("owner_id"), "company_id": task.get("company_id"), "status": task.get("status", ""), "created_at": task.get("created_at", ""), "payload": json.dumps(task, ensure_ascii=False)}
        if row:
            for key, value in values.items(): setattr(row, key, value)
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(TaskRecord(id=task["id"], **values))


def delete_task_record(task_id: str, owner_id: Optional[int] = None) -> bool:
    with db_session() as session:
        row = session.get(TaskRecord, task_id)
        if not row or (owner_id is not None and row.owner_id != owner_id):
            return False
        session.delete(row)
        return True


def load_task_records(company_id: Optional[int] = None) -> list[dict]:
    with db_session() as session:
        statement = select(TaskRecord).order_by(TaskRecord.created_at.desc())
        if company_id is not None:
            statement = statement.where(TaskRecord.company_id == int(company_id))
        result = []
        for row in session.scalars(statement).all():
            try: result.append(json.loads(row.payload))
            except json.JSONDecodeError: pass
        return result


def save_activity_job(job_id: str, filename: str, output_path: Optional[str], stats: dict, status: str = "completed", owner_id: Optional[int] = None, company_id: Optional[int] = None) -> None:
    with db_session() as session:
        row = session.get(ActivityJob, job_id)
        values = {"filename": filename, "output_path": output_path, "stats": json.dumps(stats, ensure_ascii=False), "status": status}
        if owner_id is not None:
            values["owner_id"] = owner_id
        if company_id is not None:
            values["company_id"] = company_id
        if row:
            for key, value in values.items(): setattr(row, key, value)
        else:
            session.add(ActivityJob(id=job_id, **values))


def activity_owner(job_id: str) -> Optional[int]:
    with db_session() as session:
        row = session.get(ActivityJob, job_id)
        return row.owner_id if row else None


def activity_dict(row: Optional[ActivityJob]) -> Optional[dict]:
    if not row:
        return None
    try:
        stats = json.loads(row.stats or "{}")
    except json.JSONDecodeError:
        stats = {}
    try:
        logs = json.loads(row.logs or "[]")
    except json.JSONDecodeError:
        logs = []
    try:
        config_snapshot = json.loads(row.config_snapshot or "{}")
    except json.JSONDecodeError:
        config_snapshot = {}
    return {"id": row.id, "owner_id": row.owner_id, "company_id": row.company_id, "status": row.status, "filename": row.filename, "output_path": row.output_path, "progress": row.progress, "message": row.message, "logs": logs, "stats": stats, "region_code": row.region_code, "region_name": row.region_name, "config_version": row.config_version, "config_snapshot": config_snapshot, "created_at": row.created_at.isoformat() if row.created_at else None}


def create_activity_job(job_id: str, filename: str, owner_id: int, snapshot: Optional[dict] = None) -> dict:
    snapshot = snapshot or {}
    region = snapshot.get("region", {})
    versions = snapshot.get("versions", {})
    with db_session() as session:
        row = ActivityJob(
            id=job_id,
            owner_id=owner_id,
            company_id=snapshot.get("company_id"),
            filename=filename,
            status="queued",
            progress=5,
            message="任务已进入处理队列",
            stats="{}",
            logs="[]",
            region_code=str(region.get("code", "US")),
            region_name=str(region.get("name", "美国区")),
            config_version=int(versions.get("activity", 1)),
            config_snapshot=json.dumps(snapshot, ensure_ascii=False),
        )
        session.add(row)
        session.flush()
        return activity_dict(row)


def get_activity_job(job_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
    with db_session() as session:
        row = session.get(ActivityJob, job_id)
        if not row or (owner_id is not None and row.owner_id != owner_id):
            return None
        return activity_dict(row)


def list_activity_jobs(owner_id: Optional[int], limit: int = 50, company_id: Optional[int] = None) -> list[dict]:
    with db_session() as session:
        statement = select(ActivityJob)
        if owner_id is not None:
            statement = statement.where(ActivityJob.owner_id == owner_id)
        if company_id is not None:
            statement = statement.where(ActivityJob.company_id == int(company_id))
        rows = session.scalars(statement.order_by(ActivityJob.created_at.desc()).limit(limit)).all()
        return [activity_dict(row) for row in rows]


def list_all_activity_jobs(limit: int = 100, company_id: Optional[int] = None) -> list[dict]:
    with db_session() as session:
        statement = select(ActivityJob).order_by(ActivityJob.created_at.desc()).limit(limit)
        if company_id is not None:
            statement = select(ActivityJob).where(ActivityJob.company_id == int(company_id)).order_by(ActivityJob.created_at.desc()).limit(limit)
        rows = session.scalars(statement).all()
        return [activity_dict(row) for row in rows]


def list_activity_jobs_by_status(statuses: tuple[str, ...]) -> list[dict]:
    with db_session() as session:
        rows = session.scalars(select(ActivityJob).where(ActivityJob.status.in_(statuses)).order_by(ActivityJob.created_at.asc())).all()
        return [activity_dict(row) for row in rows]


def task_status_counts() -> dict[str, int]:
    with db_session() as session:
        rows = session.execute(select(TaskRecord.status, func.count()).group_by(TaskRecord.status)).all()
        return {status: count for status, count in rows}


def activity_job_status_counts() -> dict[str, int]:
    with db_session() as session:
        rows = session.execute(select(ActivityJob.status, func.count()).group_by(ActivityJob.status)).all()
        return {status: count for status, count in rows}


def delete_activity_job(job_id: str, owner_id: Optional[int]) -> str:
    with db_session() as session:
        row = session.get(ActivityJob, job_id)
        if not row or (owner_id is not None and row.owner_id != owner_id):
            return "not_found"
        if row.status in {"queued", "running"}:
            return "active"
        session.delete(row)
        return "deleted"


def update_activity_job(job_id: str, **values) -> Optional[dict]:
    with db_session() as session:
        row = session.get(ActivityJob, job_id)
        if not row:
            return None
        for key in ("status", "progress", "message", "output_path"):
            if key in values:
                setattr(row, key, values[key])
        if "logs" in values:
            row.logs = json.dumps(values["logs"], ensure_ascii=False)
        if "stats" in values:
            row.stats = json.dumps(values["stats"], ensure_ascii=False)
        return activity_dict(row)


def get_activity_skc_rules(company_id: Optional[int] = None) -> dict:
    """读取公司级默认 SKC 识别规则。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = _setting_row(session, cid, "activity_skc_rules")
        value = _json_value(row.value, {}) if row else {}
        return deepcopy(value if isinstance(value, dict) else DEFAULT_SETTINGS["activity"]["default_skc_rules"])


def save_activity_skc_rules(rules: dict, company_id: Optional[int] = None) -> dict:
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        encoded = json.dumps(rules, ensure_ascii=False)
        row = _setting_row(session, cid, "activity_skc_rules")
        if row:
            row.value = encoded
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(AppSetting(company_id=cid, key="activity_skc_rules", value=encoded))
    return get_activity_skc_rules(company_id)


def get_settings(company_id: Optional[int] = None) -> dict:
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        # Merge persisted values into every default branch so older or partial
        # records cannot make newly added fields appear empty in the UI.
        settings = deepcopy(DEFAULT_SETTINGS)
        for row in session.scalars(select(AppSetting).where(AppSetting.company_id == cid)).all():
            try:
                value = json.loads(row.value)
                if isinstance(value, dict) and isinstance(settings.get(row.key), dict):
                    settings[row.key] = _merge_dict(settings[row.key], value)
                else:
                    settings[row.key] = value
            except json.JSONDecodeError:
                logger.warning("Invalid setting ignored: %s", row.key)
        return settings



def save_settings(settings: dict, company_id: Optional[int] = None) -> dict:
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        for key, value in settings.items():
            row = _setting_row(session, cid, key)
            encoded = json.dumps(value, ensure_ascii=False)
            if row:
                row.value = encoded
                row.updated_at = datetime.now(timezone.utc)
            else:
                session.add(AppSetting(company_id=cid, key=key, value=encoded))
    return get_settings(company_id)


def get_system_settings(defaults: dict) -> dict:
    """系统设置是全局运维配置（并发队列、熔断开关），不随公司切换。"""
    with db_session() as session:
        row = _setting_row(session, SYSTEM_COMPANY_ID, "system")
        value = _json_value(row.value, {}) if row else {}
        return _merge_dict(defaults, value if isinstance(value, dict) else {})


def save_system_settings(settings: dict) -> None:
    with db_session() as session:
        encoded = json.dumps(settings, ensure_ascii=False)
        row = _setting_row(session, SYSTEM_COMPANY_ID, "system")
        if row:
            row.value = encoded
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key="system", value=encoded))


def insert_audit_log(actor_id: Optional[int], actor_username: str, action: str, target_type: str, target_id: str, detail: str, ip: str, company_id: Optional[int] = None) -> None:
    with db_session() as session:
        session.add(AuditLog(
            actor_id=actor_id,
            actor_username=(actor_username or "")[:80],
            company_id=company_id,
            action=action[:64],
            target_type=(target_type or "")[:32],
            target_id=str(target_id or "")[:128],
            detail=(detail or "")[:4000],
            ip=(ip or "")[:64],
        ))


def list_audit_logs(
    page: int = 1,
    page_size: int = 30,
    action: str = "",
    actor_id: Optional[int] = None,
    keyword: str = "",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    company_id: Optional[int] = None,
) -> dict:
    with db_session() as session:
        statement = select(AuditLog)
        if company_id is not None:
            statement = statement.where(AuditLog.company_id == int(company_id))
        if action:
            statement = statement.where(AuditLog.action == action)
        if actor_id is not None:
            statement = statement.where(AuditLog.actor_id == actor_id)
        if start is not None:
            statement = statement.where(AuditLog.created_at >= start)
        if end is not None:
            statement = statement.where(AuditLog.created_at <= end)
        if keyword:
            like = f"%{keyword}%"
            statement = statement.where((AuditLog.detail.like(like)) | (AuditLog.target_id.like(like)) | (AuditLog.actor_username.like(like)))
        total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        rows = session.scalars(statement.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        items = [{
            "id": row.id,
            "actor_id": row.actor_id,
            "actor_username": row.actor_username,
            "company_id": row.company_id,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "detail": row.detail,
            "ip": row.ip,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        } for row in rows]
        return {"total": total, "items": items}


def delete_audit_logs(ids: list[int]) -> int:
    """按 id 批量删除审计日志，返回删除条数。"""
    cleaned = [int(x) for x in (ids or []) if str(x).strip().isdigit()]
    if not cleaned:
        return 0
    with db_session() as session:
        rows = session.scalars(select(AuditLog).where(AuditLog.id.in_(cleaned))).all()
        for row in rows:
            session.delete(row)
        return len(rows)


def distinct_audit_actions() -> list[str]:
    with db_session() as session:
        return list(session.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)).all())


def prune_audit_logs(before: datetime) -> int:
    with db_session() as session:
        return session.query(AuditLog).filter(AuditLog.created_at < before).delete(synchronize_session=False)


def prune_temu_login_logs(before: datetime) -> int:
    """清理过期店铺登录日志（temu_login_logs）。"""
    with db_session() as session:
        return (
            session.query(TemuLoginLog)
            .filter(TemuLoginLog.created_at < before)
            .delete(synchronize_session=False)
        )


def prune_temu_kefu_actions(before: datetime) -> int:
    """清理过期客服写操作审计（temu_kefu_actions）。"""
    with db_session() as session:
        return (
            session.query(TemuKefuAction)
            .filter(TemuKefuAction.created_at < before)
            .delete(synchronize_session=False)
        )


def get_user_by_username(username: str) -> Optional[dict]:
    with db_session() as session:
        row = session.scalar(select(User).where(User.username == username))
        if row is None:
            return None
        # 与 get_user 保持同构：登录响应直接用这个 dict，缺 company_name 会让
        # 前端登录后拿不到所属公司（刷新一次才恢复）
        company = session.get(Company, row.company_id) if row.company_id else None
        return {**user_dict(row), "company_name": company.name if company else "", "password_hash": row.password_hash}


def get_user(user_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(User, user_id)
        if row is None:
            return None
        company = session.get(Company, row.company_id) if row.company_id else None
        return {**user_dict(row), "company_name": company.name if company else ""}


def _user_timestamp(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    # SQLite strips timezone info on read; persisted application timestamps are UTC.
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _load_json_list(raw) -> list:
    """把 TEXT 里存的 JSON 数组读成 list（脏数据一律当空）。"""
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def _dump_json_list(items) -> str:
    cleaned = []
    for x in items or []:
        s = str(x).strip()
        if s and s not in cleaned:
            cleaned.append(s)
    return json.dumps(cleaned, ensure_ascii=False)


# ==================== 公司分组（数据域） ====================

def company_dict(row: Optional[Company]) -> Optional[dict]:
    if not row:
        return None
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "status": row.status,
        "is_default": bool(getattr(row, "is_default", False)),
        "business_profile": getattr(row, "business_profile", "set_based") or None,
        "business_set_types": _json_value(getattr(row, "business_set_types", "[]"), []) if isinstance(getattr(row, "business_set_types", None), str) else getattr(row, "business_set_types", []),
        "is_anchor": row.code == DEFAULT_COMPANY_CODE,
        "note": row.note or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _company_region_info(session, company_id: int) -> dict:
    rows = session.scalars(
        select(Region).where(Region.company_id == company_id).order_by(Region.sort_order, Region.id)
    ).all()
    primary = next((region for region in rows if region.is_default), None)
    return {
        "region_count": len(rows),
        "primary_region": (
            {
                "id": primary.id,
                "code": primary.code,
                "name": primary.name,
                "enabled": bool(primary.enabled),
                "enabled_modules": _json_value(getattr(primary, "enabled_modules_json", DEFAULT_REGION_MODULES_JSON), ["orders", "activities"]),
            }
            if primary
            else None
        ),
    }


def ensure_company_flag_schema() -> None:
    """补 companies.is_default 列，并在「一家默认公司都没有」时把锚点设为默认。

    幂等；列已存在且已有默认公司时什么都不做。
    """
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if not inspector.has_table("companies"):
            return
        columns = {c["name"] for c in inspector.get_columns("companies")}
        if "is_default" not in columns:
            connection.execute(text("ALTER TABLE companies ADD COLUMN is_default BOOLEAN NOT NULL DEFAULT 0"))
            logger.info("已给 companies 补 is_default 列")
        # 布尔列直接出现在条件里，不要写 = 1：PostgreSQL 的 boolean 不接受整数比较
        existing = connection.execute(text("SELECT 1 FROM companies WHERE is_default LIMIT 1")).fetchone()
        if existing is None:
            connection.execute(
                text("UPDATE companies SET is_default = TRUE WHERE code = :code"),
                {"code": DEFAULT_COMPANY_CODE},
            )


def ensure_company_primary_regions() -> None:
    """保证已有区域的公司恰好有一个启用的主区域。

    历史上可能因为旧数据或异常导入出现「没有主区域」或「多个主区域」。
    优先保留已启用的主区域，其次选择排序最靠前的启用区域，最后才退回停用区域。
    """
    with db_session() as session:
        company_ids = list(session.scalars(select(Region.company_id).distinct()).all())
        changed = 0
        for company_id in company_ids:
            rows = session.scalars(
                select(Region).where(Region.company_id == company_id).order_by(Region.sort_order, Region.id)
            ).all()
            if not rows:
                continue
            primary = next((row for row in rows if row.is_default and row.enabled), None)
            primary = primary or next((row for row in rows if row.enabled), None) or rows[0]
            for row in rows:
                expected = row.id == primary.id
                if row.is_default != expected:
                    row.is_default = expected
                    changed += 1
        if changed:
            logger.info("已修正 %s 个区域的主区域标记", changed)


def _company_or_default(session, company_id: Optional[int]) -> int:
    """把 None 解析成默认公司 id。

    系统内部调用（初始化、播种、迁移、后台线程）不传公司时落到默认公司，
    与「只有一家公司」时期的既有数据保持一致。
    """
    if company_id is not None:
        return int(company_id)
    row = session.scalars(select(Company).where(Company.code == DEFAULT_COMPANY_CODE)).first()
    return int(row.id) if row else 1


def _setting_row(session, company_id: int, key: str):
    return session.get(AppSetting, (company_id, key))


def backfill_inventory_submodules() -> None:
    """把「库存管理」的旧授权补齐到两个细分项。

    头程减半名单 / 克重计算头程 从「库存管理」里拆成独立权限后，老的显式配置
    （如 `["orders","inventory"]`）会突然丢掉这两个标签页。这里给已授权
    `inventory` 的账号补上细分项，保证升级前后可见范围一致。
    幂等；未配置（`[]`，按默认全开）与显式全关（`["none"]`）都不动。
    """
    pairs = (
        ("modules", "inventory", ("inventory_half", "inventory_weight")),
        ("admin_modules", "inventory", ("half_headcost", "weight_headcost")),
    )
    with db_session() as session:
        changed = 0
        for row in session.scalars(select(User)).all():
            touched = False
            for column, parent, subs in pairs:
                keys = _load_json_list(getattr(row, column))
                if not keys or parent not in keys:
                    continue
                missing = [k for k in subs if k not in keys]
                if not missing:
                    continue
                setattr(row, column, _dump_json_list(keys + missing))
                touched = True
            if touched:
                changed += 1
        if changed:
            logger.info("已把 %s 个账号的库存授权补齐到细分项", changed)


def _ensure_app_settings_schema() -> None:
    """把 app_settings 从「单主键 key」升级为「复合主键 (company_id, key)」。

    create_all 不会改已有表的主键，SQLite 也不支持原地修改主键，只能重建表。
    幂等：已经是复合主键时直接返回。生产环境由 Alembic 迁移负责，这里是本地
    与测试库的兜底（生产设置 TEMUBOX_AUTO_CREATE_TABLES=0 时不会走到）。
    """
    with engine.begin() as connection:
        inspector = sa_inspect(connection)
        if "app_settings" not in inspector.get_table_names():
            return
        columns = [c["name"] for c in inspector.get_columns("app_settings")]
        primary_key = list(inspector.get_pk_constraint("app_settings").get("constrained_columns") or [])
        if "company_id" in columns and primary_key == ["company_id", "key"]:
            return
        company_id = 1
        if "companies" in inspector.get_table_names():
            row = connection.execute(
                text("SELECT id FROM companies WHERE code = :code"), {"code": DEFAULT_COMPANY_CODE}
            ).fetchone()
            if row:
                company_id = int(row[0])
        connection.execute(text("ALTER TABLE app_settings RENAME TO app_settings_legacy"))
        connection.execute(text(
            "CREATE TABLE app_settings ("
            "company_id INTEGER NOT NULL DEFAULT 1, "
            "key VARCHAR(120) NOT NULL, "
            "value TEXT NOT NULL, "
            "updated_at DATETIME, "
            "PRIMARY KEY (company_id, key))"
        ))
        if "company_id" in columns:
            connection.execute(text(
                "INSERT INTO app_settings (company_id, key, value, updated_at) "
                "SELECT company_id, key, value, updated_at FROM app_settings_legacy"
            ))
        else:
            # system 是全局运维配置，挂 company_id=0；其余归默认公司
            connection.execute(
                text(
                    "INSERT INTO app_settings (company_id, key, value, updated_at) "
                    "SELECT CASE WHEN key = 'system' THEN :sys ELSE :cid END, key, value, updated_at "
                    "FROM app_settings_legacy"
                ),
                {"sys": SYSTEM_COMPANY_ID, "cid": company_id},
            )
        connection.execute(text("DROP TABLE app_settings_legacy"))
        logger.info("已把 app_settings 升级为 (company_id, key) 复合主键")


def ensure_company_files() -> None:
    """把旧版放在 data/ 根下的业务文件迁移到默认公司目录（幂等，只复制不删除）。

    升级后库存表、价格缓存、头程名单都按公司分目录存放；旧路径保留，
    回滚或排查时仍能拿到原文件。
    """
    from app.config import COMPANIES_DIR, HALF_HEADCOST_PATH, INVENTORY_PATH, PRICE_CACHE_PATH

    with db_session() as session:
        default = session.scalars(select(Company).where(Company.code == DEFAULT_COMPANY_CODE)).first()
        if default is None:
            return
        company_id = int(default.id)
    target = COMPANIES_DIR / str(company_id)
    inventory_dir = target / "inventories"
    try:
        inventory_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("创建公司数据目录失败：%s", inventory_dir, exc_info=True)
        return
    pairs: list[tuple[Path, Path]] = [
        (INVENTORY_PATH, inventory_dir / INVENTORY_PATH.name),
        (PRICE_CACHE_PATH, target / PRICE_CACHE_PATH.name),
        (HALF_HEADCOST_PATH, target / HALF_HEADCOST_PATH.name),
    ]
    # 其他库存类目与缓存文件（库存统计表_B.xlsx / price_cache_B.json）
    try:
        for extra in INVENTORY_PATH.parent.glob("库存统计表_*.xlsx"):
            pairs.append((extra, inventory_dir / extra.name))
        for extra in PRICE_CACHE_PATH.parent.glob("price_cache_*.json"):
            pairs.append((extra, target / extra.name))
    except OSError:
        pass
    for source, dest in pairs:
        try:
            if source.exists() and not dest.exists():
                shutil.copy2(source, dest)
                logger.info("已把业务文件迁入公司目录：%s", dest)
        except OSError:
            logger.warning("迁移业务文件失败：%s", source, exc_info=True)


def default_company_id(session=None) -> Optional[int]:
    """新账号默认归属的公司：优先 is_default，其次升级锚点（code=default）。"""
    if session is not None:
        row = session.scalars(select(Company).where(Company.is_default.is_(True)).order_by(Company.id)).first()
        if row:
            return int(row.id)
        anchor = session.scalars(select(Company).where(Company.code == DEFAULT_COMPANY_CODE)).first()
        return int(anchor.id) if anchor else None
    with db_session() as own:
        return default_company_id(own)


def ensure_default_company() -> int:
    """幂等地保证默认公司存在，并把未绑定公司的既有用户归到它。

    升级时老数据全部落到默认公司——只有一家公司时「只看本公司数据」恒成立，
    业务表现与升级前完全一致。
    """
    with db_session() as session:
        company = session.scalars(select(Company).where(Company.code == DEFAULT_COMPANY_CODE)).first()
        if company is None:
            company = Company(code=DEFAULT_COMPANY_CODE, name=DEFAULT_COMPANY_NAME, note="升级时自动创建", is_default=True, inventory_profile="A", business_profile="set_based", business_set_types="[4,5,6,8,10,12]")
            session.add(company)
            session.flush()
        elif not session.scalars(select(Company).where(Company.is_default.is_(True))).first():
            # 老库升级：还没有任何默认公司时，把锚点设为默认
            company.is_default = True
        if company.inventory_profile is None:
            # 唯一升级锚点承载历史 A 格式库存；新建的其他公司仍可保持空档案。
            company.inventory_profile = "A"
        if not company.business_profile:
            company.business_profile = "set_based"
            company.business_set_types = "[4,5,6,8,10,12]"
        session.query(User).filter(User.company_id.is_(None)).update(
            {User.company_id: company.id}, synchronize_session=False
        )
        return company.id


def list_companies() -> list[dict]:
    with db_session() as session:
        rows = session.scalars(select(Company).order_by(Company.id)).all()
        counts = dict(
            session.execute(select(User.company_id, func.count(User.id)).group_by(User.company_id)).all()
        )
        return [
            {
                **company_dict(row),
                "user_count": int(counts.get(row.id, 0)),
                "data_summary": company_data_summary(session, row.id),
                **_company_region_info(session, row.id),
            }
            for row in rows
        ]


def list_feishu_inventory_company_ids() -> list[int]:
    from app.config import FEISHU_INVENTORY_COMPANY_CODE

    with db_session() as session:
        rows = session.scalars(
            select(Company).where(Company.status == "active").order_by(Company.id)
        ).all()
        return [
            int(row.id)
            for row in rows
            if str(row.inventory_profile or "").upper() == "FEISHU"
            or (
                FEISHU_INVENTORY_COMPANY_CODE
                and str(row.code or "").lower() == FEISHU_INVENTORY_COMPANY_CODE
            )
        ]


def get_company(company_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(Company, company_id)
        if row is None:
            return None
        count = session.scalar(select(func.count(User.id)).where(User.company_id == company_id)) or 0
        return {**company_dict(row), "user_count": int(count), **_company_region_info(session, row.id)}


def get_company_inventory_profile(company_id: Optional[int]) -> Optional[str]:
    """内部读取公司的 parser profile；该实现细节不随公司管理 API 下发。"""
    if company_id is None:
        return None
    with SessionLocal() as session:
        company = session.get(Company, int(company_id))
        return company.inventory_profile if company else None


def company_headcost_enabled(company_id: Optional[int]) -> bool:
    """头程名单业务只对升级锚点公司（淼龙）开放。

    业务档案和库存解析档案都可能在后续扩展到其他公司，不能用它们推断
    头程名单是否适用。锚点公司的代号是迁移时固定的公司身份标识。
    """
    if company_id is None:
        return False
    with SessionLocal() as session:
        company = session.get(Company, int(company_id))
        return bool(company and company.code == DEFAULT_COMPANY_CODE)


def get_company_business_profile(company_id: Optional[int] = None) -> dict:
    from app.services.business_profiles import BUSINESS_PROFILES, BusinessProfileNotConfigured, normalize_business_profile, resolve_tiers
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        company = session.get(Company, cid)
        if company is None:
            raise ValueError("公司不存在")
        profile_value = company.business_profile
        if not profile_value:
            from app.config import FEISHU_INVENTORY_COMPANY_CODE

            if str(getattr(company, "inventory_profile", "") or "").upper() == "FEISHU" or (
                FEISHU_INVENTORY_COMPANY_CODE
                and str(company.code or "").lower() == FEISHU_INVENTORY_COMPANY_CODE
            ):
                profile_value = "no_set"
        if not profile_value:
            raise BusinessProfileNotConfigured(f"「{company.name}」的业务处理规则尚未确定")
        try:
            raw_set_types = json.loads(company.business_set_types or "[]")
        except (TypeError, json.JSONDecodeError):
            raw_set_types = []
        profile, set_types = normalize_business_profile(profile_value, raw_set_types)
        order_types, set_keys = resolve_tiers(profile, set_types)
        return {"company_id": cid, "profile": profile, "profile_label": BUSINESS_PROFILES[profile]["label"], "set_types": set_types, "order_types": order_types, "set_keys": set_keys}


def update_company_business_profile(company_id: int, profile: str, set_types=None) -> dict:
    from app.services.business_profiles import BusinessProfileNotConfigured, normalize_business_profile
    normalized, keys = normalize_business_profile(profile, set_types)
    with db_session() as session:
        company = session.get(Company, int(company_id))
        if company is None:
            raise ValueError("公司不存在")
        if company.code != DEFAULT_COMPANY_CODE:
            raise BusinessProfileNotConfigured(f"「{company.name}」的业务处理规则尚未确定")
        company.business_profile = normalized
        company.business_set_types = json.dumps(keys, ensure_ascii=False)
        company.updated_at = datetime.now(timezone.utc)
    return get_company_business_profile(company_id)


def create_company(code: str, name: str, note: str = "") -> dict:
    code = (code or "").strip().lower()
    name = (name or "").strip()
    if not code or not name:
        raise ValueError("公司代号与名称不能为空")
    with db_session() as session:
        if session.scalars(select(Company).where(Company.code == code)).first():
            raise ValueError(f"公司代号 {code} 已存在")
        row = Company(code=code, name=name, note=note or "", inventory_profile=None, business_profile="", business_set_types="[]")
        session.add(row)
        session.flush()
        return {**company_dict(row), "user_count": 0, "region_count": 0, "primary_region": None}


def update_company(
    company_id: int,
    *,
    name: Optional[str] = None,
    code: Optional[str] = None,
    status: Optional[str] = None,
    note: Optional[str] = None,
    is_default: Optional[bool] = None,
) -> Optional[dict]:
    with db_session() as session:
        row = session.get(Company, company_id)
        if row is None:
            return None
        if code is not None:
            code = code.strip().lower()
            if not code:
                raise ValueError("公司代号不能为空")
            if row.code == DEFAULT_COMPANY_CODE and code != DEFAULT_COMPANY_CODE:
                # 代号是系统找回「升级时那家公司」的锚，不对外暴露概念，只说清楚为什么锁
                raise ValueError("这家公司是升级时创建的初始公司，代号用于系统定位历史数据，不可修改")
            dup = session.scalars(
                select(Company).where(Company.code == code, Company.id != company_id)
            ).first()
            if dup:
                raise ValueError(f"公司代号 {code} 已存在")
            row.code = code
        if name is not None:
            name = name.strip()
            if not name:
                raise ValueError("公司名称不能为空")
            row.name = name
        if is_default:
            if row.status != "active":
                raise ValueError("停用的公司不能设为默认公司")
            if not row.business_profile:
                raise ValueError("业务处理规则尚未确定的公司不能设为新注册账号默认归属")
            primary_region = session.scalar(
                select(Region.id).where(
                    Region.company_id == company_id,
                    Region.is_default.is_(True),
                    Region.enabled.is_(True),
                ).limit(1)
            )
            if primary_region is None:
                raise ValueError("公司尚未绑定主区域，不能设为新注册账号默认归属")
            for other in session.scalars(select(Company).where(Company.is_default.is_(True))).all():
                other.is_default = False
            row.is_default = True
        if status is not None:
            if status not in ("active", "disabled"):
                raise ValueError("状态只能是 active 或 disabled")
            if status != "active":
                if row.is_default:
                    raise ValueError("默认公司不可停用，请先把默认公司改成别家")
                # 与删除同一条口径：有业务数据的公司停用等于让这些数据不可访问
                summary = company_data_summary(session, company_id)
                if any(summary.values()):
                    raise ValueError(f"该公司下还有 {_data_summary_text(summary)}，不能停用")
            row.status = status
        if note is not None:
            row.note = note
        row.updated_at = datetime.now(timezone.utc)
        session.flush()
        count = session.scalar(select(func.count(User.id)).where(User.company_id == company_id)) or 0
        summary = company_data_summary(session, company_id)
        return {**company_dict(row), "user_count": int(count), "data_summary": summary, **_company_region_info(session, row.id)}


def company_data_summary(session, company_id: int) -> dict:
    """统计一家公司名下的业务数据量。

    停用/删除的保护以「有没有业务数据」为准，而不是「是不是某家特殊公司」：
    保护的目的本来就是别把数据搞丢，按数据判断更直接，也不会把保护绑死在代号上。
    """
    return {
        "regions": int(session.scalar(select(func.count(Region.id)).where(Region.company_id == company_id)) or 0),
        "inventory_items": int(
            session.scalar(select(func.count()).select_from(InventoryItem).where(InventoryItem.company_id == company_id)) or 0
        ),
        "tasks": int(session.scalar(select(func.count()).select_from(TaskRecord).where(TaskRecord.company_id == company_id)) or 0),
        "activity_jobs": int(
            session.scalar(select(func.count()).select_from(ActivityJob).where(ActivityJob.company_id == company_id)) or 0
        ),
        "half_headcost": int(session.scalar(select(func.count()).select_from(HalfHeadcostSku).where(HalfHeadcostSku.company_id == company_id)) or 0),
        "weight_headcost": int(session.scalar(select(func.count()).select_from(WeightHeadcostSku).where(WeightHeadcostSku.company_id == company_id)) or 0),
    }


def _data_summary_text(summary: dict) -> str:
    parts = []
    for key, label in (
        ("regions", "个区域"),
        ("inventory_items", "条库存"),
        ("tasks", "个任务"),
        ("activity_jobs", "个活动任务"),
        ("half_headcost", "条头程减半名单"),
        ("weight_headcost", "条克重头程名单"),
    ):
        if summary.get(key):
            parts.append(f"{summary[key]} {label}")
    return "、".join(parts)


def delete_company(company_id: int) -> None:
    with db_session() as session:
        row = session.get(Company, company_id)
        if row is None:
            raise ValueError("公司不存在")
        if row.is_default:
            raise ValueError("默认公司不可删除，请先把默认公司改成别家")
        count = session.scalar(select(func.count(User.id)).where(User.company_id == company_id)) or 0
        if count:
            raise ValueError(f"该公司下还有 {count} 个用户，请先把他们转移到其他公司")
        # 有业务数据的公司不能删：删掉后品类/库存/任务会失去归属，界面上再也看不到
        summary = company_data_summary(session, company_id)
        if any(summary.values()):
            raise ValueError(f"该公司下还有 {_data_summary_text(summary)}，不能删除")
        session.delete(row)


def user_dict(row: Optional[User]) -> Optional[dict]:
    if not row:
        return None
    return {
        "id": row.id,
        "username": row.username,
        "display_name": row.display_name,
        "note": row.note or "",
        "role": row.role,
        "status": row.status,
        "company_id": getattr(row, "company_id", None),
        "store_access": bool(row.store_access),
        "modules": _load_json_list(row.modules),
        "store_modules": _load_json_list(row.store_modules),
        "admin_modules": _load_json_list(getattr(row, "admin_modules", None)),
        "created_at": _user_timestamp(row.created_at),
        "approved_at": _user_timestamp(row.approved_at),
    }


def create_user(username: str, password_hash: str, display_name: str = "", role: str = "user", status: str = "pending", store_access: bool = False, company_id: Optional[int] = None) -> dict:
    with db_session() as session:
        if company_id is None:
            company_id = default_company_id(session)
        row = User(username=username, password_hash=password_hash, display_name=display_name, role=role, status=status, store_access=store_access, company_id=company_id, approved_at=datetime.now(timezone.utc) if status == "approved" else None)
        session.add(row)
        session.flush()
        return {**user_dict(row), "password_hash": row.password_hash}


def update_user_status(user_id: int, status: str, company_id: Optional[int] = None) -> Optional[dict]:
    """改账号状态。`company_id` 传了才动归属公司（审核通过时可直接指定）。"""
    with db_session() as session:
        row = session.get(User, user_id)
        if not row:
            return None
        row.status = status
        row.approved_at = datetime.now(timezone.utc) if status == "approved" else None
        if company_id is not None:
            row.company_id = int(company_id)
        session.flush()
        company = session.get(Company, row.company_id) if row.company_id else None
        return {**user_dict(row), "company_name": company.name if company else ""}


def _apply_permission_snapshot(row: User, snapshot: dict) -> None:
    modules = snapshot["modules"]
    normalized_modules = list(modules)
    if snapshot["store_modules"] and "store" not in normalized_modules:
        normalized_modules.append("store")
    row.modules = _dump_json_list(normalized_modules or ["none"])
    row.store_modules = _dump_json_list(snapshot["store_modules"] or ["none"])
    row.store_access = "store" in normalized_modules
    row.admin_modules = _dump_json_list(snapshot["admin_modules"])


def approve_user_with_permissions(
    user_id: int,
    *,
    company_id: Optional[int],
    modules: list,
    store_modules: list,
    admin_modules: list,
) -> Optional[dict]:
    """原子审核并落下权限组快照，避免账号先启用、后写权限的短暂窗口。"""
    snapshot = {
        "modules": modules,
        "store_modules": store_modules,
        "admin_modules": admin_modules,
    }
    with db_session() as session:
        row = session.get(User, int(user_id))
        if row is None:
            return None
        if row.role == "admin":
            raise ValueError("不能用权限组审核管理员账号")
        if row.status != "pending":
            raise ValueError("权限组仅可用于待审核用户")
        row.status = "approved"
        row.approved_at = datetime.now(timezone.utc)
        if company_id is not None:
            company = session.get(Company, int(company_id))
            if company is None or company.status != "active":
                raise ValueError("指定的公司不存在或已停用")
            row.company_id = int(company_id)
        company = session.get(Company, int(row.company_id)) if row.company_id else None
        if company is None or company.status != "active":
            raise ValueError("用户归属公司不存在或已停用")
        _apply_permission_snapshot(row, snapshot)
        session.flush()
        company = session.get(Company, row.company_id) if row.company_id else None
        return {**user_dict(row), "company_name": company.name if company else ""}


def bulk_approve_users_with_permissions(
    user_ids: list[int],
    *,
    company_id: Optional[int],
    snapshots_by_company: dict[int, dict],
) -> list[dict]:
    """原子批量审核并按归属公司套用已过滤的权限快照，仅接受待审核普通用户。"""
    ids = list(dict.fromkeys(int(user_id) for user_id in user_ids))
    with db_session() as session:
        rows = session.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
        if len(rows) != len(ids):
            raise ValueError("所选用户中包含不存在的账号")
        if any(row.role == "admin" for row in rows):
            raise ValueError("批量审核不能包含管理员账号")
        if any(row.status != "pending" for row in rows):
            raise ValueError("权限组仅可用于待审核用户")
        now = datetime.now(timezone.utc)
        for row in rows:
            target_company_id = int(company_id) if company_id is not None else int(row.company_id or 0)
            company = session.get(Company, target_company_id) if target_company_id else None
            if company is None or company.status != "active":
                raise ValueError("用户归属公司不存在或已停用")
            snapshot = snapshots_by_company.get(target_company_id)
            if snapshot is None:
                raise ValueError("缺少用户归属公司的有效权限快照")
            row.status = "approved"
            row.approved_at = now
            if company_id is not None:
                row.company_id = int(company_id)
            _apply_permission_snapshot(row, snapshot)
        session.flush()
        companies = {row.id: row.name for row in session.scalars(select(Company)).all()}
        return [{**user_dict(row), "company_name": companies.get(row.company_id, "")} for row in rows]


def update_user_credentials(
    user_id: int,
    username: Optional[str] = None,
    password_hash: Optional[str] = None,
    display_name: Optional[str] = None,
    note: Optional[str] = None,
    store_access: Optional[bool] = None,
    modules: Optional[list] = None,
    store_modules: Optional[list] = None,
    admin_modules: Optional[list] = None,
    company_id: Optional[int] = None,
) -> Optional[dict]:
    with db_session() as session:
        row = session.get(User, user_id)
        if not row:
            return None
        if company_id is not None:
            row.company_id = company_id
        if username is not None:
            row.username = username
        if password_hash:
            row.password_hash = password_hash
        if display_name is not None:
            row.display_name = display_name
        if note is not None:
            row.note = note
        if store_access is not None:
            row.store_access = bool(store_access)
        if modules is not None:
            row.modules = _dump_json_list(modules)
            # store_access 与 modules 里的 "store" 保持同步（老代码仍读它）
            row.store_access = "store" in [str(x) for x in modules]
        if store_modules is not None:
            row.store_modules = _dump_json_list(store_modules)
        if admin_modules is not None:
            row.admin_modules = _dump_json_list(admin_modules)
        company = session.get(Company, row.company_id) if row.company_id else None
        return {**user_dict(row), "company_name": company.name if company else ""}



def delete_user(user_id: int) -> bool:
    with db_session() as session:
        row = session.get(User, user_id)
        if not row:
            return False
        session.delete(row)
        return True


def list_users() -> list[dict]:
    with db_session() as session:
        rows = session.scalars(select(User).order_by(User.id.desc())).all()
        names = {row.id: row.name for row in session.scalars(select(Company)).all()}
        return [{**user_dict(row), "company_name": names.get(row.company_id, "")} for row in rows]

def bulk_update_users(user_ids: list[int], *, display_name: Optional[str] = None, note: Optional[str] = None, status: Optional[str] = None, store_access: Optional[bool] = None, modules: Optional[list] = None, store_modules: Optional[list] = None, admin_modules: Optional[list] = None, company_id: Optional[int] = None) -> list[dict]:
    """原子批量更新普通用户资料/状态/权限，禁止混入管理员账号。

    `modules` / `store_modules` 传 `None` 表示不动；传列表（含空列表）按传入值覆盖。
    哨兵值的翻译在 main.py 用 permissions 完成，这里只负责落库。
    """
    ids = list(dict.fromkeys(user_ids))
    if status is not None and status not in {"approved", "rejected"}:
        raise ValueError("批量状态只能设为启用或禁用")
    with db_session() as session:
        rows = session.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
        if len(rows) != len(ids):
            raise ValueError("所选用户中包含不存在的账号")
        if any(row.role == "admin" for row in rows):
            raise ValueError("批量操作不能包含管理员账号")
        for row in rows:
            if display_name is not None:
                row.display_name = display_name
            if note is not None:
                row.note = note
            if status is not None:
                row.status = status
                row.approved_at = datetime.now(timezone.utc) if status == "approved" else None
            if store_access is not None:
                row.store_access = bool(store_access)
            if modules is not None:
                row.modules = _dump_json_list(modules)
                # store_access 与 modules 里的 "store" 保持同步（老代码仍读它）
                row.store_access = "store" in [str(x) for x in modules]
            if store_modules is not None:
                row.store_modules = _dump_json_list(store_modules)
            if admin_modules is not None:
                row.admin_modules = _dump_json_list(admin_modules)
            if company_id is not None:
                row.company_id = company_id
        return [user_dict(row) for row in rows]


def bulk_delete_users(user_ids: list[int]) -> list[dict]:
    """原子批量删除普通用户，禁止混入管理员账号。"""
    ids = list(dict.fromkeys(user_ids))
    with db_session() as session:
        rows = session.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
        if len(rows) != len(ids):
            raise ValueError("所选用户中包含不存在的账号")
        if any(row.role == "admin" for row in rows):
            raise ValueError("批量删除不能包含管理员账号")
        removed = [user_dict(row) for row in rows]
        for row in rows:
            session.delete(row)
        return removed


def ensure_admin_user(username: str, password_hash: str) -> Optional[dict]:
    if not username or not password_hash:
        return None
    with db_session() as session:
        row = session.scalar(select(User).where(User.username == username))
        if row:
            if row.role != "admin" or row.status != "approved":
                row.role = "admin"
                row.status = "approved"
                row.approved_at = datetime.now(timezone.utc)
            # 管理员始终拥有店铺管理入口，避免把自己锁在门外
            if not row.store_access:
                row.store_access = True
            return user_dict(row)
        row = User(username=username, password_hash=password_hash, display_name="管理员", role="admin", status="approved", store_access=True, approved_at=datetime.now(timezone.utc))
        session.add(row)
        session.flush()
        return user_dict(row)


# ==================== 店铺会话（temu_sessions / 日志 / 凭据） ====================

_TEMU_SESSION_FIELDS = {
    "account", "account_hash", "account_masked", "mall_id", "mall_name", "mall_list",
    "status", "remember", "login_at", "last_seen_at", "expires_at",
    "cooldown_until", "last_error_code", "last_error",
}


def temu_session_dict(row: Optional[TemuSession]) -> Optional[dict]:
    if not row:
        return None
    try:
        mall_list = json.loads(row.mall_list or "[]")
    except (TypeError, json.JSONDecodeError):
        mall_list = []
    return {
        "user_id": row.user_id,
        "account": row.account or "",
        "account_hash": row.account_hash or "",
        "account_masked": row.account_masked or "",
        "mall_id": row.mall_id,
        "mall_name": row.mall_name or "",
        "mall_list": mall_list,
        "status": row.status,
        "remember": bool(row.remember),
        "login_at": _user_timestamp(row.login_at),
        "last_seen_at": _user_timestamp(row.last_seen_at),
        "expires_at": _user_timestamp(row.expires_at),
        "cooldown_until": _user_timestamp(row.cooldown_until),
        "last_error_code": row.last_error_code or "",
        "last_error": row.last_error or "",
        "updated_at": _user_timestamp(row.updated_at),
    }


def get_temu_session(user_id: int) -> Optional[dict]:
    with db_session() as session:
        return temu_session_dict(session.get(TemuSession, user_id))


def upsert_temu_session(user_id: int, **fields) -> dict:
    with db_session() as session:
        row = session.get(TemuSession, user_id)
        if not row:
            row = TemuSession(user_id=user_id)
            session.add(row)
        for key, value in fields.items():
            if key not in _TEMU_SESSION_FIELDS:
                continue
            if key == "mall_list" and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            setattr(row, key, value)
        row.updated_at = datetime.now(timezone.utc)
        session.flush()
        return temu_session_dict(row)


def clear_temu_session(user_id: int, status: str = "logged_out") -> bool:
    """解绑会话：清账号/店铺信息，但保留「记住密码」偏好。"""
    with db_session() as session:
        row = session.get(TemuSession, user_id)
        if not row:
            return False
        row.status = status
        row.account = ""
        row.account_hash = ""
        row.account_masked = ""
        row.mall_id = None
        row.mall_name = ""
        row.mall_list = "[]"
        row.login_at = None
        row.last_seen_at = None
        row.expires_at = None
        row.updated_at = datetime.now(timezone.utc)
        return True


def find_temu_session_by_account(account_hash: str, exclude_user_id: Optional[int] = None) -> Optional[dict]:
    """查「同一 Temu 账号是否已被别人占用」（占用态包含 cooling，避免互踢）。"""
    if not account_hash:
        return None
    with db_session() as session:
        query = select(TemuSession).where(
            TemuSession.account_hash == account_hash,
            TemuSession.status.in_(("active", "logging_in", "cooldown")),
        )
        if exclude_user_id is not None:
            query = query.where(TemuSession.user_id != exclude_user_id)
        return temu_session_dict(session.scalars(query).first())


def clear_temu_cooldown(user_id: int) -> None:
    """把已到期的 cooldown 状态复位成 logged_out。

    冷却到期后 status 会一直停在 'cooldown'，前端据此永久禁用登录按钮、倒计时显示 0 分 00 秒。
    """
    with db_session() as session:
        row = session.get(TemuSession, user_id)
        if row and row.status == "cooldown":
            row.status = "logged_out"
            row.cooldown_until = None


def list_temu_sessions() -> list[dict]:
    with db_session() as session:
        rows = session.scalars(select(TemuSession).order_by(TemuSession.updated_at.desc())).all()
        return [temu_session_dict(row) for row in rows]


def add_temu_login_log(user_id: Optional[int], account_masked: str, action: str, code: str = "", message: str = "", ip: str = "") -> None:
    with db_session() as session:
        session.add(TemuLoginLog(
            user_id=user_id,
            account_masked=account_masked or "",
            action=action,
            code=str(code or "")[:40],
            message=str(message or "")[:255],
            ip=(ip or "")[:64],
        ))


def delete_temu_login_logs(ids: list[int]) -> int:
    """按 id 批量删除登录日志，返回删除条数。"""
    cleaned = [int(x) for x in (ids or []) if str(x).strip().isdigit()]
    if not cleaned:
        return 0
    with db_session() as session:
        rows = session.scalars(select(TemuLoginLog).where(TemuLoginLog.id.in_(cleaned))).all()
        for row in rows:
            session.delete(row)
        return len(rows)


def list_temu_login_logs(
    limit: int = 100,
    user_id: Optional[int] = None,
    action: Optional[str] = None,
    keyword: str = "",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> list[dict]:
    with db_session() as session:
        query = select(TemuLoginLog)
        if user_id is not None:
            query = query.where(TemuLoginLog.user_id == user_id)
        if action:
            query = query.where(TemuLoginLog.action == action)
        # 关键字：账号 / 消息 / IP 任一命中
        kw = (keyword or "").strip()
        if kw:
            like = f"%{kw}%"
            query = query.where(
                or_(
                    TemuLoginLog.account_masked.like(like),
                    TemuLoginLog.message.like(like),
                    TemuLoginLog.ip.like(like),
                )
            )
        if start is not None:
            query = query.where(TemuLoginLog.created_at >= start)
        if end is not None:
            query = query.where(TemuLoginLog.created_at <= end)
        query = query.order_by(TemuLoginLog.id.desc()).limit(max(1, min(int(limit), 500)))
        return [
            {
                "id": row.id,
                "user_id": row.user_id,
                "account_masked": row.account_masked,
                "action": row.action,
                "code": row.code,
                "message": row.message,
                "ip": row.ip,
                "created_at": _user_timestamp(row.created_at),
            }
            for row in session.scalars(query).all()
        ]


def _store_account_dict(row: TemuStoreAccount) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "account": row.account or "",
        "account_hash": row.account_hash or "",
        "account_masked": row.account_masked or "",
        "label": row.label or "",
        "mall_name": row.mall_name or "",
        "key_version": row.key_version,
        "created_at": _user_timestamp(row.created_at),
        "updated_at": _user_timestamp(row.updated_at),
        "last_used_at": _user_timestamp(row.last_used_at),
    }


def list_store_accounts(user_id: int) -> list[dict]:
    with db_session() as session:
        rows = session.scalars(
            select(TemuStoreAccount)
            .where(TemuStoreAccount.user_id == user_id)
            .order_by(TemuStoreAccount.updated_at.desc())
        ).all()
        return [_store_account_dict(row) for row in rows]


def get_store_account(account_id: int, user_id: Optional[int] = None) -> Optional[dict]:
    with db_session() as session:
        row = session.get(TemuStoreAccount, account_id)
        if not row or (user_id is not None and row.user_id != user_id):
            return None
        item = _store_account_dict(row)
        item["ciphertext"] = row.ciphertext
        return item


def save_store_account(
    user_id: int,
    *,
    account: str,
    account_hash: str,
    account_masked: str,
    ciphertext: str,
    key_version: int = 1,
    label: str = "",
    mall_name: str = "",
) -> dict:
    """按 (user_id, account_hash) 幂等写入：同一账号再次保存就更新密文。"""
    now = datetime.now(timezone.utc)
    with db_session() as session:
        row = session.scalar(
            select(TemuStoreAccount).where(
                TemuStoreAccount.user_id == user_id,
                TemuStoreAccount.account_hash == account_hash,
            )
        )
        if row is None:
            row = TemuStoreAccount(
                user_id=user_id,
                account=account,
                account_hash=account_hash,
                account_masked=account_masked,
                label=label or "",
                mall_name=mall_name or "",
                ciphertext=ciphertext,
                key_version=key_version,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        else:
            row.account = account
            row.account_masked = account_masked
            row.ciphertext = ciphertext
            row.key_version = key_version
            row.updated_at = now
            if label:
                row.label = label
            if mall_name:
                row.mall_name = mall_name
        session.flush()
        return _store_account_dict(row)


def touch_store_account(account_id: int) -> None:
    with db_session() as session:
        row = session.get(TemuStoreAccount, account_id)
        if row:
            row.last_used_at = datetime.now(timezone.utc)


def delete_store_account(account_id: int, user_id: int) -> bool:
    with db_session() as session:
        row = session.scalar(
            select(TemuStoreAccount).where(
                TemuStoreAccount.id == account_id,
                TemuStoreAccount.user_id == user_id,
            )
        )
        if not row:
            return False
        session.delete(row)
        return True


def get_temu_credential(user_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(TemuCredential, user_id)
        if not row:
            return None
        return {
            "user_id": row.user_id,
            "account": row.account,
            "ciphertext": row.ciphertext,
            "key_version": row.key_version,
            "updated_at": _user_timestamp(row.updated_at),
        }


def save_temu_credential(user_id: int, account: str, ciphertext: str, key_version: int = 1) -> None:
    with db_session() as session:
        row = session.get(TemuCredential, user_id)
        if not row:
            row = TemuCredential(user_id=user_id)
            session.add(row)
        row.account = account or ""
        row.ciphertext = ciphertext or ""
        row.key_version = key_version
        row.updated_at = datetime.now(timezone.utc)


def delete_temu_credential(user_id: int) -> bool:
    with db_session() as session:
        row = session.get(TemuCredential, user_id)
        if not row:
            return False
        session.delete(row)
        return True


# ==================== 客服写操作事务（temu_kefu_actions） ====================

_KEFU_ACTION_FIELDS = {
    "user_id", "batch_id", "account_masked", "tool_id", "tool_name", "data_type", "data_type_name",
    "data_id", "reason_code", "reason_detail", "stage", "preview", "product_snapshot",
    "parent_msg_id", "intercept_code", "intercept_message", "request_body", "response",
    "msg_id", "robot_reply", "error", "sent_at", "finished_at", "retry_count", "next_retry_at",
}
_KEFU_JSON_FIELDS = ("preview", "product_snapshot", "request_body", "response", "robot_reply")


def _json_or_none(value: str):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return None


def kefu_action_dict(row: Optional[TemuKefuAction]) -> Optional[dict]:
    if not row:
        return None
    data = {
        "id": row.id,
        "user_id": row.user_id,
        "batch_id": row.batch_id,
        "account_masked": row.account_masked,
        "tool_id": row.tool_id,
        "tool_name": row.tool_name,
        "data_type": row.data_type,
        "data_type_name": row.data_type_name,
        "data_id": row.data_id,
        "reason_code": row.reason_code,
        "reason_detail": row.reason_detail,
        "stage": row.stage,
        "parent_msg_id": row.parent_msg_id,
        "intercept_code": row.intercept_code,
        "intercept_message": row.intercept_message,
        "msg_id": row.msg_id,
        "error": row.error,
        "retry_count": row.retry_count or 0,
        "next_retry_at": _user_timestamp(row.next_retry_at),
        "created_at": _user_timestamp(row.created_at),
        "sent_at": _user_timestamp(row.sent_at),
        "finished_at": _user_timestamp(row.finished_at),
    }
    for name in _KEFU_JSON_FIELDS:
        data[name] = _json_or_none(getattr(row, name))
    return data


def create_kefu_action(action_id: str, **fields) -> dict:
    with db_session() as session:
        row = TemuKefuAction(id=action_id)
        for key, value in fields.items():
            if key not in _KEFU_ACTION_FIELDS:
                continue
            if key in _KEFU_JSON_FIELDS and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            setattr(row, key, value)
        session.add(row)
        session.flush()
        return kefu_action_dict(row)


def get_kefu_action(action_id: str) -> Optional[dict]:
    with db_session() as session:
        return kefu_action_dict(session.get(TemuKefuAction, action_id))


def update_kefu_action(action_id: str, **fields) -> Optional[dict]:
    with db_session() as session:
        row = session.get(TemuKefuAction, action_id)
        if not row:
            return None
        for key, value in fields.items():
            if key not in _KEFU_ACTION_FIELDS:
                continue
            if key in _KEFU_JSON_FIELDS and value is not None and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            setattr(row, key, value)
        return kefu_action_dict(row)


def list_kefu_actions(
    limit: int = 50,
    user_id: Optional[int] = None,
    stage: Optional[str] = None,
    keyword: str = "",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> list[dict]:
    with db_session() as session:
        query = select(TemuKefuAction)
        if user_id is not None:
            query = query.where(TemuKefuAction.user_id == user_id)
        if stage:
            query = query.where(TemuKefuAction.stage == stage)
        # 关键字：账号 / 工具名 / 商品 ID / 原因 任一命中
        kw = (keyword or "").strip()
        if kw:
            like = f"%{kw}%"
            query = query.where(
                or_(
                    TemuKefuAction.account_masked.like(like),
                    TemuKefuAction.tool_name.like(like),
                    TemuKefuAction.data_id.like(like),
                    TemuKefuAction.reason_detail.like(like),
                )
            )
        if start is not None:
            query = query.where(TemuKefuAction.created_at >= start)
        if end is not None:
            query = query.where(TemuKefuAction.created_at <= end)
        query = query.order_by(TemuKefuAction.created_at.desc()).limit(max(1, min(int(limit), 200)))
        return [kefu_action_dict(row) for row in session.scalars(query).all()]


def delete_kefu_actions(ids: list[str]) -> int:
    """按 id 批量删除客服操作审计记录，返回删除条数。"""
    cleaned = [str(x).strip() for x in (ids or []) if str(x).strip()]
    if not cleaned:
        return 0
    with db_session() as session:
        rows = session.scalars(select(TemuKefuAction).where(TemuKefuAction.id.in_(cleaned))).all()
        for row in rows:
            session.delete(row)
        return len(rows)


def list_kefu_actions_by_batch(batch_id: str) -> list[dict]:
    """按创建顺序返回一批里的全部操作（进度列表用）。"""
    with db_session() as session:
        rows = session.scalars(
            select(TemuKefuAction)
            .where(TemuKefuAction.batch_id == batch_id)
            .order_by(TemuKefuAction.created_at.asc(), TemuKefuAction.id.asc())
        ).all()
        return [kefu_action_dict(row) for row in rows]


def latest_kefu_sent_at(account_masked: str) -> Optional[datetime]:
    """该（脱敏）账号最近一次成功提交的时间，用于隐形限流保护。"""
    if not account_masked:
        return None
    with db_session() as session:
        row = session.scalars(
            select(TemuKefuAction)
            .where(
                TemuKefuAction.account_masked == account_masked,
                TemuKefuAction.sent_at.isnot(None),
            )
            .order_by(TemuKefuAction.sent_at.desc())
            .limit(1)
        ).first()
        return row.sent_at if row else None


def latest_kefu_parent_msg_id(account_masked: str, tool_id: Optional[str] = None) -> str:
    """该账号最近一次成功提交用过的 parentMsgId。

    工具卡片（contentType=6）只在会话早期推送，随后会被大量提交/受理消息挤出
    「最近 50 条」窗口；而 parentMsgId 本身在会话内可长期复用（实测同一 ID 用了 17 次），
    所以卡片拉不到时用这里兜底，不必让用户重开会话。
    """
    if not account_masked:
        return ""
    with db_session() as session:
        query = select(TemuKefuAction).where(
            TemuKefuAction.account_masked == account_masked,
            TemuKefuAction.parent_msg_id != "",
            TemuKefuAction.stage.in_(("sent", "accepted", "replied")),
        )
        if tool_id:
            query = query.where(TemuKefuAction.tool_id == tool_id)
        query = query.order_by(TemuKefuAction.sent_at.desc()).limit(1)
        row = session.scalars(query).first()
        return (row.parent_msg_id or "") if row else ""


def list_kefu_retry_candidates(now: datetime, limit: int = 10) -> list[dict]:
    """到期待重试的操作（stage=retry_pending 且 next_retry_at <= now）。"""
    with db_session() as session:
        rows = session.scalars(
            select(TemuKefuAction)
            .where(
                TemuKefuAction.stage == "retry_pending",
                TemuKefuAction.next_retry_at.isnot(None),
                TemuKefuAction.next_retry_at <= now,
            )
            .order_by(TemuKefuAction.next_retry_at.asc())
            .limit(max(1, min(int(limit), 50)))
        ).all()
        return [kefu_action_dict(row) for row in rows]


class ProductCreateLog(Base):
    """每次建品的落库记录：用户管理页的「今日/历史创建数」统计来源。

    批量创建时每条商品也各记一行（batch=True），失败也记，error 里是原因。
    """

    __tablename__ = "product_create_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    product_name: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(12), default="ok")  # ok / failed
    error: Mapped[str] = mapped_column(String(500), default="")
    product_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    batch: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ProductBatchState(Base):
    """批量创建任务的进度快照（一用户一条，覆盖式）。

    之前只存在进程内存里，后端一重启进度就没了，前端轮询看到 idle 会以为任务丢了。
    现在每次状态变更写穿到库，重启后能恢复。
    """

    __tablename__ = "product_batch_states"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ProductFormTemplate(Base):
    """手动创建商品的「表单模板」：把一批填好的属性存下来，下次复用。

    复用时刻意跳过易变字段（标题、图片、货号、颜色）——那些每个商品都不一样。
    """

    __tablename__ = "product_form_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    # 绑定到哪个 Temu 店铺（sha1(account) 前 16 位，与 bridge 同一套哈希）。
    # 空表示「老数据 / 不区分店铺」，对所有店铺可见。
    account_hash: Mapped[str] = mapped_column(String(40), default="", index=True)
    # 存的是 buildForm() 的 JSON 快照
    form_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


# ==================== 批量任务（temu_kefu_batches） ====================

_KEFU_BATCH_FIELDS = {
    "user_id", "account_masked", "tool_id", "tool_name", "data_type_name",
    "reason_code", "reason_detail", "status", "total", "succeeded", "failed",
    "skipped", "error", "started_at", "finished_at",
}


def kefu_batch_dict(row: Optional[TemuKefuBatch]) -> Optional[dict]:
    if not row:
        return None
    return {
        "id": row.id,
        "user_id": row.user_id,
        "account_masked": row.account_masked,
        "tool_id": row.tool_id,
        "tool_name": row.tool_name,
        "data_type_name": row.data_type_name,
        "reason_code": row.reason_code,
        "reason_detail": row.reason_detail,
        "status": row.status,
        "total": row.total,
        "succeeded": row.succeeded,
        "failed": row.failed,
        "skipped": row.skipped,
        "error": row.error,
        "created_at": _user_timestamp(row.created_at),
        "started_at": _user_timestamp(row.started_at),
        "finished_at": _user_timestamp(row.finished_at),
    }


def create_kefu_batch(batch_id: str, **fields) -> dict:
    with db_session() as session:
        row = TemuKefuBatch(id=batch_id)
        for key, value in fields.items():
            if key in _KEFU_BATCH_FIELDS:
                setattr(row, key, value)
        session.add(row)
        session.flush()
        return kefu_batch_dict(row)


def update_kefu_batch(batch_id: str, **fields) -> Optional[dict]:
    with db_session() as session:
        row = session.get(TemuKefuBatch, batch_id)
        if not row:
            return None
        for key, value in fields.items():
            if key in _KEFU_BATCH_FIELDS:
                setattr(row, key, value)
        return kefu_batch_dict(row)


def get_kefu_batch(batch_id: str) -> Optional[dict]:
    with db_session() as session:
        return kefu_batch_dict(session.get(TemuKefuBatch, batch_id))


def list_kefu_batches(user_id: Optional[int] = None, limit: int = 20) -> list[dict]:
    with db_session() as session:
        query = select(TemuKefuBatch)
        if user_id is not None:
            query = query.where(TemuKefuBatch.user_id == user_id)
        query = query.order_by(TemuKefuBatch.created_at.desc()).limit(max(1, min(int(limit), 100)))
        return [kefu_batch_dict(row) for row in session.scalars(query).all()]


def database_status() -> dict:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "dialect": engine.dialect.name}
    except Exception:
        logger.exception("Database health check failed")
        return {"status": "error", "dialect": engine.dialect.name}


if os.environ.get("TEMUBOX_SKIP_DB_INIT") != "1":
    init_database()


def get_flag(key: str) -> bool:
    """读取布尔标记（存于 app_settings，值为 JSON true/false）。系统级，不分公司。"""
    with db_session() as session:
        row = _setting_row(session, SYSTEM_COMPANY_ID, key)
        if not row:
            return False
        try:
            return bool(json.loads(row.value))
        except (json.JSONDecodeError, TypeError):
            return False


def set_flag(key: str, value: bool = True) -> None:
    """写入布尔标记。用于记录「一次性初始化是否已完成」这类状态。"""
    with db_session() as session:
        row = _setting_row(session, SYSTEM_COMPANY_ID, key)
        encoded = json.dumps(bool(value))
        if row:
            row.value = encoded
            row.updated_at = datetime.now(timezone.utc)
        else:
            session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key=key, value=encoded))

def list_product_create_logs(
    user_id: int,
    *,
    status: str = "",
    keyword: str = "",
    page: int = 1,
    size: int = 20,
) -> dict:
    """当前用户的建品记录（操作记录页「商品创建」用）。

    status 可选 ok / failed；keyword 匹配商品名。
    """
    from sqlalchemy import func, select

    conds = [ProductCreateLog.user_id == int(user_id)]
    if status in ("ok", "failed"):
        conds.append(ProductCreateLog.status == status)
    kw = (keyword or "").strip()
    if kw:
        conds.append(ProductCreateLog.product_name.ilike(f"%{kw}%"))

    page = max(1, int(page or 1))
    size = min(100, max(1, int(size or 20)))
    with db_session() as session:
        total = session.scalar(select(func.count()).select_from(ProductCreateLog).where(*conds)) or 0
        rows = session.scalars(
            select(ProductCreateLog)
            .where(*conds)
            .order_by(ProductCreateLog.created_at.desc(), ProductCreateLog.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        ok_count = session.scalar(
            select(func.count()).select_from(ProductCreateLog).where(*conds, ProductCreateLog.status == "ok")
        ) or 0
        items = [
            {
                "id": r.id,
                "product_name": r.product_name,
                "status": r.status,
                "error": r.error or "",
                "product_id": r.product_id,
                "batch": bool(r.batch),
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]
    return {
        "items": items,
        "total": int(total),
        "ok": int(ok_count),
        "failed": int(total) - int(ok_count),
        "page": page,
        "size": size,
    }


def log_product_create(
    user_id: int,
    product_name: str,
    *,
    status: str = "ok",
    error: str = "",
    product_id: Optional[int] = None,
    batch: bool = False,
) -> None:
    """记一条建品日志（失败不抛出，统计用途不能反过来影响建品）。"""
    try:
        with db_session() as session:
            session.add(
                ProductCreateLog(
                    user_id=int(user_id),
                    product_name=str(product_name or "")[:255],
                    status=str(status or "ok")[:12],
                    error=str(error or "")[:500],
                    product_id=product_id,
                    batch=bool(batch),
                )
            )
    except Exception:  # noqa: BLE001 - 日志失败不影响主流程
        logging.getLogger("temubox.product").warning("写建品日志失败", exc_info=True)


def product_create_stats(user_id: Optional[int] = None) -> dict:
    """建品统计：总成功数、今日成功数、失败数。user_id=None 时统计全站。"""
    from datetime import timedelta

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with db_session() as session:
        def _count(*conds):
            stmt = select(func.count()).select_from(ProductCreateLog)
            for c in conds:
                stmt = stmt.where(c)
            return session.scalar(stmt) or 0

        base = [] if user_id is None else [ProductCreateLog.user_id == int(user_id)]
        ok = [ProductCreateLog.status == "ok"]
        return {
            "total_ok": _count(*(base + ok)),
            "today_ok": _count(*(base + ok + [ProductCreateLog.created_at >= today])),
            "week_ok": _count(*(base + ok + [ProductCreateLog.created_at >= now - timedelta(days=7)])),
            "failed": _count(*(base + [ProductCreateLog.status == "failed"])),
        }

def save_batch_state(user_id: int, payload: dict) -> None:
    """写穿批量任务进度（失败只记日志，不能反过来影响建品）。"""
    try:
        with db_session() as session:
            row = session.get(ProductBatchState, int(user_id))
            encoded = json.dumps(payload, ensure_ascii=False)
            if row:
                row.payload = encoded
                row.updated_at = datetime.now(timezone.utc)
            else:
                session.add(ProductBatchState(user_id=int(user_id), payload=encoded))
    except Exception:  # noqa: BLE001
        logging.getLogger("temubox.product").warning("写批量进度失败", exc_info=True)


def load_batch_state(user_id: int) -> Optional[dict]:
    """读回批量任务进度（没有返回 None）。"""
    try:
        with db_session() as session:
            row = session.get(ProductBatchState, int(user_id))
            if not row or not row.payload:
                return None
            data = json.loads(row.payload)
            return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


# ==================== 工具参数（按公司隔离） ====================

TOOL_TITLE_SETTING_PREFIX = "tool_title:"


def _tool_title_setting_key(tool_code: str) -> str:
    return f"{TOOL_TITLE_SETTING_PREFIX}{tool_code}"


def get_tool_title(tool_code: str, company_id: Optional[int] = None) -> Optional[str]:
    """读取公司自定义的工具标题；未设置时返回 None，由调用方使用目录默认标题。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(AppSetting, (cid, _tool_title_setting_key(tool_code)))
        title = (row.value or "").strip() if row else ""
        return title or None


def save_tool_title(tool_code: str, title: str, company_id: Optional[int] = None) -> str:
    """保存公司自定义工具标题。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        key = _tool_title_setting_key(tool_code)
        row = session.get(AppSetting, (cid, key))
        if row is None:
            session.add(AppSetting(company_id=cid, key=key, value=title))
        else:
            row.value = title
            row.updated_at = datetime.now(timezone.utc)
        return title


def reset_tool_title(tool_code: str, company_id: Optional[int] = None) -> bool:
    """删除公司自定义标题，恢复工具目录里的默认标题。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(AppSetting, (cid, _tool_title_setting_key(tool_code)))
        if row is None:
            return False
        session.delete(row)
        return True


def get_tool_config(tool_code: str, company_id: Optional[int] = None) -> Optional[dict]:
    """读回某个工具保存过的参数；没保存过返回 None（调用方自行回退到默认参数）。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.scalars(
            select(ToolConfig).where(ToolConfig.company_id == cid, ToolConfig.tool_code == tool_code)
        ).first()
        if row is None:
            return None
        try:
            config = json.loads(row.config_json)
        except json.JSONDecodeError:
            return None
        return {
            "config": config if isinstance(config, dict) else {},
            "version": int(row.version or 1),
            "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


def save_tool_config(tool_code: str, config: dict, company_id: Optional[int] = None, updated_by: Optional[int] = None) -> dict:
    """保存工具参数；每保存一次 version +1，便于事后确认某个结果用的哪版参数。"""
    encoded = json.dumps(config, ensure_ascii=False)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.scalars(
            select(ToolConfig).where(ToolConfig.company_id == cid, ToolConfig.tool_code == tool_code)
        ).first()
        if row is None:
            row = ToolConfig(company_id=cid, tool_code=tool_code, config_json=encoded, version=1, updated_by=updated_by)
            session.add(row)
        else:
            row.config_json = encoded
            row.version = int(row.version or 1) + 1
            row.updated_by = updated_by
            row.updated_at = datetime.now(timezone.utc)
        session.flush()
        return {
            "config": config,
            "version": int(row.version),
            "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


def reset_tool_config(tool_code: str, company_id: Optional[int] = None) -> bool:
    """删掉保存的参数，回落到代码里的默认值。"""
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.scalars(
            select(ToolConfig).where(ToolConfig.company_id == cid, ToolConfig.tool_code == tool_code)
        ).first()
        if row is None:
            return False
        session.delete(row)
        return True


# ==================== 活动 ID 利润预设（按公司 + 用户隔离） ====================


def _profit_preset_dict(row: ActivityProfitPreset) -> dict:
    try:
        rules = json.loads(row.rules_json or "[]")
    except json.JSONDecodeError:
        rules = []
    return {
        "id": row.id,
        "name": row.name,
        "rules": rules if isinstance(rules, list) else [],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_activity_profit_presets(user_id: int, company_id: Optional[int] = None) -> list[dict]:
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        rows = session.scalars(
            select(ActivityProfitPreset)
            .where(ActivityProfitPreset.company_id == cid, ActivityProfitPreset.user_id == int(user_id))
            .order_by(ActivityProfitPreset.updated_at.desc(), ActivityProfitPreset.id.desc())
        ).all()
        return [_profit_preset_dict(row) for row in rows]


def save_activity_profit_preset(
    user_id: int,
    name: str,
    rules: list,
    company_id: Optional[int] = None,
    preset_id: Optional[int] = None,
) -> dict:
    """新建或更新预设。

    同名已存在时更新那一条（同一用户下名称唯一），避免用户重复点保存报错。
    """
    encoded = json.dumps(rules, ensure_ascii=False)
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = None
        if preset_id is not None:
            row = session.get(ActivityProfitPreset, int(preset_id))
            if row is not None and (row.user_id != int(user_id) or row.company_id != cid):
                # 别人的预设不能被改，按「不存在」处理，不泄露存在性
                row = None
        if row is None:
            row = session.scalars(
                select(ActivityProfitPreset).where(
                    ActivityProfitPreset.company_id == cid,
                    ActivityProfitPreset.user_id == int(user_id),
                    ActivityProfitPreset.name == name,
                )
            ).first()
        elif row.name != name:
            # 改名时不能撞上自己的另一条预设，否则唯一约束会抛 IntegrityError（500）
            dup = session.scalars(
                select(ActivityProfitPreset).where(
                    ActivityProfitPreset.company_id == cid,
                    ActivityProfitPreset.user_id == int(user_id),
                    ActivityProfitPreset.name == name,
                    ActivityProfitPreset.id != row.id,
                )
            ).first()
            if dup is not None:
                raise ValueError(f"已有同名预设「{name}」，换一个名字")
        if row is None:
            row = ActivityProfitPreset(company_id=cid, user_id=int(user_id), name=name, rules_json=encoded)
            session.add(row)
        else:
            row.name = name
            row.rules_json = encoded
            row.updated_at = datetime.now(timezone.utc)
        session.flush()
        return _profit_preset_dict(row)


def delete_activity_profit_preset(preset_id: int, user_id: int, company_id: Optional[int] = None) -> bool:
    with db_session() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(ActivityProfitPreset, int(preset_id))
        if row is None or row.user_id != int(user_id) or row.company_id != cid:
            return False
        session.delete(row)
        return True


# ==================== 全局共享权限组 ====================


def _permission_group_dict(row: PermissionGroup) -> dict:
    try:
        permissions = json.loads(row.permissions_json or "{}")
    except json.JSONDecodeError:
        permissions = {}
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "permissions": permissions if isinstance(permissions, dict) else {},
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_permission_groups() -> list[dict]:
    with db_session() as session:
        rows = session.scalars(select(PermissionGroup).order_by(PermissionGroup.name, PermissionGroup.id)).all()
        return [_permission_group_dict(row) for row in rows]


def get_permission_group(group_id: int) -> Optional[dict]:
    with db_session() as session:
        row = session.get(PermissionGroup, int(group_id))
        return _permission_group_dict(row) if row else None


def create_permission_group(name: str, description: str, permissions: dict, created_by: Optional[int]) -> dict:
    with db_session() as session:
        duplicate = session.scalars(select(PermissionGroup).where(PermissionGroup.name == name)).first()
        if duplicate is not None:
            raise ValueError("已有同名权限组")
        row = PermissionGroup(
            name=name,
            description=description,
            permissions_json=json.dumps(permissions, ensure_ascii=False),
            created_by=created_by,
        )
        session.add(row)
        session.flush()
        return _permission_group_dict(row)


def update_permission_group(group_id: int, name: str, description: str, permissions: dict) -> Optional[dict]:
    with db_session() as session:
        row = session.get(PermissionGroup, int(group_id))
        if row is None:
            return None
        duplicate = session.scalars(
            select(PermissionGroup).where(PermissionGroup.name == name, PermissionGroup.id != int(group_id))
        ).first()
        if duplicate is not None:
            raise ValueError("已有同名权限组")
        row.name = name
        row.description = description
        row.permissions_json = json.dumps(permissions, ensure_ascii=False)
        row.updated_at = datetime.now(timezone.utc)
        session.flush()
        return _permission_group_dict(row)


def delete_permission_group(group_id: int) -> bool:
    with db_session() as session:
        row = session.get(PermissionGroup, int(group_id))
        if row is None:
            return False
        session.delete(row)
        return True
