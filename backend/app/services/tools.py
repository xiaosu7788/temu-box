"""工具目录与参数解析。

设计取舍：
- **工具目录是静态代码**（默认名称/说明/分类/图标），新增工具只改目录文件；
- **显示标题可按公司覆盖**，管理员修改后该公司所有用户端同步使用；
- **参数落库**（`tool_configs`，按公司隔离），改参数走后台页面，不用发版；
- 没有保存过参数时回退到 `DEFAULTS`，所以新公司/新装环境开箱即用。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Optional

from app.database import get_tool_config, get_tool_title, reset_tool_config, reset_tool_title, save_tool_config, save_tool_title
from app.services import pricing
from app.tool_catalog import CATEGORIES, TOOLS, tool_module_key, tool_path

# 有参数的工具在这里登记默认值
DEFAULTS = {
    "eu-pricing": pricing.DEFAULT_CONFIG,
}
TOOL_TITLE_MAX_LENGTH = 40


def _static_tool(tool_code: str) -> Optional[dict]:
    for tool in TOOLS:
        if tool["code"] == tool_code:
            return tool
    return None


def _normalize_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("工具标题格式无效")
    title = " ".join(value.split())
    if not title:
        raise ValueError("工具标题不能为空")
    if len(title) > TOOL_TITLE_MAX_LENGTH:
        raise ValueError(f"工具标题不能超过 {TOOL_TITLE_MAX_LENGTH} 个字符")
    return title


def _tool_card(tool: dict, company_id: Optional[int] = None) -> dict:
    custom_title = get_tool_title(tool["code"], company_id)
    saved = get_tool_config(tool["code"], company_id) if tool.get("has_config") else None
    return {
        **tool,
        "name": custom_title or tool["name"],
        "default_name": tool["name"],
        "title_customized": bool(custom_title),
        "path": tool_path(tool["code"]),
        # 前端据此过滤卡片：没有对应工具权限就不显示
        "module": tool_module_key(tool["code"]),
        "config_version": saved["version"] if saved else 0,
        "config_customized": bool(saved),
        "updated_at": saved["updated_at"] if saved else None,
    }


def list_tools(company_id: Optional[int] = None) -> list[dict]:
    """工具列表。带上公司自定义标题、是否保存过参数及各自需要的权限 key。"""
    return [_tool_card(tool, company_id) for tool in TOOLS]


def get_tool(tool_code: str, company_id: Optional[int] = None) -> Optional[dict]:
    tool = _static_tool(tool_code)
    if tool is None:
        return None
    custom_title = get_tool_title(tool_code, company_id)
    return {
        **tool,
        "name": custom_title or tool["name"],
        "default_name": tool["name"],
        "title_customized": bool(custom_title),
    }


def update_title(tool_code: str, title: object, company_id: Optional[int] = None) -> dict:
    tool = _static_tool(tool_code)
    if tool is None:
        raise ValueError("工具不存在")
    normalized = _normalize_title(title)
    if normalized == tool["name"]:
        reset_tool_title(tool_code, company_id)
    else:
        save_tool_title(tool_code, normalized, company_id)
    updated = get_tool(tool_code, company_id)
    if updated is None:
        raise ValueError("工具不存在")
    return updated


def reset_title(tool_code: str, company_id: Optional[int] = None) -> dict:
    tool = _static_tool(tool_code)
    if tool is None:
        raise ValueError("工具不存在")
    reset_tool_title(tool_code, company_id)
    updated = get_tool(tool_code, company_id)
    if updated is None:
        raise ValueError("工具不存在")
    return updated


def resolve_config(tool_code: str, company_id: Optional[int] = None) -> tuple[dict, dict]:
    """返回 (生效参数, 元信息)。没保存过就用默认值。"""
    tool = _static_tool(tool_code)
    if tool is None:
        raise ValueError("工具不存在")
    if not tool.get("has_config"):
        return {}, {"version": 0, "customized": False, "updated_at": None, "updated_by": None}

    saved = get_tool_config(tool_code, company_id)
    if saved:
        return saved["config"], {
            "version": saved["version"],
            "customized": True,
            "updated_at": saved["updated_at"],
            "updated_by": saved["updated_by"],
        }
    return deepcopy(DEFAULTS[tool_code]), {
        "version": 0,
        "customized": False,
        "updated_at": None,
        "updated_by": None,
    }


def update_config(tool_code: str, payload: dict, company_id: Optional[int] = None, updated_by: Optional[int] = None) -> dict:
    """校验后保存。以当前生效值为底做增量覆盖，避免前端漏传字段把参数清零。"""
    tool = _static_tool(tool_code)
    if tool is None:
        raise ValueError("工具不存在")
    if not tool.get("has_config"):
        raise ValueError("该工具没有可调整的参数")

    current, _ = resolve_config(tool_code, company_id)
    # 只对认识的工具做结构校验，避免以后加新工具时这里漏改
    if tool_code == "eu-pricing":
        config = pricing.normalize_config(payload, base=current)
    else:
        config = {**current, **(payload or {})}
    return save_tool_config(tool_code, config, company_id=company_id, updated_by=updated_by)


def revert_config(tool_code: str, company_id: Optional[int] = None) -> bool:
    """恢复默认参数（删掉保存的记录）。"""
    if _static_tool(tool_code) is None:
        raise ValueError("工具不存在")
    return reset_tool_config(tool_code, company_id)
