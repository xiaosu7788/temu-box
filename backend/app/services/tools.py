"""工具目录与参数解析。

设计取舍：
- **工具本身是静态目录**（名称/说明/分类/图标都写在代码里），新增工具只改这一个文件；
- **参数落库**（`tool_configs`，按公司隔离），改参数走后台页面，不用发版；
- 没有保存过参数时回退到 `DEFAULTS`，所以新公司/新装环境开箱即用。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Optional

from app.database import get_tool_config, reset_tool_config, save_tool_config
from app.services import pricing
from app.tool_catalog import CATEGORIES, TOOLS, tool_module_key, tool_path

# 有参数的工具在这里登记默认值
DEFAULTS = {
    "eu-pricing": pricing.DEFAULT_CONFIG,
}


def list_tools(company_id: Optional[int] = None) -> list[dict]:
    """工具列表。带上该公司是否保存过参数、当前版本，以及各自需要的权限 key。"""
    items = []
    for tool in TOOLS:
        saved = get_tool_config(tool["code"], company_id) if tool.get("has_config") else None
        items.append(
            {
                **tool,
                "path": tool_path(tool["code"]),
                # 前端据此过滤卡片：没有对应工具权限就不显示
                "module": tool_module_key(tool["code"]),
                "config_version": saved["version"] if saved else 0,
                "config_customized": bool(saved),
                "updated_at": saved["updated_at"] if saved else None,
            }
        )
    return items


def get_tool(tool_code: str) -> Optional[dict]:
    for tool in TOOLS:
        if tool["code"] == tool_code:
            return tool
    return None


def resolve_config(tool_code: str, company_id: Optional[int] = None) -> tuple[dict, dict]:
    """返回 (生效参数, 元信息)。没保存过就用默认值。"""
    tool = get_tool(tool_code)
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
    tool = get_tool(tool_code)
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
    if get_tool(tool_code) is None:
        raise ValueError("工具不存在")
    return reset_tool_config(tool_code, company_id)