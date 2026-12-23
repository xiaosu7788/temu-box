"""电商成图自动质检。

本地规则检查尺寸、清晰度与白底边界；配置策划渠道后，模板语义和文字检查
与独立的商品身份核验分别执行。质检不修改正式图片，也不影响任务成功状态。
"""
from __future__ import annotations

import io
import json
import logging
import threading
from datetime import timedelta
from typing import Optional

from PIL import Image, ImageOps, ImageStat
from sqlalchemy import select

from app.database import ImageAsset, ImageEcomProject, ImageEcomSlot, ImageJob, SessionLocal
from app.services import image_studio

logger = logging.getLogger("temubox.image_ecom_quality")

_RUNNING: set[str] = set()
_RUNNING_LOCK = threading.Lock()
_VISION_SEMAPHORE = threading.BoundedSemaphore(2)


def enqueue_job(job_id: str) -> None:
    """在后台执行质检，避免拖慢批次后续槽位调度。"""
    with _RUNNING_LOCK:
        if job_id in _RUNNING:
            return
        _RUNNING.add(job_id)
    _mark_checking(job_id)
    thread = threading.Thread(
        target=_run_and_store,
        args=(job_id,),
        daemon=True,
        name=f"ecom-qa-{job_id[:8]}",
    )
    thread.start()


def _run_and_store(job_id: str) -> None:
    try:
        report = evaluate_job(job_id)
        if report is None:
            report = {
                "status": "skipped",
                "score": None,
                "mode": "local",
                "summary": "没有可检查的成图。",
                "issues": [],
                "assets": [],
                "checked_at": image_studio.now().isoformat(),
            }
        store_report(job_id, report)
    except Exception as exc:  # noqa: BLE001 - 质检失败不能影响正式生图结果
        logger.warning("电商成图自动质检失败：%s (%s)", job_id, type(exc).__name__)
        store_report(job_id, {
            "status": "skipped",
            "score": None,
            "mode": "local",
            "summary": "自动质检未完成，可手动检查结果。",
            "issues": [],
            "assets": [],
            "checked_at": image_studio.now().isoformat(),
        })
    finally:
        with _RUNNING_LOCK:
            _RUNNING.discard(job_id)


def resume_pending_checks() -> None:
    """服务重启后补跑已经完成但尚未写入质检结果的电商任务。"""
    cutoff = image_studio.now() - timedelta(minutes=30)
    with SessionLocal() as session:
        slots = session.scalars(select(ImageEcomSlot).where(
            ImageEcomSlot.job_id.is_not(None),
        )).all()
        pending_job_ids = []
        for slot in slots:
            render_spec = image_studio._json(slot.render_json, {})
            if (
                not isinstance(render_spec, dict)
                or not isinstance(render_spec.get("qa"), dict)
                or render_spec["qa"].get("status") != "checking"
            ):
                continue
            job = session.get(ImageJob, slot.job_id) if slot.job_id else None
            finished_at = image_studio._as_utc(job.finished_at) if job and job.finished_at else None
            if (
                job
                and not job.deleted_at
                and job.status == "succeeded"
                and finished_at
                and finished_at >= cutoff
            ):
                pending_job_ids.append(job.id)
    for job_id in pending_job_ids[:20]:
        enqueue_job(job_id)


def _mark_checking(job_id: str) -> None:
    with SessionLocal.begin() as session:
        job = session.get(ImageJob, job_id)
        if not job:
            return
        params = image_studio._json(job.params_json, {})
        slot = session.get(ImageEcomSlot, params.get("ecom_slot_id"))
        if not slot or slot.job_id != job_id:
            return
        render_spec = image_studio._json(slot.render_json, {})
        if not isinstance(render_spec, dict):
            render_spec = {}
        render_spec["qa"] = {
            "status": "checking",
            "score": None,
            "mode": "local",
            "summary": "正在检查成图",
            "issues": [],
            "assets": [],
            "checked_at": image_studio.now().isoformat(),
        }
        slot.render_json = json.dumps(render_spec, ensure_ascii=False)
        slot.updated_at = image_studio.now()


