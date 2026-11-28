"""模块权限：一级模块 + 店铺管理下的二级模块。

## 三种状态必须区分清楚

- **未配置**：`users.modules` 是空数组（历史数据、刚注册的账号）。生效值按默认
  策略给（除店铺外全开），否则新加中间件时所有人都会被 403 挡住。
- **显式无权限**：存哨兵 `["none"]`。管理员在「用户管理」把模块全部关掉时写这个值，
  生效值为空数组 —— 和品类的「空 = 无权限」保持一致，不能悄悄给回默认。
- **已授权**：正常 key 列表。

写入永远走 `modules_for_storage` / `store_modules_for_storage`：传空列表 = 显式无权限，
由服务端转成哨兵，所以 API 调用方不需要知道哨兵的存在。

品类权限用 `ALL_CATEGORIES = "*"` 表示「全部品类（含以后新增）」；空数组仍然是
「没有任何品类权限」（见 DECISIONS D1）。
"""

from __future__ import annotations

from typing import Optional

from app.database import _dump_json_list, _load_json_list

# 哨兵：显式「一个都不给」。它不是合法 key，normalize 时特殊处理。
NONE_MARKER = "none"

# 品类权限通配符：全部品类，包含之后新建的品类。
ALL_CATEGORIES = "*"

# 一级模块。key 与前端菜单/路由保持一致；group/desc 供权限面板分组与说明。
MODULES = [
    {
        "key": "orders",
        "label": "订单计算",
        "path": "/orders",
        "group": "业务",
        "desc": "上传订单表算成本、导出结果",
    },
    {
        "key": "inventory",
        "label": "库存管理",
        "path": "/inventory",
        "group": "业务",
        "desc": "库存统计表、SKU 查询、头程名单",
    },
    {
        "key": "activities",
        "label": "批量报名活动",
        "path": "/activities",
        "group": "业务",
        "desc": "按 SKC 规则处理活动报名表",
    },
    {
        "key": "tasks",
        "label": "任务记录",
        "path": "/tasks",
        "group": "业务",
        "desc": "查看自己提交的批量任务与结果",
    },
    {
        "key": "store",
        "label": "店铺管理",
        "path": "/store",
        "group": "店铺",
        "desc": "登录 Temu 店铺后的查询与操作入口",
    },
]

# 店铺管理下的二级模块。
STORE_MODULES = [
    {
        "key": "goods",
        "label": "商品查询",
        "path": "/store/goods",
        "desc": "查商品、看状态与销量",
    },
    {
        "key": "create",
        "label": "创建商品",
        "path": "/store/create",
        "desc": "按类目模板新建 / 批量创建商品",
    },
    {
        "key": "kefu",
        "label": "客服自助",
        "path": "/store/kefu",
        "desc": "下架、发布到站点、价格刷新",
    },
    {
        "key": "actions",
        "label": "操作记录",
        "path": "/store/actions",
        "desc": "看自己提交过的客服操作",
    },
]

MODULE_KEYS = [m["key"] for m in MODULES]
STORE_MODULE_KEYS = [m["key"] for m in STORE_MODULES]

# 未配置权限时的默认生效值（历史行为，别改）。
DEFAULT_USER_MODULES = [k for k in MODULE_KEYS if k != "store"]

# 权限模板：前端「一键套用」，后端也用它做默认值与校验。
TEMPLATES = [
    {
        "key": "full",
        "label": "全功能",
        "desc": "业务 4 个模块 + 店铺管理全部",
        "modules": list(MODULE_KEYS),
        "store_modules": list(STORE_MODULE_KEYS),
    },
    {
        "key": "biz",
        "label": "订单与库存",
        "desc": "只做订单成本和库存查询",
        "modules": ["orders", "inventory"],
        "store_modules": [],
    },
    {
        "key": "activity",
        "label": "活动运营",
        "desc": "订单、库存、批量报名、任务记录",
        "modules": ["orders", "inventory", "activities", "tasks"],
        "store_modules": [],
    },
    {
        "key": "store",
        "label": "店铺运营",
        "desc": "只给店铺：商品查询、客服自助、操作记录",
        "modules": ["store"],
        "store_modules": ["goods", "kefu", "actions"],
    },
]


def _as_list(value) -> list[str]:
    raw = value if isinstance(value, list) else _load_json_list(value)
    return [str(x) for x in raw]


def has_none_marker(value) -> bool:
    """是否被显式设成「一个都不给」。"""
    return NONE_MARKER in _as_list(value)


def normalize_modules(value, *, is_admin: bool = False) -> list[str]:
    """过滤非法 key 并去重（保留哨兵之外的合法 key）；管理员恒为全量。"""
    if is_admin:
        return list(MODULE_KEYS)
    items = [str(x) for x in (value or []) if str(x) in MODULE_KEYS]
    # 保持定义顺序，避免前端勾选顺序影响展示
    return [k for k in MODULE_KEYS if k in items]


