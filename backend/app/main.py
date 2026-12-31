from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import urllib.request
import os
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Optional

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from openpyxl import load_workbook

from app.config import (
    AUTH_SECRET_IS_DEFAULT,
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    CLEANUP_INTERVAL_SECONDS,
    COOKIE_SECURE,
    FEISHU_INVENTORY_COMPANY_CODE,
    INVENTORY_DIR,
    INVENTORY_PATH,
    MAX_UPLOAD_BYTES,
    PI_AGENT_TOKEN,
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE,
    IMAGE_UPLOADS_DIR,
    ensure_directories,
)
from app.database import (
    list_product_create_logs,
    get_temu_session,
    create_user,
    delete_activity_profit_preset,
    list_activity_profit_presets,
    save_activity_profit_preset,
    create_permission_group,
    delete_permission_group,
    approve_user_with_permissions,
    bulk_approve_users_with_permissions,
    get_permission_group,
    list_permission_groups,
    update_permission_group,
    database_status,
    create_inventory_item,
    delete_inventory_item,
    update_inventory_item,
    delete_user,
    ensure_admin_user,
    get_user,
    get_user_by_username,
    get_temu_credential,
    list_users,
    list_companies,
    get_company,
    create_company,
    update_company,
    delete_company,
    ensure_default_company,
    delete_audit_logs,
    delete_kefu_actions,
    delete_temu_login_logs,
    list_temu_login_logs,
    update_user_credentials,
    update_user_status,
    bulk_delete_users,
    bulk_update_users,
    count_half_entries,
    company_headcost_enabled,
    save_activity_skc_rules,
    get_company_business_profile,
    get_company_inventory_profile,
    update_company_business_profile,
    get_activity_skc_rules,
)
from app.schemas import ActivitySkuRulesPayload, AdminUserBulkDeleteRequest, AdminUserBulkUpdateRequest, AdminUserUpdateRequest, CompanyBusinessProfileRequest, CompanyCreateRequest, CompanyUpdateRequest, FeishuColumnOrderPayload, FeishuColumnWidthsPayload, FeishuSettingsPayload, FeishuTableCreatePayload, FeishuTableUpdatePayload, HalfHeadcostCreateRequest, HalfHeadcostUpdateRequest, InventoryApplyRequest, InventoryItemCreateRequest, InventoryItemUpdateRequest, LoginRequest, PdfToolSettingsPayload, RegionCreateRequest, RegionUpdateRequest, RegisterRequest, SettingsPayload, SkuQueryRequest, StoreKefuActionRequest, StoreKefuBatchRequest, StoreKefuQueryBatchRequest, StoreKefuQueryRequest, StoreLoginRequest, SystemSettingsPayload, PermissionGroupCreateRequest, PermissionGroupUpdateRequest, UserApproveRequest, WeightHeadcostCreateRequest, WeightHeadcostUpdateRequest
from app.services.auth import admin_access, admin_user, company_scope, current_user, hash_password, login_user, make_session, public_user, store_user, validate_username
from app.services import activity_cost, audit, permissions, credential_cipher, feishu_settings, feishu_sync, feishu_tables, product_create, product_templates, store_accounts, store_goods, store_kefu, store_kefu_actions, store_kefu_batch, store_kefu_retry, store_session, system, updater
from app.services import image_brand_assets, image_ecom, image_studio
from app.services import pdf_tools
from app.services.pdf_jobs import pdf_job_manager
from app.services import pricing as pricing_service
from app.services import tools as tool_service
from app.tool_catalog import TOOLS as TOOL_CATALOG, tool_module_key
from app.services.store_session import StoreError
from app.services.business_profiles import BUSINESS_PROFILES, BusinessProfileNotConfigured, business_profile_defaults
from app.services.cleanup import cleanup_scheduler, purge_all, run_once as run_cleanup_once
from app.services.half_headcost import delete_entry, entry_exists, load_entries, merge_upload, save_entry
from app.services.weight_headcost import delete_entry as delete_weight_entry, entry_exists as weight_entry_exists, headcost_for_weight, load_entries as load_weight_entries, merge_upload as merge_weight_upload, save_entry as save_weight_entry
from app.services.activity import MAX_PREVIEW_PAGE_SIZE, MAX_PREVIEW_ROWS, PREVIEW_RESULT_FILTERS, normalize_drop_skc_list, normalize_id_profit_rules, normalize_parse_config, preview_activity_workbook
from app.services.activity_tasks import activity_task_manager
from app.services.monitoring import snapshot as monitoring_snapshot
from app.services.regions import create_region, delete_region, get_region_profile, list_regions, region_snapshot, update_region
from app.services.inventory import all_pending_uploads, apply_pending_upload, build_inventory_filter_options, discard_pending_upload, filter_catalog_items, inventory_path_for, inventory_source_available, invalidate_cache, inventory_status, load_price_catalog, stage_pending_upload
from app.services.feishu_inventory import FeishuInventoryError
from app.services.table_filters import parse_table_filters
from app.services.taskpool import QueueFullError
from app.services.tasks import task_manager
from app.version import info as version_info, version as app_version


ensure_directories()
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

logger = logging.getLogger("temubox.store")

if AUTH_SECRET_IS_DEFAULT:
    logger.warning(
        "AUTH_SECRET 仍是默认值，会话 cookie 可被伪造；请在 .env 或环境变量里设置一个随机密钥"
    )

app = FastAPI(
    title="Temu-Box API",
    version=app_version(),
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)


@app.exception_handler(BusinessProfileNotConfigured)
async def business_profile_not_configured(request: Request, exc: BusinessProfileNotConfigured):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== 模块权限守卫 ====================
# 前端隐藏菜单只挡住普通操作；这里才是真正的边界：
# 没有对应模块权限时，直接调 API 也返回 403。
_STORE_WRITE_HINTS = ("/create", "/preview", "/batch", "/upload", "/material")


def _module_rule(path: str, method: str) -> Optional[tuple[str, Optional[str]]]:
    """路径 → (一级模块, 店铺二级模块)。None 表示不拦。"""
    if not path.startswith("/api/"):
        return None
    # 公共接口：登录、健康检查、自身信息、模块清单
    if path.startswith(("/api/auth/", "/api/health", "/api/permissions", "/api/version", "/api/status")):
        return None
    if path.startswith("/api/admin/"):
        return None  # 由 admin_access 依赖按后台模块逐页判定
    if path.startswith("/api/store/"):
        sub = path[len("/api/store/"):]
        if sub.startswith("kefu"):
            return ("store", "kefu")
        if sub.startswith("actions"):
            return ("store", "actions")
        if sub.startswith("goods"):
            return ("store", "goods")
        if sub.startswith("products"):
            # 查询/模板/素材走 goods，创建/预览/批量/上传走 create
            if method in ("POST", "PUT", "PATCH", "DELETE") or any(h in path for h in _STORE_WRITE_HINTS):
                return ("store", "create")
            return ("store", "goods")
        return ("store", None)
    if path.startswith(("/api/image/", "/api/image-jobs", "/api/image-batches", "/api/image-presets", "/api/image-uploads", "/api/image-materials", "/api/image-gallery", "/api/images/")):
        return ("image", None)
    if path.startswith("/api/inventory"):
        return ("inventory", None)
    if path.startswith("/api/tools"):
        # 列表接口要「工具箱」本身；具体工具（/api/tools/<code>...）要该工具的细分权限
        rest = path[len("/api/tools"):].strip("/")
        if rest:
            tool_code = rest.split("/")[0]
            if any(item["code"] == tool_code for item in TOOL_CATALOG):
                return (tool_module_key(tool_code), None)
        return ("tools", None)
    if path.startswith("/api/activities"):
        return ("activities", None)
    if path.startswith("/api/tasks"):
        return ("tasks", None)
    return None


@app.middleware("http")
async def module_guard(request: Request, call_next):
    path = request.url.path
    rule = _module_rule(path, request.method)
    # 头程名单：用户端标签页（业务模块）与后台标签页（后台模块）共用同一批接口，
    # 任一命中即放行，避免只被授予后台权限的账号被业务模块挡住
    headcost = permissions.headcost_access_for(path) if rule is None else None
    if rule is None and headcost is None:
        return await call_next(request)

    try:
        user = current_user(request)
    except HTTPException:
        # 未登录交给原接口返回 401，这里不抢答
        return await call_next(request)

    if headcost is not None:
        business_key, admin_key = headcost
        if permissions.has_module(user, business_key) or permissions.has_admin_module(user, admin_key):
            return await call_next(request)
        return JSONResponse(
            status_code=403,
            content={"detail": f"没有「{permissions.label_of(business_key)}」权限，请联系管理员开通"},
        )

    module, sub_module = rule
    if not permissions.has_module(user, module):
        return JSONResponse(
            status_code=403,
            content={"detail": f"没有「{permissions.label_of(module)}」模块权限，请联系管理员开通"},
        )
    if sub_module and not permissions.has_store_module(user, sub_module):
        return JSONResponse(
            status_code=403,
            content={"detail": f"没有店铺管理里的「{permissions.label_of(sub_module)}」权限，请联系管理员开通"},
        )
    return await call_next(request)



@app.on_event("startup")
def bootstrap_admin() -> None:
    if ADMIN_PASSWORD:
        ensure_admin_user(ADMIN_USERNAME, hash_password(ADMIN_PASSWORD))
    elif not get_user_by_username(ADMIN_USERNAME):
        logging.getLogger("temubox.auth").warning("ADMIN_PASSWORD 未配置，管理员账号尚未创建")
    # 管理员建好之后再回填一次：init_database 阶段还没有 admin 账号，
    # 这一步保证它也归属默认公司（幂等，只补 company_id 为空的）
    ensure_default_company()
    pdf_tools.apply_settings(system.get())
    pdf_job_manager.apply_settings(system.get())
    cleanup_scheduler.start()
    feishu_sync.feishu_sync_scheduler.start()
    # 线程只能 start 一次：多个 TestClient / 多次 startup 时保持幂等
    if not store_kefu_retry.scheduler.is_alive():
        store_kefu_retry.scheduler.start()
    image_studio.resume_queued_jobs()
    image_ecom.recover_adaptive_workflows()
    image_ecom.recover_interrupted_assist_tasks()


def validate_excel(upload: UploadFile) -> None:
    filename = upload.filename or ""
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail=f"{filename or '文件'} 不是 .xlsx/.xlsm 文件")


async def save_upload(upload: UploadFile, destination: Path) -> int:
    validate_excel(upload)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".upload")
    size = 0
    try:
        with temp.open("wb") as handle:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="上传文件超过服务器限制")
                handle.write(chunk)
        os.replace(temp, destination)
    finally:
        await upload.close()
        if temp.exists():
            temp.unlink()
    return size


@app.get("/api/health")
def health():
    database = database_status()
    return {"status": "ok" if database["status"] == "ok" else "degraded", "version": app.version, "database": database}


