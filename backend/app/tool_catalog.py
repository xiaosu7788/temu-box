"""工具目录（纯数据，不依赖任何 app 模块）。

单独放一个叶子模块，是为了让 `permissions.py`（需要按工具生成细分权限）和
`services/tools.py`（需要目录）都能安全导入，不必担心循环依赖。
"""

from __future__ import annotations

TOOLS = [
    {
        "code": "eu-pricing",
        "name": "泛欧定价计算器",
        "desc": "输入实重，算出欧盟各国与德国的价差，以及半托管 / 自营 / 本土店三种定价差",
        "category": "定价",
        "icon": "Money",
        "has_config": True,
        "keywords": "泛欧 欧盟 定价 差价 运费 DHL 半托管 自营 本土店",
    },
    {
        "code": "pdf-tools",
        "name": "PDF 工具",
        "desc": "PDF 转 Word、Word 转 PDF，或将多张图片合并为 PDF",
        "category": "文件处理",
        "icon": "Document",
        "has_config": False,
        "has_runtime_settings": True,
        "keywords": "PDF Word DOC DOCX 图片 合并 文档 格式转换",
    },
]

# 分类顺序即界面 Tab 顺序
CATEGORIES = ["定价", "计算", "文件处理", "其他"]


def tool_module_key(tool_code: str) -> str:
    """工具 code → 权限 key。code 里可能有连字符，key 统一用下划线。"""
    return "tool_" + tool_code.replace("-", "_").replace(" ", "_").lower()


def tool_path(tool_code: str) -> str:
    return f"/tools/{tool_code}"
