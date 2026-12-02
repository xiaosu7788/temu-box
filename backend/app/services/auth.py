from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request

from app.config import AUTH_SECRET, SESSION_COOKIE_NAME, SESSION_MAX_AGE
from app.database import get_company, get_user, get_user_by_username
from app.services import permissions

PASSWORD_ITERATIONS = 600_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,80}$")


def validate_username(username: str) -> str:
    username = username.strip()
    if not USERNAME_RE.fullmatch(username):
        raise ValueError("用户名需为 3-80 位字母、数字、下划线、点或短横线")
    return username


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), decode(salt_text), int(iterations))
        return hmac.compare_digest(digest, decode(digest_text))
    except (TypeError, ValueError, UnicodeError):
        return False


def _sign(value: str) -> str:
    return hmac.new(AUTH_SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()


def make_session(user_id: int) -> str:
    payload = f"{user_id}.{int(time.time()) + SESSION_MAX_AGE}"
    return f"{payload}.{_sign(payload)}"


def session_user_id(token: Optional[str]) -> Optional[int]:
    if not token:
        return None
    try:
        user_text, expires_text, signature = token.split(".", 2)
        payload = f"{user_text}.{expires_text}"
        if not hmac.compare_digest(signature, _sign(payload)) or int(expires_text) < int(time.time()):
            return None
        return int(user_text)
    except (TypeError, ValueError):
        return None


def public_user(user: dict) -> dict:
    data = {
        key: user[key]
        for key in ("id", "username", "display_name", "role", "status", "store_access", "created_at", "approved_at", "company_id", "company_name")
        if key in user
    }
    # 管理员始终拥有店铺管理入口（与 services.auth.store_user 的放行规则保持一致）
    if data.get("role") == "admin":
        data["store_access"] = True
    return data


def current_user(request: Request) -> dict:
    user_id = session_user_id(request.cookies.get(SESSION_COOKIE_NAME))
    user = get_user(user_id) if user_id else None
    if not user or user["status"] != "approved":
        raise HTTPException(status_code=401, detail="请先登录")
    return user


# 管理员切换公司视角用的请求头；普通用户带这个头会被忽略（以自己绑定的公司为准）
COMPANY_HEADER = "X-Company-Id"


def company_scope(request: Request, user: dict = Depends(current_user)) -> Optional[int]:
    """本次请求的数据域公司 id。

    - 普通用户：强制等于自己绑定的公司，忽略任何客户端参数（防越权）
    - 管理员：可用 `X-Company-Id` 切到别的公司；不传则用自己绑定的公司
    - 普通用户未绑定公司：403，让「没有数据域」这件事显式暴露，而不是返回空列表

    返回 None 仅出现在「管理员且自己也没绑定公司」的极端情况，表示不限制。
    """
    own = user.get("company_id")
    if user.get("role") != "admin":
        if not own:
            raise HTTPException(status_code=403, detail="账号未分配公司，请联系管理员")
        return int(own)
    raw = (request.headers.get(COMPANY_HEADER) or "").strip()
    if raw:
        try:
            target = int(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="公司参数无效") from exc
        company = get_company(target)
        if not company:
            raise HTTPException(status_code=404, detail="公司不存在")
        if company["status"] != "active":
            raise HTTPException(status_code=403, detail="该公司已停用")
        return target
    return int(own) if own else None


def admin_user(request: Request) -> dict:
    """纯管理员判定（不看后台模块）。

    用在前端路由守卫那类「必须真管理员」的场景；后台接口一律用 `admin_access`，
    这样只被授予部分后台模块的用户也能进自己那一页。
    """
    user = current_user(request)
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以执行此操作")
    return user


def admin_access(request: Request) -> dict:
    """后台准入：管理员全通；普通用户按 `admin_modules` 逐页放行。

    按**请求路径**判定需要哪个后台模块（映射表在 `permissions.ADMIN_PATH_MODULES`），
    这样 60+ 个 `/api/admin/*` 路由不需要逐个改依赖，新增路由只要登记映射即可。
    未登记的后台路径一律拒绝——宁可 403 也不要默认放行。
    """
    user = current_user(request)
    if user["role"] == "admin":
        return user
    module = permissions.resolve_admin_module(request.url.path)
    if not module:
        raise HTTPException(status_code=403, detail="只有管理员可以执行此操作")
    if not permissions.has_admin_module(user, module):
        raise HTTPException(
            status_code=403,
            detail=f"没有「{permissions.label_of(module)}」的后台管理权限，请联系管理员开通",
        )
    return user


def store_user(request: Request) -> dict:
    """店铺管理模块准入：管理员始终放行，普通用户需管理员开通 store_access。"""
    user = current_user(request)
    if user["role"] == "admin" or user.get("store_access"):
        return user
    raise HTTPException(status_code=403, detail="未开通店铺管理模块，请联系管理员")


def login_user(username: str, password: str) -> dict:
    user = get_user_by_username(username.strip())
    if not user or not verify_password(password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="账号正在等待管理员审核")
    if user["status"] != "approved":
        raise HTTPException(status_code=403, detail="账号已禁用" if user["status"] == "rejected" else "账号暂不可用")
    return user
