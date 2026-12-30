"""电商 Agent 权威 Skill 的读取与版本校验。"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path


DEFAULT_SKILL_PATH = (
    Path(__file__).resolve().parents[3]
    / "shared"
    / "ecom-agent-skill.md"
)


def skill_path() -> Path:
    configured = os.environ.get("ECOM_SKILL_PATH", "").strip()
    return Path(configured).expanduser().resolve() if configured else DEFAULT_SKILL_PATH


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    normalized = raw.lstrip("\ufeff").replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized.strip()
    end = normalized.find("\n---\n", 4)
    if end < 0:
        raise ValueError("电商 Agent Skill frontmatter 未闭合")
    metadata: dict[str, str] = {}
    for line in normalized[4:end].splitlines():
        separator = line.find(":")
        if separator <= 0:
            continue
        key = line[:separator].strip()
        value = line[separator + 1:].strip()
        if key:
            metadata[key] = value
    return metadata, normalized[end + len("\n---\n"):].strip()


def load_ecom_skill() -> dict:
    path = skill_path()
    raw = path.read_text(encoding="utf-8")
    metadata, body = _parse_frontmatter(raw)
    if not body:
        raise ValueError("电商 Agent Skill 内容为空")
    return {
        "path": str(path),
        "version": metadata.get("version", ""),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "body": body,
        "characters": len(body),
    }


def metadata() -> dict:
    loaded = load_ecom_skill()
    return {
        "version": loaded["version"],
        "sha256": loaded["sha256"],
        "characters": loaded["characters"],
        "filename": Path(loaded["path"]).name,
    }
