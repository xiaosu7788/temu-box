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
from app.tool_catalog import TOOLS, tool_module_key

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
    # 库存管理下的两个数据页。path 留空：它们不是独立页面，而是 /inventory 里的标签页，
    # 进入页面仍需要 `inventory`，这里控制的是「看不看得到这份数据」。
    {
        "key": "inventory_half",
        "label": "头程减半名单",
        "path": "",
        "group": "业务",
        "parent": "inventory",
        "desc": "库存管理里的「头程减半名单」：查看、导入、增删（需同时授予「库存管理」）",
    },
    {
        "key": "inventory_weight",
        "label": "克重计算头程",
        "path": "",
        "group": "业务",
        "parent": "inventory",
        "desc": "库存管理里的「克重计算头程」：查看、导入、增删（需同时授予「库存管理」）",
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
        "key": "tools",
        "label": "工具箱",
        "path": "/tools",
        "group": "业务",
        "desc": "泛欧定价计算器等小工具",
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

# 二级模块统一标注父模块：权限面板据此把它们收进「店铺管理」行的细分弹窗，
# 不在一级列表里单独占一行。
for _sub in STORE_MODULES:
    _sub["parent"] = "store"

# 每个工具一个细分权限，挂在「工具箱」下面：只给用户开他能用的工具。
# 目录来自 tool_catalog，新增工具自动获得权限项，不用改这里。
for _tool in TOOLS:
    MODULES.append(
        {
            "key": tool_module_key(_tool["code"]),
            "label": _tool["name"],
            "path": "",
            "group": "业务",
            "parent": "tools",
            "desc": f"工具箱里的「{_tool['name']}」",
        }
    )

MODULE_KEYS = [m["key"] for m in MODULES]
STORE_MODULE_KEYS = [m["key"] for m in STORE_MODULES]

# ==================== 后台管理权限 ====================
# 与「业务模块权限」是**两条独立的线**：`modules` 管用户端能做什么，
# `admin_modules` 管这个普通用户能不能进 `/admin/*` 后台、能进哪几页。
#
# 语义与 modules 不同（故意如此）：
# - 空数组 / 未配置 = **没有任何后台权限**（后台默认只属于 role=admin，不能靠默认值兜底，
#   否则一旦加校验，所有用户都会突然拿到后台入口）。
# - `["*"]` = 全部「可下放」的后台模块（新增模块自动包含，但不含 `ADMIN_ONLY`）。
# - `role == "admin"` 恒为全量。
ADMIN_MODULES = [
    {
        "key": "monitoring",
        "label": "系统监控",
        "path": "/admin/monitoring",
        "group": "概览",
        "desc": "数据库、磁盘、内存、任务队列",
    },
    {
        "key": "tasks",
        "label": "任务记录",
        "path": "/admin/tasks",
        "group": "概览",
        "desc": "查看所有用户的任务、删除记录、下载结果",
    },
    {
        "key": "inventory",
        "label": "库存管理",
        "path": "/admin/inventory",
        "group": "业务配置",
        "desc": "库存统计表上传、SKU 价格",
    },
    {
        "key": "half_headcost",
        "label": "头程减半名单",
        "path": "",
        "group": "业务配置",
        "parent": "inventory",
        "desc": "后台「库存管理」里的头程减半名单标签页：查看、导入、增删",
    },
    {
        "key": "weight_headcost",
        "label": "克重计算头程",
        "path": "",
        "group": "业务配置",
        "parent": "inventory",
        "desc": "后台「库存管理」里的克重计算头程标签页：查看、导入、增删",
    },
    {
        "key": "categories",
        "label": "品类管理",
        "path": "/admin/categories",
        "group": "业务配置",
        "desc": "品类、站点映射、品类计算参数",
    },
    {
        "key": "regions",
        "label": "区域设置",
        "path": "/admin/regions",
        "group": "业务配置",
        "desc": "区域成本、币种、排序与启停",
    },
    {
        "key": "settings",
        "label": "成本参数",
        "path": "/admin/settings",
        "group": "业务配置",
        "desc": "操作费、头程、利润区间（直接影响算价）",
    },
    {
        "key": "activity",
        "label": "活动设置",
        "path": "/admin/activity-settings",
        "group": "业务配置",
        "desc": "活动默认值、SKC 识别规则",
    },
    {
        "key": "tools",
        "label": "工具管理",
        "path": "/admin/tools",
        "group": "业务配置",
        "desc": "工具箱里各工具的参数（价格表、汇率、利润率等）",
    },
    {
        "key": "store_users",
        "label": "店铺用户",
        "path": "/admin/store-users",
        "group": "店铺",
        "desc": "店铺账号绑定、模板、会话与强制退出",
    },
    {
        "key": "store_center",
        "label": "店铺日志与审计",
        "path": "/admin/store-center",
        "group": "店铺",
        "desc": "登录/失效事件、客服写操作、操作审计",
    },
    {
        "key": "companies",
        "label": "公司管理",
        "path": "/admin/companies",
        "group": "系统",
        "desc": "公司分组（数据域）与用户归属",
    },
    {
        "key": "users",
        "label": "用户管理",
        "path": "/admin/users",
        "group": "系统",
        "desc": "审核、权限分配、删除用户",
    },
    {
        "key": "system",
        "label": "系统设置",
        "path": "/admin/system",
        "group": "系统",
        "desc": "并发队列、自动清理、清空历史、版本更新",
    },
]

ADMIN_MODULE_KEYS = [m["key"] for m in ADMIN_MODULES]

# 不可下放的模块：`users` 能改别人的权限（等于能给自己提权），
# `companies` 能改用户归属的数据域（等于能切换别人能看到哪家公司的数据），
# `system` 能清空历史数据并触发升级/回滚。这三个只留给 role=admin。
ADMIN_ONLY_KEYS = ("users", "system", "companies")

# 可以授予普通用户的后台模块
GRANTABLE_ADMIN_KEYS = [k for k in ADMIN_MODULE_KEYS if k not in ADMIN_ONLY_KEYS]

# 未配置权限时的默认生效值（历史行为，别改）。
DEFAULT_USER_MODULES = [k for k in MODULE_KEYS if k != "store"]

# 权限模板：前端「一键套用」，后端也用它做默认值与校验。
def _with_submodules(keys: list[str]) -> list[str]:
    """模板里给了父模块就自动带上它的细分项，保持与拆权前一致的可见范围。"""
    result = list(keys)
    for parent in list(keys):
        for sub in MODULES:
            if sub.get("parent") == parent and sub["key"] not in result:
                result.append(sub["key"])
    return result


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
        "modules": _with_submodules(["orders", "inventory"]),
        "store_modules": [],
    },
    {
        "key": "activity",
        "label": "活动运营",
        "desc": "订单、库存、批量报名、任务记录",
        "modules": _with_submodules(["orders", "inventory", "activities", "tasks"]),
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


# ==================== 后台管理权限的解析与判定 ====================
# 后台接口路径 → 所需后台模块。按顺序匹配，靠前的更具体。
# 未列出的路径一律返回 None，调用方必须拒绝（宁可 403 也不要默认放行）。
ADMIN_PATH_MODULES = (
    ("/api/admin/inventory", "inventory"),
    # 头程名单拆成独立后台权限：只给「库存管理」不再自动包含这两份数据
    ("/api/admin/half-headcost", "half_headcost"),
    ("/api/admin/weight-headcost", "weight_headcost"),
    # 后台库存页的上传/预览/重建与头程导入走的是不带 admin 前缀的老路径，
    # 但依赖同样是 admin_access。不登记这里，被授权用户会被当成「未登记路径」403。
    # 注意：`/api/inventory/categories`、`/api/inventory/items`(GET)、`/api/inventory/status`
    # 是**用户端**接口（current_user），不走 admin_access，登记不会影响它们。
    ("/api/inventory", "inventory"),
    ("/api/half-headcost", "half_headcost"),
    ("/api/weight-headcost", "weight_headcost"),
    ("/api/admin/categories", "categories"),
    ("/api/admin/regions", "regions"),
    ("/api/admin/region-configs", "settings"),
    ("/api/admin/settings", "settings"),
    ("/api/admin/activity-settings", "activity"),
    ("/api/admin/tools", "tools"),
    ("/api/admin/activity-tasks", "tasks"),
    ("/api/admin/tasks", "tasks"),
    ("/api/admin/monitoring", "monitoring"),
    ("/api/admin/companies", "companies"),
    ("/api/admin/store-users", "store_users"),
    ("/api/admin/store-sessions", "store_users"),
    ("/api/admin/store-logs", "store_center"),
    ("/api/admin/kefu-actions", "store_center"),
    ("/api/admin/audit-logs", "store_center"),
    ("/api/admin/users", "users"),
    ("/api/admin/system-settings", "system"),
    ("/api/admin/maintenance", "system"),
    ("/api/admin/update", "system"),
)


def resolve_admin_module(path: str) -> Optional[str]:
    """后台接口路径 → 需要哪个后台模块；未登记返回 None。"""
    normalized = (path or "").rstrip("/")
    for prefix, key in ADMIN_PATH_MODULES:
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return key
    return None


# 头程名单接口两端都会调：用户端「库存管理」标签页（业务模块）与后台「库存管理」
# 标签页（后台模块）。中间件按「任一命中即放行」判定，否则只被授予后台权限的账号
# 会被业务模块挡住。
HEADCOST_ACCESS = (
    ("/api/half-headcost", "inventory_half", "half_headcost"),
    ("/api/weight-headcost", "inventory_weight", "weight_headcost"),
)


def headcost_access_for(path: str) -> Optional[tuple[str, str]]:
    """命中头程名单路径时返回 (业务模块, 后台模块)。"""
    normalized = (path or "").rstrip("/")
    for prefix, business_key, admin_key in HEADCOST_ACCESS:
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return (business_key, admin_key)
    return None


def normalize_admin_modules(value) -> list[str]:
    """过滤非法 key 并去重；`*` 单独保留。`ADMIN_ONLY_KEYS` 永远不能写进来。"""
    items = [str(x).strip() for x in (value or []) if str(x).strip()]
    if ALL_CATEGORIES in items:
        return [ALL_CATEGORIES]
    return [k for k in ADMIN_MODULE_KEYS if k in items and k not in ADMIN_ONLY_KEYS]


def admin_modules_for_storage(value) -> list[str]:
    """写入语义：空列表 = 没有任何后台权限。

    ⚠️ 这里**不用** `NONE_MARKER`：业务模块默认是「除店铺外全开」，所以需要哨兵区分
    「未配置」和「显式全关」；而后台权限默认就是「没有」，空数组本身就是明确含义。
    """
    return normalize_admin_modules(value)


def dump_admin_modules(modules) -> str:
    return _dump_json_list(normalize_admin_modules(modules))


def admin_modules_of(user: dict) -> list[str]:
    """生效的后台模块。管理员恒全量；`*` = 全部可下放模块。"""
    if (user.get("role") or "") == "admin":
        return list(ADMIN_MODULE_KEYS)
    raw = _as_list(user.get("admin_modules"))
    if ALL_CATEGORIES in raw:
        return list(GRANTABLE_ADMIN_KEYS)
    return [k for k in ADMIN_MODULE_KEYS if k in raw and k not in ADMIN_ONLY_KEYS]


def has_admin_module(user: dict, key: str) -> bool:
    return key in admin_modules_of(user)


def label_of(key: str) -> str:
    """模块 key → 中文名（错误提示里给用户看）。"""
    for group in (MODULES, STORE_MODULES, ADMIN_MODULES):
        for m in group:
            if m["key"] == key:
                return m["label"]
    return key


def catalog() -> dict:
    return {
        "modules": MODULES,
        "store_modules": STORE_MODULES,
        "admin_modules": ADMIN_MODULES,
        "admin_only": list(ADMIN_ONLY_KEYS),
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
        "admin_modules": admin_modules_of(user),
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
    raw_admin = _as_list(user.get("admin_modules"))
    store_enabled = "store" in modules_of(user)
    return {
        "modules": [] if has_none_marker(raw_modules) else normalize_modules(_as_list(raw_modules)),
        "store_modules": [] if has_none_marker(raw_store) else normalize_store_modules(_as_list(raw_store)),
        "modules_configured": bool(_as_list(raw_modules)),
        "store_modules_configured": bool(_as_list(raw_store)),
        "categories": [c for c in raw_categories if c != ALL_CATEGORIES],
        "categories_all": ALL_CATEGORIES in raw_categories,
        "admin_modules": [k for k in raw_admin if k != ALL_CATEGORIES],
        "admin_modules_all": ALL_CATEGORIES in raw_admin,
        "effective_modules": modules_of(user),
        "effective_store_modules": store_modules_of(user) if store_enabled else [],
        "effective_admin_modules": admin_modules_of(user),
        "store_enabled": store_enabled,
    }


def normalize_permission_group(value, known_categories: Optional[set[str]] = None) -> dict:
    """权限组只保存四个权限范围的逻辑快照，不保存 users 表的哨兵值。"""
    if not isinstance(value, dict):
        raise ValueError("权限组权限格式不正确")
    modules = set(normalize_modules(value.get("modules")))
    store_modules = set(normalize_store_modules(value.get("store_modules")))
    admin_modules = set(normalize_admin_modules(value.get("admin_modules")))
    # 细分项需要父模块入口；与权限抽屉开细分时的联动规则保持一致。
    for item in MODULES:
        if item.get("parent") and item["key"] in modules:
            modules.add(item["parent"])
    if store_modules:
        modules.add("store")
    for item in ADMIN_MODULES:
        parent = item.get("parent")
        if item["key"] in admin_modules and parent:
            if parent in ADMIN_ONLY_KEYS:
                admin_modules.discard(item["key"])
            else:
                admin_modules.add(parent)
    raw_categories = value.get("categories", [])
    if not isinstance(raw_categories, list) or len(raw_categories) > 100:
        raise ValueError("权限组品类范围最多可包含 100 项")
    if any(len(str(code).strip()) > 40 for code in raw_categories):
        raise ValueError("品类代码长度不能超过 40 个字符")
    if any(not str(code).strip() for code in raw_categories):
        raise ValueError("权限组品类代码不能为空")
    return {
        "modules": normalize_modules(list(modules)),
        "store_modules": normalize_store_modules(list(store_modules)),
        "categories": normalize_categories(raw_categories, known_categories),
        "admin_modules": normalize_admin_modules(list(admin_modules)),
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
