"""Audit logging for security-relevant and administrative operations."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import Request

from app.database import distinct_audit_actions, insert_audit_log, list_audit_logs

logger = logging.getLogger("temubox.audit")

IP_MAX_LEN = 64


def client_ip(request: Optional[Request]) -> str:
    """取真实客户端 IP。

    后端只在内网被 frontend 的 nginx 反代（容器端口没映射到宿主机），所以可以
    信任 nginx 写入的转发头。只读 `request.client.host` 的话，审计与店铺登录日志
    记到的永远是 Docker 内网地址（172.x.x.x），出问题（风控、越权）时无法追溯来源。
    """
    if request is None:
        return ""
    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first[:IP_MAX_LEN]
    real = (request.headers.get("x-real-ip") or "").strip()
    if real:
        return real[:IP_MAX_LEN]
    return (request.client.host if request.client else "")[:IP_MAX_LEN]


def record(
    actor: Optional[dict],
    action: str,
    target_type: str = "",
    target_id: object = "",
    detail: str = "",
    request: Optional[Request] = None,
    company_id: Optional[int] = None,
) -> None:
    """记录一条审计日志。审计写入失败不应影响主流程。

    `company_id` 不传时取操作者所属公司；失败登录这类没有 actor 的事件，
    由调用方显式传入「被尝试账号所在公司」。
    """
    try:
        ip = client_ip(request)
        insert_audit_log(
            actor_id=actor.get("id") if actor else None,
            actor_username=(actor.get("username") if actor else "") or "",
            action=action,
            target_type=target_type,
            target_id=str(target_id or ""),
            detail=detail,
            ip=ip,
            # 记录「哪家公司的人做的」：审计列表按公司过滤
            company_id=(
                company_id
                if company_id is not None
                else (actor.get("company_id") if actor else None)
            ),
        )
    except Exception:
        logger.exception("Failed to write audit log: %s", action)


def query(
    page: int = 1,
    page_size: int = 30,
    action: str = "",
    actor_id: Optional[int] = None,
    keyword: str = "",
    start=None,
    end=None,
    company_id: Optional[int] = None,
) -> dict:
    return list_audit_logs(
        page=page,
        page_size=page_size,
        action=action,
        actor_id=actor_id,
        keyword=keyword,
        start=start,
        end=end,
        company_id=company_id,
    )


def actions() -> list[str]:
    return distinct_audit_actions()