@app.post("/api/auth/register")
def register(request: RegisterRequest, http_request: Request):
    try:
        username = validate_username(request.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if get_user_by_username(username):
        raise HTTPException(status_code=409, detail="用户名已存在")
    try:
        create_user(username, hash_password(request.password), request.display_name.strip())
    except Exception as exc:
        if get_user_by_username(username):
            raise HTTPException(status_code=409, detail="用户名已存在") from exc
        raise
    audit.record(None, "auth.register", "user", username, "新用户注册，等待审核", http_request)
    return {"message": "注册成功，请等待管理员审核"}


@app.post("/api/auth/login")
def login(request: LoginRequest, http_request: Request, response: Response):
    try:
        user = login_user(request.username, request.password)
    except HTTPException as exc:
        # 失败登录没有 actor：把事件归到「被尝试账号所在公司」，
        # 否则公司管理员在审计里看不到自己公司的撞库尝试
        target = get_user_by_username(request.username)
        audit.record(
            None, "auth.login_failed", "user", request.username, exc.detail, http_request,
            company_id=(target or {}).get("company_id"),
        )
        raise
    response.set_cookie(SESSION_COOKIE_NAME, make_session(user["id"]), max_age=SESSION_MAX_AGE, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    audit.record(user, "auth.login", "user", user["username"], "登录成功", http_request)
    # 必须带上权限快照，和 /api/auth/me 保持同构：
    # 前端登录后直接用这个对象刷菜单，缺 modules 会让普通用户登录后导航栏全空，
    # 只有手动刷新页面（重新走 /api/auth/me）才恢复。管理员不受影响（恒全开），
    # 所以这个坑只在普通账号上暴露。
    return {**public_user(user), **permissions.apply_to_form(user)}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"message": "已退出登录"}


@app.get("/api/auth/me")
def me(user: dict = Depends(current_user)):
    return {**public_user(user), **permissions.apply_to_form(user)}


@app.get("/api/status")
def status(user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    headcost_enabled = company_headcost_enabled(company)
    half_count = count_half_entries(company_id=company) if headcost_enabled else 0
    inventory_profile = company_inventory_profile(company)
    return {
        "version": app.version,
        "inventory_enabled": bool(inventory_profile),
        "inventory": inventory_status(category=inventory_profile or "A", company_id=company) if inventory_profile else {"exists": False, "sku_count": 0, "message": "该公司库存逻辑尚未启用"},
        "headcost_enabled": headcost_enabled,
        "half_headcost_count": half_count,
        "tasks": task_manager.list(8, user["id"], company),
        # 用户端顶栏是否显示「所属公司」标签：系统设置里的开关
        "show_company_badge": bool(system.get().get("show_company_badge", True)),
    }


def company_inventory_profile(company_id: Optional[int]) -> Optional[str]:
    """内部返回公司的库存 parser key；空值代表公司库存流程尚未启用。"""
    if FEISHU_INVENTORY_COMPANY_CODE and company_id is not None:
        company = get_company(company_id)
        if company and str(company.get("code") or "").lower() == FEISHU_INVENTORY_COMPANY_CODE:
            return "FEISHU"
    return get_company_inventory_profile(company_id)


def activity_pricing_mode(company_id: Optional[int]) -> str:
    return "inventory_cost" if company_inventory_profile(company_id) == "FEISHU" else "standard"


def attach_activity_pricing_mode(settings: Optional[dict], company_id: Optional[int]) -> Optional[dict]:
    if not isinstance(settings, dict):
        return settings
    result = {**settings, "activity": {**(settings.get("activity") or {})}}
    result["activity"]["pricing_mode"] = activity_pricing_mode(company_id)
    return result


def prepare_activity_snapshot(region_code: Optional[str], company_id: Optional[int]) -> dict:
    snapshot = region_snapshot(region_code, company_id=company_id, required_module="activities")
    mode = activity_pricing_mode(snapshot.get("company_id") or company_id)
    snapshot["activity_pricing_mode"] = mode
    if mode == "inventory_cost":
        context = activity_cost.build_cost_context(snapshot.get("company_id") or company_id)
        region = snapshot.get("region") or {}
        context["default_site"] = f"{region.get('code', '')} {region.get('name', '')}".strip()
        snapshot["activity_cost_context"] = context
    return snapshot


def apply_activity_profit_override(
    snapshot: dict,
    min_percent: Optional[float],
    max_percent: Optional[float],
) -> dict:
    if snapshot.get("activity_pricing_mode") != "inventory_cost" or min_percent is None:
        return snapshot
    snapshot["settings"] = activity_cost.apply_profit_override(
        snapshot.get("settings") or {},
        min_percent,
        max_percent,
    )
    return snapshot


def require_inventory_profile(company_id: Optional[int]) -> str:
    profile = company_inventory_profile(company_id)
    if not profile:
        raise HTTPException(status_code=409, detail="当前公司库存流程尚未启用")
    return profile


def require_headcost_business(company_id: Optional[int]) -> None:
    if not company_headcost_enabled(company_id):
        raise HTTPException(status_code=409, detail="当前公司未启用头程名单业务")


# ==================== 店铺管理（每个用户登录自己的店铺） ====================

def _store_http_error(exc: StoreError) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    # 记下具体原因，400 只回给前端 detail，日志里看不到会很难排查
    logger.warning("store error [%s/%s]: %s", exc.code or "-", exc.status, exc.message)
    return HTTPException(status_code=exc.status, detail=exc.message, headers=headers)


def _client_ip(request: Request) -> str:
    # 走 nginx 反代后 request.client.host 是 Docker 内网地址，
    # 真实来源 IP 在转发头里（见 audit.client_ip）
    return audit.client_ip(request)


@app.get("/api/store/session")
def store_session_view(user: dict = Depends(store_user)):
    return store_session.view(user["id"])


@app.post("/api/store/session/send-code")
def store_session_send_code(payload: dict, user: dict = Depends(store_user)):
    """发登录验证码。触发风控（54001）时前端用来弹「获取验证码」。"""
    account = str(payload.get("account") or "").strip()
    if not account:
        session = get_temu_session(user["id"]) or {}
        account = str(session.get("account") or "")
    if not account:
        raise HTTPException(status_code=400, detail="请先填写账号")
    try:
        return temu_bridge.send_login_code(account, payload.get("contact_type"))
    except StoreError as exc:
        raise _store_http_error(exc) from None
    except Exception as exc:  # noqa: BLE001 - bridge 侧错误统一转 502
        raise HTTPException(status_code=502, detail=f"发码失败：{exc}") from None


@app.post("/api/store/session/login")
def store_session_login(payload: StoreLoginRequest, request: Request, user: dict = Depends(store_user)):
    try:
        data = store_session.login(
            user,
            account=payload.account or "",
            password=payload.password or "",
            mall_id=payload.mall_id,
            remember=payload.remember,
            use_remembered=payload.use_remembered,
            account_id=payload.account_id,
            verify_code=payload.verify_code,
            ip=_client_ip(request),
        )
    except StoreError as exc:
        audit.record(
            user,
            "store.login_failed",
            "temu_session",
            store_session.mask_account(payload.account or ""),
            exc.message,
            request,
        )
        raise _store_http_error(exc) from None
    # 新会话的卡片 msgId 与旧会话无关，清掉缓存重新唤醒
    store_kefu.invalidate_card_cache()
    store_goods.invalidate_cache()
    audit.record(
        user,
        "store.login",
        "temu_session",
        data.get("account_masked", ""),
        f"登录店铺：{data.get('mall_name') or ''}",
        request,
    )
    return data


@app.post("/api/store/session/logout")
def store_session_logout(request: Request, user: dict = Depends(store_user)):
    data = store_session.logout(user, ip=_client_ip(request))
    # 换会话/退出后旧卡片 msgId 不可再用
    store_kefu.invalidate_card_cache()
    store_goods.invalidate_cache()
    audit.record(user, "store.logout", "temu_session", data.get("account_masked", ""), "退出店铺登录", request)
    return data


@app.get("/api/store/accounts")
def store_list_accounts(user: dict = Depends(store_user)):
    """当前用户保存的店铺账号列表（不含密码）。"""
    try:
        return {"items": store_accounts.list_for_user(user["id"])}
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/accounts")
async def store_add_account(payload: dict, request: Request, user: dict = Depends(store_user)):
    """新增/更新一个店铺账号密码（默认调用方已勾选保存）。"""
    try:
        item = store_accounts.encrypt_and_save(
            user["id"],
            account=str(payload.get("account") or ""),
            password=str(payload.get("password") or ""),
            label=str(payload.get("label") or ""),
            mall_name=str(payload.get("mall_name") or ""),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None
    audit.record(user, "store.account_save", "temu_store_account", item["account_masked"], "保存店铺账号", request)
    return item


@app.delete("/api/store/accounts/{account_id}")
def store_delete_account(account_id: int, request: Request, user: dict = Depends(store_user)):
    try:
        ok = store_accounts.remove(user["id"], account_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None
    if not ok:
        raise HTTPException(status_code=404, detail="店铺账号不存在")
    audit.record(user, "store.account_delete", "temu_store_account", str(account_id), "删除店铺账号", request)
    return {"deleted": True}


@app.post("/api/store/session/refresh")
def store_session_refresh(request: Request, user: dict = Depends(store_user)):
    return store_session.refresh(user, ip=_client_ip(request))


@app.delete("/api/store/session/remember")
def store_session_forget_password(request: Request, user: dict = Depends(store_user)):
    cleared = store_session.clear_remembered(user["id"])
    audit.record(user, "store.forget_password", "temu_session", user["username"], "清除已保存的店铺密码", request)
    return {"cleared": bool(cleared)}


@app.get("/api/store/sites")
def store_sites(force: bool = Query(False), user: dict = Depends(store_user)):
    """104 个站点表（默认带缓存，force=true 强制刷新）。"""
    try:
        return {"items": store_goods.sites(user["id"], force=force)}
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/goods")
def store_goods_list(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    site: Optional[str] = Query(None, max_length=32),
    keyword: Optional[str] = Query(None, max_length=120),
    # 0 = 未发布到任何站点，1 = 已加入站点（由生命周期 selectStatus=12 推导）
    site_status: Optional[int] = Query(None, ge=0, le=1),
    # 生命周期状态：9 待选品 / 10 待处理 / 12 已加入站点 / 13 待价格校验
    select_status: Optional[int] = Query(None),
    # 搜索类型：auto（数字→SKC，其它→商品名）/ name / spu / skc / sku / extcode
    search_type: Optional[str] = Query(None, max_length=16),
    # 时间范围（1 创建 / 4 价格确认 / 6 加入站点 / 7 下架）
    time_type: Optional[int] = Query(None),
    time_begin: Optional[int] = Query(None),
    time_end: Optional[int] = Query(None),
    # 状态类筛选：逗号分隔的枚举列表
    price_review_status: Optional[str] = Query(None, max_length=64),
    sample_qc_status: Optional[str] = Query(None, max_length=64),
    todo_types: Optional[str] = Query(None, max_length=64),
    punish_status: Optional[str] = Query(None, max_length=64),
    limit_status: Optional[str] = Query(None, max_length=64),
    remove_status: Optional[int] = Query(None),
    force: bool = Query(False),
    user: dict = Depends(store_user),
):
    """商品列表（行粒度 = SKC，数据来自「上新生命周期管理」接口并走服务端筛选）。

    一次只取一页（平台连续 8~10 次请求/分钟会 40001），异常时回退商品列表接口。
    """
    def _ints(raw: Optional[str]) -> Optional[list[int]]:
        if not raw:
            return None
        values = [part.strip() for part in raw.split(",") if part.strip()]
        return [int(v) for v in values if v.lstrip("-").isdigit()] or None

    try:
        return store_goods.list_goods(
            user["id"],
            page=page,
            page_size=page_size,
            site_id=site,
            keyword=keyword,
            search_type=search_type,
            site_status=site_status,
            select_status=select_status,
            time_type=time_type,
            time_begin=time_begin,
            time_end=time_end,
            price_review_status=_ints(price_review_status),
            sample_qc_status=_ints(sample_qc_status),
            todo_types=_ints(todo_types),
            punish_status=_ints(punish_status),
            limit_status=_ints(limit_status),
            remove_status=remove_status,
            force=force,
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


# ==================== 商品创建 ====================
@app.post("/api/store/products/category/suggest")
def store_product_category_suggest(payload: dict, user: dict = Depends(store_user)):
    """按商品名推荐 Temu 类目路径（填 catPath 用）。"""
    try:
        return product_create.category_suggest(user["id"], str(payload.get("name") or ""))
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/constants")
def store_product_constants(user: dict = Depends(store_user)):
    """固定枚举：敏感类型 / SKU 分类。"""
    try:
        return product_create.constants(user["id"])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/regions")
def store_product_regions(refresh: bool = Query(False), user: dict = Depends(store_user)):
    """产地 / 制造地点候选值。"""
    try:
        return product_create.regions(user["id"], refresh=refresh)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/size-templates")
def store_product_size_templates(
    cat_id: int = Query(..., ge=1),
    site_id: int = Query(0),
    group_id: int = Query(0),
    user: dict = Depends(store_user),
):
    """尺码表模板列表（businessId → sizeTemplateIds）。按站点尺码组过滤。"""
    try:
        return product_create.size_templates(user["id"], cat_id, site_id, group_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/size-spec-config")
def store_product_size_spec_config(cat_id: int = Query(..., ge=1), user: dict = Depends(store_user)):
    """尺码体系映射（站点 → 尺码组）。"""
    try:
        return product_create.size_spec_config(user["id"], cat_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/category/config")
def store_product_category_config(
    leaf_cat_id: int = Query(..., ge=1),
    site_id: int = Query(100, ge=1),
    user: dict = Depends(store_user),
):
    """类目配置：必填项、标题长度上限、敏感属性。"""
    try:
        return product_create.category_config(user["id"], leaf_cat_id, site_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/category/search")
def store_product_category_search(payload: dict, user: dict = Depends(store_user)):
    """类目关键字搜索（多条模糊）。"""
    try:
        return product_create.category_search(
            user["id"],
            str(payload.get("keyword") or ""),
            is_en=bool(payload.get("is_en")),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/category/hints")
def store_product_category_hints(user: dict = Depends(store_user)):
    """常用推荐类目。"""
    try:
        return product_create.category_hints(user["id"])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/warehouses")
def store_product_warehouses(site_id: Optional[int] = Query(None), user: dict = Depends(store_user)):
    """发货仓列表（含名称与覆盖站点）。"""
    try:
        return product_create.warehouses(user["id"], site_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/category/children")
def store_product_category_children(
    parent_cat_id: int = Query(0, ge=0),
    user: dict = Depends(store_user),
):
    """逐级类目树（parent_cat_id=0 取一级）。"""
    try:
        return product_create.category_children(user["id"], parent_cat_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/category/path")
def store_product_category_path(payload: dict, user: dict = Depends(store_user)):
    """catId 列表反查完整类目路径。"""
    try:
        return product_create.category_path(user["id"], payload.get("cat_ids") or [])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/template")
def store_product_template(
    cat_id: int = Query(..., ge=1),
    refresh: bool = Query(False),
    user: dict = Depends(store_user),
):
    """类目模板（属性定义 + 概要），前端据此渲染表单。"""
    try:
        return product_create.category_template(user["id"], cat_id, refresh=refresh)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/describe")
def store_product_describe(payload: dict, user: dict = Depends(store_user)):
    """按已选属性返回应显示字段 / 缺失项 / 颜色尺码选项。"""
    try:
        return product_create.describe(user["id"], int(payload.get("cat_id") or 0), payload.get("selected") or {})
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/sites")
def store_product_sites(refresh: bool = Query(False), user: dict = Depends(store_user)):
    try:
        return product_create.sites(user["id"], refresh=refresh)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/env")
def store_product_env(
    site_id: Optional[int] = Query(None),
    refresh: bool = Query(False),
    user: dict = Depends(store_user),
):
    """店铺环境：可用仓库 + 运费模板（创建商品必需）。"""
    try:
        return product_create.store_env(user["id"], site_id, refresh=refresh)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/size-template/validate")
def store_product_validate_size_template(
    cat_id: int = Query(..., ge=1),
    ids: str = Query(""),
    general_size_type: int = Query(0),
    size_values: str = Query(""),
    user: dict = Depends(store_user),
):
    """预检尺码模板：类目不符 / 类型不符 / 尺码覆盖不到。"""
    try:
        return product_create.validate_size_template(
            user["id"],
            cat_id,
            [x for x in ids.split(",") if x.strip()],
            general_size_type,
            [x for x in size_values.split(",") if x.strip()],
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/image-proxy")
def store_product_image_proxy(url: str = Query(..., max_length=2000), user: dict = Depends(store_user)):
    """同源转发素材图，供前端 canvas 裁剪使用。

    浏览器的 canvas 一旦画出跨域图就会被污染，toDataURL 直接抛 SecurityError；
    而给 <img> 加 crossOrigin 又要求 CDN 返回正确的 CORS 头，缺一个头整张图都加载不出来。
    走同源代理一劳永逸：前端拿到的就是自家域名下的字节。

    ⚠️ 只允许 Temu 的图片域名，避免变成任意 URL 的 SSRF 跳板。
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed_suffix = (".kwcdn.com", ".temu.com", ".pddpic.com", ".alicdn.com")
    if parsed.scheme not in ("http", "https") or not host.endswith(allowed_suffix):
        raise HTTPException(status_code=400, detail="不允许的图片地址")

    # 磁盘缓存：同一张图第二次直接读盘（裁剪器打开时要等它，跨区域拉 CDN 太慢）
    import hashlib

    cache_dir = Path(config.DATA_DIR) / "img_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    cache_file = cache_dir / key
    if cache_file.is_file():
        return Response(content=cache_file.read_bytes(), media_type="image/jpeg")

    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://seller.kuajingmaihuo.com/"})
    try:
        with urllib.request.urlopen(request, timeout=20) as upstream:
            data = upstream.read(12 * 1024 * 1024 + 1)  # 超过 12MB 视为异常
            content_type = upstream.headers.get("Content-Type", "image/jpeg")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"获取图片失败：{exc}") from None

    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="图片过大")
    try:
        cache_file.write_bytes(data)
    except OSError:
        pass  # 缓存写失败不影响本次返回
    return Response(content=data, media_type=content_type)


@app.get("/api/store/products/form-templates")
def store_form_templates(user: dict = Depends(store_user)):
    """我的表单模板列表（只返回当前店铺的）。"""
    try:
        session = get_temu_session(user["id"]) or {}
        return product_templates.list_templates(user["id"], shop=str(session.get("account") or ""))
    except Exception as exc:  # noqa: BLE001 - 不能把 500 扔给前端而没有任何线索
        logger.exception("列表单模板失败")
        raise HTTPException(status_code=500, detail=f"列表单模板失败：{exc}") from None


@app.get("/api/store/products/form-templates/{template_id}")
def store_form_template_detail(template_id: int, user: dict = Depends(store_user)):
    """取模板内容（只返回可复用字段）。"""
    try:
        session = get_temu_session(user["id"]) or {}
        return product_templates.get_template(
            user["id"], template_id, shop=str(session.get("account") or "")
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/form-templates")
def store_form_template_save(payload: dict, user: dict = Depends(store_user)):
    """把当前填好的表单存成模板（同名则覆盖）。"""
    try:
        session = get_temu_session(user["id"]) or {}
        return product_templates.save_template(
            user["id"],
            str(payload.get("name") or ""),
            str(payload.get("note") or ""),
            payload.get("form") or {},
            shop=str(session.get("account") or ""),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.patch("/api/store/products/form-templates/{template_id}")
def store_form_template_update(template_id: int, payload: dict, user: dict = Depends(store_user)):
    """改模板名称/备注；传 form 时同时用新参数覆盖内容。"""
    try:
        return product_templates.update_template(
            user["id"],
            template_id,
            name=payload.get("name"),
            note=payload.get("note"),
            form=payload.get("form"),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.delete("/api/store/products/form-templates/{template_id}")
def store_form_template_delete(template_id: int, user: dict = Depends(store_user)):
    try:
        return product_templates.delete_template(user["id"], template_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/folders")
def store_product_folders(user: dict = Depends(store_user)):
    """素材文件夹树。"""
    try:
        return product_create.material_folders(user["id"])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/material/remove")
def store_product_material_remove(payload: dict, user: dict = Depends(store_user)):
    """删除素材（批量下架）。"""
    try:
        return product_create.remove_material(
            user["id"],
            payload.get("img_ids") or [],
            payload.get("video_ids") or [],
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/products/images")
def store_product_images(
    carousel: bool = Query(False),
    page_no: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    name: Optional[str] = Query(None, max_length=80),
    proportion: Optional[str] = Query(None, max_length=16),
    # 0=视频 1=图片，不传=图片
    type: Optional[int] = Query(None, ge=0, le=1),
    folder_id: int = Query(0, ge=0),
    user: dict = Depends(store_user),
):
    """素材库（创建商品只能从素材库取图/视频）。"""
    try:
        return product_create.images(
            user["id"],
            carousel=carousel,
            page_no=page_no,
            page_size=page_size,
            name=name,
            proportion=proportion,
            material_type=type,
            folder_id=folder_id,
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/preview")
def store_product_preview(payload: dict, user: dict = Depends(store_user)):
    """校验表单 + 组装请求体（不创建）。"""
    try:
        return product_create.preview(user["id"], payload.get("form") or payload)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/create")
def store_product_create(payload: dict, request: Request, user: dict = Depends(store_user)):
    """创建商品。dry_run 默认 True（只到 draft/save）。"""
    dry_run = payload.get("dry_run")
    dry_run = True if dry_run is None else bool(dry_run)
    try:
        result = product_create.create(user["id"], payload.get("form") or payload, dry_run=dry_run)
    except StoreError as exc:
        audit.record(user, "store.product_create_failed", "temu_product", str(payload.get("form", {}).get("name", ""))[:80], exc.message, request)
        raise _store_http_error(exc) from None
    audit.record(
        user,
        "store.product_create",
        "temu_product",
        str(result.get("product_id") or result.get("draft_id") or ""),
        f"{'预览' if dry_run else '创建'}：{result.get('form', {}).get('name', '')}",
        request,
    )
    return result


@app.post("/api/store/products/material/compress")
def store_product_material_compress(payload: dict, user: dict = Depends(store_user)):
    """压缩图片（超尺寸时用）。"""
    try:
        return product_create.compress_images(user["id"], payload.get("urls") or [])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/material/crop")
def store_product_material_crop(payload: dict, user: dict = Depends(store_user)):
    """服务端裁剪：把 CDN 图按 cutConfig 裁成新图。"""
    try:
        return product_create.crop_image(
            user["id"], str(payload.get("url") or ""), payload.get("cut_config") or {}
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/upload-video")
def store_product_upload_video(payload: dict, user: dict = Depends(store_user)):
    """上传视频到素材中心（≤30MB，MP4，内部会等转码完成）。"""
    try:
        return product_create.upload_video(
            user["id"],
            str(payload.get("content_base64") or ""),
            str(payload.get("file_name") or "upload.mp4"),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/upload-many")
def store_product_upload_many(payload: dict, user: dict = Depends(store_user)):
    """批量上传图片到素材库（对齐官网 5 步流程，含 MD5 查重与并发上传）。"""
    try:
        return product_create.upload_images(
            user["id"],
            payload.get("files") or [],
            int(payload.get("concurrency") or 4),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None
    except Exception as exc:  # noqa: BLE001 - 批量上传涉及上游多步，兜住未预期的异常避免裸 500
        logging.getLogger(__name__).exception("批量上传失败")
        raise HTTPException(status_code=502, detail=f"批量上传失败：{exc}") from None


@app.post("/api/store/products/upload")
def store_product_upload(payload: dict, user: dict = Depends(store_user)):
    """上传图片到素材库（base64，≤2MB）。"""
    try:
        return product_create.upload_image(
            user["id"],
            str(payload.get("content_base64") or ""),
            str(payload.get("file_name") or "upload.jpg"),
            int(payload.get("crop_width") or 0),
            int(payload.get("crop_height") or 0),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None


def _current_account_hash(user_id: int) -> str:
    """当前用户正在使用的店铺的 account_hash；没登录返回空串（此时不做店铺过滤）。

    批量任务记录挂在 user_id 上，一个用户可切换多个店铺，
    不过滤的话在 B 店会看到 A 店的任务进度。
    """
    try:
        session = get_temu_session(user_id)
        account = (session or {}).get("account") or ""
        return hashlib.sha1(account.strip().lower().encode("utf-8")).hexdigest()[:16] if account else ""
    except Exception:  # noqa: BLE001
        return ""


@app.get("/api/store/products/batch")
def store_product_batch_status(user: dict = Depends(store_user)):
    return product_create.batch_status(user["id"], _current_account_hash(user["id"]))


@app.post("/api/store/products/batch")
def store_product_batch_start(payload: dict, request: Request, user: dict = Depends(store_user)):
    """启动批量创建（后台串行执行，每项间隔 20 秒）。"""
    dry_run = payload.get("dry_run")
    dry_run = True if dry_run is None else bool(dry_run)
    try:
        state = product_create.start_batch(
            user["id"],
            payload.get("items") or [],
            dry_run=dry_run,
            account_hash=_current_account_hash(user["id"]),
        )
    except StoreError as exc:
        raise _store_http_error(exc) from None
    audit.record(
        user,
        "store.product_batch_start",
        "temu_product",
        str(state.get("total")),
        f"批量{'预览' if dry_run else '创建'} {state.get('total')} 个商品",
        request,
    )
    return state


@app.get("/api/store/product-logs")
def store_product_logs(
    status: str = "",
    keyword: str = "",
    page: int = 1,
    size: int = 20,
    user: dict = Depends(store_user),
):
    """建品记录（操作记录页「商品创建」标签）。"""
    return list_product_create_logs(
        user["id"], status=status, keyword=keyword, page=page, size=size
    )


@app.delete("/api/store/products/batch")
def store_product_batch_clear(user: dict = Depends(store_user)):
    """清空已结束的批量任务记录。"""
    try:
        return product_create.clear_batch(user["id"], _current_account_hash(user["id"]))
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/products/batch/cancel")
def store_product_batch_cancel(user: dict = Depends(store_user)):
    return product_create.cancel_batch(user["id"], _current_account_hash(user["id"]))


@app.get("/api/store/goods/filters")
def store_goods_filters(user: dict = Depends(store_user)):
    """生命周期快捷筛选计数 + 待办计数（给筛选下拉显示数量）。"""
    try:
        return store_goods.quick_filters(user["id"])
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/goods/{product_id}/lifecycle")
def store_goods_lifecycle(product_id: str, user: dict = Depends(store_user)):
    """该商品各 SKC 的生命周期阶段与时间轴（详情抽屉用）。"""
    try:
        return store_goods.product_lifecycle(user["id"], product_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/goods/{product_id}")
def store_goods_detail(product_id: str, user: dict = Depends(store_user)):
    """商品详情（queryForImage：轮播图 / 多语言 / SKC-SKU 结构）。"""
    try:
        return store_goods.goods_detail(user["id"], product_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


# ==================== 客服自助工具（只读；写操作在 P3 的 action 事务里） ====================

@app.get("/api/store/kefu/tools")
def store_kefu_tools(force: bool = Query(False), user: dict = Depends(store_user)):
    """4 个自助工具定义（toolId 由服务端下发，默认缓存 30 分钟）。"""
    try:
        return {"items": store_kefu.tools(user["id"], force=force)}
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/kefu/card")
def store_kefu_card(
    tool_id: Optional[str] = Query(None, max_length=32),
    max_pages: int = Query(10, ge=1, le=50),
    user: dict = Depends(store_user),
):
    """工具卡片（下架原因枚举的来源）。会按 toolId 精确找并自动向前翻页。"""
    try:
        return store_kefu.card(user["id"], tool_id=tool_id, max_pages=max_pages)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/kefu/cards")
def store_kefu_cards(
    max_pages: int = Query(10, ge=1, le=50),
    user: dict = Depends(store_user),
):
    """每个工具的最新卡片（可用于预热 parentMsgId / 排障）。"""
    try:
        return {"items": store_kefu.cards(user["id"], max_pages=max_pages)}
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/store/kefu/messages")
def store_kefu_messages(limit: int = Query(50, ge=1, le=50), user: dict = Depends(store_user)):
    """客服会话消息（服务端上限 50 条，已剥离 HTML）。"""
    try:
        return store_kefu.messages(user["id"], limit=limit)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/kefu/query")
def store_kefu_query(payload: StoreKefuQueryRequest, user: dict = Depends(store_user)):
    """只读查商品（SKC / SKU / SPU），提交前确认商品身份用。"""
    try:
        return store_kefu.query_product(user["id"], payload.type, payload.id, payload.tool_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


# ==================== 客服写操作：预览 → 确认 → 回执 ====================

@app.post("/api/store/kefu/query-batch")
def store_kefu_query_batch(payload: StoreKefuQueryBatchRequest, user: dict = Depends(store_user)):
    """批量只读查询：一串编号换成商品详情（可反复执行，不产生任何副作用）。"""
    try:
        return store_kefu.query_batch(user["id"], payload.type, payload.ids, payload.tool_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/kefu/batches", status_code=202)
def store_kefu_batch_create(payload: StoreKefuBatchRequest, request: Request, user: dict = Depends(store_user)):
    """批量执行客服工具：入队后在后台线程串行「查商品 → 拦截 → 提交 → 回执」。"""
    try:
        data = store_kefu_batch.start_batch(
            user,
            tool_id=payload.tool_id or "",
            tool_name=payload.tool_name or "",
            data_type=payload.data_type or "",
            ids=payload.ids,
            reason_code=payload.reason_code,
            reason_detail=payload.reason_detail or "",
        )
    except StoreError as exc:
        audit.record(user, "store.kefu_batch_failed", "temu_kefu_batch", payload.tool_id or "", exc.message, request)
        raise _store_http_error(exc) from None
    batch = data["batch"]
    audit.record(
        user,
        "store.kefu_batch",
        "temu_kefu_batch",
        batch["id"],
        f"{batch['tool_name']} · {batch['data_type_name']} · {batch['total']} 个编号",
        request,
    )
    return data


@app.get("/api/store/kefu/batches")
def store_kefu_batch_list(limit: int = Query(20, ge=1, le=50), user: dict = Depends(store_user)):
    return {"items": store_kefu_batch.list_batches(user, limit=limit)}


@app.get("/api/store/kefu/batches/{batch_id}")
def store_kefu_batch_get(batch_id: str, user: dict = Depends(store_user)):
    """批量进度：整批状态 + 每个编号的阶段/回执。"""
    try:
        return store_kefu_batch.batch_view(user, batch_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/kefu/batches/{batch_id}/cancel")
def store_kefu_batch_cancel(batch_id: str, request: Request, user: dict = Depends(store_user)):
    """停止剩余未执行的编号（已发送的无法撤回）。"""
    try:
        data = store_kefu_batch.cancel_batch(user, batch_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None
    audit.record(user, "store.kefu_batch_cancel", "temu_kefu_batch", batch_id, "取消批量任务", request)
    return data


@app.post("/api/store/kefu/actions", status_code=201)
def store_kefu_action_create(payload: StoreKefuActionRequest, request: Request, user: dict = Depends(store_user)):
    """创建写操作预览：一次完成查商品 + 拦截检查 + 组装报文（**不发送**）。"""
    try:
        action = store_kefu_actions.create_action(
            user,
            tool_id=payload.tool_id or "",
            tool_name=payload.tool_name or "",
            data_type=payload.data_type or "",
            data_id=payload.data_id,
            reason_code=payload.reason_code,
            reason_detail=payload.reason_detail or "",
            parent_msg_id=payload.parent_msg_id,
        )
    except StoreError as exc:
        audit.record(
            user,
            "store.kefu_preview_failed",
            "temu_kefu_action",
            payload.data_id,
            f"{payload.tool_id or payload.tool_name or ''}：{exc.message}",
            request,
        )
        raise _store_http_error(exc) from None
    audit.record(
        user,
        "store.kefu_preview",
        "temu_kefu_action",
        action["id"],
        f"{action['tool_name']} {action['data_type_name']} {action['data_id']}",
        request,
    )
    return action


@app.post("/api/store/kefu/actions/{action_id}/confirm")
def store_kefu_action_confirm(action_id: str, request: Request, user: dict = Depends(store_user)):
    """确认发送（幂等：同一 action 只会真正发一次消息）。"""
    try:
        action = store_kefu_actions.confirm_action(user, action_id)
    except StoreError as exc:
        audit.record(user, "store.kefu_submit_failed", "temu_kefu_action", action_id, exc.message, request)
        raise _store_http_error(exc) from None
    audit.record(
        user,
        "store.kefu_submit",
        "temu_kefu_action",
        action_id,
        f"{action['tool_name']} {action['data_type_name']} {action['data_id']}",
        request,
    )
    return action


@app.get("/api/store/kefu/actions")
def store_kefu_action_list(
    limit: int = Query(30, ge=1, le=100),
    stage: Optional[str] = Query(None, max_length=20),
    user: dict = Depends(store_user),
):
    return {"items": store_kefu_actions.list_actions(user, limit=limit, stage=stage)}


@app.get("/api/store/kefu/actions/{action_id}")
def store_kefu_action_get(action_id: str, user: dict = Depends(store_user)):
    try:
        return store_kefu_actions.get_action(user, action_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.post("/api/store/kefu/actions/{action_id}/reply")
def store_kefu_action_reply(action_id: str, user: dict = Depends(store_user)):
    """拉机器人回执（前端在提交后每 3 秒轮询，最多 5 次）。"""
    try:
        return store_kefu_actions.fetch_reply(user, action_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/admin/kefu-actions")
def admin_kefu_actions(
    limit: int = Query(100, ge=1, le=200),
    stage: Optional[str] = Query(None, max_length=20),
    keyword: str = Query("", max_length=80),
    start: Optional[str] = Query(None, max_length=32),
    end: Optional[str] = Query(None, max_length=32),
    _admin: dict = Depends(admin_access),
):
    """跨用户的客服写操作审计。支持关键字（账号/工具/商品）与时间范围。"""
    def _parse(v):
        if not v:
            return None
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None

    return {
        "items": store_kefu_actions.list_all_actions(
            limit=limit,
            stage=stage,
            keyword=keyword,
            start=_parse(start),
            end=_parse(end),
        )
    }


@app.delete("/api/admin/kefu-actions")
def admin_kefu_actions_delete(payload: dict, _admin: dict = Depends(admin_access)):
    """批量删除客服操作审计记录。"""
    return {"deleted": delete_kefu_actions(payload.get("ids") or [])}


@app.get("/api/admin/store-logs")
def admin_store_logs(
    limit: int = Query(100, ge=1, le=500),
    action: Optional[str] = Query(None, max_length=32),
    user_id: Optional[int] = Query(None),
    keyword: str = Query("", max_length=80),
    start: Optional[str] = Query(None, max_length=32),
    end: Optional[str] = Query(None, max_length=32),
    _admin: dict = Depends(admin_access),
):
    """店铺登录/退出/失效事件（含 54001 冷却记录）。支持关键字与时间范围筛选。"""
    def _parse(v):
        if not v:
            return None
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None

    return {
        "items": list_temu_login_logs(
            limit=limit,
            user_id=user_id,
            action=action,
            keyword=keyword,
            start=_parse(start),
            end=_parse(end),
        )
    }


@app.delete("/api/admin/store-logs")
def admin_store_logs_delete(payload: dict, _admin: dict = Depends(admin_access)):
    """批量删除登录日志。"""
    ids = payload.get("ids") or []
    return {"deleted": delete_temu_login_logs(ids)}


@app.get("/api/regions")
def public_regions(_user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    return {"items": list_regions(company_id=company)}


@app.get("/api/regions/{code}/settings")
def public_region_settings(code: str, _user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    try:
        profile = get_region_profile(code, company_id=company)
        profile["settings"] = attach_activity_pricing_mode(profile.get("settings"), company)
        return profile
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/settings")
def get_public_settings(region_code: Optional[str] = Query(None, max_length=16), _user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    try:
        return attach_activity_pricing_mode(
            get_region_profile(region_code, company_id=company)["settings"],
            company,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/inventory")
def get_inventory_status(_user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    profile = company_inventory_profile(company)
    if not profile:
        return {"exists": False, "inventory_enabled": False, "headcost_enabled": False, "sku_count": 0, "message": "该公司库存逻辑尚未启用"}
    return {**inventory_status(profile, company), "inventory_enabled": True, "headcost_enabled": company_headcost_enabled(company)}


@app.get("/api/inventory/filter-options")
def get_inventory_filter_options(_user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    inventory_profile = company_inventory_profile(company)
    if not inventory_profile:
        return {"suppliers": [], "ship_from": [], "product_statuses": [], "source_sheets": []}
    try:
        catalog = load_price_catalog(category=inventory_profile, company_id=company)
    except FileNotFoundError:
        return {"suppliers": [], "ship_from": [], "product_statuses": [], "source_sheets": []}
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return build_inventory_filter_options(catalog)


@app.get("/api/inventory/items")
def list_inventory_items(
    query: str = Query("", max_length=80),
    set_type: str = Query("", max_length=64),
    source_sheet: str = Query("", max_length=255),
    price_min: Optional[float] = Query(None, ge=0),
    price_max: Optional[float] = Query(None, ge=0),
    row_min: Optional[int] = Query(None, ge=1),
    row_max: Optional[int] = Query(None, ge=1),
    supplier: str = Query("", max_length=200),
    ship_from: str = Query("", max_length=100),
    product_status: str = Query("", max_length=64),
    germany_cost_min: Optional[float] = Query(None, ge=0),
    germany_cost_max: Optional[float] = Query(None, ge=0),
    uk_cost_min: Optional[float] = Query(None, ge=0),
    uk_cost_max: Optional[float] = Query(None, ge=0),
    filters: str = Query("", max_length=8000),
    filter_match: str = Query("all", max_length=16),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=10, le=200),
    user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    inventory_profile = company_inventory_profile(company)
    if not inventory_profile:
        raise HTTPException(status_code=409, detail="当前公司库存逻辑尚未启用")
    try:
        parsed_filters, normalized_match = parse_table_filters(filters, filter_match)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        catalog = load_price_catalog(category=inventory_profile, company_id=company)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"{exc}，请联系管理员上传库存统计表") from exc
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    items = filter_catalog_items(
        catalog,
        query=query,
        set_type=set_type,
        source_sheet=source_sheet,
        price_min=price_min,
        price_max=price_max,
        row_min=row_min,
        row_max=row_max,
        supplier=supplier,
        ship_from=ship_from,
        product_status=product_status,
        germany_cost_min=germany_cost_min,
        germany_cost_max=germany_cost_max,
        uk_cost_min=uk_cost_min,
        uk_cost_max=uk_cost_max,
        filters=parsed_filters,
        filter_match=normalized_match,
    )
    start = (page - 1) * page_size
    return {"total": len(items), "items": items[start:start + page_size]}


@app.post("/api/inventory/preview")
async def stage_inventory_preview(request: Request, file: UploadFile = File(...), _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    from app.services.inventory import company_files_dir
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持上传 Excel")
    # 候选文件放在本公司目录下：两家公司同时上传也不会互相覆盖
    base = company_files_dir(company) or INVENTORY_DIR
    base.mkdir(parents=True, exist_ok=True)
    candidate = base / f"pending_inventory_{category}.candidate.xlsx"
    await save_upload(file, candidate)
    try:
        state = await run_in_threadpool(lambda: stage_pending_upload(candidate, category, company))
    except Exception as exc:
        candidate.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"库存表无法读取：{exc}") from exc
    audit.record(_admin, "inventory.preview", "inventory", "库存统计表", f"上传公司库存表待确认：{file.filename}，共 {state['sku_count']} 个 SKU", request)
    return {"message": "库存表已解析，请确认变更后应用", **state}


@app.get("/api/inventory/pending")
def get_pending_inventory(_admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    profile = company_inventory_profile(company)
    if not profile:
        return {"pending": None, "inventory_enabled": False}
    all_states = all_pending_uploads(company)
    state = all_states.get(profile)
    return {"pending": state, "inventory_enabled": True}


@app.post("/api/inventory/pending/apply")
def apply_pending_inventory(payload: InventoryApplyRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持应用 Excel 变更")
    keep_skus = sorted({sku.strip().upper() for sku in payload.keep_skus if sku.strip()})
    skip_skus = sorted({sku.strip().upper() for sku in payload.skip_skus if sku.strip()})
    try:
        result = apply_pending_upload(keep_skus, skip_skus, category, company)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="没有待确认的库存上传") from exc
    merged = result["merged"]
    audit.record(
        _admin, "inventory.apply", "inventory", "库存统计表",
        f"应用公司库存表变更：共 {len(merged)} 个 SKU，保留旧值 {len(keep_skus)} 项，跳过新增 {len(skip_skus)} 项",
        request,
    )
    return {
        "message": "库存表变更已应用",
        "sku_count": len(merged),
        "kept": len(keep_skus),
        "skipped": len(skip_skus),
        **inventory_status(category, company),
    }


@app.post("/api/inventory/pending/discard")
def discard_pending_inventory(request: Request, payload: Optional[InventoryApplyRequest] = None, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    category = company_inventory_profile(company)
    if not category:
        return {"message": "当前公司库存逻辑尚未启用", "discarded": False}
    discarded = discard_pending_upload(category, company)
    if discarded:
        audit.record(_admin, "inventory.discard", "inventory", "库存统计表", "取消公司待确认的库存上传", request)
    return {"message": "已取消上传" if discarded else "当前没有待确认的上传", "discarded": discarded}


@app.post("/api/inventory")
async def upload_inventory(request: Request, file: UploadFile = File(...), _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    from app.services.inventory import inventory_path_for
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持上传 Excel")
    destination = inventory_path_for(category, company)
    candidate = destination.with_name(f"库存统计表_{category}.candidate.xlsx")
    await save_upload(file, candidate)
    try:
        workbook = await run_in_threadpool(
            load_workbook, candidate, read_only=True, data_only=True, keep_links=False
        )
        workbook.close()
    except Exception as exc:
        candidate.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"库存表无法读取：{exc}") from exc
    os.replace(candidate, destination)
    invalidate_cache(category, company)
    audit.record(_admin, "inventory.upload", "inventory", "库存统计表", f"上传公司库存表：{file.filename}", request)
    return {"message": "库存表已更新，缓存将在下次查询时自动重建", **inventory_status(category, company)}


def parse_activity_rules(value: Optional[str], allowed_pieces=None) -> Optional[dict]:
    if value is None:
        return None
    if len(value) > 20_000:
        raise HTTPException(status_code=400, detail="SKC识别规则内容过大")
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="SKC识别规则不是有效的JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="SKC识别规则必须是JSON对象")
    try:
        return normalize_parse_config(payload, allowed_pieces=allowed_pieces)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def parse_activity_id_profit_rules(value: Optional[str]) -> Optional[list[dict]]:
    if value is None:
        return None
    if len(value) > 200_000:
        raise HTTPException(status_code=400, detail="ID利润条件内容过大")
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="ID利润条件不是有效的JSON") from exc
    try:
        return normalize_id_profit_rules(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def parse_activity_drop_skc_list(value: Optional[str]) -> list[str]:
    """解析前端勾选的「要删除的无法识别 SKC」列表；未提供时返回空列表（不删行）。"""
    if value is None:
        return []
    if len(value) > 100_000:
        raise HTTPException(status_code=400, detail="要删除的SKC列表内容过大")
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="要删除的SKC列表不是有效的JSON") from exc
    try:
        return normalize_drop_skc_list(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/activities/preview")
async def preview_bulk_activity(
    file: UploadFile = File(...),
    skc_rules: Optional[str] = Form(None),
    id_profit_rules: Optional[str] = Form(None),
    cost_profit_percent_min: Optional[float] = Form(None, ge=0, le=1000),
    cost_profit_percent_max: Optional[float] = Form(None, ge=0, le=1000),
    region_code: Optional[str] = Form(None),
    page: int = Form(1, ge=1),
    page_size: int = Form(MAX_PREVIEW_ROWS, ge=1, le=MAX_PREVIEW_PAGE_SIZE),
    result_filter: Optional[str] = Form(None),
    site_filter: Optional[str] = Form(None, max_length=64),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    validate_excel(file)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传文件超过服务器限制")
    if result_filter is not None and result_filter not in PREVIEW_RESULT_FILTERS:
        raise HTTPException(status_code=400, detail="result_filter 只能是 单品 / 套装 / 无法识别")
    profile = get_company_business_profile(company)
    parse_config = parse_activity_rules(skc_rules, frozenset(profile["set_keys"]))
    parsed_id_profit_rules = parse_activity_id_profit_rules(id_profit_rules)
    try:
        snapshot = await run_in_threadpool(lambda: prepare_activity_snapshot(region_code, company))
        apply_activity_profit_override(snapshot, cost_profit_percent_min, cost_profit_percent_max)
        return await run_in_threadpool(
            preview_activity_workbook,
            content,
            parse_config,
            snapshot["settings"],
            parsed_id_profit_rules,
            page,
            page_size,
            result_filter or None,
            snapshot.get("activity_cost_context"),
            site_filter or None,
        )
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/activities/bulk", status_code=202)
async def process_bulk_activity(
    request: Request,
    file: UploadFile = File(...),
    uplift_limit: Optional[float] = Form(None, ge=0, le=1000),
    skc_rules: Optional[str] = Form(None),
    id_profit_rules: Optional[str] = Form(None),
    cost_profit_percent_min: Optional[float] = Form(None, ge=0, le=1000),
    cost_profit_percent_max: Optional[float] = Form(None, ge=0, le=1000),
    region_code: Optional[str] = Form(None),
    drop_unrecognized_skcs: Optional[str] = Form(None),
    # 未显式传值时默认删除全部无法识别的 SKC 所在行；显式传 false 才会保留
    drop_all_unrecognized: Optional[bool] = Form(None),
    user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    validate_excel(file)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传文件超过服务器限制")

    upload_name = file.filename or "报名活动.xlsx"
    business_profile = get_company_business_profile(company)
    parse_config = parse_activity_rules(skc_rules, frozenset(business_profile["set_keys"]))
    parsed_id_profit_rules = parse_activity_id_profit_rules(id_profit_rules)
    drop_skcs = parse_activity_drop_skc_list(drop_unrecognized_skcs)
    if drop_all_unrecognized is not None:
        drop_everything = bool(drop_all_unrecognized)
    else:
        # 两个参数都不传 → 默认删除全部；显式传了 SKC 列表（即使是空数组）→ 按列表执行
        drop_everything = drop_unrecognized_skcs is None
    try:
        snapshot = await run_in_threadpool(lambda: prepare_activity_snapshot(region_code, company))
        apply_activity_profit_override(snapshot, cost_profit_percent_min, cost_profit_percent_max)
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if activity_task_manager.queue_full():
        raise HTTPException(status_code=429, detail="后台任务队列已满，请稍后再试")
    try:
        job = await run_in_threadpool(
            activity_task_manager.create,
            upload_name,
            user["id"],
            content,
            snapshot,
            uplift_limit,
            parse_config,
            parsed_id_profit_rules,
            drop_skcs,
            drop_everything,
        )
    except QueueFullError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    if drop_everything:
        drop_note = "，删除全部无法识别的SKC所在行"
    elif drop_skcs:
        drop_note = f"，删除{len(drop_skcs)}个无法识别的SKC所在行"
    else:
        drop_note = ""
    audit.record(user, "activity.create", "activity_job", job["id"], f"提交批量报名活动：{upload_name}（区域 {snapshot['region']['code']}）{drop_note}", request)
    return {
        **job,
        "download_url": f"/api/activities/{job['id']}/download",
    }


@app.get("/api/activities")
def list_activity_tasks(limit: int = Query(50, ge=1, le=100), user: dict = Depends(current_user)):
    return {"items": activity_task_manager.list(user["id"], limit)}


# ==================== 活动 ID 利润预设 ====================
# 用户把自己常用的「ID → 利润调整」存下来，报活动时一键套用。
# 路由必须声明在 /api/activities/{job_id} 之前，否则会被当成 job_id。


def _preset_rules(payload: dict) -> list:
    try:
        return normalize_id_profit_rules((payload or {}).get("rules"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _preset_name(payload: dict) -> str:
    name = str((payload or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="预设名称不能为空")
    if len(name) > 60:
        raise HTTPException(status_code=400, detail="预设名称不能超过 60 个字符")
    return name


@app.get("/api/activities/profit-presets")
def list_profit_presets(user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    return {"items": list_activity_profit_presets(user["id"], company)}


@app.post("/api/activities/profit-presets", status_code=201)
def create_profit_preset(payload: dict, request: Request, user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    name = _preset_name(payload)
    rules = _preset_rules(payload)
    if not rules:
        raise HTTPException(status_code=400, detail="至少要有一条 ID 利润条件")
    try:
        saved = save_activity_profit_preset(user["id"], name, rules, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(user, "activity.preset.save", "activity_preset", str(saved["id"]), f"保存 ID 利润预设「{name}」（{len(rules)} 条）", request)
    return saved


@app.put("/api/activities/profit-presets/{preset_id}")
def update_profit_preset(preset_id: int, payload: dict, request: Request, user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    name = _preset_name(payload)
    rules = _preset_rules(payload)
    if not rules:
        raise HTTPException(status_code=400, detail="至少要有一条 ID 利润条件")
    try:
        saved = save_activity_profit_preset(user["id"], name, rules, company, preset_id=preset_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(user, "activity.preset.update", "activity_preset", str(preset_id), f"更新 ID 利润预设「{name}」（{len(rules)} 条）", request)
    return saved


@app.delete("/api/activities/profit-presets/{preset_id}")
def delete_profit_preset(preset_id: int, request: Request, user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    if not delete_activity_profit_preset(preset_id, user["id"], company):
        raise HTTPException(status_code=404, detail="预设不存在")
    audit.record(user, "activity.preset.delete", "activity_preset", str(preset_id), "删除 ID 利润预设", request)
    return {"message": "预设已删除"}


@app.get("/api/activities/{job_id}")
def get_activity_task(job_id: str, user: dict = Depends(current_user)):
    job = activity_task_manager.get(job_id, user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="活动任务不存在")
    return job


@app.delete("/api/activities/{job_id}")
def delete_activity_task(job_id: str, request: Request, user: dict = Depends(current_user)):
    result = activity_task_manager.delete(job_id, user["id"])
    if result == "active":
        raise HTTPException(status_code=409, detail="处理中任务暂不能删除，请等待任务完成")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="活动任务不存在")
    audit.record(user, "activity.delete", "activity_job", job_id, "删除自己的报名活动任务", request)
    return {"message": "活动任务记录已删除", "id": job_id}


@app.get("/api/activities/{job_id}/download")
def download_activity(job_id: str, user: dict = Depends(current_user)):
    output_path = activity_task_manager.result_path(job_id, user["id"])
    if not output_path:
        raise HTTPException(status_code=404, detail="处理结果不存在或已过期")
    return FileResponse(
        output_path,
        filename=output_path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.post("/api/inventory/rebuild")
async def rebuild_inventory(request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    category = require_inventory_profile(company)
    if category == "FEISHU":
        from app.services.feishu_inventory import load_catalog

        try:
            catalog = await run_in_threadpool(lambda: load_catalog(company, force=True))
        except FeishuInventoryError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        audit.record(_admin, "inventory.rebuild", "inventory", "SKU基础信息表", f"强制同步飞书库存，共 {len(catalog)} 个 SKU", request)
        return {**inventory_status(category, company), "message": "飞书库存已同步", "sku_count": len(catalog)}
    invalidate_cache(category, company)
    catalog = await run_in_threadpool(lambda: load_price_catalog(category=category, company_id=company))
    audit.record(_admin, "inventory.rebuild", "inventory", "price_cache", f"重建公司库存缓存，共 {len(catalog)} 个 SKU", request)
    return {**inventory_status(category, company), "message": "库存缓存已重建", "sku_count": len(catalog)}


@app.get("/api/admin/inventory")
def admin_inventory_status(_admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    profile = company_inventory_profile(company)
    if not profile:
        return {"exists": False, "inventory_enabled": False, "headcost_enabled": False, "sku_count": 0, "message": "该公司库存逻辑尚未启用"}
    return {**inventory_status(profile, company), "inventory_enabled": True, "headcost_enabled": company_headcost_enabled(company)}


@app.get("/api/admin/inventory/items")
def admin_inventory_items(
    query: str = Query("", max_length=80),
    set_type: str = Query("", max_length=64),
    source_sheet: str = Query("", max_length=255),
    price_min: Optional[float] = Query(None, ge=0),
    price_max: Optional[float] = Query(None, ge=0),
    row_min: Optional[int] = Query(None, ge=1),
    row_max: Optional[int] = Query(None, ge=1),
    supplier: str = Query("", max_length=200),
    ship_from: str = Query("", max_length=100),
    product_status: str = Query("", max_length=64),
    germany_cost_min: Optional[float] = Query(None, ge=0),
    germany_cost_max: Optional[float] = Query(None, ge=0),
    uk_cost_min: Optional[float] = Query(None, ge=0),
    uk_cost_max: Optional[float] = Query(None, ge=0),
    filters: str = Query("", max_length=8000),
    filter_match: str = Query("all", max_length=16),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=10, le=200),
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    inventory_profile = company_inventory_profile(company)
    if not inventory_profile:
        raise HTTPException(status_code=409, detail="当前公司库存逻辑尚未启用")
    try:
        parsed_filters, normalized_match = parse_table_filters(filters, filter_match)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 还没上传库存表时给 404 + 说明，别把 FileNotFoundError 抛成 500：
    # 被授予「库存管理」后台权限的用户第一次进来就会撞上这个空状态。
    try:
        catalog = load_price_catalog(category=inventory_profile, company_id=company)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"{exc}，请先上传库存统计表") from exc
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    items = filter_catalog_items(
        catalog,
        query=query,
        set_type=set_type,
        source_sheet=source_sheet,
        price_min=price_min,
        price_max=price_max,
        row_min=row_min,
        row_max=row_max,
        supplier=supplier,
        ship_from=ship_from,
        product_status=product_status,
        germany_cost_min=germany_cost_min,
        germany_cost_max=germany_cost_max,
        uk_cost_min=uk_cost_min,
        uk_cost_max=uk_cost_max,
        filters=parsed_filters,
        filter_match=normalized_match,
    )
    start = (page - 1) * page_size
    return {"total": len(items), "items": items[start:start + page_size]}


@app.post("/api/admin/inventory/items", status_code=201)
def admin_create_inventory_item(payload: InventoryItemCreateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    normalized = payload.sku.strip().upper()
    if not normalized:
        raise HTTPException(status_code=400, detail="SKU 不能为空")
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持手工新增")
    try:
        item = create_inventory_item(normalized, payload.price, payload.set_type.strip() or "单品", category, payload.manual_combo, company)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record(_admin, "inventory.item_create", "inventory_item", normalized, f"新增库存明细：{normalized}{'（手动组合）' if payload.manual_combo else ''}", request)
    return {"message": "库存明细已添加", "item": item, **inventory_status(category, company)}


@app.put("/api/admin/inventory/items/{sku}")
def admin_update_inventory_item(sku: str, payload: InventoryItemUpdateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    old_sku = sku.strip().upper()
    normalized = payload.sku.strip().upper()
    if not old_sku or not normalized:
        raise HTTPException(status_code=400, detail="SKU 不能为空")
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持手工编辑")
    try:
        item = update_inventory_item(old_sku, normalized, payload.price, payload.set_type.strip() or "单品", category, payload.manual_combo, company)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="库存 SKU 不存在")
    audit.record(_admin, "inventory.item_update", "inventory_item", normalized, f"更新库存明细：{old_sku} → {normalized}{'（手动组合）' if payload.manual_combo else ''}", request)
    return {"message": "库存明细已更新", "item": item, **inventory_status(category, company)}


@app.delete("/api/admin/inventory/items/{sku}")
def admin_delete_inventory_item(sku: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    normalized = sku.strip().upper()
    category = require_inventory_profile(company)
    if category == "FEISHU":
        raise HTTPException(status_code=409, detail="当前公司库存来自飞书，只读同步，不支持删除")
    if not normalized or not delete_inventory_item(normalized, category, company):
        raise HTTPException(status_code=404, detail="库存 SKU 不存在")
    audit.record(_admin, "inventory.item_delete", "inventory_item", normalized, f"删除库存明细：{normalized}", request)
    return {"message": "库存明细已删除", "sku": normalized, **inventory_status(category, company)}


@app.post("/api/skus/query")
async def query_skus(request: SkuQueryRequest, _user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    normalized = list(dict.fromkeys(sku.strip().upper() for sku in request.skus if sku.strip()))
    if not normalized:
        raise HTTPException(status_code=400, detail="请输入至少一个 SKU")
    profile = require_inventory_profile(company)
    try:
        catalog = await run_in_threadpool(
            lambda: load_price_catalog(category=profile, company_id=company)
        )
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    results = []
    for sku in normalized:
        item = catalog.get(sku)
        results.append({"sku": sku, "found": item is not None, **(item or {})})
    return {"total": len(normalized), "found": sum(item["found"] for item in results), "items": results}


@app.get("/api/half-headcost")
def list_half_headcost(
    query: str = Query("", max_length=80),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=10, le=200),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    require_headcost_business(company)
    entries = load_entries(company)
    keyword = query.strip().upper()
    items = [{"sku": sku, "set_type": value} for sku, value in sorted(entries.items()) if not keyword or keyword in sku.upper()]
    start = (page - 1) * page_size
    return {"total": len(items), "items": items[start:start + page_size]}


@app.post("/api/half-headcost/import")
async def import_half_headcost(
    request: Request,
    file: UploadFile = File(...),
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    require_headcost_business(company)
    validate_excel(file)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传文件超过服务器限制")
    try:
        result = await run_in_threadpool(merge_upload, content, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "half_headcost.import", "half_headcost", str(company), f"导入头程减半名单：{file.filename}（新增 {result['added']}）", request)
    return {"message": "头程减半名单已合并", **result}


@app.delete("/api/half-headcost/{sku}")
def remove_half_headcost(sku: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = sku.strip().upper()
    if not delete_entry(normalized, company):
        raise HTTPException(status_code=404, detail="SKU 不在头程减半名单中")
    audit.record(_admin, "half_headcost.delete", "half_headcost", normalized, f"从头程减半名单删除：{normalized}", request)
    return {"message": "已删除", "sku": normalized}



@app.post("/api/admin/half-headcost", status_code=201)
def admin_create_half_headcost(payload: HalfHeadcostCreateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = payload.sku.strip().upper()
    if not normalized:
        raise HTTPException(status_code=400, detail="SKU 不能为空")
    if company is None:
        raise HTTPException(status_code=400, detail="请先选择公司")
    existed = entry_exists(normalized, company)
    try:
        item = save_entry(normalized, payload.set_type, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "half_headcost.create", "half_headcost", normalized, f"{'覆盖' if existed else '新增'}公司头程减半名单：{normalized}（{item['set_type']}）", request)
    return {"message": "该 SKU 已存在，已覆盖类型" if existed else "头程减半名单已添加", "item": item}


@app.put("/api/admin/half-headcost/{sku}")
def admin_update_half_headcost(sku: str, payload: HalfHeadcostUpdateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = sku.strip().upper()
    if not normalized or company is None:
        raise HTTPException(status_code=400, detail="SKU 或公司无效")
    if not entry_exists(normalized, company):
        raise HTTPException(status_code=404, detail="SKU 不在头程减半名单中")
    item = save_entry(normalized, payload.set_type, company)
    audit.record(_admin, "half_headcost.update", "half_headcost", normalized, f"更新公司头程减半名单：{normalized} → {item['set_type']}", request)
    return {"message": "头程减半名单已更新", "item": item}


def _weight_item(sku: str, weight_g: float) -> dict:
    return {"sku": sku, "weight_g": round(float(weight_g), 2), "headcost": headcost_for_weight(weight_g)}


@app.get("/api/weight-headcost")
def list_weight_headcost(
    query: str = Query("", max_length=80),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=10, le=200),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    require_headcost_business(company)
    entries = load_weight_entries(company)
    keyword = query.strip().upper()
    items = [_weight_item(sku, weight) for sku, weight in sorted(entries.items()) if not keyword or keyword in sku.upper()]
    start = (page - 1) * page_size
    return {"total": len(items), "items": items[start:start + page_size]}


@app.post("/api/weight-headcost/import")
async def import_weight_headcost(
    request: Request,
    file: UploadFile = File(...),
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    require_headcost_business(company)
    validate_excel(file)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传文件超过服务器限制")
    try:
        result = await run_in_threadpool(merge_weight_upload, content, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "weight_headcost.import", "weight_headcost", str(company), f"导入公司克重名单：{file.filename}（新增 {result['added']}，更新 {result['updated']}）", request)
    return {"message": "克重计算头程名单已合并", **result}


@app.delete("/api/weight-headcost/{sku}")
def remove_weight_headcost(sku: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = sku.strip().upper()
    if not delete_weight_entry(normalized, company):
        raise HTTPException(status_code=404, detail="编号不在克重计算头程名单中")
    audit.record(_admin, "weight_headcost.delete", "weight_headcost", normalized, f"从公司克重名单删除：{normalized}", request)
    return {"message": "已删除", "sku": normalized}


@app.post("/api/admin/weight-headcost", status_code=201)
def admin_create_weight_headcost(payload: WeightHeadcostCreateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = payload.sku.strip().upper()
    if not normalized or company is None:
        raise HTTPException(status_code=400, detail="编号或公司无效")
    existed = weight_entry_exists(normalized, company)
    try:
        item = save_weight_entry(normalized, payload.weight_g, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "weight_headcost.create", "weight_headcost", normalized, f"{'覆盖' if existed else '新增'}公司克重名单：{normalized}（{item['weight_g']}g）", request)
    return {"message": "该编号已存在，已覆盖克重" if existed else "克重计算头程名单已添加", "item": item}


@app.put("/api/admin/weight-headcost/{sku}")
def admin_update_weight_headcost(sku: str, payload: WeightHeadcostUpdateRequest, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    require_headcost_business(company)
    normalized = sku.strip().upper()
    if not normalized or company is None:
        raise HTTPException(status_code=400, detail="编号或公司无效")
    if not weight_entry_exists(normalized, company):
        raise HTTPException(status_code=404, detail="编号不在克重计算头程名单中")
    try:
        item = save_weight_entry(normalized, payload.weight_g, company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "weight_headcost.update", "weight_headcost", normalized, f"更新公司克重名单：{normalized} → {item['weight_g']}g", request)
    return {"message": "克重计算头程名单已更新", "item": item}


@app.post("/api/tasks", status_code=202)
async def create_task(
    request: Request,
    sales: UploadFile = File(...),
    delivery: UploadFile = File(...),
    half_headcost: Optional[UploadFile] = File(None),
    region_code: Optional[str] = Form(None),
    user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    if task_manager.queue_full():
        raise HTTPException(status_code=429, detail="后台任务队列已满，请稍后再试")
    validate_excel(sales)
    validate_excel(delivery)
    if half_headcost:
        require_headcost_business(company)
        validate_excel(half_headcost)
    try:
        # 快照按当前公司取：任务执行时用这份快照，不会因为管理员切了公司而算错成本
        snapshot = await run_in_threadpool(lambda: region_snapshot(region_code, company_id=company, required_module="orders"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    bound_inventory = require_inventory_profile(company)
    if not inventory_source_available(bound_inventory, company):
        raise HTTPException(status_code=409, detail="服务器尚未配置公司库存数据源")
    task = task_manager.create(
        sales.filename or "销售订单.xlsx",
        delivery.filename or "派送订单.xlsx",
        half_headcost.filename if half_headcost else None,
        user["id"],
        snapshot,
        company,
    )
    try:
        await save_upload(sales, task_manager.file_path(task["id"], "sales"))
        await save_upload(delivery, task_manager.file_path(task["id"], "delivery"))
        if half_headcost:
            await save_upload(half_headcost, task_manager.file_path(task["id"], "half_headcost"))
    except Exception:
        raise
    task_manager.queue(task["id"])
    audit.record(user, "task.create", "task", task["id"], f"提交订单计算（区域 {snapshot['region']['code']}）", request)
    return task_manager.get(task["id"], user["id"])


@app.get("/api/tasks")
def list_tasks(limit: int = Query(30, ge=1, le=100), user: dict = Depends(current_user)):
    return {"items": task_manager.list(limit, user["id"])}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str, user: dict = Depends(current_user)):
    task = task_manager.get(task_id, user["id"])
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str, request: Request, user: dict = Depends(current_user)):
    result = task_manager.delete(task_id, user["id"])
    if result == "active":
        raise HTTPException(status_code=409, detail="处理中任务暂不能删除，请等待任务完成")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="任务不存在")
    audit.record(user, "task.delete", "task", task_id, "删除自己的订单计算任务", request)
    return {"message": "任务记录已删除", "id": task_id}


@app.get("/api/tasks/{task_id}/download")
def download_task(task_id: str, user: dict = Depends(current_user)):
    result = task_manager.result_path(task_id, user["id"])
    if not result:
        raise HTTPException(status_code=404, detail="结果文件尚未生成")
    return FileResponse(
        result,
        filename="销售订单汇总表.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/api/admin/tasks")
def admin_tasks(limit: int = Query(100, ge=1, le=500), _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    users = {user["id"]: user for user in list_users()}
    items = []
    # 按公司过滤：切到某家公司时只看得到那家公司的任务
    for task in task_manager.list(limit, company_id=company):
        owner = users.get(task.get("owner_id"))
        items.append({
            **task,
            "owner_name": (owner.get("display_name") or owner.get("username")) if owner else "历史用户",
            "owner_username": owner.get("username") if owner else "-",
        })
    return {"items": items}


@app.get("/api/admin/activity-tasks")
def admin_activity_tasks(limit: int = Query(100, ge=1, le=500), _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    users = {user["id"]: user for user in list_users()}
    items = []
    for task in activity_task_manager.list_admin(limit, company):
        owner = users.get(task.get("owner_id"))
        items.append({
            **task,
            "owner_name": (owner.get("display_name") or owner.get("username")) if owner else "历史用户",
            "owner_username": owner.get("username") if owner else "-",
        })
    return {"items": items}


@app.delete("/api/admin/tasks/{task_id}")
def admin_delete_task(task_id: str, request: Request, _admin: dict = Depends(admin_access)):
    result = task_manager.delete(task_id, None)
    if result == "active":
        raise HTTPException(status_code=409, detail="处理中任务暂不能删除，请等待任务完成")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="任务不存在")
    audit.record(_admin, "task.admin_delete", "task", task_id, "管理员删除订单计算任务", request)
    return {"message": "任务记录已删除", "id": task_id}


@app.get("/api/admin/tasks/{task_id}/download")
def admin_download_task(task_id: str, _admin: dict = Depends(admin_access)):
    result = task_manager.result_path(task_id, None)
    if not result:
        raise HTTPException(status_code=404, detail="结果文件尚未生成")
    return FileResponse(
        result,
        filename="销售订单汇总表.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.delete("/api/admin/activity-tasks/{job_id}")
def admin_delete_activity_task(job_id: str, request: Request, _admin: dict = Depends(admin_access)):
    result = activity_task_manager.delete(job_id, None)
    if result == "active":
        raise HTTPException(status_code=409, detail="处理中任务暂不能删除，请等待任务完成")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="活动任务不存在")
    audit.record(_admin, "activity.admin_delete", "activity_job", job_id, "管理员删除报名活动任务", request)
    return {"message": "活动任务记录已删除", "id": job_id}


@app.get("/api/admin/activity-tasks/{job_id}/download")
def admin_download_activity(job_id: str, _admin: dict = Depends(admin_access)):
    output_path = activity_task_manager.result_path(job_id, None)
    if not output_path:
        raise HTTPException(status_code=404, detail="处理结果不存在或已过期")
    return FileResponse(
        output_path,
        filename=output_path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

@app.get("/api/admin/store-users")
def admin_store_users(_admin: dict = Depends(admin_access)):
    """后台店铺管理：开通店铺的用户 + 建品统计 + 模板数 + 会话状态。"""
    return product_templates.admin_user_overview()


@app.get("/api/admin/store-users/{user_id}/templates")
def admin_store_user_templates(user_id: int, _admin: dict = Depends(admin_access)):
    """某用户保存的表单模板（后台只读查看 + 删除）。"""
    return product_templates.admin_user_templates(user_id)


@app.delete("/api/admin/store-users/{user_id}/templates/{template_id}")
def admin_store_user_template_delete(user_id: int, template_id: int, _admin: dict = Depends(admin_access)):
    """管理员删除某用户的模板。"""
    try:
        return product_templates.delete_template(user_id, template_id)
    except StoreError as exc:
        raise _store_http_error(exc) from None


@app.get("/api/admin/store-sessions")
def admin_store_sessions(_admin: dict = Depends(admin_access)):
    """店铺会话总览（账号一律脱敏；用于排障与强制下线）。"""
    return {"items": store_session.list_all()}


@app.delete("/api/admin/store-sessions/{user_id}")
def admin_revoke_store_session(user_id: int, request: Request, _admin: dict = Depends(admin_access)):
    target = get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    revoked = store_session.revoke(user_id, reason="admin_revoked", ip=_client_ip(request))
    audit.record(_admin, "store.revoke", "user", target["username"], "管理员强制退出店铺会话", request)
    return {"revoked": bool(revoked)}


@app.get("/api/permissions")
def permission_catalog(_user: dict = Depends(current_user)):
    """模块清单（前端渲染菜单/权限勾选用）。"""
    return permissions.catalog()


@app.get("/api/admin/permission-groups")
def admin_list_permission_groups(_admin: dict = Depends(admin_user)):
    return {"items": list_permission_groups()}


def _resolve_permission_group_snapshot(group_id: int, company_id: int, group: Optional[dict] = None) -> dict:
    group = group or get_permission_group(group_id)
    if group is None:
        raise HTTPException(status_code=400, detail="指定的权限组不存在")
    company = get_company(int(company_id))
    if company is None or company.get("status") != "active":
        raise HTTPException(status_code=400, detail="用户归属公司不存在或已停用")
    return permissions.normalize_permission_group(group["permissions"])


def _normalized_permission_group_payload(payload: PermissionGroupCreateRequest) -> tuple[str, str, dict]:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="权限组名称不能为空")
    # 权限组全局共享；类别 code 由各公司的品类表独立维护，因此创建组时保留 code，
    # 套用到用户权限时再由现有 user 更新接口按当前公司的有效品类过滤。
    permissions_snapshot = permissions.normalize_permission_group(payload.permissions.model_dump())
    return name, payload.description.strip(), permissions_snapshot


@app.post("/api/admin/permission-groups", status_code=201)
def admin_create_permission_group(payload: PermissionGroupCreateRequest, request: Request, admin: dict = Depends(admin_user)):
    name, description, snapshot = _normalized_permission_group_payload(payload)
    try:
        item = create_permission_group(name, description, snapshot, admin.get("id"))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record(admin, "permission_group.create", "permission_group", str(item["id"]), f"创建权限组「{name}」", request)
    return item


@app.put("/api/admin/permission-groups/{group_id}")
def admin_update_permission_group(group_id: int, payload: PermissionGroupUpdateRequest, request: Request, admin: dict = Depends(admin_user)):
    if not get_permission_group(group_id):
        raise HTTPException(status_code=404, detail="权限组不存在")
    name, description, snapshot = _normalized_permission_group_payload(payload)
    try:
        item = update_permission_group(group_id, name, description, snapshot)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="权限组不存在")
    audit.record(admin, "permission_group.update", "permission_group", str(group_id), f"更新权限组「{name}」", request)
    return item


@app.delete("/api/admin/permission-groups/{group_id}")
def admin_delete_permission_group(group_id: int, request: Request, admin: dict = Depends(admin_user)):
    item = get_permission_group(group_id)
    if item is None or not delete_permission_group(group_id):
        raise HTTPException(status_code=404, detail="权限组不存在")
    audit.record(admin, "permission_group.delete", "permission_group", str(group_id), f"删除权限组「{item['name']}」", request)
    return {"deleted": True, "id": group_id}


@app.get("/api/admin/companies")
def admin_companies(_admin: dict = Depends(admin_access)): 
    """公司分组（数据域）列表，带各自用户数。

    当前阶段只承载「公司 + 用户归属」；品类/区域/库存等按公司隔离在后续阶段接入。
    """
    return {"items": list_companies()}


@app.post("/api/admin/companies", status_code=201)
def admin_create_company(payload: CompanyCreateRequest, request: Request, admin: dict = Depends(admin_access)):
    try:
        company = create_company(payload.code, payload.name, payload.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(admin, "company.create", "company", company["code"], f"新建公司 {company['name']}", request)
    return company


@app.patch("/api/admin/companies/{company_id}")
def admin_update_company(company_id: int, payload: CompanyUpdateRequest, request: Request, admin: dict = Depends(admin_access)):
    try:
        company = update_company(
            company_id,
            name=payload.name,
            code=payload.code,
            status=payload.status,
            note=payload.note,
            is_default=payload.is_default,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if company is None:
        raise HTTPException(status_code=404, detail="公司不存在")
    audit.record(admin, "company.update", "company", company["code"], f"更新公司 {company['name']}", request)
    return company


@app.get("/api/admin/company-business-profile")
def admin_get_company_business_profile(
    company_id: Optional[int] = Query(None, ge=1),
    _admin: dict = Depends(admin_access),
    current_company: Optional[int] = Depends(company_scope),
):
    target = company_id or current_company
    if target is None:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        return get_company_business_profile(target)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/api/admin/company-business-profile")
def admin_update_company_business_profile(
    payload: CompanyBusinessProfileRequest,
    request: Request,
    company_id: Optional[int] = Query(None, ge=1),
    current_company: Optional[int] = Depends(company_scope),
    admin: dict = Depends(admin_access),
):
    target = company_id or current_company
    if target is None or get_company(target) is None:
        raise HTTPException(status_code=400, detail="请选择有效公司")
    try:
        updated = update_company_business_profile(target, payload.profile, payload.set_types)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(admin, "company.business_profile.update", "company", str(target), f"更新公司业务档案：{updated['profile_label']}", request)
    return updated


@app.delete("/api/admin/companies/{company_id}")
def admin_delete_company(company_id: int, request: Request, admin: dict = Depends(admin_access)):
    try:
        delete_company(company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(admin, "company.delete", "company", str(company_id), "删除公司", request)
    return {"message": "公司已删除"}


@app.get("/api/admin/users")
def admin_users(_admin: dict = Depends(admin_access)):
    """用户列表。每项带权限快照：区分「未配置（走默认）」与「显式全关」。"""
    return {"items": [{**user, **permissions.snapshot_for_admin(user)} for user in list_users()]}


@app.get("/api/admin/users/{user_id}/store-accounts")
def admin_view_store_accounts(
    user_id: int,
    request: Request,
    with_password: bool = Query(False),
    admin: dict = Depends(admin_access),
):
    """管理员查看某个用户保存的所有店铺。

    `with_password=true` 时一并解密密码（明文，会写审计）；默认只给脱敏账号。
    """
    if not get_user(user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    if with_password and not credential_cipher.enabled():
        raise HTTPException(status_code=409, detail="未配置 CREDENTIAL_KEY，无法解密店铺密码")
    items = store_accounts.list_for_user(user_id, with_password=with_password)
    binding = store_session.user_binding(user_id)
    active = binding.get("account_masked") if binding.get("bound") else ""
    for item in items:
        item["active"] = bool(active) and item["account_masked"] == active
    if with_password:
        audit.record(
            admin,
            "store.view_accounts",
            "temu_store_account",
            f"user#{user_id}",
            f"查看 {len(items)} 个店铺账号密码",
            request,
        )
    return {"items": items, "active_account_masked": active}


@app.get("/api/admin/users/{user_id}/store-binding")
def admin_view_store_binding(user_id: int, admin: dict = Depends(admin_access)):
    """管理员查看某个用户已绑定的店铺信息（账号脱敏，不含密码）。"""
    if not get_user(user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    return store_session.user_binding(user_id)


@app.get("/api/admin/users/{user_id}/store-credential")
def admin_view_store_credential(user_id: int, request: Request, admin: dict = Depends(admin_access)):
    """管理员查看某个用户保存的店铺账号密码（明文，操作会写审计）。"""
    target = get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    if not credential_cipher.enabled():
        raise HTTPException(status_code=409, detail="未配置 CREDENTIAL_KEY，无法解密已保存的店铺密码")
    record = get_temu_credential(user_id)
    if not record or not record.get("ciphertext"):
        raise HTTPException(status_code=404, detail="该用户尚未保存店铺账号密码")
    try:
        password = credential_cipher.decrypt(record["ciphertext"])
    except Exception:  # noqa: BLE001 - 密钥更换/密文损坏
        raise HTTPException(status_code=500, detail="密码解密失败（CREDENTIAL_KEY 可能已更换）") from None
    audit.record(
        admin,
        "store.view_credential",
        "temu_credential",
        record["account"],
        "管理员查看店铺账号密码",
        request,
    )
    return {
        "account": record["account"],
        "password": password,
        "updated_at": record["updated_at"],
    }


@app.post("/api/admin/users/{user_id}/approve")
@app.post("/api/admin/users/{user_id}/enable", include_in_schema=False)
def approve_user(
    user_id: int,
    request: Request,
    payload: Optional[UserApproveRequest] = None,
    _admin: dict = Depends(admin_access),
):
    """审核通过（启用）。

    可顺带指定归属公司：新用户注册时落在「默认公司」，管理员审核时在哪个公司视角下
    就放进哪家，省掉事后手动换绑。不传 company_id 则保持原归属（历史行为）。
    """
    target = get_user(user_id)
    if not target or target["role"] == "admin":
        raise HTTPException(status_code=404, detail="普通用户不存在")

    company_id = payload.company_id if payload else None
    company_name = ""
    effective_company_id = company_id if company_id is not None else target.get("company_id")
    if company_id is not None:
        company = get_company(company_id)
        if not company:
            raise HTTPException(status_code=400, detail="指定的公司不存在")
        if company.get("status") != "active":
            raise HTTPException(status_code=400, detail="停用的公司不能作为归属")
        company_name = company["name"]
    elif effective_company_id is not None:
        company = get_company(effective_company_id)
        company_name = company["name"] if company else ""

    permission_group_name = ""
    try:
        if payload and payload.permission_group_id is not None:
            if _admin.get("role") != "admin":
                raise HTTPException(status_code=403, detail="只有管理员可以在审核时套用权限组")
            if target.get("status") != "pending":
                raise HTTPException(status_code=400, detail="权限组只可在首次审核待审核用户时套用")
            if effective_company_id is None:
                raise HTTPException(status_code=400, detail="请先为用户选择归属公司再套用权限组")
            target_company = get_company(int(effective_company_id))
            if target_company is None or target_company.get("status") != "active":
                raise HTTPException(status_code=400, detail="用户归属公司不存在或已停用")
            permission_group = get_permission_group(payload.permission_group_id)
            snapshot = _resolve_permission_group_snapshot(payload.permission_group_id, int(effective_company_id), permission_group)
            user = approve_user_with_permissions(
                user_id,
                company_id=company_id,
                modules=snapshot["modules"],
                store_modules=snapshot["store_modules"],
                admin_modules=permissions.admin_modules_for_storage(snapshot["admin_modules"]),
            )
            permission_group_name = permission_group["name"]
        else:
            user = update_user_status(user_id, "approved", company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    detail = f"启用用户账号（归属公司：{company_name}）" if company_name else "启用用户账号"
    if permission_group_name:
        detail += f"；套用权限组「{permission_group_name}」"
    audit.record(_admin, "user.enable", "user", user["username"], detail, request)
    return public_user({**user, **permissions.snapshot_for_admin(user)})


@app.post("/api/admin/users/{user_id}/disable")
@app.post("/api/admin/users/{user_id}/reject", include_in_schema=False)
def disable_user(user_id: int, request: Request, _admin: dict = Depends(admin_access)):
    target = get_user(user_id)
    if not target or target["role"] == "admin":
        raise HTTPException(status_code=404, detail="普通用户不存在")
    user = update_user_status(user_id, "rejected")
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    audit.record(_admin, "user.disable", "user", user["username"], "禁用用户账号", request)
    return public_user(user)


@app.patch("/api/admin/users/bulk")
def admin_bulk_update_users(payload: AdminUserBulkUpdateRequest, request: Request, _admin: dict = Depends(admin_access)):
    """批量改资料 / 状态 / 权限。

    权限字段和模块权限面板同构：`modules` / `store_modules` 传空数组 = 显式全关。
    """
    fields = payload.model_fields_set
    permission_fields = {"modules", "store_modules", "admin_modules"}
    approval_group_id = payload.permission_group_id if payload.status == "approved" else None
    if payload.permission_group_id is not None and approval_group_id is None:
        raise HTTPException(status_code=400, detail="权限组只能用于审核通过待审核用户")
    if not fields.intersection({"display_name", "note", "status", "store_access", "company_id", "permission_group_id"} | permission_fields):
        raise HTTPException(status_code=400, detail="请至少选择一个要批量修改的字段")
    try:
        if approval_group_id is not None:
            if _admin.get("role") != "admin":
                raise HTTPException(status_code=403, detail="只有管理员可以在审核时套用权限组")
            if "status" not in fields or payload.status != "approved":
                raise HTTPException(status_code=400, detail="权限组只能用于审核通过")
            target_users = {user["id"]: user for user in list_users() if user["id"] in payload.user_ids}
            if len(target_users) != len(set(payload.user_ids)):
                raise HTTPException(status_code=400, detail="所选用户中包含不存在的账号")
            if any(user["role"] == "admin" or user["status"] != "pending" for user in target_users.values()):
                raise HTTPException(status_code=400, detail="权限组仅可用于待审核的普通用户")
            company_id = payload.company_id
            company = get_company(company_id) if company_id is not None else None
            if company_id is not None and (company is None or company.get("status") != "active"):
                raise HTTPException(status_code=400, detail="指定的公司不存在或已停用")
            permission_group = get_permission_group(approval_group_id)
            if permission_group is None:
                raise HTTPException(status_code=400, detail="指定的权限组不存在")
            resolved_groups: dict[int, dict] = {}
            for user in target_users.values():
                target_company = company_id if company_id is not None else user.get("company_id")
                if target_company is None:
                    raise HTTPException(status_code=400, detail="用户没有归属公司")
                if target_company not in resolved_groups:
                    resolved_groups[target_company] = _resolve_permission_group_snapshot(approval_group_id, int(target_company), permission_group)
            try:
                items = bulk_approve_users_with_permissions(
                    payload.user_ids,
                    company_id=payload.company_id,
                    snapshots_by_company=resolved_groups,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            detail = f"批量审核通过 {len(items)} 个用户并套用权限组「{permission_group['name']}」"
            audit.record(_admin, "user.bulk_update", "user", "bulk", detail, request)
            return {
                "items": [{**item, **permissions.snapshot_for_admin(item)} for item in items],
                "updated": len(items),
                "store_sessions_revoked": 0,
            }

        items = bulk_update_users(
            payload.user_ids,
            display_name=(payload.display_name or "").strip() if "display_name" in fields else None,
            note=(payload.note or "").strip() if "note" in fields else None,
            status=payload.status if "status" in fields else None,
            store_access=payload.store_access if "store_access" in fields else None,
            modules=permissions.modules_for_storage(payload.modules) if "modules" in fields else None,
            store_modules=permissions.store_modules_for_storage(payload.store_modules) if "store_modules" in fields else None,
            admin_modules=permissions.admin_modules_for_storage(payload.admin_modules) if "admin_modules" in fields else None,
            company_id=payload.company_id if "company_id" in fields else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 收回店铺权限时必须同时销毁店铺会话：否则会话仍占着该 Temu 账号，别处无法登录
    revoked = 0
    if fields.intersection({"store_access", "modules"}):
        for item in items:
            if "store" in permissions.modules_of(item):
                continue
            if store_session.revoke(item["id"], reason="access_revoked", ip=_client_ip(request)):
                revoked += 1
    detail = f"批量更新 {len(items)} 个用户"
    if fields & permission_fields:
        detail += "（含权限）"
    audit.record(_admin, "user.bulk_update", "user", "bulk", detail, request)
    return {
        "items": [{**item, **permissions.snapshot_for_admin(item)} for item in items],
        "updated": len(items),
        "store_sessions_revoked": revoked,
    }


@app.post("/api/admin/users/bulk-delete")
def admin_bulk_delete_users(payload: AdminUserBulkDeleteRequest, request: Request, _admin: dict = Depends(admin_access)):
    try:
        items = bulk_delete_users(payload.user_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "user.bulk_delete", "user", "bulk", f"批量删除 {len(items)} 个用户", request)
    return {"deleted_ids": [item["id"] for item in items], "deleted": len(items)}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, payload: AdminUserUpdateRequest, request: Request, _admin: dict = Depends(admin_access)):
    target = get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    fields = payload.model_fields_set
    # 管理员账号只允许改「所属公司」（数据域）——管理员可以给自己或同行管理员换绑公司，
    # 但用户名/密码/状态/权限仍走各自的管理流程，不能从这个接口改。
    if target["role"] == "admin" and fields - {"company_id"}:
        raise HTTPException(status_code=400, detail="管理员账号只能修改所属公司")
    username = target["username"]
    if payload.username is not None:
        try:
            username = validate_username(payload.username)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        existing = get_user_by_username(username)
        if existing and existing["id"] != user_id:
            raise HTTPException(status_code=409, detail="用户名已存在")
    store_access = payload.store_access if "store_access" in fields else None
    # 模块权限：只传了的才改，未传保持原样；空列表 = 显式全关（写哨兵，不退化成默认）
    modules = permissions.modules_for_storage(payload.modules) if "modules" in fields else None
    store_modules = permissions.store_modules_for_storage(payload.store_modules) if "store_modules" in fields else None
    # 后台管理权限：空列表 = 没有任何后台权限（不走哨兵）；`*` = 全部可下放模块。
    # `users` / `system` 在 normalize 里被过滤，防止借「用户管理」给自己提权。
    admin_modules = permissions.admin_modules_for_storage(payload.admin_modules) if "admin_modules" in fields else None
    user = update_user_credentials(
        user_id,
        username=username if payload.username is not None else None,
        password_hash=hash_password(payload.password) if payload.password else None,
        display_name=(payload.display_name or "").strip() if "display_name" in fields else None,
        note=(payload.note or "").strip() if "note" in fields else None,
        store_access=store_access,
        modules=modules,
        store_modules=store_modules,
        admin_modules=admin_modules,
        company_id=payload.company_id if "company_id" in fields else None,
    )
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    # 关闭店铺管理模块 → 立刻销毁该用户的店铺会话（释放被占用的 Temu 账号）
    store_removed = store_access is False or ("modules" in fields and "store" not in permissions.modules_of(user))
    revoked = store_session.revoke(user_id, reason="access_revoked", ip=_client_ip(request)) if store_removed else False
    changed = [name for name in ("username", "display_name", "note", "store_access") if name in fields]
    if payload.password:
        changed.append("password")
    if fields.intersection({"modules", "store_modules"}):
        changed.append("权限")
    if "admin_modules" in fields:
        changed.append("后台权限")
    if "company_id" in fields:
        changed.append("所属公司")
    audit.record(_admin, "user.update", "user", user["username"], f"修改用户账号（{', '.join(changed) or '无字段变化'}）", request)
    if store_access is not None:
        audit.record(
            _admin,
            "user.store_access",
            "user",
            user["username"],
            f"{'开通' if store_access else '关闭'}店铺管理模块"
            + ("（已强制退出店铺会话）" if revoked else ""),
            request,
        )
    return {**user, **permissions.snapshot_for_admin(user)}


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, request: Request, _admin: dict = Depends(admin_access)):
    target = get_user(user_id)
    if not target or target["role"] == "admin":
        raise HTTPException(status_code=404, detail="普通用户不存在")
    if not delete_user(user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    audit.record(_admin, "user.delete", "user", target["username"], "删除用户", request)
    return {"message": "用户已删除", "id": user_id}


@app.get("/api/admin/settings")
def admin_get_settings(region_code: Optional[str] = Query(None, max_length=16), _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        return attach_activity_pricing_mode(
            get_region_profile(region_code, include_disabled=True, company_id=company)["settings"],
            company,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/api/admin/settings")
def admin_update_settings(payload: SettingsPayload, request: Request, region_code: Optional[str] = Query(None, max_length=16), admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        profile = get_region_profile(region_code, include_disabled=True, company_id=company)
        if activity_pricing_mode(company) == "inventory_cost":
            activity_cost.sku_profit_rate_map(
                normalize_id_profit_rules(payload.activity.get("id_profit_rules", []))
            )
        updated = update_region(profile["code"], {**profile, "settings": payload.model_dump()}, admin["id"], company_id=company)
        audit.record(admin, "settings.update", "region", profile["code"], "更新公司区域成本参数", request)
        return attach_activity_pricing_mode(updated["settings"], company)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/activity-settings/skc-rules")
def admin_get_activity_skc_rules(_admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    profile = get_company_business_profile(company)
    try:
        rules = normalize_parse_config(
            get_activity_skc_rules(company),
            allowed_pieces=frozenset(profile["set_keys"]),
        )
    except (TypeError, ValueError):
        rules = None
    return rules or business_profile_defaults(profile["profile"], profile["set_types"])["activity"]["default_skc_rules"]


@app.put("/api/admin/activity-settings/skc-rules")
def admin_update_activity_skc_rules(payload: ActivitySkuRulesPayload, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        profile = get_company_business_profile(company)
        rules = normalize_parse_config(payload.model_dump(), allowed_pieces=frozenset(profile["set_keys"]))
        if rules is None:
            raise ValueError("默认SKC识别规则不能为空")
        saved = save_activity_skc_rules(rules, company_id=company)
        audit.record(_admin, "activity_rules.update", "settings", f"company/{company}", "更新公司默认 SKC 识别规则", request)
        return saved
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/regions")
def admin_regions(_admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    return {"items": list_regions(include_disabled=True, company_id=company)}


@app.get("/api/admin/regions/{code}")
def admin_region(code: str, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        return get_region_profile(code, include_disabled=True, company_id=company, allow_missing_profile=True)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/admin/regions", status_code=201)
def admin_create_region(payload: RegionCreateRequest, request: Request, admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        region = create_region(payload.model_dump(), admin["id"], company_id=company)
        audit.record(admin, "region.create", "region", region["code"], f"新增区域 {region['name']}", request)
        return region
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/admin/regions/{code}")
def admin_update_region(code: str, payload: RegionUpdateRequest, request: Request, admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        region = update_region(code, payload.model_dump(), admin["id"], company_id=company)
        audit.record(admin, "region.update", "region", region["code"], "更新区域配置", request)
        return region
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/admin/regions/{code}")
def admin_delete_region(code: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        delete_region(code, company_id=company)
        audit.record(_admin, "region.delete", "region", code.strip().upper(), "删除区域", request)
        return {"message": "区域已删除", "code": code.strip().upper()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/system-settings")
def admin_get_system_settings(_admin: dict = Depends(admin_access)):
    return {
        "settings": system.get(),
        "pools": {
            "orders": task_manager.pool_stats(),
            "activities": activity_task_manager.pool_stats(),
        },
        "cleanup": {
            "interval_seconds": CLEANUP_INTERVAL_SECONDS,
            "last_run_at": cleanup_scheduler.last_run_at,
            "last_result": cleanup_scheduler.last_run,
        },
        "feishu_sync": feishu_sync.feishu_sync_scheduler.status(),
    }


@app.put("/api/admin/system-settings")
def admin_update_system_settings(payload: SystemSettingsPayload, request: Request, _admin: dict = Depends(admin_access)):
    try:
        settings = system.update(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    task_manager.apply_pool_settings(settings)
    activity_task_manager.apply_pool_settings(settings)
    pdf_tools.apply_settings(settings)
    pdf_job_manager.apply_settings(settings)
    audit.record(_admin, "system_settings.update", "settings", "system", "更新系统运行参数", request)
    return {
        "settings": settings,
        "pools": {
            "orders": task_manager.pool_stats(),
            "activities": activity_task_manager.pool_stats(),
        },
        "feishu_sync": feishu_sync.feishu_sync_scheduler.status(),
    }


@app.get("/api/admin/feishu-settings")
def admin_get_feishu_settings(_admin: dict = Depends(admin_access)):
    return feishu_settings.get_admin_view()


@app.put("/api/admin/feishu-settings")
def admin_update_feishu_settings(
    payload: FeishuSettingsPayload,
    request: Request,
    _admin: dict = Depends(admin_access),
):
    try:
        result = feishu_settings.save_admin(payload.model_dump())
    except feishu_settings.FeishuSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from app.services import feishu_inventory

    feishu_inventory.invalidate_all_caches()
    audit.record(
        _admin,
        "feishu_settings.update",
        "settings",
        "feishu",
        "更新飞书库存凭证",
        request,
    )
    return result


def _feishu_oauth_page(title: str, message: str, *, success: bool) -> str:
    color = "#16855b" if success else "#c45656"
    notify = (
        "<script>if (window.opener) window.opener.postMessage('feishu-oauth-success', '*');</script>"
        if success
        else ""
    )
    return (
        "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
        "<title>飞书授权</title>"
        "<body style='margin:0;padding:48px 24px;font-family:system-ui,sans-serif;"
        "color:#1d2939;text-align:center;background:#f7f9fc;'>"
        f"<h2 style='color:{color};font-size:22px;'>{escape(title)}</h2>"
        f"<p style='font-size:14px;color:#667085;'>{escape(message)}</p>"
        f"{notify}</body></html>"
    )


@app.get("/api/admin/feishu-oauth/start")
def admin_start_feishu_oauth(_admin: dict = Depends(admin_access)):
    try:
        authorization_url = feishu_settings.oauth_authorization_url()
    except feishu_settings.FeishuSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(authorization_url, status_code=302)


@app.get("/api/admin/feishu-oauth/callback")
def admin_finish_feishu_oauth(
    code: str = Query("", max_length=2048),
    state: str = Query("", max_length=2048),
    error: str = Query("", max_length=256),
    error_description: str = Query("", max_length=2048),
):
    if error:
        message = error_description or error
        return HTMLResponse(
            _feishu_oauth_page("飞书授权失败", message, success=False),
            status_code=400,
        )
    try:
        feishu_settings.complete_oauth(code, state)
    except feishu_settings.FeishuSettingsError as exc:
        return HTMLResponse(
            _feishu_oauth_page("飞书授权失败", str(exc), success=False),
            status_code=400,
        )
    return HTMLResponse(
        _feishu_oauth_page(
            "飞书授权成功",
            "已保存授权凭证，可以关闭此页面并返回后台设置。",
            success=True,
        )
    )


@app.get("/api/admin/feishu-columns")
def admin_get_feishu_columns(_admin: dict = Depends(admin_access)):
    from app.services import feishu_inventory

    return {"columns": feishu_inventory.available_columns()}


@app.put("/api/admin/feishu-columns")
def admin_update_feishu_columns(
    payload: FeishuColumnOrderPayload,
    request: Request,
    _admin: dict = Depends(admin_access),
):
    from app.services import feishu_inventory

    try:
        saved = feishu_settings.save_column_order(payload.columns)
    except feishu_settings.FeishuSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        _admin,
        "feishu_columns.update",
        "settings",
        "feishu",
        "更新飞书库存列顺序",
        request,
    )
    return {"columns": feishu_inventory.available_columns(), "saved": saved}


@app.get("/api/admin/feishu-column-widths")
def admin_get_feishu_column_widths(_admin: dict = Depends(admin_access)):
    return {"widths": feishu_settings.get_column_widths()}


@app.put("/api/admin/feishu-column-widths")
def admin_update_feishu_column_widths(
    payload: FeishuColumnWidthsPayload,
    request: Request,
    _admin: dict = Depends(admin_access),
):
    try:
        widths = feishu_settings.save_column_widths(payload.widths)
    except feishu_settings.FeishuSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        _admin,
        "feishu_column_widths.update",
        "settings",
        "feishu",
        "更新飞书库存列宽",
        request,
    )
    return {"widths": widths}


@app.get("/api/feishu-tables")
def list_my_feishu_tables(
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    return {"tables": feishu_tables.list_tables(int(company), include_disabled=False)}


@app.get("/api/feishu-tables/{source_id}/records")
def get_my_feishu_table_records(
    source_id: int,
    query: str = Query("", max_length=200),
    filters: str = Query("", max_length=8000),
    filter_match: str = Query("all", max_length=16),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=10, le=200),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        parsed_filters, normalized_match = parse_table_filters(filters, filter_match)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return feishu_tables.get_records(
            int(company),
            int(source_id),
            query=query,
            filters=parsed_filters,
            filter_match=normalized_match,
            page=page,
            page_size=page_size,
        )
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/feishu-tables/{source_id}/column-values")
def get_my_feishu_table_column_values(
    source_id: int,
    column: str = Query(..., min_length=1, max_length=255),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        return feishu_tables.list_column_values(int(company), int(source_id), column)
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/feishu-media")
def get_feishu_media(
    token: str = Query(..., min_length=1, max_length=1024),
    extra: str = Query("", max_length=16384),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    from app.services import feishu_inventory

    try:
        content, content_type = feishu_inventory.download_media(token, extra)
    except FeishuInventoryError as exc:
        if exc.http_status == 404:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@app.get("/api/admin/feishu-tables")
def admin_list_feishu_tables(
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    return {"tables": feishu_tables.list_tables(int(company), include_disabled=True)}


@app.post("/api/admin/feishu-tables")
def admin_create_feishu_table(
    payload: FeishuTableCreatePayload,
    request: Request,
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        table = feishu_tables.create_table(
            int(company),
            payload.name,
            payload.wiki_url,
            enabled=payload.enabled,
            use_view=payload.use_view,
        )
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_tables.create",
        "feishu_table",
        str(table["id"]),
        f"新增飞书数据表 {table['name']}",
        request,
    )
    return {"table": table}


@app.put("/api/admin/feishu-tables/{source_id}")
def admin_update_feishu_table(
    source_id: int,
    payload: FeishuTableUpdatePayload,
    request: Request,
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        table = feishu_tables.update_table(
            int(company),
            int(source_id),
            name=payload.name,
            wiki_url=payload.wiki_url,
            enabled=payload.enabled,
            use_view=payload.use_view,
        )
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_tables.update",
        "feishu_table",
        str(source_id),
        f"更新飞书数据表 {table['name']}",
        request,
    )
    return {"table": table}


@app.delete("/api/admin/feishu-tables/{source_id}")
def admin_delete_feishu_table(
    source_id: int,
    request: Request,
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        feishu_tables.delete_table(int(company), int(source_id))
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_tables.delete",
        "feishu_table",
        str(source_id),
        "删除飞书数据表",
        request,
    )
    return {"ok": True}


@app.post("/api/admin/feishu-tables/{source_id}/sync")
def admin_sync_feishu_table(
    source_id: int,
    request: Request,
    background: bool = Query(False),
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        if background:
            result = feishu_tables.start_sync(int(source_id), company_id=int(company))
            table = result["table"]
            started = result["started"]
        else:
            table = feishu_tables.sync_source(int(source_id), company_id=int(company), force=True)
            started = True
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FeishuInventoryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_tables.sync",
        "feishu_table",
        str(source_id),
        f"同步飞书数据表 {table['name']}",
        request,
    )
    return {"table": table, "started": started}


@app.get("/api/admin/feishu-tables/{source_id}/column-settings")
def admin_get_feishu_table_column_settings(
    source_id: int,
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        return feishu_tables.get_column_settings(int(company), int(source_id))
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/admin/feishu-tables/{source_id}/columns")
def admin_update_feishu_table_columns(
    source_id: int,
    payload: FeishuColumnOrderPayload,
    request: Request,
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        columns = feishu_tables.save_column_order(int(company), int(source_id), payload.columns)
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_table_columns.update",
        "feishu_table",
        str(source_id),
        "更新飞书数据表列顺序",
        request,
    )
    return {"columns": columns}


@app.put("/api/admin/feishu-tables/{source_id}/column-widths")
def admin_update_feishu_table_column_widths(
    source_id: int,
    payload: FeishuColumnWidthsPayload,
    request: Request,
    admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    if not company:
        raise HTTPException(status_code=400, detail="请先选择公司")
    try:
        widths = feishu_tables.save_column_widths(int(company), int(source_id), payload.widths)
    except feishu_tables.FeishuTableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(
        admin,
        "feishu_table_column_widths.update",
        "feishu_table",
        str(source_id),
        "更新飞书数据表列宽",
        request,
    )
    return {"widths": widths}


# ==================== 工具箱 ====================
# 工具目录是静态的（services/tools.py），参数按公司存在 tool_configs 表；
# 没保存过就回退到默认参数，所以开箱即用。


async def _read_pdf_tool_upload(upload: UploadFile, allowed_extensions: set[str], settings: dict) -> tuple[str, bytes]:
    try:
        filename = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        extension = Path(filename).suffix.lower()
        if extension not in allowed_extensions:
            allowed = "、".join(sorted(allowed_extensions))
            raise HTTPException(status_code=400, detail=f"文件格式不支持，请选择 {allowed} 文件。")
        content = await upload.read(settings["upload_limit_bytes"] + 1)
    finally:
        await upload.close()

    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空。")
    if len(content) > settings["upload_limit_bytes"]:
        limit_mb = settings["upload_limit_bytes"] // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"文件不能超过 {limit_mb} MB。")
    return filename, content


async def _read_pdf_tool_images(uploads: list[UploadFile], settings: dict) -> list[tuple[str, bytes]]:
    if not uploads:
        raise HTTPException(status_code=400, detail="请至少选择一张图片。")
    if len(uploads) > settings["max_images"]:
        raise HTTPException(status_code=413, detail=f"一次最多合并 {settings['max_images']} 张图片。")

    items: list[tuple[str, bytes]] = []
    total_bytes = 0
    try:
        for upload in uploads:
            filename = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
            extension = Path(filename).suffix.lower()
            if extension not in {".jpg", ".jpeg", ".png", ".webp"}:
                raise HTTPException(status_code=400, detail="仅支持 JPG、PNG 和 WebP 图片。")
            content = await upload.read(settings["upload_limit_bytes"] - total_bytes + 1)
            total_bytes += len(content)
            if total_bytes > settings["upload_limit_bytes"]:
                limit_mb = settings["upload_limit_bytes"] // (1024 * 1024)
                raise HTTPException(status_code=413, detail=f"图片总大小不能超过 {limit_mb} MB。")
            if not content:
                raise HTTPException(status_code=400, detail=f"{filename} 是空文件。")
            items.append((filename, content))
    finally:
        for upload in uploads:
            await upload.close()
    return items


def _pdf_tool_download(content: bytes, filename: str, media_type: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": pdf_tools.content_disposition(filename),
            "Cache-Control": "private, no-store",
        },
    )


@app.get("/api/tools")
def tools_index(_user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    """工具卡片墙用：目录 + 该公司是否自定义过参数。"""
    return {"categories": tool_service.CATEGORIES, "items": tool_service.list_tools(company)}


@app.get("/api/tools/{tool_code}")
def tool_detail(tool_code: str, _user: dict = Depends(current_user), company: Optional[int] = Depends(company_scope)):
    tool = tool_service.get_tool(tool_code, company)
    if tool is None:
        raise HTTPException(status_code=404, detail="工具不存在")
    config, meta = tool_service.resolve_config(tool_code, company)
    return {"tool": tool, "config": config, "meta": meta}


@app.get("/api/tools/pdf-tools/settings")
def pdf_tool_settings(_user: dict = Depends(current_user)):
    return pdf_tools.public_settings()


@app.get("/api/tools/{tool_code}/calc")
def tool_calc(
    tool_code: str,
    weight: float = Query(..., gt=0, le=pricing_service.MAX_WEIGHT),
    _user: dict = Depends(current_user),
    company: Optional[int] = Depends(company_scope),
):
    """按重量实时计算。目前只有泛欧定价挂了算法。"""
    if tool_code != "eu-pricing":
        raise HTTPException(status_code=400, detail="该工具不支持计算")
    config, meta = tool_service.resolve_config(tool_code, company)
    return {
        **pricing_service.calculate(config, weight),
        "config_version": meta["version"],
        "config_customized": meta["customized"],
    }


@app.post("/api/tools/pdf-tools/pdf-to-word")
async def tool_pdf_to_word(file: UploadFile = File(...), _user: dict = Depends(current_user)):
    settings = pdf_tools.runtime_settings()
    filename, content = await _read_pdf_tool_upload(file, {".pdf"}, settings)
    try:
        converted = await run_in_threadpool(pdf_tools.pdf_to_word, content, settings)
    except pdf_tools.PdfToolError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _pdf_tool_download(
        converted,
        pdf_tools.output_filename(filename, "docx"),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.post("/api/tools/pdf-tools/word-to-pdf")
async def tool_word_to_pdf(file: UploadFile = File(...), _user: dict = Depends(current_user)):
    settings = pdf_tools.runtime_settings()
    filename, content = await _read_pdf_tool_upload(file, {".doc", ".docx"}, settings)
    try:
        converted = await run_in_threadpool(pdf_tools.word_to_pdf, content, filename, settings)
    except pdf_tools.PdfToolError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _pdf_tool_download(
        converted,
        pdf_tools.output_filename(filename, "pdf"),
        "application/pdf",
    )


@app.post("/api/tools/pdf-tools/images-to-pdf")
async def tool_images_to_pdf(files: list[UploadFile] = File(...), _user: dict = Depends(current_user)):
    settings = pdf_tools.runtime_settings()
    uploads = await _read_pdf_tool_images(files, settings)
    try:
        converted = await run_in_threadpool(pdf_tools.images_to_pdf, uploads, settings)
    except pdf_tools.PdfToolError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    filename = pdf_tools.output_filename(uploads[0][0], "pdf") if len(uploads) == 1 else "图片合集.pdf"
    return _pdf_tool_download(converted, filename, "application/pdf")


@app.post("/api/tools/pdf-tools/jobs/{mode}", status_code=202)
async def create_pdf_tool_job(
    mode: str,
    file: Optional[UploadFile] = File(None),
    files: list[UploadFile] = File(default=[]),
    user: dict = Depends(current_user),
):
    settings = pdf_tools.runtime_settings()
    if mode == "images-to-pdf":
        uploads = await _read_pdf_tool_images(files, settings)
    elif mode in {"pdf-to-word", "word-to-pdf"}:
        if file is None:
            raise HTTPException(status_code=400, detail="请选择要转换的文件。")
        extensions = {".pdf"} if mode == "pdf-to-word" else {".doc", ".docx"}
        uploads = [await _read_pdf_tool_upload(file, extensions, settings)]
    else:
        for upload in files:
            await upload.close()
        if file is not None:
            await file.close()
        raise HTTPException(status_code=404, detail="PDF 转换类型不存在。")

    try:
        return await run_in_threadpool(pdf_job_manager.submit, mode, user["id"], uploads, settings)
    except QueueFullError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/tools/pdf-tools/jobs/{job_id}")
def get_pdf_tool_job(job_id: str, user: dict = Depends(current_user)):
    job = pdf_job_manager.get(job_id, user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="PDF 转换任务不存在或已过期。")
    return job


@app.get("/api/tools/pdf-tools/jobs/{job_id}/result")
def download_pdf_tool_job(job_id: str, user: dict = Depends(current_user)):
    result = pdf_job_manager.result_path(job_id, user["id"])
    if not result:
        raise HTTPException(status_code=404, detail="PDF 转换结果尚未就绪或已过期。")
    path, filename = result
    media_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if filename.lower().endswith(".docx")
        else "application/pdf"
    )
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/admin/tools")
def admin_tools(_admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    return {"categories": tool_service.CATEGORIES, "items": tool_service.list_tools(company)}


@app.get("/api/admin/tools/pdf-tools/settings")
def admin_pdf_tool_settings(_admin: dict = Depends(admin_access)):
    return pdf_tools.public_settings()


@app.put("/api/admin/tools/pdf-tools/settings")
def admin_update_pdf_tool_settings(
    payload: PdfToolSettingsPayload,
    request: Request,
    _admin: dict = Depends(admin_access),
):
    try:
        settings = system.update(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    pdf_tools.apply_settings(settings)
    saved = pdf_tools.public_settings()
    audit.record(
        _admin,
        "pdf_tool_settings.update",
        "settings",
        "system",
        f"更新 PDF 工具全局限制（转换并发 {saved['pdf_conversion_workers']}）",
        request,
    )
    return saved


@app.get("/api/admin/tools/{tool_code}")
def admin_tool_detail(tool_code: str, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    tool = tool_service.get_tool(tool_code, company)
    if tool is None:
        raise HTTPException(status_code=404, detail="工具不存在")
    config, meta = tool_service.resolve_config(tool_code, company)
    return {"tool": tool, "config": config, "meta": meta, "defaults": tool_service.DEFAULTS.get(tool_code, {})}


@app.put("/api/admin/tools/{tool_code}/title")
def admin_update_tool_title(tool_code: str, payload: dict, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        tool = tool_service.update_title(tool_code, payload.get("name"), company)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "tool.title.update", "tool", tool_code, f"更新工具标题为「{tool['name']}」", request)
    return {"message": "工具标题已保存", "tool": tool}


@app.delete("/api/admin/tools/{tool_code}/title")
def admin_reset_tool_title(tool_code: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        tool = tool_service.reset_title(tool_code, company)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit.record(_admin, "tool.title.reset", "tool", tool_code, f"恢复工具默认标题「{tool['name']}」", request)
    return {"message": "已恢复默认标题", "tool": tool}


@app.put("/api/admin/tools/{tool_code}")
def admin_update_tool(tool_code: str, payload: dict, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        saved = tool_service.update_config(tool_code, payload, company, _admin.get("id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(_admin, "tool.config.update", "tool", tool_code, f"更新工具参数（版本 {saved['version']}）", request)
    return {"message": "工具参数已保存", **saved}


@app.post("/api/admin/tools/{tool_code}/preview")
def admin_tool_preview(tool_code: str, payload: dict, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    """用「还没保存的草稿参数」试算，方便保存前先看效果。"""
    if tool_code != "eu-pricing":
        raise HTTPException(status_code=400, detail="该工具不支持预览")
    raw = payload or {}
    try:
        weight = float(raw.get("weight") or 4)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="重量必须是数字") from None
    if not (0 < weight <= pricing_service.MAX_WEIGHT):
        raise HTTPException(status_code=400, detail=f"重量必须在 0 ~ {pricing_service.MAX_WEIGHT} 之间")
    current, _ = tool_service.resolve_config(tool_code, company)
    try:
        config = pricing_service.normalize_config(raw.get("config") or {}, base=current)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return pricing_service.calculate(config, weight)


@app.post("/api/admin/tools/{tool_code}/reset")
def admin_reset_tool(tool_code: str, request: Request, _admin: dict = Depends(admin_access), company: Optional[int] = Depends(company_scope)):
    try:
        changed = tool_service.revert_config(tool_code, company)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if changed:
        audit.record(_admin, "tool.config.reset", "tool", tool_code, "恢复工具默认参数", request)
    return {"message": "已恢复默认参数" if changed else "当前就是默认参数", "reset": changed}


# ==================== 生图工作台 ====================

_PRIVATE_IMAGE_CACHE_CONTROL = "private, max-age=31536000, immutable"


def _image_error(exc: image_studio.ImageStudioError) -> HTTPException:
    if exc.code in {
        "IMAGE_ECOM_PROJECT_NOT_FOUND",
        "IMAGE_ECOM_SLOT_NOT_FOUND",
        "IMAGE_ECOM_STYLE_PRESET_NOT_FOUND",
        "IMAGE_ECOM_PRODUCT_ARCHIVE_NOT_FOUND",
    }:
        return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if exc.code == "IMAGE_ECOM_AI_TIMEOUT":
        return HTTPException(status_code=504, detail={"code": exc.code, "message": str(exc)})
    if exc.code in {"IMAGE_ECOM_AI_UPSTREAM_FAILED", "IMAGE_ECOM_AI_INVALID_RESPONSE"}:
        return HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)})
    status_code = 429 if exc.code in {"IMAGE_CONCURRENCY_LIMIT", "IMAGE_MATERIAL_LIMIT", "IMAGE_POINTS_INSUFFICIENT"} else 409
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _private_image_cache_headers() -> dict[str, str]:
    return {"Cache-Control": _PRIVATE_IMAGE_CACHE_CONTROL, "Vary": "Cookie"}


def _image_asset_response(item: dict) -> Response:
    headers = _private_image_cache_headers()
    if item.get("url", "").startswith("http"):
        return Response(
            content=image_studio.read_asset_bytes(item),
            media_type=item["mime"],
            headers=headers,
        )
    return FileResponse(
        item["path"],
        media_type=item["mime"],
        filename=item["filename"],
        headers=headers,
    )


@app.get("/api/image/availability")
def image_availability(_user: dict = Depends(current_user)):
    return image_studio.availability()


@app.get("/api/image/usage")
def image_usage(user: dict = Depends(current_user)):
    return image_studio.usage(user["id"])


@app.get("/api/image-presets")
def image_presets(user: dict = Depends(current_user)):
    return {"items": image_studio.list_presets(user["id"])}


@app.post("/api/image-presets", status_code=201)
def create_image_preset(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_studio.save_preset(user["id"], payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.put("/api/image-presets/{preset_id}")
def update_image_preset(preset_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        return image_studio.save_preset(user["id"], payload, preset_id=preset_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image-presets/{preset_id}")
def delete_image_preset(preset_id: str, user: dict = Depends(current_user)):
    if not image_studio.delete_preset(preset_id, user["id"]):
        raise HTTPException(status_code=404, detail="生图预设不存在")
    return {"message": "生图预设已删除", "id": preset_id}


@app.post("/api/image-uploads", status_code=201)
async def image_upload_reference(
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    content = await file.read(20 * 1024 * 1024 + 1)
    await file.close()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="参考图不能超过 20 MB")
    try:
        return image_studio.upload_reference(user["id"], content, file.filename or "reference.png", file.content_type or "")
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image-uploads/{upload_id}")
def image_upload_file(upload_id: str, user: dict = Depends(current_user)):
    item = image_studio.get_upload(upload_id, user["id"])
    if not item:
        raise HTTPException(status_code=404, detail="参考图不存在")
    if item.get("url", "").startswith("http"):
        return RedirectResponse(item["url"], status_code=307)
    return FileResponse(item["path"], media_type=item["mime"], filename=item["filename"])


@app.delete("/api/image-uploads/{upload_id}")
def delete_image_upload(upload_id: str, user: dict = Depends(current_user)):
    deleted = image_studio.delete_upload(upload_id, user["id"])
    return {"deleted": deleted}


@app.get("/api/image-materials")
def image_materials(sort: str = Query("recent", pattern="^(recent|used)$"), user: dict = Depends(current_user)):
    return image_studio.list_materials(user["id"], sort)


@app.post("/api/image-materials/upload", status_code=201)
async def image_material_upload(file: UploadFile = File(...), user: dict = Depends(current_user)):
    content = await file.read(20 * 1024 * 1024 + 1)
    await file.close()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="素材不能超过 20 MB")
    try:
        return image_studio.upload_material(user["id"], content, file.filename or "material.png", file.content_type or "")
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image-materials/from-assets", status_code=201)
def image_materials_from_assets(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_studio.save_assets_as_materials(user["id"], payload.get("asset_ids") or [])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image-materials/use")
def image_materials_use(payload: dict, user: dict = Depends(current_user)):
    try:
        count = image_studio.mark_materials_used(user["id"], payload.get("material_ids") or [])
        return {"used": count}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image-materials")
def image_materials_delete(payload: dict, user: dict = Depends(current_user)):
    try:
        count = image_studio.delete_materials(user["id"], payload.get("material_ids") or [])
        return {"deleted": count}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image-materials/{material_id}/file")
def image_material_file(material_id: str, user: dict = Depends(current_user)):
    item = image_studio.get_material(material_id, user["id"])
    if not item:
        raise HTTPException(status_code=404, detail="素材不存在")
    if item.get("storage_url", "").startswith("http"):
        return RedirectResponse(item["storage_url"], status_code=307)
    return FileResponse(item["path"], media_type=item["mime"], filename=item["filename"])


@app.get("/api/image-jobs")
def image_jobs(
    query: str = Query("", max_length=120),
    status: str = Query("", max_length=24),
    cursor: Optional[str] = Query(None, max_length=256),
    limit: int = Query(40, ge=1, le=100),
    user: dict = Depends(current_user),
):
    try:
        return image_studio.list_jobs(user["id"], query, status, limit, cursor)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image/ecom/catalog")
def image_ecom_catalog(_user: dict = Depends(current_user)):
    return image_ecom.catalog()


@app.get("/api/image/ecom/libraries")
def image_ecom_libraries(user: dict = Depends(current_user)):
    return image_ecom.list_libraries(user["id"])


@app.get("/api/image/brand-assets")
def image_brand_asset_list(
    kind: str = Query("", max_length=16),
    user: dict = Depends(current_user),
):
    try:
        return {"items": image_brand_assets.list_assets(user["id"], kind)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/brand-assets", status_code=201)
async def image_brand_asset_upload(
    kind: str = Form(...),
    name: str = Form(""),
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    limit = image_brand_assets.FONT_MAX_BYTES if kind == "font" else image_brand_assets.IMAGE_MAX_BYTES
    content = await file.read(limit + 1)
    filename = file.filename or "asset"
    await file.close()
    if len(content) > limit:
        raise HTTPException(status_code=413, detail="品牌资产文件过大")
    try:
        return {"asset": image_brand_assets.upload_asset(user["id"], kind, name, filename, content)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.put("/api/image/brand-assets/{asset_id}")
def image_brand_asset_rename(asset_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        return {"asset": image_brand_assets.rename_asset(user["id"], asset_id, str(payload.get("name") or ""))}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image/brand-assets/{asset_id}")
def image_brand_asset_delete(asset_id: str, user: dict = Depends(current_user)):
    try:
        image_brand_assets.delete_asset(user["id"], asset_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"message": "品牌资产已删除", "id": asset_id}


@app.get("/api/image/brand-assets/{asset_id}/file")
def image_brand_asset_file(asset_id: str, user: dict = Depends(current_user)):
    try:
        asset, content = image_brand_assets.read_asset(user["id"], asset_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return Response(
        content=content,
        media_type=asset["mime"],
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/api/image/ecom/style-presets", status_code=201)
def create_image_ecom_style_preset(payload: dict, user: dict = Depends(current_user)):
    try:
        return {"preset": image_ecom.save_style_preset(user["id"], payload)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.put("/api/image/ecom/style-presets/{preset_id}")
def update_image_ecom_style_preset(preset_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        return {"preset": image_ecom.save_style_preset(user["id"], payload, preset_id=preset_id)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image/ecom/style-presets/{preset_id}")
def delete_image_ecom_style_preset(preset_id: str, user: dict = Depends(current_user)):
    if not image_ecom.delete_style_preset(user["id"], preset_id):
        raise HTTPException(status_code=404, detail="品牌风格预设不存在")
    return {"message": "品牌风格预设已删除", "id": preset_id}


@app.post("/api/image/ecom/product-archives", status_code=201)
def create_image_ecom_product_archive(payload: dict, user: dict = Depends(current_user)):
    try:
        return {"archive": image_ecom.save_product_archive(user["id"], payload)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.put("/api/image/ecom/product-archives/{archive_id}")
def update_image_ecom_product_archive(archive_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        return {"archive": image_ecom.save_product_archive(user["id"], payload, archive_id=archive_id)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image/ecom/product-archives/{archive_id}")
def delete_image_ecom_product_archive(archive_id: str, user: dict = Depends(current_user)):
    if not image_ecom.delete_product_archive(user["id"], archive_id):
        raise HTTPException(status_code=404, detail="商品档案不存在")
    return {"message": "商品档案已删除", "id": archive_id}


@app.post("/api/image/ecom/plan/preview")
def image_ecom_plan_preview(payload: dict, user: dict = Depends(current_user)):
    try:
        return {"plan": image_ecom.preview_project(payload, user["id"])}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/assist")
def image_ecom_assist(payload: dict, user: dict = Depends(current_user)):
    try:
        return {"suggestion": image_ecom.assist_project(user["id"], payload)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/prompt/optimize")
def image_ecom_prompt_optimize(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_ecom.optimize_agent_prompt(user["id"], payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/assist/tasks", status_code=202)
def create_image_ecom_assist_task(payload: dict, user: dict = Depends(current_user)):
    try:
        return {"task": image_ecom.create_assist_task(user["id"], payload)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/pi/tools")
async def image_ecom_pi_tool_bridge(payload: dict, request: Request):
    token = request.headers.get("X-Pi-Agent-Token", "")
    if not PI_AGENT_TOKEN or token != PI_AGENT_TOKEN:
        raise HTTPException(status_code=403, detail="Pi Agent 工具调用未授权")
    result = await run_in_threadpool(image_ecom.execute_pi_tool, payload)
    return {"result": result}


@app.get("/api/image/ecom/assist/tasks/{task_id}")
def get_image_ecom_assist_task(task_id: str, user: dict = Depends(current_user)):
    task = image_ecom.get_assist_task(user["id"], task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="AI 任务不存在或已过期")
    return {"task": task}


@app.post("/api/image/ecom/assist/tasks/{task_id}/cancel")
def cancel_image_ecom_assist_task(task_id: str, user: dict = Depends(current_user)):
    task = image_ecom.cancel_assist_task(user["id"], task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="AI 任务不存在或已过期")
    return {"task": task}


@app.post("/api/image/ecom/assist/tasks/{task_id}/retry", status_code=202)
def retry_image_ecom_assist_task(task_id: str, user: dict = Depends(current_user)):
    try:
        task = image_ecom.retry_assist_task(user["id"], task_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    if task is None:
        raise HTTPException(status_code=404, detail="AI 任务不存在或已过期")
    return {"task": task}


@app.get("/api/image/ecom/assist/tasks/{task_id}/events")
async def stream_image_ecom_assist_task(
    task_id: str,
    request: Request,
    after: int = Query(0, ge=0),
    user: dict = Depends(current_user),
):
    async def event_stream():
        cursor = max(0, int(after or 0))
        header_cursor = request.headers.get("last-event-id", "").strip()
        if header_cursor.isdigit():
            cursor = max(cursor, int(header_cursor))
        loop = asyncio.get_running_loop()
        last_emit = loop.time()
        deadline = loop.time() + 440
        last_task_poll = 0.0
        task: Optional[dict] = None

        def frame(event_name: str, payload: dict, sequence: int) -> str:
            return (
                f"id: {max(0, int(sequence))}\n"
                f"event: {event_name}\n"
                f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            )

        while loop.time() < deadline:
            if await request.is_disconnected():
                return
            now = loop.time()
            if task is None or now - last_task_poll >= 1.0:
                task = await run_in_threadpool(image_ecom.get_assist_task, user["id"], task_id)
                if task is None:
                    yield frame(
                        "error",
                        {"message": "AI 任务不存在或已过期"},
                        cursor,
                    )
                    return
                last_task_poll = now
            try:
                event_seq = max(0, int(task.get("event_seq") or 0))
            except (TypeError, ValueError):
                event_seq = 0
            terminal = task.get("status") in {"succeeded", "failed", "cancelled"}
            if terminal:
                yield frame("done", task, max(cursor, event_seq))
                return
            replay = image_ecom.get_assist_task_events(task_id, cursor)
            events = replay.get("events") if isinstance(replay, dict) else []
            events = events if isinstance(events, list) else []
            if isinstance(replay, dict) and replay.get("missing"):
                yield frame("snapshot", task, max(cursor, event_seq))
                cursor = max(cursor, event_seq)
                last_emit = now
            else:
                sent = False
                for item in events:
                    if not isinstance(item, dict):
                        continue
                    sequence = max(0, int(item.get("seq") or 0))
                    if sequence <= cursor:
                        continue
                    event_name = str(item.get("event") or "progress")
                    payload = item.get("data") if isinstance(item.get("data"), dict) else {}
                    yield frame(event_name, payload, sequence)
                    cursor = sequence
                    last_emit = now
                    sent = True
                    if event_name == "done":
                        return
                if not sent and event_seq > cursor:
                    yield frame("snapshot", task, event_seq)
                    cursor = event_seq
                    last_emit = now
            if loop.time() - last_emit >= 10:
                yield ": ping\n\n"
                last_emit = loop.time()
            await asyncio.sleep(0.05)
        yield frame(
            "error",
            {"message": "AI 处理超时"},
            cursor,
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/image/ecom/chat-draft")
def get_image_ecom_chat_draft(user: dict = Depends(current_user)):
    return image_ecom.get_chat_draft(user["id"])


@app.put("/api/image/ecom/chat-draft")
def save_image_ecom_chat_draft(payload: dict, user: dict = Depends(current_user)):
    return image_ecom.save_chat_draft(
        user["id"],
        payload.get("messages"),
        payload.get("state"),
        payload.get("expected_revision"),
        payload.get("persist_conversation", True) is not False,
    )


@app.get("/api/image/ecom/agent/conversations")
def list_image_ecom_agent_conversations(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: dict = Depends(current_user),
):
    try:
        return image_ecom.list_agent_conversations(user["id"], limit=limit, offset=offset)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/agent/conversations")
def create_image_ecom_agent_conversation(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_ecom.create_agent_conversation(user["id"], payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image/ecom/agent/conversations/{conversation_id}")
def get_image_ecom_agent_conversation(conversation_id: str, user: dict = Depends(current_user)):
    try:
        return image_ecom.get_agent_conversation(user["id"], conversation_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.put("/api/image/ecom/agent/conversations/{conversation_id}")
def save_image_ecom_agent_conversation(
    conversation_id: str,
    payload: dict,
    user: dict = Depends(current_user),
):
    try:
        return image_ecom.save_agent_conversation(user["id"], conversation_id, payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.patch("/api/image/ecom/agent/conversations/{conversation_id}")
def rename_image_ecom_agent_conversation(
    conversation_id: str,
    payload: dict,
    user: dict = Depends(current_user),
):
    try:
        return image_ecom.rename_agent_conversation(
            user["id"],
            conversation_id,
            payload.get("title"),
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image/ecom/agent/conversations")
def delete_image_ecom_agent_conversations(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_ecom.delete_agent_conversations(user["id"], payload.get("ids"))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image/ecom/agent/conversations/bulk-delete")
def bulk_delete_image_ecom_agent_conversations(payload: dict, user: dict = Depends(current_user)):
    try:
        return image_ecom.delete_agent_conversations(user["id"], payload.get("ids"))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image/ecom/agent/conversations/{conversation_id}")
def delete_image_ecom_agent_conversation(conversation_id: str, user: dict = Depends(current_user)):
    try:
        return image_ecom.delete_agent_conversations(user["id"], [conversation_id])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image/ecom/projects")
def image_ecom_projects(limit: int = Query(30, ge=1, le=100), user: dict = Depends(current_user)):
    return {"items": image_ecom.list_projects(user["id"], limit)}


@app.post("/api/image/ecom/projects", status_code=202)
def create_image_ecom_project(request: Request, payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.create_project(user["id"], payload, request.headers.get("Idempotency-Key", "")[:160])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.post("/api/image/ecom/projects/chat-generate", status_code=202)
def generate_image_ecom_chat_slot(payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.generate_chat_slot(
            user["id"],
            payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
            str(payload.get("slot_key") or ""),
            project_id=str(payload.get("project_id") or ""),
            instruction=str(payload.get("instruction") or ""),
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.post("/api/image/ecom/projects/{project_id}/chat-agent/replan", status_code=202)
def replan_image_ecom_chat_slot(project_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.auto_replan_chat_slot(
            project_id,
            str(payload.get("slot_key") or ""),
            user["id"],
            note=str(payload.get("note") or ""),
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.get("/api/image/ecom/projects/{project_id}")
def image_ecom_project_detail(project_id: str, user: dict = Depends(current_user)):
    project = image_ecom.get_project(project_id, user["id"])
    if not project:
        raise HTTPException(status_code=404, detail="电商套图项目不存在")
    return {"project": project}


@app.get("/api/image/ecom/projects/{project_id}/slots/{slot_id}/events")
async def stream_image_ecom_project_slot(
    project_id: str,
    slot_id: str,
    request: Request,
    user: dict = Depends(current_user),
):
    async def event_stream():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 15 * 60
        last_job = ""
        last_status = ""
        last_progress = -1
        last_iteration = -1
        last_quality = ""
        output_job = ""
        terminal_job = ""
        auto_wait_since: Optional[float] = None
        last_emit = loop.time()
        while loop.time() < deadline:
            if await request.is_disconnected():
                return
            snapshot = await run_in_threadpool(
                image_ecom.get_slot_generation_snapshot,
                project_id,
                slot_id,
                user["id"],
            )
            if snapshot is None:
                yield f"event: error\ndata: {json.dumps({'message': '电商套图槽位不存在'}, ensure_ascii=False)}\n\n"
                return
            job_id = str(snapshot.get("job_id") or "")
            status = str(snapshot.get("status") or "")
            progress = int(snapshot.get("progress") or 0)
            iteration = int(snapshot.get("iteration") or 0)
            if job_id and job_id != last_job:
                payload = {
                    "name": "replan_slot" if last_job or iteration > 0 else "generate_image",
                    "job_id": job_id,
                    "previous_job_id": last_job,
                    "slot_key": snapshot.get("slot_key") or "",
                    "iteration": iteration,
                    "max_iterations": snapshot.get("max_iterations") or 0,
                }
                yield f"event: tool_call\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                last_job = job_id
                last_status = ""
                last_progress = -1
                output_job = ""
                terminal_job = ""
                auto_wait_since = None
                last_emit = loop.time()
            if status != last_status or progress != last_progress or iteration != last_iteration:
                payload = {
                    "job_id": job_id,
                    "status": status,
                    "progress": progress,
                    "iteration": iteration,
                    "max_iterations": snapshot.get("max_iterations") or 0,
                    "auto_pending": bool(snapshot.get("auto_pending")),
                }
                yield f"event: progress\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                last_status = status
                last_progress = progress
                last_iteration = iteration
                last_emit = loop.time()
            if status == "succeeded" and output_job != job_id:
                yield f"event: tool_result\ndata: {json.dumps({'name': 'generate_image', 'job_id': job_id, 'status': status}, ensure_ascii=False)}\n\n"
                payload = {
                    "job_id": job_id,
                    "status": status,
                    "assets": snapshot.get("assets") or [],
                    "previews": snapshot.get("previews") or [],
                    "iteration": iteration,
                }
                yield f"event: file_output\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                output_job = job_id
                last_emit = loop.time()
            quality = snapshot.get("quality") if isinstance(snapshot.get("quality"), dict) else {}
            quality_status = str(quality.get("status") or "")
            quality_signature = f"{job_id}:{quality_status}:{iteration}"
            if (
                quality_status in {"passed", "warning", "failed", "skipped"}
                and quality_signature != last_quality
            ):
                payload = {
                    "name": "ecom_quality",
                    "job_id": job_id,
                    "quality": quality,
                    "iteration": iteration,
                }
                yield f"event: tool_result\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                last_quality = quality_signature
                last_emit = loop.time()
            if status in {"failed", "timed_out", "cancelled"} and terminal_job != job_id:
                payload = {
                    "name": "generate_image",
                    "job_id": job_id,
                    "status": status,
                    "message": snapshot.get("error_message") or "图片生成失败",
                }
                yield f"event: tool_result\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                terminal_job = job_id
                last_emit = loop.time()
            if snapshot.get("terminal"):
                yield f"event: done\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
                return
            if snapshot.get("auto_pending"):
                if auto_wait_since is None:
                    auto_wait_since = loop.time()
                elif loop.time() - auto_wait_since >= 240:
                    yield f"event: error\ndata: {json.dumps({'message': '自动重规划等待超时'}, ensure_ascii=False)}\n\n"
                    return
            else:
                auto_wait_since = None
            if loop.time() - last_emit >= 10:
                yield ": ping\n\n"
                last_emit = loop.time()
            await asyncio.sleep(0.75)
        yield f"event: error\ndata: {json.dumps({'message': '电商生图实时等待超时'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.put("/api/image/ecom/projects/{project_id}/conversation")
def save_image_ecom_project_conversation(project_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.save_project_conversation(
            project_id,
            user["id"],
            payload.get("messages"),
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.post("/api/image/ecom/projects/{project_id}/slots/{slot_id}/retry")
def retry_image_ecom_slot(project_id: str, slot_id: str, user: dict = Depends(current_user)):
    try:
        project = image_ecom.retry_slot(project_id, slot_id, user["id"])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.patch("/api/image/ecom/projects/{project_id}/slots/{slot_id}/select")
def select_image_ecom_slot_asset(project_id: str, slot_id: str, payload: dict, user: dict = Depends(current_user)):
    asset_id = str(payload.get("asset_id") or "").strip()
    if not asset_id:
        raise HTTPException(status_code=400, detail="请选择候选图片")
    try:
        project = image_ecom.select_asset(project_id, slot_id, asset_id, user["id"])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.post("/api/image/ecom/projects/{project_id}/control")
def control_image_ecom_project(project_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.control_project(project_id, user["id"], str(payload.get("action") or ""))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.post("/api/image/ecom/projects/{project_id}/workflow/decision")
def decide_image_ecom_workflow(project_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        project = image_ecom.workflow_decision(
            project_id,
            user["id"],
            str(payload.get("action") or ""),
            note=payload.get("note") or "",
            use_suggestion=payload.get("use_suggestion", True) is not False,
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    return {"project": project}


@app.delete("/api/image/ecom/projects/{project_id}")
def delete_image_ecom_project(project_id: str, user: dict = Depends(current_user)):
    if not image_ecom.delete_project(project_id, user["id"]):
        raise HTTPException(status_code=404, detail="电商套图项目不存在")
    return {"message": "电商套图项目已删除", "id": project_id}


@app.get("/api/image-batches")
def image_batches(user: dict = Depends(current_user)):
    return {"batch": image_studio.get_batch(None, user["id"])}


@app.post("/api/image-batches", status_code=202)
def create_image_batch(request: Request, payload: dict, user: dict = Depends(current_user)):
    try:
        key = request.headers.get("Idempotency-Key", "")[:160]
        return {"batch": image_studio.create_batch(user["id"], payload, key)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image-batches/{batch_id}")
def get_image_batch(batch_id: str, user: dict = Depends(current_user)):
    batch = image_studio.get_batch(batch_id, user["id"])
    if not batch:
        raise HTTPException(status_code=404, detail="生图批次不存在")
    return {"batch": batch}


@app.post("/api/image-batches/{batch_id}/control")
def control_image_batch(batch_id: str, payload: dict, user: dict = Depends(current_user)):
    try:
        return {"batch": image_studio.control_batch(batch_id, user["id"], str(payload.get("action", "")))}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image-jobs", status_code=202)
def create_image_job(request: Request, payload: dict, user: dict = Depends(current_user)):
    try:
        request_key = request.headers.get("Idempotency-Key", "")[:160]
        return {"job": image_studio.create_job(user["id"], payload, request_key=request_key)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image-jobs/{job_id}")
def image_job_detail(job_id: str, user: dict = Depends(current_user)):
    result = image_studio.get_job(job_id, user["id"])
    if not result:
        raise HTTPException(status_code=404, detail="生图任务不存在")
    return {"job": result}


@app.get("/api/image-jobs/{job_id}/events")
async def stream_image_job(
    job_id: str,
    request: Request,
    user: dict = Depends(current_user),
):
    async def event_stream():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 15 * 60
        last_status = ""
        last_progress = -1
        sent_call = False
        emitted_output = False
        last_emit = loop.time()
        while loop.time() < deadline:
            if await request.is_disconnected():
                return
            job = await run_in_threadpool(image_studio.get_job, job_id, user["id"])
            if job is None:
                yield f"event: error\ndata: {json.dumps({'message': '生图任务不存在'}, ensure_ascii=False)}\n\n"
                return
            status = str(job.get("status") or "")
            progress = int(job.get("progress") or 0)
            if not sent_call:
                payload = {
                    "name": "generate_image",
                    "job_id": job_id,
                    "count": job.get("requested_images") or 1,
                }
                yield f"event: tool_call\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                sent_call = True
                last_emit = loop.time()
            if status != last_status or progress != last_progress:
                payload = {
                    "job_id": job_id,
                    "status": status,
                    "progress": progress,
                    "error_message": job.get("error_message") or "",
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                last_status = status
                last_progress = progress
                last_emit = loop.time()
            if status == "succeeded" and not emitted_output:
                yield f"event: tool_result\ndata: {json.dumps({'name': 'generate_image', 'job_id': job_id, 'status': status}, ensure_ascii=False)}\n\n"
                payload = {
                    "job_id": job_id,
                    "status": status,
                    "assets": job.get("assets") or [],
                    "previews": job.get("previews") or [],
                }
                yield f"event: file_output\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                emitted_output = True
                last_emit = loop.time()
            elif status in {"failed", "timed_out", "cancelled"} and not emitted_output:
                payload = {
                    "name": "generate_image",
                    "job_id": job_id,
                    "status": status,
                    "message": job.get("error_message") or "",
                }
                yield f"event: tool_result\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                emitted_output = True
                last_emit = loop.time()
            if status in {"succeeded", "failed", "timed_out", "cancelled"}:
                yield f"event: done\ndata: {json.dumps(job, ensure_ascii=False)}\n\n"
                return
            if loop.time() - last_emit >= 10:
                yield ": ping\n\n"
                last_emit = loop.time()
            await asyncio.sleep(0.5)
        yield f"event: error\ndata: {json.dumps({'message': '生图实时等待超时'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/image-jobs/{job_id}/previews/{request_index}")
def image_job_preview(job_id: str, request_index: int, user: dict = Depends(current_user)):
    if request_index < 0 or request_index >= image_studio.IMAGE_COUNT_MAX:
        raise HTTPException(status_code=404, detail="生图预览不存在")
    preview = image_studio.get_job_preview_content(job_id, request_index, user["id"])
    if preview is None:
        raise HTTPException(status_code=404, detail="生图预览不存在")
    mime, content = preview
    return Response(
        content=content,
        media_type=mime,
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


@app.post("/api/image-jobs/{job_id}/cancel")
def cancel_image_job(job_id: str, user: dict = Depends(current_user)):
    try:
        return {"job": image_studio.cancel_job(job_id, user["id"])}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image-jobs/{job_id}/retry", status_code=202)
def retry_image_job(job_id: str, payload: Optional[dict] = Body(default=None), user: dict = Depends(current_user)):
    try:
        mode = (payload or {}).get("mode", "all")
        return {"job": image_studio.retry_job(job_id, user["id"], mode=mode)}
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.delete("/api/image-jobs/{job_id}")
def delete_image_job(job_id: str, user: dict = Depends(current_user)):
    if not image_studio.delete_job(job_id, user["id"]):
        raise HTTPException(status_code=404, detail="生图任务不存在")
    return {"message": "生图任务已删除", "id": job_id}


@app.post("/api/image-jobs/bulk-delete")
def bulk_delete_image_jobs(payload: Optional[dict] = Body(default=None), user: dict = Depends(current_user)):
    try:
        return image_studio.bulk_delete_jobs((payload or {}).get("ids", []), user["id"])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/images/{asset_id}/thumbnail")
def image_asset_thumbnail(asset_id: str, request: Request, user: dict = Depends(current_user)):
    try:
        content = image_studio.get_asset_thumbnail(asset_id, user["id"])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    if content is None:
        raise HTTPException(status_code=404, detail="生图结果不存在")
    etag = f'"{hashlib.sha256(content).hexdigest()}"'
    headers = _private_image_cache_headers()
    headers["ETag"] = etag
    requested_etags = {value.strip() for value in request.headers.get("if-none-match", "").split(",") if value.strip()}
    if etag in requested_etags:
        return Response(status_code=304, headers=headers)
    return Response(content=content, media_type="image/webp", headers=headers)


@app.get("/api/images/{asset_id}")
def image_asset_file(asset_id: str, user: dict = Depends(current_user)):
    item = image_studio.get_asset(asset_id, user["id"])
    if not item:
        raise HTTPException(status_code=404, detail="生图结果不存在")
    try:
        return _image_asset_response(item)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/image-gallery/export")
def export_image_gallery(
    job_id: list[str] = Query(default=[]),
    cursor_created_at: Optional[str] = Query(default=None),
    cursor_id: Optional[str] = Query(default=None),
    user: dict = Depends(current_user),
):
    if (cursor_created_at is None) != (cursor_id is None):
        raise _image_error(image_studio.ImageStudioError("图库分卷游标不完整，请重新开始导出。", "IMAGE_GALLERY_CURSOR_INVALID"))
    cursor = {"createdAt": cursor_created_at, "id": cursor_id} if cursor_created_at and cursor_id else None
    try:
        return image_studio.export_image_gallery(user["id"], job_ids=job_id or None, cursor=cursor)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.post("/api/image-gallery/import")
async def import_image_gallery(request: Request, user: dict = Depends(current_user)):
    raw_body = await request.body()
    if len(raw_body) > 4 * 1024 * 1024:
        raise _image_error(image_studio.ImageStudioError("图库导入清单请求过大。", "IMAGE_GALLERY_MANIFEST_TOO_LARGE"))
    try:
        body = json.loads(raw_body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _image_error(image_studio.ImageStudioError("图库导入请求不是有效 JSON。", "IMAGE_GALLERY_MANIFEST_INVALID")) from exc
    if not isinstance(body, dict):
        raise _image_error(image_studio.ImageStudioError("图库导入请求格式无效。", "IMAGE_GALLERY_MANIFEST_INVALID"))
    manifest = body.get("manifest")
    if len(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 2 * 1024 * 1024:
        raise _image_error(image_studio.ImageStudioError("备份清单过大。", "IMAGE_GALLERY_MANIFEST_TOO_LARGE"))
    try:
        return image_studio.import_image_gallery(user["id"], manifest, body.get("files"))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/admin/image/summary")
def admin_image_summary(_admin: dict = Depends(admin_access)):
    jobs = image_studio.list_admin_jobs(page=1, page_size=1)
    return {"total": jobs["total"], "counts": jobs["counts"], "channels": image_studio.list_channels(), "availability": image_studio.availability()}


@app.get("/api/admin/image/basic-settings")
def admin_image_basic_settings(_admin: dict = Depends(admin_access)):
    return image_studio.image_studio_settings()


@app.get("/api/admin/image/ecom/settings")
def admin_image_ecom_settings(_admin: dict = Depends(admin_access)):
    return image_ecom.get_admin_settings()


@app.get("/api/admin/image/ecom/statistics")
def admin_image_ecom_statistics(_admin: dict = Depends(admin_access)):
    return image_ecom.statistics()


@app.put("/api/admin/image/ecom/settings")
def admin_update_image_ecom_settings(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_ecom.save_admin_settings(payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.ecom.settings.update",
        "image_ecom_settings",
        "1",
        f"更新电商套图配置，默认方案 {result['default_package_key']}",
        request,
    )
    return result


@app.post("/api/admin/image/ecom/templates", status_code=201)
def admin_create_image_ecom_template(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_ecom.create_admin_template(payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.ecom.template.create",
        "image_ecom_template",
        str(payload.get("id") or ""),
        f"新增电商场景模板：{payload.get('name') or payload.get('id') or ''}",
        request,
    )
    return result


@app.put("/api/admin/image/ecom/templates/{template_id}")
def admin_update_image_ecom_template(template_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_ecom.update_admin_template(template_id, payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.ecom.template.update",
        "image_ecom_template",
        template_id,
        f"修改电商场景模板：{payload.get('name') or template_id}",
        request,
    )
    return result


@app.delete("/api/admin/image/ecom/templates/{template_id}")
def admin_delete_image_ecom_template(template_id: str, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_ecom.delete_admin_template(template_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.ecom.template.delete",
        "image_ecom_template",
        template_id,
        "删除自定义电商模板或恢复内置模板默认配置",
        request,
    )
    return result


@app.put("/api/admin/image/basic-settings")
def admin_update_image_basic_settings(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.save_image_studio_settings(payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.settings.update",
        "image_settings",
        "defaults",
        (
            f"更新生图基础配置：模型 {result['default_model_id'] or '自动'}，比例 {result['default_size']}，"
            f"{result['default_count']} 张；图片自动清理"
            f"{'开启，保留 ' + str(result['image_retention_days']) + ' 天' if result['image_retention_enabled'] else '关闭'}"
        ),
        request,
    )
    return result


@app.get("/api/admin/image/points")
def admin_image_points(_admin: dict = Depends(admin_access)):
    return image_studio.image_points_overview()


@app.put("/api/admin/image/points/rule")
def admin_update_image_points_rule(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.update_image_points_rule(admin["id"], payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.points.rule.update", "image_points_rule", "1", "更新生图积分规则", request)
    return result


@app.post("/api/admin/image/points/grant", status_code=201)
def admin_grant_image_points(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.grant_image_points(
            admin["id"], payload.get("owner_id"), payload.get("amount"), payload.get("note"), payload.get("request_key"),
        )
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.points.grant", "image_point_account", str(result["owner_id"]), f"赠送生图积分 {result['delta']} 分", request)
    return result


@app.get("/api/admin/image/logical-models")
def admin_image_logical_models(_admin: dict = Depends(admin_access)):
    return {"items": image_studio.list_logical_models()}


@app.get("/api/admin/image/capability-matrix")
def admin_image_capability_matrix(_admin: dict = Depends(admin_access)):
    return image_studio.channel_capability_matrix()


@app.post("/api/admin/image/logical-models/sync")
def admin_sync_image_logical_models(request: Request, admin: dict = Depends(admin_access)):
    items = image_studio.sync_logical_models()
    audit.record(admin, "image.logical_models.sync", "image_logical_model", "all", f"同步逻辑模型目录 {len(items)} 个", request)
    return {"items": items}


@app.put("/api/admin/image/logical-models")
def admin_save_image_logical_model(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    model_id = str(payload.get("id") or "")
    try:
        result = image_studio.save_logical_model(model_id, payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.logical_model.update", "image_logical_model", model_id, f"更新逻辑模型「{result['nickname']}」", request)
    return result


@app.get("/api/admin/image/jobs")
def admin_image_jobs(
    query: str = Query("", max_length=120),
    status: str = Query("", max_length=24),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    _admin: dict = Depends(admin_access),
):
    return image_studio.list_admin_jobs(query, status, page, page_size)


@app.get("/api/admin/image/jobs/{job_id}")
def admin_image_job_detail(job_id: str, _admin: dict = Depends(admin_access)):
    job = image_studio.get_admin_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="生图任务不存在")
    return {"job": job}


@app.get("/api/admin/image/attempts")
def admin_image_attempts(
    query: str = Query("", max_length=120),
    status: str = Query("", max_length=24),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(admin_access),
):
    return image_studio.list_attempts(query, status, limit, offset)


@app.get("/api/admin/image/assets")
def admin_image_assets(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    query: str = Query("", max_length=120),
    _admin: dict = Depends(admin_access),
):
    return image_studio.list_assets(limit, offset, query)


@app.post("/api/admin/image/assets/delete")
def admin_delete_image_assets(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.delete_admin_assets(payload.get("asset_ids") or [])
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.assets.delete", "image_assets", "batch", f"批量删除生图资产 {result['deleted']} 个，失败 {len(result['errors'])} 个", request)
    return result


@app.get("/api/admin/image/assets/{asset_id}/file")
def admin_image_asset_file(asset_id: str, _admin: dict = Depends(admin_access)):
    item = image_studio.get_asset(asset_id)
    if not item:
        raise HTTPException(status_code=404, detail="生图结果不存在")
    try:
        return _image_asset_response(item)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc


@app.get("/api/admin/image/billing")
def admin_image_billing(period: str = Query("", max_length=7), _admin: dict = Depends(admin_access)):
    return image_studio.image_billing(period)


@app.get("/api/admin/image/storage/config")
def admin_image_storage_config(_admin: dict = Depends(admin_access)):
    return image_studio.image_storage_overview()


@app.post("/api/admin/image/storage/versioning")
def admin_set_image_storage_versioning(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    target = str(payload.get("target") or "")
    enabled = payload.get("enabled")
    if target not in {"primary", "backup"} or not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="存储目标或版本保留状态无效")
    try:
        governance = image_studio.image_storage.set_bucket_versioning(target, enabled)
    except image_studio.image_storage.ImageStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record(
        admin,
        "image.storage.versioning",
        "image_storage",
        target,
        f"{'启用' if enabled else '暂停'}{('主桶' if target == 'primary' else '备份桶')}版本保留",
        request,
    )
    return {"target": target, "governance": governance}


@app.post("/api/admin/image/storage/lifecycle")
def admin_set_image_storage_lifecycle(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    target = str(payload.get("target") or "")
    days = payload.get("days")
    if target not in {"primary", "backup"}:
        raise HTTPException(status_code=400, detail="存储目标无效")
    if days == 0:
        days = None
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650):
        raise HTTPException(status_code=400, detail="非当前版本保留天数必须是 1–3650 的整数")
    try:
        governance = image_studio.image_storage.set_bucket_lifecycle(target, days)
    except image_studio.image_storage.ImageStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record(
        admin,
        "image.storage.lifecycle",
        "image_storage",
        target,
        f"设置{('主桶' if target == 'primary' else '备份桶')}非当前版本保留：{'关闭' if days is None else f'{days} 天'}",
        request,
    )
    return {"target": target, "governance": governance}


@app.get("/api/admin/image/storage/scan")
def admin_scan_image_backup(limit: int = Query(5000, ge=1, le=5000), _admin: dict = Depends(admin_access)):
    try:
        return image_studio.scan_image_backup(limit)
    except image_studio.image_storage.ImageStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/admin/image/assets/{asset_id}/backup")
def admin_backup_image_asset(asset_id: str, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.backup_image_asset(asset_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.storage.backup", "image_asset", asset_id, f"备份生图对象 {result['bytes']} 字节", request)
    return result


@app.post("/api/admin/image/assets/{asset_id}/restore")
def admin_restore_image_asset(asset_id: str, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.restore_image_asset(asset_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.storage.restore", "image_asset", asset_id, f"从备份恢复生图对象 {result['bytes']} 字节", request)
    return result


@app.post("/api/admin/image/storage/restore-drill")
def admin_image_restore_drill(request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.image_storage.restore_drill()
    except image_studio.ImageStorageError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record(admin, "image.storage.restore_drill", "image_storage", "restore", "完成独立恢复桶 SHA-256 隔离演练", request)
    return result


@app.post("/api/admin/image/billing", status_code=201)
def admin_add_image_billing(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.add_image_billing_entry(admin["id"], payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.billing.add", "image_billing_entry", result["id"], f"录入 {result['period']} 生图供应商账单", request)
    return result


@app.delete("/api/admin/image/billing/{entry_id}")
def admin_delete_image_billing(entry_id: str, request: Request, admin: dict = Depends(admin_access)):
    if not image_studio.delete_image_billing_entry(entry_id):
        raise HTTPException(status_code=404, detail="供应商账单记录不存在")
    audit.record(admin, "image.billing.delete", "image_billing_entry", entry_id, "删除生图供应商账单记录", request)
    return {"deleted": True, "id": entry_id}


@app.post("/api/admin/image/channels", status_code=201)
def admin_create_image_channel(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.save_channel(payload)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.channel.create", "image_channel", result["id"], f"新增生图渠道「{result['name']}」", request)
    return result


@app.put("/api/admin/image/channels/{channel_id}")
def admin_update_image_channel(channel_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.save_channel(payload, channel_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.channel.update", "image_channel", channel_id, f"更新生图渠道「{result['name']}」", request)
    return result


@app.post("/api/admin/image/channels/{channel_id}/probe")
def admin_probe_image_channel(channel_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.probe_channel_models(channel_id, bool(payload.get("sync_models")))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(
        admin,
        "image.channel.probe",
        "image_channel",
        channel_id,
        f"{'探测并同步' if payload.get('sync_models') else '探测'}生图渠道模型目录：{result['message']}",
        request,
    )
    return result


@app.patch("/api/admin/image/channels/{channel_id}/enabled")
def admin_toggle_image_channel(channel_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.set_channel_enabled(channel_id, bool(payload.get("enabled")))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.channel.toggle", "image_channel", channel_id, f"{'启用' if result['enabled'] else '停用'}生图渠道", request)
    return result


@app.delete("/api/admin/image/channels/{channel_id}")
def admin_delete_image_channel(channel_id: str, request: Request, admin: dict = Depends(admin_access)):
    if not image_studio.delete_channel(channel_id):
        raise HTTPException(status_code=404, detail="生图渠道不存在")
    audit.record(admin, "image.channel.delete", "image_channel", channel_id, "删除生图渠道", request)
    return {"message": "生图渠道已删除"}


@app.post("/api/admin/image/models/discover")
def admin_discover_image_models(payload: dict, request: Request, admin: dict = Depends(admin_access)):
    base_url = str(payload.get("base_url") or "")
    api_key = str(payload.get("api_key") or "")
    channel_id = str(payload.get("channel_id") or "")
    protocol = str(payload.get("protocol") or "openai")
    auth_mode = str(payload.get("auth_mode") or "bearer")
    auth_header = str(payload.get("auth_header") or "")
    auth_prefix = str(payload.get("auth_prefix") or "")
    if channel_id and not api_key:
        with image_studio.SessionLocal() as session:
            channel = session.get(image_studio.ImageChannel, channel_id)
            if channel is None:
                raise HTTPException(status_code=404, detail="生图渠道不存在")
            base_url = base_url or channel.base_url or ""
            protocol = str(payload.get("protocol") or channel.protocol or "openai")
            auth_mode = str(payload.get("auth_mode") or channel.auth_mode or "bearer")
            auth_header = str(payload.get("auth_header") or channel.auth_header or "")
            auth_prefix = str(payload.get("auth_prefix") or channel.auth_prefix or "")
            if channel.api_key_ciphertext:
                try:
                    api_key = credential_cipher.decrypt(channel.api_key_ciphertext)
                except credential_cipher.CredentialError as exc:
                    raise HTTPException(status_code=409, detail="渠道密钥无法解密，请重新保存密钥") from exc
    try:
        result = image_studio.discover_channel_models(base_url, api_key, protocol, auth_mode, auth_header, auth_prefix)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.channel.models_discover", "image_channel", channel_id or "unsaved", f"探测生图渠道模型目录（发现 {result['count']} 个模型）", request)
    return {"ok": bool(result["models"]), **result}


@app.post("/api/admin/image/jobs/{job_id}/cancel")
def admin_cancel_image_job(job_id: str, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.cancel_job(job_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.cancel", "image_job", job_id, "后台取消生图任务", request)
    return {"job": result}


@app.post("/api/admin/image/jobs/{job_id}/review/confirm-failed")
def admin_confirm_image_job_failed(job_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        reason = str(payload.get("reason") or "")
        result = image_studio.confirm_review_failed(job_id, reason)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.review.confirm_failed", "image_job", job_id, f"人工确认生图任务失败：{reason[:240]}", request)
    return {"job": result}


@app.post("/api/admin/image/jobs/{job_id}/review/provide-result")
def admin_provide_image_job_result(job_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        urls = payload.get("urls") or []
        if isinstance(urls, str):
            urls = [item.strip() for item in urls.splitlines() if item.strip()]
        result = image_studio.provide_review_results(job_id, urls, str(payload.get("note") or ""))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.review.provide_result", "image_job", job_id, f"人工补录生图结果 {len(result['assets'])} 张", request)
    return {"job": result}


@app.post("/api/admin/image/jobs/{job_id}/review/resume-query")
def admin_resume_image_job_query(job_id: str, payload: dict, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.resume_review_query(job_id, str(payload.get("provider_task_id") or ""))
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.review.resume_query", "image_job", job_id, f"继续查询生图上游状态：{result.get('status', 'unknown')}", request)
    return result


@app.post("/api/admin/image/jobs/{job_id}/retry", status_code=202)
def admin_retry_image_job(job_id: str, request: Request, admin: dict = Depends(admin_access)):
    try:
        result = image_studio.retry_job(job_id)
    except image_studio.ImageStudioError as exc:
        raise _image_error(exc) from exc
    audit.record(admin, "image.retry", "image_job", job_id, "后台重试生图任务", request)
    return {"job": result}


@app.get("/api/admin/audit-logs")
def admin_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=10, le=200),
    action: str = Query("", max_length=64),
    actor_id: Optional[int] = Query(None),
    keyword: str = Query("", max_length=80),
    start: Optional[str] = Query(None, max_length=32),
    end: Optional[str] = Query(None, max_length=32),
    _admin: dict = Depends(admin_access),
    company: Optional[int] = Depends(company_scope),
):
    def _parse(v):
        if not v:
            return None
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None

    return audit.query(
        page=page,
        page_size=page_size,
        action=action.strip(),
        actor_id=actor_id,
        keyword=keyword.strip(),
        start=_parse(start),
        end=_parse(end),
        company_id=company,
    ) | {"actions": audit.actions()}


@app.delete("/api/admin/audit-logs")
def admin_audit_logs_delete(payload: dict, _admin: dict = Depends(admin_access)):
    """批量删除审计日志。"""
    return {"deleted": delete_audit_logs(payload.get("ids") or [])}


@app.get("/api/admin/monitoring")
def admin_monitoring(_admin: dict = Depends(admin_access)):
    return monitoring_snapshot()

@app.get("/api/version")
def read_version(_user: dict = Depends(current_user)):
    """当前版本号与更新日志。

    任何已登录用户可读：后台顶栏的版本胶囊对「只有部分后台权限」的用户也要显示，
    而版本号本身不含敏感信息。升级/回滚接口仍然只走 `admin_access` 的 system 模块。
    """
    return version_info()


@app.post("/api/admin/maintenance/cleanup")
def admin_run_cleanup(request: Request, _admin: dict = Depends(admin_access)):
    result = run_cleanup_once()
    audit.record(_admin, "maintenance.cleanup", "system", "cleanup", f"手动执行清理：{result}", request)
    return result


@app.post("/api/admin/maintenance/purge")
def admin_run_purge(request: Request, _admin: dict = Depends(admin_access)):
    result = purge_all()
    audit.record(_admin, "maintenance.purge", "system", "purge", f"清空全部历史数据：{result}", request)
    return result


def _start_update_action(action: str, admin: dict, request: Request) -> dict:
    label = "一键更新" if action == "update" else "回滚到上一版本"
    try:
        result = updater.start(action)
    except updater.UpdaterError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    audit.record(admin, f"update.{action}", "system", "updater", f"{label}：已提交执行", request)
    return result


@app.get("/api/admin/update/status")
def admin_update_status(_admin: dict = Depends(admin_access)):
    """运维边车状态：当前版本、落后提交、镜像、回滚点。未启用时回 enabled=False。"""
    try:
        return updater.status()
    except updater.UpdaterError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/api/admin/update/job")
def admin_update_job(since: int = Query(0, ge=0), _admin: dict = Depends(admin_access)):
    """按 since 增量拉取当前任务的步骤与日志。"""
    try:
        return updater.job(since)
    except updater.UpdaterError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.post("/api/admin/update", status_code=202)
def admin_update_run(request: Request, admin: dict = Depends(admin_access)):
    """一键更新：备份 → 拉代码 → 拉镜像 → 重启 → 健康检查，全部由边车串行执行。"""
    return _start_update_action("update", admin, request)


@app.post("/api/admin/update/rollback", status_code=202)
def admin_update_rollback(request: Request, admin: dict = Depends(admin_access)):
    """回滚到「上一次在本页执行更新之前」的代码 + 镜像，回滚点是一次性的。"""
    return _start_update_action("rollback", admin, request)
