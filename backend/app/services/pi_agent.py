"""可选 Pi Agent sidecar 客户端。"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from app import config
from app.services import ecom_skill, image_studio

logger = logging.getLogger(__name__)


def available() -> bool:
    return bool(config.PI_AGENT_URL and config.PI_AGENT_TOKEN)


def _watch_response_cancel(
    response,
    cancel_check: Callable[[], bool],
    done: threading.Event,
) -> None:
    while not done.wait(0.2):
        if cancel_check():
            try:
                response.close()
            except Exception as exc:  # noqa: BLE001 - 响应可能已结束
                logger.debug("关闭 Pi Agent 响应失败：%s", type(exc).__name__)
            return


def _usage_from_event(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    result: dict = {}
    mapping = {
        "prompt_tokens": ("prompt_tokens", "input"),
        "completion_tokens": ("completion_tokens", "output"),
        "total_tokens": ("total_tokens", "totalTokens"),
    }
    for target, sources in mapping.items():
        for source in sources:
            try:
                value = int(raw.get(source) or 0)
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                result[target] = value
                break
    for source in ("cost_usd", "cost"):
        try:
            value = float(raw.get(source) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            result["cost_usd"] = round(value, 8)
            break
    cost = raw.get("cost")
    if "cost_usd" not in result and isinstance(cost, dict):
        try:
            value = float(cost.get("total") or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            result["cost_usd"] = round(value, 8)
    return result


def _session_key(owner_id: int, payload: dict, project_id: str) -> str:
    raw_session_id = (
        str(payload.get("session_id") or "").strip()
        or project_id
        or "agent"
    )
    product_context_id = str(
        payload.get("product_context_id") or payload.get("productContextId") or ""
    ).strip()[:180]
    session_key = f"user:{int(owner_id)}:{raw_session_id[:120]}"
    if product_context_id:
        context_digest = hashlib.sha256(product_context_id.encode("utf-8")).hexdigest()[:16]
        session_key = f"{session_key}:ctx:{context_digest}"
    return session_key


def run_agent(
    owner_id: int,
    payload: dict,
    settings: dict,
    channel_payload: dict,
    *,
    current_slots: list[dict],
    enabled_template_ids: set[str],
    project_id: str,
    message: str,
    vision_analysis: str = "",
    runtime_context: str = "",
    conversation: Optional[list[dict]] = None,
    progress: Optional[Callable[[str, str, dict], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    if not available():
        raise image_studio.ImageStudioError(
            "Pi Agent 服务尚未配置。",
            "IMAGE_ECOM_PI_UNAVAILABLE",
        )
    try:
        skill = ecom_skill.load_ecom_skill()
    except (OSError, ValueError) as exc:
        raise image_studio.ImageStudioError(
            f"电商 Agent Skill 无法读取：{exc}",
            "IMAGE_ECOM_SKILL_INVALID",
        ) from exc
    session_id = _session_key(owner_id, payload, project_id)
    model_name = settings.get("analysis_model") or ""
    base_url = channel_payload.get("base_url") or ""
    api_key = channel_payload.get("api_key") or ""
    if not model_name or not base_url:
        raise image_studio.ImageStudioError(
            "Pi Agent 缺少策划模型配置。",
            "IMAGE_ECOM_PI_MODEL_REQUIRED",
        )
    auth_mode = str(channel_payload.get("auth_mode") or "bearer")
    model_headers = image_studio._channel_auth_headers(
        api_key,
        auth_mode,
        str(channel_payload.get("auth_header") or ""),
        str(channel_payload.get("auth_prefix") or ""),
    )
    if auth_mode != "bearer":
        # Pi SDK 必须拿到非空 API Key；非 Bearer 模式用显式头覆盖 SDK 默认鉴权。
        model_headers["Authorization"] = None
    sdk_api_key = api_key if auth_mode == "bearer" and api_key else "pi-local-auth"
    context = {
        "payload": payload,
        "current_slots": current_slots,
        "enabled_template_ids": sorted(enabled_template_ids),
        "project_id": project_id,
        "message": message,
        "vision_analysis": vision_analysis,
    }
    body = json.dumps({
        "owner_id": int(owner_id),
        "session_id": session_id,
        "message": message,
        "history": conversation if conversation is not None else (payload.get("conversation") or []),
        "vision_analysis": vision_analysis,
        "runtime_context": runtime_context,
        "skill_sha256": skill["sha256"],
        "model": {
            "provider": "temubox-openai",
            "api": "openai-completions",
            "model": model_name,
            "base_url": base_url,
            "api_key": sdk_api_key,
            "headers": model_headers,
            "input": ["text"],
            "compat": {
                "supportsDeveloperRole": False,
                "supportsReasoningEffort": False,
                "supportsUsageInStreaming": True,
            },
        },
        "context": context,
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{config.PI_AGENT_URL}/run",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "X-Pi-Agent-Token": config.PI_AGENT_TOKEN,
        },
        method="POST",
    )
    response = None
    done = threading.Event()
    watcher = None
    event_name = ""
    data_lines: list[str] = []
    reply = ""
    trace: list[dict] = []
    artifacts: list[dict] = []
    submitted: dict = {}
    usage: dict = {}
    duration_ms = 0
    started = time.monotonic()
    try:
        opener = urllib.request.build_opener(image_studio._NoRedirectHandler())
        response = opener.open(request, timeout=config.PI_AGENT_TIMEOUT)
        if getattr(response, "status", 200) >= 400:
            raise image_studio.ImageStudioError(
                "Pi Agent 请求失败。",
                "IMAGE_ECOM_PI_FAILED",
            )
        if cancel_check:
            watcher = threading.Thread(
                target=_watch_response_cancel,
                args=(response, cancel_check, done),
                daemon=True,
                name="temubox-pi-cancel-watch",
            )
            watcher.start()
        while True:
            if cancel_check and cancel_check():
                raise image_studio.ImageStudioError(
                    "已停止生成。",
                    "IMAGE_ECOM_AI_CANCELLED",
                )
            raw_line = response.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                if event_name and data_lines:
                    raw_data = "\n".join(data_lines)
                    try:
                        data = json.loads(raw_data)
                    except json.JSONDecodeError:
                        data = {}
                    if event_name == "text_delta":
                        delta = data.get("delta") if isinstance(data, dict) else ""
                        if delta and progress:
                            reply += delta
                            progress("reply", "正在回复", {"delta": delta})
                    elif event_name == "tool_start" and progress:
                        progress("tool", f"调用 {data.get('name', 'tool')}", {
                            "tool": data.get("name", "tool"),
                            "tool_call_id": data.get("id", ""),
                        })
                    elif event_name == "tool_progress" and progress:
                        progress("tool", f"{data.get('name', 'tool')} 处理中", {
                            "tool": data.get("name", "tool"),
                            "tool_call_id": data.get("id", ""),
                            "detail": data.get("detail", ""),
                        })
                    elif event_name == "done":
                        reply = str(data.get("reply") or reply)
                        trace = list(data.get("trace") or [])
                        artifacts = list(data.get("artifacts") or [])
                        submitted = (
                            data.get("result")
                            if isinstance(data.get("result"), dict)
                            else {}
                        )
                        usage = _usage_from_event(data.get("usage"))
                        duration_ms = int(data.get("duration_ms") or 0)
                    elif event_name == "error":
                        raise image_studio.ImageStudioError(
                            str(data.get("message") or "Pi Agent 请求失败。"),
                            "IMAGE_ECOM_PI_FAILED",
                        )
                event_name = ""
                data_lines = []
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not reply and not artifacts and not trace:
            raise image_studio.ImageStudioError(
                "Pi Agent 没有返回有效结果。",
                "IMAGE_ECOM_PI_FAILED",
            )
    except urllib.error.HTTPError as exc:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            ) from exc
        detail = ""
        try:
            detail = exc.read(300).decode("utf-8", errors="replace")
        except OSError:
            detail = ""
        raise image_studio.ImageStudioError(
            f"Pi Agent 请求失败：{detail or exc.code}",
            "IMAGE_ECOM_PI_FAILED",
        ) from exc
    except image_studio.ImageStudioError:
        raise
    except (OSError, ValueError) as exc:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            ) from exc
        raise image_studio.ImageStudioError(
            "无法连接 Pi Agent 服务。",
            "IMAGE_ECOM_PI_UNAVAILABLE",
        ) from exc
    finally:
        done.set()
        if watcher is not None:
            watcher.join(timeout=0.5)
        if response is not None:
            response.close()
    for artifact in artifacts:
        if progress and isinstance(artifact, dict):
            progress("file_output", "图片生成完成", {
                "tool": "pi_agent",
                "artifact": artifact,
            })
    return {
        "reply": reply,
        "trace": trace,
        "artifacts": artifacts,
        "plan": submitted,
        "usage": usage,
        "duration_ms": duration_ms or max(0, int((time.monotonic() - started) * 1000)),
    }