def _expected_ratio(size: str) -> Optional[float]:
    value = image_studio._safe_text(size, 32).lower()
    if ":" not in value:
        return None
    left, right = value.split(":", 1)
    try:
        width, height = float(left), float(right)
    except ValueError:
        return None
    return width / height if width > 0 and height > 0 else None


def _local_asset_report(
    content: bytes,
    *,
    expected_size: str,
    slot_key: str,
    compiled_prompt: str,
) -> dict:
    issues: list[dict] = []
    try:
        with Image.open(io.BytesIO(content)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.load()
    except Exception as exc:  # noqa: BLE001 - Pillow exposes multiple decoder exceptions
        return {
            "score": 0,
            "issues": [{
                "code": "IMAGE_UNREADABLE",
                "severity": "error",
                "message": "生成结果无法正常解码",
            }],
        }

    width, height = image.size
    expected_ratio = _expected_ratio(expected_size)
    if expected_ratio is not None and height:
        actual_ratio = width / height
        if abs(actual_ratio - expected_ratio) > max(0.025, expected_ratio * 0.02):
            issues.append({
                "code": "ASPECT_RATIO_MISMATCH",
                "severity": "error",
                "message": f"实际比例与设定 {expected_size} 不一致",
            })
    if min(width, height) < 512:
        issues.append({
            "code": "LOW_RESOLUTION",
            "severity": "warning",
            "message": f"图片尺寸偏小：{width}×{height}",
        })

    grayscale = image.convert("L")
    if ImageStat.Stat(grayscale).stddev[0] < 3:
        issues.append({
            "code": "BLANK_IMAGE",
            "severity": "error",
            "message": "图片近似纯色或空白",
        })

    white_required = (
        slot_key == "hero-01"
        or "seamless pure white #FFFFFF" in (compiled_prompt or "")
    )
    if white_required:
        sample = image.copy()
        sample.thumbnail((256, 256), Image.Resampling.LANCZOS)
        sample_width, sample_height = sample.size
        pixels = sample.load()
        thickness = max(2, int(min(sample_width, sample_height) * 0.05))
        border_pixels = []
        for x in range(sample_width):
            for y in range(thickness):
                border_pixels.append(pixels[x, y])
                border_pixels.append(pixels[x, sample_height - 1 - y])
        for y in range(thickness, sample_height - thickness):
            for x in range(thickness):
                border_pixels.append(pixels[x, y])
                border_pixels.append(pixels[sample_width - 1 - x, y])
        white_ratio = sum(
            1
            for red, green, blue in border_pixels
            if min(red, green, blue) >= 242 and max(red, green, blue) - min(red, green, blue) <= 12
        ) / max(1, len(border_pixels))
        if white_ratio < 0.72:
            issues.append({
                "code": "WHITE_BACKGROUND_NOT_CLEAN",
                "severity": "error",
                "message": f"白底主图边缘近白覆盖率仅 {round(white_ratio * 100)}%",
            })

    score = 100
    for issue in issues:
        score -= 30 if issue["severity"] == "error" else 10
    return {"score": max(0, score), "issues": issues}


def _dhash64(image: Image.Image, *, center: bool = False) -> int:
    sample = image
    if center:
        width, height = sample.size
        margin_x = int(width * 0.12)
        margin_y = int(height * 0.12)
        if width - margin_x * 2 >= 8 and height - margin_y * 2 >= 8:
            sample = sample.crop((margin_x, margin_y, width - margin_x, height - margin_y))
    gray = ImageOps.grayscale(sample).resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        offset = row * 9
        for column in range(8):
            bits = (bits << 1) | int(pixels[offset + column] > pixels[offset + column + 1])
    return bits


def _visual_hash_distance(first: bytes, second: bytes) -> Optional[int]:
    try:
        with Image.open(io.BytesIO(first)) as left_source, Image.open(io.BytesIO(second)) as right_source:
            left = ImageOps.exif_transpose(left_source).convert("RGB")
            right = ImageOps.exif_transpose(right_source).convert("RGB")
            distances = [
                bin(_dhash64(left) ^ _dhash64(right)).count("1"),
                bin(_dhash64(left, center=True) ^ _dhash64(right, center=True)).count("1"),
            ]
            return min(distances)
    except Exception:  # noqa: BLE001 - 损坏的候选图交由对应任务自己的质检报告
        return None


def _vision_channel_payload(channel) -> Optional[dict]:
    if channel is None or channel.provider == "fake":
        return None
    try:
        api_key = (
            image_studio.credential_cipher.decrypt(channel.api_key_ciphertext)
            if channel.api_key_ciphertext
            else ""
        )
    except image_studio.credential_cipher.CredentialError:
        return None
    return {
        "provider": channel.provider,
        "base_url": channel.base_url or "",
        "auth_mode": channel.auth_mode or "bearer",
        "auth_header": channel.auth_header or "",
        "auth_prefix": channel.auth_prefix or "",
        "api_key": api_key,
    }


def _sanitize_vision_report(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    try:
        score = max(0, min(100, int(value.get("score", 0))))
    except (TypeError, ValueError):
        return None
    raw_issues = value.get("issues") if isinstance(value.get("issues"), list) else []
    issues = []
    for item in raw_issues[:8]:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "warning").lower()
        if severity not in {"warning", "error"}:
            severity = "warning"
        message = image_studio._safe_text(item.get("message"), 240)
        if not message:
            continue
        issues.append({
            "code": image_studio._safe_text(item.get("code"), 80).upper() or "VISUAL_ISSUE",
            "severity": severity,
            "message": message,
        })
    passed = value.get("passed") is True and not any(item["severity"] == "error" for item in issues)
    summary = image_studio._safe_text(value.get("summary"), 240)
    if not passed and not issues:
        issues.append({
            "code": "VISUAL_REJECTED",
            "severity": "error",
            "message": summary or "视觉质检未通过",
        })
    metrics: dict[str, int] = {}
    raw_metrics = value.get("metrics") if isinstance(value.get("metrics"), dict) else {}
    for key in ("subject_ratio_pct", "whitespace_pct"):
        raw_metric = raw_metrics.get(key)
        if raw_metric in (None, ""):
            continue
        try:
            metrics[key] = max(0, min(100, int(round(float(raw_metric)))))
        except (TypeError, ValueError):
            continue
    return {
        "passed": passed,
        "score": score,
        "summary": summary or ("视觉质检通过" if passed else "视觉质检发现问题"),
        "issues": issues,
        "metrics": metrics,
    }


def _apply_composition_metrics(report: dict, visual_plan: object) -> None:
    if not isinstance(report, dict) or not isinstance(visual_plan, dict):
        return
    metrics = report.get("metrics") if isinstance(report.get("metrics"), dict) else {}
    target_subject = visual_plan.get("subject_ratio_pct")
    observed_subject = metrics.get("subject_ratio_pct")
    issues = report.get("issues")
    if not isinstance(issues, list):
        issues = []
        report["issues"] = issues
    existing_codes = {str(item.get("code") or "").upper() for item in issues if isinstance(item, dict)}
    if (
        isinstance(target_subject, (int, float))
        and isinstance(observed_subject, (int, float))
        and abs(int(observed_subject) - int(target_subject)) > 12
        and "COMPOSITION_SUBJECT_RATIO" not in existing_codes
    ):
        issues.append({
            "code": "COMPOSITION_SUBJECT_RATIO",
            "severity": "warning",
            "message": f"成图商品占比约 {int(observed_subject)}%，偏离本槽位目标 {int(target_subject)}%",
        })
        report["score"] = min(int(report.get("score", 100)), 78)
    target_whitespace = visual_plan.get("whitespace_pct")
    observed_whitespace = metrics.get("whitespace_pct")
    if (
        isinstance(target_whitespace, (int, float))
        and isinstance(observed_whitespace, (int, float))
        and int(observed_whitespace) + 8 < int(target_whitespace)
        and "COMPOSITION_WHITESPACE_LOW" not in existing_codes
    ):
        issues.append({
            "code": "COMPOSITION_WHITESPACE_LOW",
            "severity": "warning",
            "message": f"成图留白约 {int(observed_whitespace)}%，低于本槽位目标 {int(target_whitespace)}%",
        })
        report["score"] = min(int(report.get("score", 100)), 78)


def _vision_asset_report(
    channel_payload: dict,
    settings: dict,
    *,
    generated_image: dict,
    reference_images: list[dict],
    slot: dict,
    project: dict,
) -> dict:
    from app.services import image_ecom

    generated_urls = image_ecom._vision_content_urls([generated_image])
    expected = {
        "slot_key": slot.get("slot_key"),
        "slot_title": slot.get("title"),
        "template_id": slot.get("template_id"),
        "template_name": slot.get("template_name"),
        "size": slot.get("size"),
        "conversion_driver": project.get("conversion_driver"),
        "product": project.get("product"),
        "style_lock": project.get("style_lock"),
        "shot_plan": project.get("shot_plan"),
        "visual_plan": slot.get("visual_plan"),
        "reference_states": project.get("reference_states"),
        "compiled_prompt": image_studio._safe_text(slot.get("compiled_prompt"), 3500),
        "copy_language": project.get("copy_language"),
        "text_render_mode": project.get("text_render_mode"),
    }
    issues_schema = (
        '{"passed":true,"score":0,"summary":"",'
        '"metrics":{"subject_ratio_pct":0,"whitespace_pct":0},'
        '"issues":[{"code":"","severity":"warning|error","message":""}]}'
    )
    content = [
        {
            "type": "text",
            "text": (
                "你是严格的电商成图质检员。只输出一个可解析 JSON 对象。"
                f"返回结构：{issues_schema}。score 为 0–100。"
                "只报告图片中可以直接看到的问题，不要因信息不足猜测。"
            ),
        },
    ]
    content.append({
        "type": "text",
        "text": (
            "下面这张是待检查的生成图片。请重点检查："
            "1. 是否真正符合槽位标题和模板用途，例如白底、尺寸规格、同类对比、微距细节、包装展示、平铺、多角度等；"
            "2. 是否存在畸形、缺失关键部件、重复错误产品或商品被裁切；"
            "3. 图片文字是否符合目标语言、是否清晰可读、是否有乱码或虚构认证/数据，任何 CTA、Shop Now、立即购买按钮都算错误；"
            "4. 是否符合给定视觉风格、镜头与构图要求。商品与参考图是否同一 SKU 由独立身份检测处理，本项不要重复判断。"
            "5. 是否遵守该槽位的 visual_plan；参考图含多种产品形态时，成图不得意外带入未选中的其他形态或多辆车/多件商品并排。"
            "6. 请目测估计商品主体占画面面积的比例 subject_ratio_pct，以及未被主体、文字或道具占据的干净留白比例 "
            "whitespace_pct，并填在 metrics 中。无法可靠估计时填 null，不要猜测。"
            f"本次生成要求：{json.dumps(expected, ensure_ascii=False)}"
        ),
    })
    content.extend(
        {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
        for url in generated_urls
    )
    messages = [
        {
            "role": "system",
            "content": "你只依据可见证据做电商图片质检，返回严格 JSON，不输出 Markdown。",
        },
        {"role": "user", "content": content},
    ]
    raw = image_ecom._extract_json_object(
        image_ecom._assistant_chat(channel_payload, settings, messages)
    )
    report = _sanitize_vision_report(raw)
    if report is None:
        raise image_studio.ImageStudioError(
            "视觉质检响应格式无效。",
            "IMAGE_ECOM_QA_INVALID_RESPONSE",
        )
    _apply_composition_metrics(report, slot.get("visual_plan"))
    return report


def _sanitize_identity_report(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    verdict = str(value.get("verdict") or "").strip().lower()
    if verdict not in {"same", "different", "uncertain"}:
        return None
    try:
        confidence = max(0, min(100, int(value.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0
    differences = [
        text
        for item in (value.get("differences") if isinstance(value.get("differences"), list) else [])[:6]
        if (text := image_studio._safe_text(item, 180))
    ]
    summary = image_studio._safe_text(value.get("summary"), 240)
    if confidence < 65:
        verdict = "uncertain"
    if verdict == "different" and not differences and summary:
        differences.append(summary)
    status = {"same": "passed", "different": "failed", "uncertain": "uncertain"}[verdict]
    return {
        "status": status,
        "verdict": verdict,
        "confidence": confidence,
        "summary": summary or {
            "same": "成图商品与参考商品一致",
            "different": "成图商品与参考商品不一致",
            "uncertain": "身份检测置信度不足",
        }[verdict],
        "differences": differences,
    }


def _identity_asset_report(
    channel_payload: dict,
    settings: dict,
    *,
    generated_image: dict,
    reference_images: list[dict],
    slot: dict,
) -> dict:
    from app.services import image_ecom

    reference_urls = image_ecom._vision_content_urls(reference_images)
    generated_urls = image_ecom._vision_content_urls([generated_image])
    slot_label = slot.get("title") or slot.get("slot_key")
    visual_plan = slot.get("visual_plan") if isinstance(slot.get("visual_plan"), dict) else {}
    state_label = (
        image_studio._safe_text(visual_plan.get("subject_state_label"), 80)
        or image_studio._safe_text(visual_plan.get("subject_state"), 80)
    )
    state_rule = (
        f"本槽位指定的商品形态是「{state_label}」，当前成图只应展示这个形态。"
        if state_label and state_label not in {"primary", "main"}
        else ""
    )
    schema = (
        '{"verdict":"same|different|uncertain","confidence":0,'
        '"summary":"","differences":[""]}'
    )
    content = [{
        "type": "text",
        "text": (
            "你是独立的商品身份核验器。只输出一个可解析 JSON 对象。"
            f"返回结构：{schema}。confidence 为 0–100。"
            "比较时只判断是否为同一商品/SKU：核对轮廓、结构、关键部件、材质、颜色和比例。"
            "忽略拍摄角度、背景、光线、构图、滤镜和文字排版差异。"
            "参考图可能同时展示多个商品形态或配置；只要成图与其中一个与槽位状态对应的形态一致即可，"
            "不要求复刻参考图中的全部对象，也不得因少画其他形态判为不一致。"
            f"{state_rule}"
            "只有证据充分时才给出 same 或 different；看不清或被遮挡时返回 uncertain。"
        ),
    }]
    content.append({
        "type": "text",
        "text": f"商品参考图（{len(reference_urls)} 张）：",
    })
    content.extend(
        {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
        for url in reference_urls
    )
    content.append({
        "type": "text",
        "text": f"待核验成图（槽位：{slot_label}）：",
    })
    content.extend(
        {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
        for url in generated_urls
    )
    messages = [
        {
            "role": "system",
            "content": "你只比较商品身份，依据可见证据返回严格 JSON，不输出 Markdown。",
        },
        {"role": "user", "content": content},
    ]
    raw = image_ecom._extract_json_object(
        image_ecom._assistant_chat(channel_payload, settings, messages)
    )
    report = _sanitize_identity_report(raw)
    if report is None:
        raise image_studio.ImageStudioError(
            "商品身份检测响应格式无效。",
            "IMAGE_ECOM_IDENTITY_INVALID_RESPONSE",
        )
    return report


def _combine_asset_report(
    local: dict,
    vision: Optional[dict],
    identity: Optional[dict] = None,
) -> dict:
    local_score = int(local.get("score", 100))
    issues = list(local.get("issues") or [])
    score = local_score
    summary = ""
    mode = "local"
    if vision is not None:
        mode = "local+vision"
        score = min(score, int(vision.get("score", 0)))
        issues.extend(vision.get("issues") or [])
        summary = image_studio._safe_text(vision.get("summary"), 240)
    if identity is not None and identity.get("status") != "unverified":
        mode = f"{mode}+identity"
        identity_status = identity.get("status")
        confidence = int(identity.get("confidence", 0))
        if identity_status == "failed":
            score = min(score, max(20, 100 - confidence))
            message = image_studio._safe_text(identity.get("summary"), 240) or "成图商品与参考商品不一致"
            issues.append({
                "code": "PRODUCT_IDENTITY_MISMATCH",
                "severity": "error",
                "message": message,
            })
            summary = message
        elif identity_status == "uncertain":
            score = min(score, 75)
            issues.append({
                "code": "PRODUCT_IDENTITY_UNCERTAIN",
                "severity": "warning",
                "message": image_studio._safe_text(identity.get("summary"), 240) or "身份检测置信度不足",
            })
            if not summary:
                summary = "商品身份检测置信度不足"
    deduped = []
    seen = set()
    for item in issues:
        key = (item.get("code"), item.get("message"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    if not summary:
        summary = "本地规则检查通过" if not deduped else image_studio._safe_text(deduped[0].get("message"), 240)
    has_error = any(item.get("severity") == "error" for item in deduped)
    status = "failed" if has_error or score < 60 else "warning" if deduped or score < 80 else "passed"
    return {
        "status": status,
        "score": max(0, min(100, score)),
        "mode": mode,
        "summary": summary,
        "issues": deduped[:10],
        "identity": identity,
        "metrics": vision.get("metrics") if isinstance(vision, dict) else {},
    }


def evaluate_job(job_id: str) -> Optional[dict]:
    from app.services import image_ecom

    with SessionLocal() as session:
        job = session.get(ImageJob, job_id)
        if not job or job.deleted_at:
            return None
        params = image_studio._json(job.params_json, {})
        if not params.get("ecom_project_id"):
            return None
        slot = session.get(ImageEcomSlot, params.get("ecom_slot_id"))
        project = session.get(ImageEcomProject, params.get("ecom_project_id"))
        if not slot or not project or slot.job_id != job_id:
            return None
        settings = image_ecom._read_ecom_settings(session)
        assistant, channel = image_ecom._assistant_state(session, settings)
        channel_payload = (
            _vision_channel_payload(channel)
            if settings.get("qa_enabled", True) and assistant["configured"]
            else None
        )
        assets = session.scalars(select(ImageAsset).where(
            ImageAsset.job_id == job_id,
            ImageAsset.owner_id == job.owner_id,
            ImageAsset.deleted_at.is_(None),
        ).order_by(ImageAsset.sort_order)).all()
        peer_assets = []
        for peer_slot in session.scalars(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project.id,
            ImageEcomSlot.id != slot.id,
            ImageEcomSlot.job_id.is_not(None),
        )).all():
            peer_asset = session.get(ImageAsset, peer_slot.selected_asset_id) if peer_slot.selected_asset_id else None
            if peer_asset is None:
                peer_asset = session.scalar(select(ImageAsset).where(
                    ImageAsset.job_id == peer_slot.job_id,
                    ImageAsset.owner_id == job.owner_id,
                    ImageAsset.deleted_at.is_(None),
                ).order_by(ImageAsset.sort_order).limit(1))
            if peer_asset is not None:
                peer_assets.append({
                    "asset_id": peer_asset.id,
                    "slot_key": peer_slot.slot_key,
                    "title": peer_slot.title,
                })
        owner_id = job.owner_id
        references = list(params.get("references") or [])[:image_studio.IMAGE_REFERENCE_MAX]
        render_state = image_studio._json(slot.render_json, {})
        visual_plan = render_state.get("visual_plan") if isinstance(render_state, dict) else {}
        slot_snapshot = {
            "slot_key": slot.slot_key,
            "title": slot.title,
            "template_id": slot.template_id,
            "template_name": slot.template_name,
            "variant": slot.variant,
            "size": slot.size,
            "compiled_prompt": slot.compiled_prompt,
            "visual_plan": visual_plan if isinstance(visual_plan, dict) else {},
        }
        style_lock = image_studio._json(project.style_lock_json, {})
        product = image_studio._json(project.product_json, {})
        project_params = image_studio._json(project.params_json, {})
        shot_sequence = project_params.get("shot_sequence") if isinstance(project_params.get("shot_sequence"), dict) else {}
        order_index = slot.order_index
        project_snapshot = {
            "conversion_driver": project_params.get("conversion_driver"),
            "product": product,
            "style_lock": style_lock,
            "copy_language": project_params.get("copy_language") or product.get("copy_language"),
            "text_render_mode": project_params.get("text_render_mode") or product.get("text_render_mode"),
            "reference_states": project_params.get("reference_states") or [],
            "shot_plan": {
                "category": (
                    shot_sequence.get("categories", [])[order_index]
                    if isinstance(shot_sequence.get("categories"), list)
                    and order_index < len(shot_sequence.get("categories") or [])
                    else ""
                ),
                "framing": (
                    shot_sequence.get("framing", [])[order_index]
                    if isinstance(shot_sequence.get("framing"), list)
                    and order_index < len(shot_sequence.get("framing") or [])
                    else ""
                ),
            },
        }
        asset_snapshots = [{
            "id": asset.id,
            "sort_order": asset.sort_order,
            "mime": asset.mime,
            "width": asset.width,
            "height": asset.height,
        } for asset in assets]

    reference_images = []
    for reference in references:
        try:
            reference_images.append(image_studio._load_image_upload(owner_id, reference))
        except image_studio.ImageStudioError:
            continue
    peer_images = []
    for peer in peer_assets:
        peer_item = image_studio.get_asset(peer["asset_id"], owner_id)
        if not peer_item:
            continue
        try:
            peer_content = image_studio.read_asset_bytes(peer_item)
        except Exception:  # noqa: BLE001 - 其他槽位临时不可读时不阻断本槽位质检
            continue
        if peer_content:
            peer_images.append({
                "slot_key": peer["slot_key"],
                "title": peer["title"],
                "content": peer_content,
            })

    reports = []
    vision_disabled_reason = ""
    identity_disabled_reason = ""
    for asset in asset_snapshots:
        item = image_studio.get_asset(asset["id"], owner_id)
        if not item:
            continue
        content = image_studio.read_asset_bytes(item)
        local = _local_asset_report(
            content,
            expected_size=item.get("size") or slot_snapshot["size"],
            slot_key=slot_snapshot["slot_key"],
            compiled_prompt=slot_snapshot["compiled_prompt"],
        )
        closest = None
        for peer in peer_images:
            distance = _visual_hash_distance(content, peer["content"])
            if distance is None or distance > 6:
                continue
            if closest is None or distance < closest[0]:
                closest = (distance, peer)
        if closest is not None:
            distance, peer = closest
            local["issues"].append({
                "code": "SET_COMPOSITION_SIMILAR",
                "severity": "warning",
                "message": f"与「{peer['title']}」的主体构图高度相似，建议调整姿态或镜头",
            })
            local["score"] = max(0, int(local.get("score", 100)) - 12)
        identity = None
        vision = None
        if reference_images:
            if channel_payload and not identity_disabled_reason:
                try:
                    with _VISION_SEMAPHORE:
                        identity = _identity_asset_report(
                            channel_payload,
                            settings,
                            generated_image={"mime": asset["mime"], "bytes": content},
                            reference_images=reference_images,
                            slot=slot_snapshot,
                        )
                except Exception as exc:  # noqa: BLE001 - 身份检测故障不阻断独立视觉质检
                    identity_disabled_reason = type(exc).__name__
                    logger.warning("电商商品身份检测降级：%s (%s)", job_id, type(exc).__name__)
            if identity is None:
                identity = {
                    "status": "unverified",
                    "verdict": "uncertain",
                    "confidence": 0,
                    "summary": "身份检测不可用",
                    "differences": [],
                }
        if channel_payload and not vision_disabled_reason:
            try:
                with _VISION_SEMAPHORE:
                    vision = _vision_asset_report(
                        channel_payload,
                        settings,
                        generated_image={"mime": asset["mime"], "bytes": content},
                        reference_images=reference_images,
                        slot=slot_snapshot,
                        project=project_snapshot,
                    )
            except Exception as exc:  # noqa: BLE001 - 视觉模型故障降级为本地检查
                vision_disabled_reason = type(exc).__name__
                logger.warning("电商视觉质检降级为本地检查：%s (%s)", job_id, type(exc).__name__)
        combined = _combine_asset_report(local, vision, identity)
        reports.append({
            "asset_id": asset["id"],
            "request_index": asset["sort_order"],
            **combined,
        })
    if not reports:
        return None
    status_order = {"passed": 0, "warning": 1, "failed": 2}
    worst = max(reports, key=lambda item: status_order[item["status"]])
    modes = {item["mode"] for item in reports}
    if any("vision" in mode for mode in modes):
        mode = "local+vision+identity" if any("identity" in mode for mode in modes) else "local+vision"
    elif any("identity" in mode for mode in modes):
        mode = "local+identity"
    else:
        mode = "local"
    issues = [
        {
            "asset_id": item["asset_id"],
            "request_index": item["request_index"],
            **issue,
        }
        for item in reports
        for issue in item["issues"]
    ][:12]
    identities = [
        item.get("identity")
        for item in reports
        if isinstance(item.get("identity"), dict)
    ]
    if any(item.get("status") == "failed" for item in identities):
        identity_status = "failed"
    elif any(item.get("status") == "uncertain" for item in identities):
        identity_status = "uncertain"
    elif any(item.get("status") == "passed" for item in identities):
        identity_status = "passed"
    else:
        identity_status = "unverified"
    return {
        "status": worst["status"],
        "score": min(item["score"] for item in reports),
        "mode": mode,
        "summary": worst["summary"],
        "issues": issues,
        "assets": reports,
        "metrics": [
            {
                "asset_id": item["asset_id"],
                "request_index": item["request_index"],
                **(item.get("metrics") or {}),
            }
            for item in reports
            if item.get("metrics")
        ],
        "identity_status": identity_status,
        "vision_note": (
            "视觉模型不可用，已完成本地规则检查"
            if vision_disabled_reason else ""
        ),
        "identity_note": (
            "身份检测模型不可用，未完成商品身份核验"
            if identity_disabled_reason else ""
        ),
        "checked_at": image_studio.now().isoformat(),
    }


def store_report(job_id: str, report: dict) -> None:
    with SessionLocal.begin() as session:
        job = session.get(ImageJob, job_id)
        if not job:
            return
        params = image_studio._json(job.params_json, {})
        slot = session.get(ImageEcomSlot, params.get("ecom_slot_id"))
        if not slot or slot.job_id != job_id:
            return
        render_spec = image_studio._json(slot.render_json, {})
        if not isinstance(render_spec, dict):
            render_spec = {}
        render_spec["qa"] = report
        slot.render_json = json.dumps(render_spec, ensure_ascii=False)
        slot.updated_at = image_studio.now()
    try:
        from app.services import image_ecom

        image_ecom.handle_adaptive_job_review(job_id)
    except Exception as exc:  # noqa: BLE001 - 流程推进失败不能覆盖已落库的质检结果
        logger.warning("电商逐张流程推进失败：%s (%s)", job_id, type(exc).__name__)
        try:
            from app.services import image_ecom

            image_ecom.handle_adaptive_job_failed(job_id, "自动审片异常，请重试当前图片。")
        except Exception as fallback_exc:  # noqa: BLE001 - 兜底失败仍保留原质检结果
            logger.warning("电商逐张流程异常兜底失败：%s (%s)", job_id, type(fallback_exc).__name__)


def run_job_now(job_id: str) -> Optional[dict]:
    """供测试和运维命令同步执行质检。"""
    report = evaluate_job(job_id)
    if report is not None:
        store_report(job_id, report)
    return report