def normalize_store_modules(value) -> list[str]:
    items = [str(x) for x in (value or []) if str(x) in STORE_MODULE_KEYS]
    return [k for k in STORE_MODULE_KEYS if k in items]


def modules_for_storage(value) -> list[str]:
    """写入语义：空列表 = 显式无权限 → 存哨兵，不能退化成「未配置」。"""
    return normalize_modules(value) or [NONE_MARKER]


def store_modules_for_storage(value) -> list[str]:
    subs = normalize_store_modules(value)
    if not subs:
        return [NONE_MARKER]
    return subs


def dump_modules(modules) -> str:
    return _dump_json_list(normalize_modules(modules))


def dump_store_modules(modules) -> str:
    return _dump_json_list(normalize_store_modules(modules))


def modules_of(user: dict) -> list[str]:
    """从 user dict 读一级模块的**生效值**；管理员恒全量。

    优先级：哨兵（显式全关）> 已配置列表 > 未配置走默认；
    `store_access` 是老数据的兼容别名，为真时补上 store。
    """
    if (user.get("role") or "") == "admin":
        return list(MODULE_KEYS)
    raw = user.get("modules")
    if has_none_marker(raw):
        return []
    mods = normalize_modules(_as_list(raw))
    if not mods:
        # 没配置过权限的老用户/新用户：按历史行为给默认值（除店铺外全开），
        # 否则加了中间件后所有人都会被 403 挡住
        mods = list(DEFAULT_USER_MODULES)
    if user.get("store_access") and "store" not in mods:
        mods = [k for k in MODULE_KEYS if k in (set(mods) | {"store"})]
    return mods


def store_modules_of(user: dict) -> list[str]:
    """店铺二级模块的生效值。

    - 哨兵 → 空（店铺入口还在，但里面一页都没有）；
    - 未配置且有一级 store 权限 → 全开（兼容老用户）。
    """
    if (user.get("role") or "") == "admin":
        return list(STORE_MODULE_KEYS)
    raw = user.get("store_modules")
    if has_none_marker(raw):
        return []
    mods = normalize_store_modules(_as_list(raw))
    if not mods and "store" in modules_of(user):
        return list(STORE_MODULE_KEYS)
    return mods


def has_module(user: dict, key: str) -> bool:
    return key in modules_of(user)


def has_store_module(user: dict, key: str) -> bool:
    return key in store_modules_of(user)


def label_of(key: str) -> str:
    """模块 key → 中文名（错误提示里给用户看）。"""
    for m in MODULES:
        if m["key"] == key:
            return m["label"]
    for m in STORE_MODULES:
        if m["key"] == key:
            return m["label"]
    return key


def catalog() -> dict:
    return {
        "modules": MODULES,
        "store_modules": STORE_MODULES,
        "templates": TEMPLATES,
        "all_categories": ALL_CATEGORIES,
        "defaults": {
            "modules": list(DEFAULT_USER_MODULES),
            "store_modules": list(STORE_MODULE_KEYS),
        },
    }


def apply_to_form(user: dict) -> dict:
    """给前端 /api/me 用的权限快照（生效值）。"""
    return {
        "modules": modules_of(user),
        "store_modules": store_modules_of(user),
        "is_admin": (user.get("role") or "") == "admin",
    }


def snapshot_for_admin(user: dict) -> dict:
    """给后台「用户管理」列表用的权限快照。

    和 `apply_to_form` 的区别：这里要区分「未配置（走默认）」和「显式全关」，
    并把品类通配符翻译成 `categories_all`，前端不需要知道哨兵与 `*` 的存在。
    """
    raw_modules = user.get("modules")
    raw_store = user.get("store_modules")
    raw_categories = _as_list(user.get("categories"))
    store_enabled = "store" in modules_of(user)
    return {
        "modules": [] if has_none_marker(raw_modules) else normalize_modules(_as_list(raw_modules)),
        "store_modules": [] if has_none_marker(raw_store) else normalize_store_modules(_as_list(raw_store)),
        "modules_configured": bool(_as_list(raw_modules)),
        "store_modules_configured": bool(_as_list(raw_store)),
        "categories": [c for c in raw_categories if c != ALL_CATEGORIES],
        "categories_all": ALL_CATEGORIES in raw_categories,
        "effective_modules": modules_of(user),
        "effective_store_modules": store_modules_of(user) if store_enabled else [],
        "store_enabled": store_enabled,
    }


def normalize_categories(value, known: Optional[set[str]] = None) -> list[str]:
    """品类权限归一化：允许 `*`，其余必须是已知品类 code。"""
    out: list[str] = []
    for code in value or []:
        code = str(code).strip()
        if not code:
            continue
        if code != ALL_CATEGORIES and known is not None and code not in known:
            continue
        if code not in out:
            out.append(code)
    # 有通配符时不必再列具体品类
    if ALL_CATEGORIES in out:
        return [ALL_CATEGORIES]
    return out
