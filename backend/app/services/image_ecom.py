"""电商套图规划、提示词编译与项目编排。"""
from __future__ import annotations

import ast
import hashlib
import http.client
import io
import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import delete, func, select

from app.database import (
    AppSetting,
    ImageAsset,
    ImageChannel,
    ImageEcomAssistTask,
    ImageEcomProductArchive,
    ImageEcomProject,
    ImageEcomSlot,
    ImageEcomStylePreset,
    ImageJob,
    ImageJobBatch,
    SYSTEM_COMPANY_ID,
    SessionLocal,
)
from app.services import ecom_skill, image_brand_assets, image_studio, pi_agent

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "ecom_templates"
ECOM_SETTINGS_KEY = "image_ecom_settings"
ECOM_CHAT_DRAFT_KEY = "image_ecom_chat_draft"
ECOM_CHAT_SUMMARY_KEY = "image_ecom_chat_summary"
ECOM_AGENT_CONVERSATION_INDEX_KEY = "ecom_agent_conv"
ECOM_AGENT_CONVERSATION_KEY = "ecom_agent_conv_item"
ECOM_AGENT_CONVERSATION_LIMIT = 100
ECOM_SETTINGS_DEFAULTS = {
    "default_package_key": "full",
    "default_candidate_count": 1,
    "analysis_channel_id": "",
    "analysis_model": "",
    "vision_channel_id": "",
    "vision_model": "",
    "analysis_path": "chat/completions",
    "assistant_capabilities": {},
    "qa_enabled": True,
    "disabled_template_ids": [],
    "disabled_package_keys": [],
    "template_overrides": {},
    "custom_templates": [],
    "custom_packages": [],
    "platform_rules": {
        "Temu": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 4, "whitespace_pct": 20, "reserved_canvas": [1000, 1000], "reserved_zones": []},
        "Amazon": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 4, "whitespace_pct": 22, "reserved_canvas": [1000, 1000], "reserved_zones": []},
        "Shopify": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 5, "whitespace_pct": 20, "reserved_canvas": [1000, 1000], "reserved_zones": []},
        "社媒内容": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 6, "whitespace_pct": 18, "reserved_canvas": [1000, 1000], "reserved_zones": []},
        "国内电商": {
            "hero_size": "1:1",
            "detail_size": "3:4",
            "safe_margin_pct": 4,
            "whitespace_pct": 45,
            "reserved_canvas": [1000, 1000],
            "reserved_zones": [
                {
                    "id": "platform-price-top-center",
                    "name": "平台价格叠加区",
                    "section": "hero",
                    "position": "top_center",
                    "x": 400,
                    "y": 0,
                    "width": 200,
                    "height": 100,
                    "kind": "platform",
                },
                {
                    "id": "brand-logo-top-left",
                    "name": "Logo 区",
                    "section": "hero",
                    "position": "top_left",
                    "x": 0,
                    "y": 0,
                    "width": 200,
                    "height": 100,
                    "kind": "logo",
                },
            ],
        },
        "通用电商": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 4, "whitespace_pct": 20, "reserved_canvas": [1000, 1000], "reserved_zones": []},
    },
}
ECOM_AI_TIMEOUT_SECONDS = 90
ECOM_AI_TOTAL_TIMEOUT_SECONDS = 120
ECOM_AI_VISION_MAX_TOKENS = 800
ECOM_AI_RESPONSE_MAX_BYTES = 2 * 1024 * 1024
ECOM_AI_IMAGE_MAX_SIDE = 1024
ECOM_AI_IMAGE_QUALITY = 80
ECOM_AI_IMAGE_MAX_COUNT = image_studio.IMAGE_REFERENCE_MAX
ECOM_AI_DEFAULT_MAX_TOKENS = 1600
ECOM_AI_ANALYZE_MAX_TOKENS = 2400
ECOM_AI_BLUEPRINT_MAX_TOKENS = 4096
ECOM_AI_PLAN_MAX_TOKENS = 4096
ECOM_AI_PLAN_SLOTS_PER_BATCH = 3
ECOM_PROMPT_TARGET_MAX = 6000
ECOM_FINAL_PROMPT_TARGET_MAX = 4200
ECOM_FINAL_PROMPT_TEXT_MAX = 4800
ECOM_WORKFLOW_MODES = {"batch", "step", "auto"}
ECOM_WORKFLOW_DEFAULT_MAX_RETRIES = 2
ECOM_WORKFLOW_REVIEW_MAX_TOKENS = 1800
ECOM_WORKFLOW_REPLAN_MAX_TOKENS = 3200
ECOM_WORKFLOW_DEFAULT_MAX_REPLANS = 1
ECOM_CHAT_AGENT_MAX_ITERATIONS = 3
ECOM_CHAT_HISTORY_LIMIT = 80
ECOM_CHAT_HISTORY_ITEM_MAX = 2000
ECOM_CHAT_HISTORY_STORAGE_LIMIT = 300
ECOM_CHAT_PRESENTATION_MAX_BYTES = 180_000
ECOM_CHAT_STATE_MAX_BYTES = 500_000
ECOM_CHAT_ACTIVE_WINDOW = 40
ECOM_CHAT_SUMMARY_BATCH = 20
ECOM_CHAT_SUMMARY_MAX = 6000
ECOM_CHAT_MESSAGE_MAX = 2000
ECOM_CHAT_AGENT_REPLY_MAX = 6000
ECOM_CHAT_AGENT_IMAGE_WAIT_SECONDS = 180
_VISUAL_PLAN_PROMPT_MODES = {"compiled", "direct"}
_ADAPTIVE_RETRY_CODES = frozenset({
    "CAMERA_ANGLE_MISMATCH",
    "COMPOSITION_SUBJECT_RATIO",
    "COMPOSITION_WHITESPACE_LOW",
    "FORBIDDEN_CTA",
    "INVENTED_CLAIM",
    "PRODUCT_IDENTITY_MISMATCH",
    "PRODUCT_IDENTITY_UNCERTAIN",
    "RESERVED_ZONE_OCCUPIED",
    "SET_COMPOSITION_SIMILAR",
    "STYLE_LOCK_DRIFT",
    "SUBJECT_CLIPPED",
    "TEMPLATE_STRUCTURE_MISMATCH",
    "TEXT_COPY_MISMATCH",
    "TEXT_UNREADABLE",
})
_ADAPTIVE_RECOVERY_RUNNING: set[str] = set()
_ADAPTIVE_RECOVERY_LOCK = threading.Lock()
ECOM_ASSIST_TASK_RETENTION = timedelta(hours=1)
ECOM_ASSIST_TASK_CONCURRENCY = 4
ECOM_ASSIST_TASK_EVENT_LOG_LIMIT = 1000
_ASSIST_TASK_SEMAPHORE = threading.BoundedSemaphore(ECOM_ASSIST_TASK_CONCURRENCY)
_ASSIST_TASK_STREAM_LOCK = threading.Lock()
_ASSIST_TASK_STREAM_TEXT: dict[str, str] = {}
_ASSIST_TASK_CANCEL_EVENTS: dict[str, threading.Event] = {}
_ASSIST_TASK_EVENT_SEQ: dict[str, int] = {}
_ASSIST_TASK_HEARTBEAT: dict[str, object] = {}
_ASSIST_TASK_EVENT_LOG: dict[str, list[dict]] = {}
_AGENT_GENERATION_LOCK = threading.Lock()
_AGENT_GENERATION_PENDING: dict[str, dict] = {}
_AGENT_GENERATION_LIMIT = 400
_HIDDEN_AGENT_PROGRESS_TOOLS = {"get_template", "generate_image"}
QUALITY_LEARNING_MIN_RUNS = 3
MODULE_LABELS = {"hero": "主图", "detail": "详情页", "marketing": "营销图"}
TEMPLATE_GROUPS = {
    "hero-image": ("hero",),
    "lifestyle-scene": ("hero", "detail"),
    "flat-lay": ("hero",),
    "detail-macro": ("hero", "detail"),
    "poster-banner": ("hero", "marketing"),
    "social-media": ("marketing",),
    "ugc-style": ("hero", "marketing"),
    "model-showcase": ("hero",),
    "before-after": ("hero", "detail"),
    "packaging": ("hero", "detail"),
    "infographic": ("detail",),
    "creative-concept": ("hero", "marketing"),
    "size-spec": ("detail",),
    "multi-product": ("hero", "detail"),
    "livestream": ("marketing",),
    "try-on-virtual": ("hero", "detail"),
    "exploded-view": ("hero", "detail"),
    "ghost-mannequin": ("hero",),
    "multi-angle-grid": ("hero", "detail"),
    "magazine-editorial": ("marketing",),
    "seasonal-campaign": ("marketing",),
    "luxury-atmospherics": ("marketing",),
    "device-mockup": ("marketing",),
    "storefront": ("marketing",),
    "sports-campaign": ("marketing",),
}

_HERO_SLOTS = (
    {"slot_key": "hero-01", "title": "白底主图", "template_id": "hero-image", "variant": "", "size": "1:1"},
    {"slot_key": "hero-02", "title": "细节卖点", "template_id": "detail-macro", "variant": "texture", "size": "1:1"},
    {"slot_key": "hero-03", "title": "场景主图", "template_id": "lifestyle-scene", "variant": "morning", "size": "1:1"},
    {"slot_key": "hero-04", "title": "差异化对比", "template_id": "before-after", "variant": "simple", "size": "1:1"},
    {"slot_key": "hero-05", "title": "促销转化", "template_id": "poster-banner", "variant": "minimal", "size": "1:1"},
)
_DETAIL_SLOTS = (
    {"slot_key": "detail-01", "title": "首屏承接", "template_id": "hero-image", "variant": "fresh", "size": "3:4"},
    {"slot_key": "detail-02", "title": "痛点对比", "template_id": "before-after", "variant": "simple", "size": "3:4"},
    {"slot_key": "detail-03", "title": "核心机制", "template_id": "detail-macro", "variant": "texture", "size": "3:4"},
    {"slot_key": "detail-04", "title": "核心利益", "template_id": "infographic", "variant": "feature-grid", "size": "3:4"},
    {"slot_key": "detail-05", "title": "使用步骤", "template_id": "size-spec", "variant": "technical", "size": "3:4"},
    {"slot_key": "detail-06", "title": "场景覆盖", "template_id": "lifestyle-scene", "variant": "cozy", "size": "3:4"},
    {"slot_key": "detail-07", "title": "工艺与信任", "template_id": "detail-macro", "variant": "craftsmanship", "size": "3:4"},
    {"slot_key": "detail-08", "title": "收尾转化", "template_id": "poster-banner", "variant": "minimal", "size": "3:4"},
)
PACKAGES = {
    "hero": {"name": "主图速成", "description": "5 张核心商品主图", "slots": _HERO_SLOTS},
    "detail": {"name": "详情页方案", "description": "8 张商品详情页模块", "slots": _DETAIL_SLOTS},
    "full": {"name": "完整套图", "description": "5 张主图 + 8 张详情页", "slots": _HERO_SLOTS + _DETAIL_SLOTS},
    "custom": {"name": "自定义套图", "description": "从模板库自由组合", "slots": ()},
}
SLOT_TEMPLATE_LABELS = {
    "hero-01": "纯白底 Packshot",
    "hero-02": "细节微距图",
    "hero-03": "场景化生活图",
    "hero-04": "普通方案/本产品对比图",
    "hero-05": "促销转化海报",
    "detail-01": "首屏承接信息图",
    "detail-02": "痛点对比图",
    "detail-03": "核心机制解析图",
    "detail-04": "核心利益信息图",
    "detail-05": "使用步骤图",
    "detail-06": "场景覆盖信息图",
    "detail-07": "工艺与信任图",
    "detail-08": "收尾展示图",
}

SLOT_PROFILES = {
    "hero-01": {
        "category": "front",
        "shot": "eye-level slight 3/4 front view showing the complete product silhouette",
        "background_mode": "white",
        "directive": (
            "Premium e-commerce hero packshot. The exact product from the reference image, photographed at a slight 3/4 angle showing the full product. "
            "Replace the reference background completely with a seamless pure white {bg} studio sweep. The product occupies 38% of the frame, centered, with at least 45% clean whitespace. "
            "Soft diffused daylight from the upper left, subtle natural contact shadow. No props, no hands, no gradient, no scenery, no environmental context."
        ),
        "negative": "original reference background, kitchen, table, props, gradient background, environmental scene",
    },
    "hero-02": {
        "category": "macro",
        "shot": "clean 90-degree side-profile macro close-up on a genuine product detail",
        "background_mode": "light",
        "directive": (
            "Pure product photography close-up, absolutely textless. The same exact product from the reference image, photographed from a clean side profile. "
            "Tight macro zoom on the most distinctive real material, texture, joint or construction detail of this same product; the detail occupies about 50% of the frame. "
            "Clean studio background {bg}, soft directional side lighting revealing genuine surface texture, shallow depth of field."
        ),
        "negative": "different object, substitute object, icons, infographic elements, graphic overlay",
    },
    "hero-03": {
        "category": "scene",
        "shot": "eye-level lifestyle view with the product recognizable at natural scale",
        "background_mode": "scene",
        "directive": (
            "Photorealistic lifestyle scene. Place the exact product from the reference image in a natural use setting on a warm tabletop with one or two restrained, relevant props. "
            "This scene must be visually distinct from the white hero image and from every infographic panel: show an actual environment, background depth and realistic contextual light. "
            "Medium product framing with the product occupying about 35–38% of the frame and at least 35% breathing space. Warm natural window light, commercial lifestyle photography. No people."
        ),
    },
    "hero-05": {
        "category": "front",
        "shot": "commercial campaign hero with a clear product stage and generous negative space",
        "background_mode": "dark",
        "layout": "poster",
        "content_fields": ("headline_text", "subtitle_text", "price_info"),
        "directive": (
            "Promotional closing hero on a deep brand-dark {bg} background. Center the exact product from the reference image, occupying 35% of the frame, with refined warm rim lighting from the upper left. "
            "No kitchen, tabletop or lifestyle scene. Keep the bottom 30% calm and uncluttered for a fixed copy panel; generous whitespace and a premium campaign mood. "
            "No props, no clutter."
        ),
        "directive_no_copy": (
            "Promotional campaign hero on a deep brand-dark {bg} background. Center the exact product from the reference image, occupying 42% of the frame, "
            "with refined warm rim lighting from the upper left. Clean studio presentation, no kitchen or lifestyle scene, no props, generous whitespace."
        ),
        "directive_ai": (
            "Premium promotional poster on a deep brand-dark {bg} background. Center the exact product from the reference image, occupying 35% of the frame, "
            "with refined warm rim lighting from the upper left. Place the provided headline and subtitle in clean high-contrast modern typography. "
            "Generous whitespace, balanced hierarchy, no CTA button, no props or clutter, and render only the provided copy."
        ),
    },
    "detail-01": {
        "category": "front",
        "shot": "front three-quarter opening infographic product view",
        "background_mode": "light",
        "layout": "infographic",
        "content_fields": ("headline_text", "subtitle_text", "feature_list"),
        "directive": (
            "E-commerce infographic opening-screen base image on a clean light {bg} background. Center the exact product from the reference image at a slight 3/4 angle, occupying 38% of the frame. "
            "Reserve the top 20% and bottom 24% as calm, uncluttered panels for fixed headline and benefit badges. Keep a clear central product stage with generous whitespace. "
            "Keep graphic regions clean and minimal."
        ),
        "directive_no_copy": (
            "E-commerce opening product hero on a clean light {bg} background. Center the exact product from the reference image at a slight 3/4 angle, "
            "occupying 42% of the frame, with a clean minimal studio stage and generous whitespace."
        ),
        "directive_ai": (
            "E-commerce infographic opening screen on a clean light {bg} background. Top: the provided headline in dark modern typography. "
            "Center: the exact product from the reference image at a slight 3/4 angle, occupying 38% of the frame. "
            "Arrange four thin-line feature icons with the provided short labels around the product, two on each side, using the same restrained accent color and rounded label style. "
            "Airy premium editorial layout with generous whitespace, no dense body text and no extra copy."
        ),
    },
    "detail-03": {
        "category": "top",
        "shot": "high 45-degree overhead angle looking down at visible construction details",
        "background_mode": "light",
        "layout": "infographic",
        "presentation": "callouts",
        "content_fields": ("headline_text", "subtitle_text", "feature_list"),
        "directive": (
            "E-commerce mechanism-explanation base image on {bg}. Show the exact product from a high 45-degree angle looking down, occupying 42% of the frame, with sharp focus on genuinely visible construction, functional or surface details. "
            "Add one or two circular magnified detail insets connected by thin leader lines to genuinely visible components, such as the lid latch, seal seam or joint; never invent internal parts. "
            "Reserve top 20% and bottom 26% for fixed headline and mechanism callouts. "
            "Clean technical art direction."
        ),
        "directive_no_copy": (
            "E-commerce mechanism-explanation visual on {bg}. Show the exact product from a high 45-degree angle looking down in the center-left area, occupying 42% of the frame. "
            "Add two circular magnified detail insets connected by thin leader lines to genuinely visible components such as the lid latch and seal seam; show only construction details supported by the reference image and never invent internal parts. "
            "Clean technical infographic art direction with balanced whitespace and no empty header or footer panels."
        ),
        "directive_ai": (
            "E-commerce mechanism-explanation infographic on a clean light {bg} background. Top: the provided headline in dark typography. "
            "Center-left: the exact product from the reference image at a high 45-degree angle, occupying 42% of the frame. "
            "Add two circular magnified detail insets connected by thin leader lines to genuinely visible components, each paired with one of the provided short callout labels in a rounded label. "
            "Clean technical editorial layout, generous whitespace, no invented internal parts and no extra text."
        ),
        "negative": "invented internal components, imaginary mechanism, unsupported cutaway",
    },
    "detail-04": {
        "category": "top",
        "shot": "true elevated overhead product view with generous negative space",
        "background_mode": "light",
        "layout": "benefits",
        "content_fields": ("headline_text", "subtitle_text", "feature_list"),
        "directive": (
            "E-commerce benefits infographic base on {bg}. Place the exact product from the reference image on the left 58% of the canvas, photographed from a true 55–60 degree elevated overhead angle with the top surface clearly visible, occupying about 35% of the frame. "
            "Keep the right 38% as a calm, uniform empty panel reserved for fixed benefit rows. Clean two-column hierarchy, at least 48% whitespace, soft studio lighting. "
            "Do not center the product; keep the right panel calm and uniform."
        ),
        "directive_no_copy": (
            "E-commerce overhead benefits hero on {bg}. Photograph the exact product from the reference image from a true 55–60 degree elevated overhead angle with the top surface clearly visible, placed center-left and occupying 40% of the frame. "
            "Clean hard floor shadow, balanced single-subject composition, generous whitespace and soft studio lighting. "
            "Do not use an eye-level front view, window-light stripes or a plain centered front packshot."
        ),
        "directive_ai": (
            "E-commerce benefits infographic on a clean light {bg} background. Left: the exact product from the reference image at a true 55–60 degree elevated overhead angle, occupying 35% of the frame. "
            "Right: the provided headline in dark typography above stacked rounded white benefit cards, each with a thin-line icon and one provided short benefit label. "
            "Clean two-column hierarchy, dark text, one restrained accent color, generous whitespace and no extra copy."
        ),
    },
    "detail-05": {
        "category": "low",
        "shot": "low-angle final-result product view in the center-right area",
        "background_mode": "light",
        "layout": "steps",
        "content_fields": ("headline_text", "subtitle_text", "usage_steps"),
        "directive": (
            "E-commerce usage-guide base image on {bg}. Show the exact product from the reference image as the final finished result in a low-angle hero view, occupying about 28% of the frame in the center-right area. "
            "Reserve the top 16% for a fixed headline and the bottom 28% as an uncluttered panel for fixed numbered steps. No hands."
        ),
        "directive_no_copy": (
            "E-commerce usage-guide hero on {bg}. Show the exact product from the reference image as the final finished result in a dynamic low-angle hero view, "
            "occupying about 34% of the frame in the center-right area, with generous whitespace and soft studio lighting on a clean seamless studio surface. "
            "No hands, no plants, no window, no props and no lifestyle environment."
        ),
        "directive_ai": (
            "E-commerce usage-guide infographic on a clean light {bg} background. Top: the provided headline in dark typography. "
            "Middle: a clean horizontal timeline of numbered accent circles with the provided short step labels and minimal thin-line illustrations. "
            "Bottom-right: the exact product from the reference image in a low-angle finished-result view, occupying 25% of the frame. "
            "Airy editorial layout, generous whitespace, no hands and no extra text."
        ),
    },
    "detail-06": {
        "category": "scene",
        "shot": "three equal vertical scene cards showing the same product in three distinct environments",
        "background_mode": "scene",
        "layout": "coverage",
        "content_fields": ("headline_text", "subtitle_text"),
        "labels_en": ["Home", "Work", "Outdoors"],
        "labels_zh": ["居家", "办公", "户外"],
        "directive": (
            "E-commerce scene-coverage base image presented as a clean three-panel triptych. Create three equal vertical rounded scene cards in one row, each showing the same exact reference product at about 25% scale in a different use environment: "
            "one setting for {scene_1}, one for {scene_2} and one for {scene_3}, each visually appropriate to the product. Maintain consistent product identity, consistent camera scale and soft natural lighting across all three cards. "
            "Reserve the top 20% for a fixed headline and the bottom 22% for three fixed coverage labels."
        ),
        "directive_no_copy": (
            "E-commerce scene-coverage infographic base on {bg}. Create three equal vertical rounded scene cards filling the main canvas in one row, each showing the same exact reference product at about 25% scale in a different environment: "
            "one setting for {scene_1}, one for {scene_2} and one for {scene_3}, each visually appropriate to the product. Keep product identity, camera scale and soft natural lighting consistent across all three cards. "
            "Reserve only the bottom 22% for three fixed scene labels. Keep the top edge clean and open; do not draw a top header box, benefit badges, icons or extra panels."
        ),
        "directive_ai": (
            "E-commerce scene-coverage infographic on a clean light neutral background. Top: the provided headline in dark typography. "
            "Create three equal vertical rounded photo cards in one row, each showing the exact same reference product at about 25% scale in an environment matching {scene_1}, {scene_2} and {scene_3}. "
            "Place the three provided short scene labels beneath the cards in consistent rounded labels. Keep product identity and scale consistent, use soft natural lighting, generous whitespace and no extra text."
        ),
    },
    "detail-07": {
        "category": "macro",
        "shot": "extreme macro craft-detail view with clear negative space",
        "background_mode": "light",
        "layout": "benefits",
        "presentation": "badges",
        "content_fields": ("headline_text", "subtitle_text", "feature_list"),
        "directive": (
            "E-commerce trust and craftsmanship base image on {bg}. Left 58% of the frame: an extreme macro of the product body material, surface finish, seam or construction detail of the exact reference product, avoiding a repeated lid-button close-up; detail occupying about 45% of the canvas with shallow depth of field. "
            "Right 38%: a calm uniform empty panel reserved for fixed trust badges. Premium studio lighting, clean composition. No fake certifications or badges."
        ),
        "directive_no_copy": (
            "E-commerce material craftsmanship macro on {bg}. Center an extreme macro of the body material, surface finish, grain, seam or collar detail of the exact reference product, "
            "with the detail occupying about 45% of the frame, shallow depth of field and premium studio lighting. Focus on the body material and construction below the lid; do not repeat the lid latch close-up used by the mechanism slot. Balanced single-subject composition."
        ),
        "directive_ai": (
            "E-commerce craftsmanship and trust infographic on a clean light {bg} background. Left: an extreme macro of the exact product's body material, seam, finish or construction detail, occupying 45% of the frame with shallow depth of field; avoid repeating the mechanism close-up. "
            "Right: the provided headline above stacked rounded white trust badges, each with a thin-line icon and one provided short label. "
            "Warm neutral studio lighting, dark text, one restrained accent color, generous whitespace, no fake certifications and no extra text."
        ),
        "negative": "fake certification, invented badge, unsupported quality claim",
    },
    "detail-08": {
        "category": "front",
        "shot": "closing campaign product hero with deliberate negative space for headline and labels",
        "background_mode": "dark",
        "layout": "poster",
        "presentation": "closing",
        "content_fields": ("headline_text", "subtitle_text", "price_info"),
        "directive": (
            "E-commerce closing campaign base image on a deep brand-dark {bg} background. Center the exact product from the reference image, occupying about 32% of the frame, with warm rim lighting and premium contrast. "
            "Reserve the top 16% for a fixed headline and the bottom 24% as a calm area for benefit labels. No CTA button, no props, no environment clutter, generous whitespace."
        ),
        "directive_no_copy": (
            "E-commerce closing campaign hero on a deep brand-dark {bg} background. Place the exact product from the reference image slightly left of center, occupying about 38% of the frame, "
            "with strong warm rim lighting from the upper left and open negative space on the right. No props, no environment clutter, generous whitespace."
        ),
        "directive_ai": (
            "Closing campaign poster on a deep brand-dark {bg} background. Top: the provided headline in light typography. "
            "Center: the exact product from the reference image, occupying 32% of the frame, with warm rim lighting and premium contrast. "
            "Below the product: the provided short benefit labels in rounded chips. "
            "Editorial commercial layout, generous whitespace, no CTA button, no props, no logos and no extra copy."
        ),
    },
}

_SLOT_PROFILE_TEMPLATE_IDS = {
    "hero-01": "hero-image",
    "hero-02": "detail-macro",
    "hero-03": "lifestyle-scene",
    "hero-05": "poster-banner",
    "detail-01": "hero-image",
    "detail-03": "detail-macro",
    "detail-04": "infographic",
    "detail-05": "size-spec",
    "detail-06": "lifestyle-scene",
    "detail-07": "detail-macro",
    "detail-08": "poster-banner",
}


def _active_slot_profile(slot_key: str, template_id: str) -> Optional[dict]:
    """固定槽位画面指令只在槽位仍使用其原始模板时生效。"""
    if _SLOT_PROFILE_TEMPLATE_IDS.get(slot_key) != template_id:
        return None
    return SLOT_PROFILES.get(slot_key)


def _package_slots(
    package_key: str,
    enabled_template_ids: Optional[set[str]] = None,
    packages: Optional[dict[str, dict]] = None,
) -> list[dict]:
    package = (packages or _effective_packages(_current_ecom_settings())).get(package_key)
    if package is None or package_key == "custom":
        return []
    return [
        {
            **slot,
            "section": slot.get("section") or (
                "hero" if slot["slot_key"].startswith("hero") else "detail"
            ),
        }
        for slot in package["slots"]
        if enabled_template_ids is None or slot["template_id"] in enabled_template_ids
    ]


DEFAULT_STYLE_LOCK = {
    "visual_direction": "premium commercial e-commerce visual system",
    "palette": ["#FFFFFF", "#2D2D2D", "#E5E7EB"],
    "color_temperature": "neutral studio lighting with consistent warm and cool balance",
    "lighting": "soft diffused commercial lighting, natural shadows",
    "background": "clean commercial product setting",
    "typography": "clean modern typography with high legibility",
    "layout_system": "rounded information panels, clear hierarchy and generous whitespace",
    "icon_system": "consistent thin-line icons with restrained accent color",
    "product_presentation": "stable product scale, placement, silhouette, material and color",
    "camera": "professional commercial product photography",
    "negative": "watermark, fake logo, distorted product, duplicate product, extra text",
}
CONVERSION_DRIVER_OPTIONS = (
    {"key": "auto", "label": "自动判断"},
    {"key": "visual", "label": "视觉驱动"},
    {"key": "pain", "label": "痛点驱动"},
    {"key": "emotion", "label": "情感价值"},
)
CONVERSION_DRIVER_KEYS = {item["key"] for item in CONVERSION_DRIVER_OPTIONS}
_PAIN_DRIVER_TERMS = (
    "痛点", "问题", "解决", "省时", "省力", "节省", "效率", "防漏", "防水",
    "防摔", "防滑", "保护", "安全", "耐用", "清洁", "收纳", "便携", "折叠",
    "避震", "缓解", "舒适", "无负担", "免安装", "一键",
)
_EMOTION_DRIVER_TERMS = (
    "礼物", "礼盒", "纪念", "情侣", "生日", "节日", "治愈", "氛围", "装饰",
    "收藏", "时尚", "身份", "优雅", "高级", "品味", "陪伴", "惊喜", "个性",
    "浪漫", "专属", "仪式感",
)
CROSS_BORDER_PLATFORMS = {"temu", "amazon", "shopify", "跨境电商", "跨境电商平台"}
ECOM_PLATFORMS = ("Temu", "Amazon", "Shopify", "社媒内容", "通用电商")
COPY_LANGUAGE_OPTIONS = (
    {"key": "auto", "label": "跟随平台"},
    {"key": "en", "label": "English"},
    {"key": "zh", "label": "简体中文"},
    {"key": "none", "label": "无文字"},
)
COPY_LANGUAGE_KEYS = {item["key"] for item in COPY_LANGUAGE_OPTIONS}
TEXT_RENDER_MODES = {"overlay", "ai"}
DYNAMIC_TEMPLATE_ID = "ai-dynamic"
DYNAMIC_TEMPLATE_NAME = "AI 动态结构"
OVERLAY_LAYOUTS = {
    "poster-banner": "poster",
    "before-after": "comparison",
    "infographic": "infographic",
    "size-spec": "dimensions",
    "social-media": "social",
}
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
EXACT_COPY_CONTEXT_KEYS = {
    "headline", "headline_text", "subtitle", "subtitle_text", "cta", "cta_text",
    "price", "price_info", "feature_list", "f1", "f2", "f3", "f4", "data_points",
    "usage_steps", "size_annotations", "measurements", "before", "after",
    "before_description", "after_description", "before_state", "after_state",
}


def _text(value: object, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _plain_text(value: object, limit: int) -> str:
    return _text(value, limit).strip("「」『』\"'“”").strip()[:limit]


def _has_cjk(value: str) -> bool:
    return bool(_CJK_RE.search(value or ""))


def _chinese_project_title(value: object, product_name: str) -> str:
    title = _plain_text(value, 160)
    if title and _has_cjk(title):
        return title
    name = _plain_text(product_name, 120) or "商品"
    return f"{name} · 电商套图"


def _resolve_copy_language(value: object, platform: str) -> str:
    selected = _text(value, 16).lower() or "auto"
    if selected not in COPY_LANGUAGE_KEYS:
        selected = "auto"
    if selected == "auto":
        return "en" if _text(platform, 40).lower() in CROSS_BORDER_PLATFORMS else "zh"
    return selected


def _copy_text(
    value: object,
    fallback: str,
    language: str,
    *,
    allow_numeric: bool = False,
) -> str:
    if language == "none":
        return ""
    text = _plain_text(value, 500)
    if language == "en":
        if _has_cjk(text):
            return fallback
        latin = bool(re.search(r"[A-Za-z]", text))
        numeric = allow_numeric and bool(re.search(r"\d", text))
        return text if latin or numeric else fallback
    return text or fallback


def _copy_list(value: object, fallback: list[str], language: str) -> list[str]:
    if language == "none":
        return []
    items = _text_list(value, 8, 240)
    if language == "en":
        items = [item for item in items if not _has_cjk(item) and re.search(r"[A-Za-z]", item)]
    return items or list(fallback)


def _text_list(value: object, limit: int = 8, item_limit: int = 240) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[\n,，、]+", value)
    if not isinstance(value, list):
        return []
    return [text for item in value if (text := _text(item, item_limit))][:limit]


def _json(value: str, fallback):
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _normalize_platform_rules(value: object) -> dict:
    result = deepcopy(ECOM_SETTINGS_DEFAULTS["platform_rules"])
    if not isinstance(value, dict):
        return result
    for platform in ECOM_PLATFORMS:
        raw = value.get(platform)
        if not isinstance(raw, dict):
            continue
        for size_key in ("hero_size", "detail_size"):
            try:
                size = image_studio._normalize_size(raw.get(size_key))
                if size != "auto":
                    result[platform][size_key] = size
            except image_studio.ImageStudioError:
                pass
        for key, low, high in (("safe_margin_pct", 0, 15), ("whitespace_pct", 0, 50)):
            try:
                number = int(raw.get(key, result[platform][key]))
            except (TypeError, ValueError):
                number = result[platform][key]
            result[platform][key] = max(low, min(high, number))
        result[platform]["reserved_canvas"] = _normalize_reserved_canvas(raw.get("reserved_canvas"))
        result[platform]["reserved_zones"] = _normalize_reserved_zones(
            raw.get("reserved_zones"),
            result[platform]["reserved_canvas"],
        )
    return result


RESERVED_ZONE_SECTIONS = {"all", "hero", "detail", "marketing"}
RESERVED_ZONE_POSITIONS = {
    "top_left",
    "top_center",
    "top_right",
    "middle_left",
    "middle_right",
    "bottom_left",
    "bottom_center",
    "bottom_right",
}


def _normalize_reserved_canvas(value: object) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return [1000, 1000]
    try:
        width, height = (int(item) for item in value)
    except (TypeError, ValueError):
        return [1000, 1000]
    return [max(100, min(4096, width)), max(100, min(4096, height))]


def _normalize_reserved_zones(value: object, canvas: list[int]) -> list[dict]:
    if not isinstance(value, list):
        return []
    width, height = canvas
    result: list[dict] = []
    for index, raw in enumerate(value[:12]):
        if not isinstance(raw, dict):
            continue
        name = _text(raw.get("name"), 40) or f"预留区 {index + 1}"
        section = _text(raw.get("section"), 20).lower()
        if section not in RESERVED_ZONE_SECTIONS:
            section = "all"
        position = _text(raw.get("position"), 30).lower()
        if position not in RESERVED_ZONE_POSITIONS:
            position = "top_right"
        try:
            x = int(raw.get("x", 0))
            y = int(raw.get("y", 0))
            zone_width = int(raw.get("width", 0))
            zone_height = int(raw.get("height", 0))
        except (TypeError, ValueError):
            continue
        if zone_width < 8 or zone_height < 8:
            continue
        x = max(0, min(width - 1, x))
        y = max(0, min(height - 1, y))
        zone_width = min(zone_width, width - x)
        zone_height = min(zone_height, height - y)
        if zone_width < 8 or zone_height < 8:
            continue
        result.append(
            {
                "id": _text(raw.get("id"), 40) or f"zone-{index + 1}",
                "name": name,
                "section": section,
                "position": position,
                "x": x,
                "y": y,
                "width": zone_width,
                "height": zone_height,
                "kind": _text(raw.get("kind"), 20) or "ui",
            }
        )
    return result


def _matching_reserved_zones(value: object, section: str) -> list[dict]:
    if not isinstance(value, list):
        return []
    selected = {section, "all"} if section else {"all"}
    return [
        zone
        for zone in value
        if isinstance(zone, dict)
        and str(zone.get("section") or "all") in selected
    ]


def _template_slug(value: object, field: str = "模板 ID") -> str:
    slug = _text(value, 80).lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,79}", slug):
        raise image_studio.ImageStudioError(
            f"{field}只能包含小写字母、数字、连字符和下划线。",
            "IMAGE_ECOM_TEMPLATE_INVALID",
        )
    return slug


def _normalize_string_map(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        key: text
        for raw_key, raw_value in value.items()
        if (key := _text(raw_key, 80)) and (text := _text(raw_value, 4000))
    }


def _normalize_template_definition(
    value: object,
    template_id: str = "",
    base: Optional[dict] = None,
) -> dict:
    if value is not None and not isinstance(value, dict):
        raise image_studio.ImageStudioError("电商模板格式无效。", "IMAGE_ECOM_TEMPLATE_INVALID")
    merged = deepcopy(base or {})
    if isinstance(value, dict):
        merged.update(deepcopy(value))
    slug = _template_slug(template_id or merged.get("id"))
    name = _text(merged.get("name"), 120)
    if not name:
        raise image_studio.ImageStudioError("请填写模板名称。", "IMAGE_ECOM_TEMPLATE_NAME_REQUIRED")
    raw_groups = merged.get("groups")
    if not isinstance(raw_groups, list):
        raw_groups = list(TEMPLATE_GROUPS.get(slug, ("hero",)))
    groups = []
    for item in raw_groups:
        group = _text(item, 24)
        if group in {"hero", "detail", "marketing"} and group not in groups:
            groups.append(group)
    if not groups:
        groups = ["hero"]
    raw_prompt = merged.get("prompt_template")
    if not isinstance(raw_prompt, dict):
        raise image_studio.ImageStudioError("提示词模板格式无效。", "IMAGE_ECOM_TEMPLATE_PROMPT_INVALID")
    prompt_template: dict[str, str] = {}
    for raw_key, raw_value in raw_prompt.items():
        key = _text(raw_key, 80)
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            raise image_studio.ImageStudioError(
                f"提示词字段名无效：{key or '空字段'}。",
                "IMAGE_ECOM_TEMPLATE_PROMPT_INVALID",
            )
        text = _text(raw_value, 8000)
        if text:
            prompt_template[key] = text
    if not prompt_template:
        raise image_studio.ImageStudioError("请至少填写一个提示词字段。", "IMAGE_ECOM_TEMPLATE_PROMPT_INVALID")
    raw_variants = merged.get("variants") if isinstance(merged.get("variants"), dict) else {}
    variants: dict[str, dict] = {}
    for raw_key, raw_variant in raw_variants.items():
        key = _text(raw_key, 80)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise image_studio.ImageStudioError(
                f"模板变体名无效：{key or '空变体'}。",
                "IMAGE_ECOM_TEMPLATE_VARIANT_INVALID",
            )
        variant = raw_variant if isinstance(raw_variant, dict) else {}
        overrides = variant.get("overrides") if isinstance(variant.get("overrides"), dict) else {}
        variants[key] = {
            "description": _text(variant.get("description"), 160),
            "overrides": _normalize_string_map(overrides),
        }
    raw_structure = merged.get("structure_spec")
    structure_spec = (
        _normalize_structure_spec(raw_structure)
        if _structure_spec_has_content(raw_structure)
        else {}
    )
    return {
        "id": slug,
        "name": name,
        "groups": groups,
        "keywords": _text_list(merged.get("keywords"), 30, 80),
        "trigger_phrases": _text_list(merged.get("trigger_phrases"), 30, 160),
        "prompt_template": prompt_template,
        "defaults": _normalize_string_map(merged.get("defaults")),
        "variants": variants,
        "category_tips": _normalize_string_map(merged.get("category_tips")),
        "examples": _text_list(merged.get("examples"), 20, 4000),
        "anti_ai_tips": _text(merged.get("anti_ai_tips"), 4000),
        "supports_image_reference": merged.get("supports_image_reference", True) is not False,
        "structure_spec": structure_spec,
    }


def _template_version(template: dict) -> str:
    core = {
        key: template.get(key)
        for key in (
            "id", "name", "groups", "keywords", "trigger_phrases", "prompt_template",
            "defaults", "variants", "category_tips", "examples", "anti_ai_tips",
            "supports_image_reference", "structure_spec",
        )
    }
    encoded = json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:12]


@lru_cache(maxsize=1)
def _builtin_templates() -> dict[str, dict]:
    templates: dict[str, dict] = {}
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        value = _json(path.read_text(encoding="utf-8"), {})
        template_id = _text(value.get("id"), 80)
        if not template_id:
            continue
        value["groups"] = list(TEMPLATE_GROUPS.get(template_id, ("hero",)))
        try:
            normalized = _normalize_template_definition(value, template_id)
        except image_studio.ImageStudioError as exc:
            raise RuntimeError(f"电商模板文件无效：{path.name}") from exc
        normalized["version"] = _template_version(normalized)
        templates[template_id] = normalized
    if not templates:
        raise RuntimeError("电商模板目录为空")
    return templates


def _resolve_template_config(stored: dict, strict: bool = False) -> tuple[dict, list[dict], dict[str, dict]]:
    builtins = _builtin_templates()
    raw_overrides = stored.get("template_overrides") if isinstance(stored.get("template_overrides"), dict) else {}
    overrides: dict[str, dict] = {}
    for raw_id, raw_template in raw_overrides.items():
        try:
            template_id = _template_slug(raw_id)
            if template_id not in builtins:
                raise image_studio.ImageStudioError(
                    f"只能修改内置电商模板：{template_id}。",
                    "IMAGE_ECOM_TEMPLATE_INVALID",
                )
            normalized = _normalize_template_definition(
                raw_template,
                template_id,
                base=builtins[template_id],
            )
            if normalized != builtins[template_id]:
                overrides[template_id] = normalized
        except image_studio.ImageStudioError:
            if strict:
                raise
    raw_custom = stored.get("custom_templates") if isinstance(stored.get("custom_templates"), list) else []
    custom_templates: list[dict] = []
    seen_ids: set[str] = set()
    for raw_template in raw_custom:
        try:
            normalized = _normalize_template_definition(raw_template)
            template_id = normalized["id"]
            if template_id in builtins or template_id in seen_ids:
                raise image_studio.ImageStudioError(
                    f"电商模板 ID 已存在：{template_id}。",
                    "IMAGE_ECOM_TEMPLATE_ID_EXISTS",
                )
            custom_templates.append(normalized)
            seen_ids.add(template_id)
        except image_studio.ImageStudioError:
            if strict:
                raise
    effective: dict[str, dict] = {}
    for template_id, base in builtins.items():
        current = deepcopy(overrides.get(template_id, base))
        current["version"] = _template_version(current)
        current["_custom"] = False
        current["_overridden"] = template_id in overrides
        if _structure_spec_has_content(current.get("structure_spec")):
            current["_structure_spec"] = deepcopy(_normalize_structure_spec(current.get("structure_spec")))
        effective[template_id] = current
    for raw_template in custom_templates:
        current = deepcopy(raw_template)
        current["version"] = _template_version(current)
        current["_custom"] = True
        current["_overridden"] = False
        if _structure_spec_has_content(current.get("structure_spec")):
            current["_structure_spec"] = deepcopy(_normalize_structure_spec(current.get("structure_spec")))
        effective[current["id"]] = current
    return overrides, custom_templates, effective


def _normalize_custom_package(value: object, templates: dict[str, dict]) -> dict:
    if not isinstance(value, dict):
        raise image_studio.ImageStudioError("套图方案格式无效。", "IMAGE_ECOM_PACKAGE_INVALID")
    key = _template_slug(value.get("key"), "方案 ID")
    if key in PACKAGES or key == "custom":
        raise image_studio.ImageStudioError(f"套图方案 ID 与内置方案冲突：{key}。", "IMAGE_ECOM_PACKAGE_ID_EXISTS")
    name = _text(value.get("name"), 120)
    if not name:
        raise image_studio.ImageStudioError("请填写套图方案名称。", "IMAGE_ECOM_PACKAGE_NAME_REQUIRED")
    raw_slots = value.get("slots")
    if not isinstance(raw_slots, list) or not raw_slots:
        raise image_studio.ImageStudioError("套图方案至少需要一个槽位。", "IMAGE_ECOM_PACKAGE_EMPTY")
    if len(raw_slots) > 30:
        raise image_studio.ImageStudioError("单个套图方案最多包含 30 个槽位。", "IMAGE_ECOM_PACKAGE_LIMIT")
    slots: list[dict] = []
    seen_slot_keys: set[str] = set()
    for index, raw_slot in enumerate(raw_slots):
        if not isinstance(raw_slot, dict):
            raise image_studio.ImageStudioError("套图方案槽位格式无效。", "IMAGE_ECOM_PACKAGE_INVALID")
        template_id = _text(raw_slot.get("template_id"), 80)
        template = templates.get(template_id)
        if template is None:
            raise image_studio.ImageStudioError(f"套图方案引用了不存在的模板：{template_id or '空模板'}。", "IMAGE_ECOM_PACKAGE_TEMPLATE_INVALID")
        section = _text(raw_slot.get("section"), 24) or template["groups"][0]
        if section not in {"hero", "detail", "marketing"}:
            section = template["groups"][0]
        slot_key = _text(raw_slot.get("slot_key"), 80).lower() or f"{section}-pkg-{key}-{index + 1}"
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,79}", slot_key):
            raise image_studio.ImageStudioError(f"槽位 ID 无效：{slot_key}。", "IMAGE_ECOM_PACKAGE_SLOT_INVALID")
        if slot_key in seen_slot_keys:
            raise image_studio.ImageStudioError(f"套图方案中存在重复槽位：{slot_key}。", "IMAGE_ECOM_PACKAGE_SLOT_DUPLICATE")
        seen_slot_keys.add(slot_key)
        variant = _text(raw_slot.get("variant"), 80)
        if variant and variant not in (template.get("variants") or {}):
            raise image_studio.ImageStudioError(f"模板「{template['name']}」不存在变体：{variant}。", "IMAGE_ECOM_PACKAGE_VARIANT_INVALID")
        try:
            size = image_studio._normalize_size(
                raw_slot.get("size") or ("3:4" if section == "detail" else "1:1")
            )
        except image_studio.ImageStudioError as exc:
            raise image_studio.ImageStudioError("套图方案槽位画幅比例无效。", "IMAGE_ECOM_SIZE_INVALID") from exc
        slots.append({
            "slot_key": slot_key,
            "section": section,
            "title": _text(raw_slot.get("title"), 160) or template["name"],
            "template_id": template_id,
            "variant": variant,
            "size": size,
        })
    return {
        "key": key,
        "name": name,
        "description": _text(value.get("description"), 500),
        "slots": slots,
    }


def _normalize_custom_packages(
    value: object,
    templates: dict[str, dict],
    strict: bool = False,
) -> list[dict]:
    if not isinstance(value, list):
        if strict and value not in (None, []):
            raise image_studio.ImageStudioError("自定义套图方案格式无效。", "IMAGE_ECOM_PACKAGE_INVALID")
        return []
    if len(value) > 30:
        if strict:
            raise image_studio.ImageStudioError("自定义套图方案数量过多。", "IMAGE_ECOM_PACKAGE_LIMIT")
        value = value[:30]
    packages: list[dict] = []
    seen: set[str] = set()
    for raw_package in value:
        try:
            package = _normalize_custom_package(raw_package, templates)
            if package["key"] in seen:
                raise image_studio.ImageStudioError(f"套图方案 ID 重复：{package['key']}。", "IMAGE_ECOM_PACKAGE_ID_EXISTS")
            seen.add(package["key"])
            packages.append(package)
        except image_studio.ImageStudioError:
            if strict:
                raise
    return packages


def _build_package_map(custom_packages: list[dict]) -> dict[str, dict]:
    packages: dict[str, dict] = {}
    for key, value in PACKAGES.items():
        if key == "custom":
            continue
        packages[key] = {
            "name": value["name"],
            "description": value["description"],
            "slots": deepcopy(value["slots"]),
            "builtin": True,
        }
    for package in custom_packages:
        packages[package["key"]] = {**deepcopy(package), "builtin": False}
    return packages


def _normalize_disabled_package_keys(
    value: object,
    custom_packages: list[dict],
    strict: bool = False,
) -> list[str]:
    if not isinstance(value, list):
        if strict and value not in (None, []):
            raise image_studio.ImageStudioError("停用套图方案配置格式无效。", "IMAGE_ECOM_PACKAGE_SETTINGS_INVALID")
        return []
    valid = (set(PACKAGES) - {"custom"}) | {item["key"] for item in custom_packages}
    result: list[str] = []
    for raw_key in value:
        key = _text(raw_key, 64)
        if not key:
            continue
        if key not in valid:
            if strict:
                raise image_studio.ImageStudioError(f"停用了不存在的套图方案：{key}。", "IMAGE_ECOM_PACKAGE_INVALID")
            continue
        if key not in result:
            result.append(key)
    return result


def _effective_packages(settings: dict) -> dict[str, dict]:
    all_packages = _build_package_map(settings.get("custom_packages") or [])
    disabled = set(settings.get("disabled_package_keys") or [])
    effective = {
        key: value
        for key, value in all_packages.items()
        if key not in disabled
    }
    effective["custom"] = {
        "name": PACKAGES["custom"]["name"],
        "description": PACKAGES["custom"]["description"],
        "slots": [],
        "builtin": True,
    }
    return effective


def _validate_package_template_variants(
    template_id: str,
    template: dict,
    custom_packages: list[dict],
) -> None:
    for package in _build_package_map(custom_packages).values():
        for slot in package["slots"]:
            if slot["template_id"] != template_id:
                continue
            variant = _text(slot.get("variant"), 80)
            if variant and variant not in (template.get("variants") or {}):
                raise image_studio.ImageStudioError(
                    f"套图方案「{package['name']}」引用了不存在的模板变体「{variant}」。",
                    "IMAGE_ECOM_TEMPLATE_VARIANT_IN_USE",
                )


def _write_ecom_settings(session, settings: dict) -> None:
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, ECOM_SETTINGS_KEY))
    encoded = json.dumps(settings, ensure_ascii=False)
    if row is None:
        session.add(AppSetting(company_id=SYSTEM_COMPANY_ID, key=ECOM_SETTINGS_KEY, value=encoded))
    else:
        row.value, row.updated_at = encoded, image_studio.now()


def _read_ecom_settings(session) -> dict:
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, ECOM_SETTINGS_KEY))
    stored = _json(row.value, {}) if row else {}
    if not isinstance(stored, dict):
        stored = {}
    template_overrides, custom_templates, templates = _resolve_template_config(stored)
    raw_disabled = stored.get("disabled_template_ids")
    disabled_template_ids = [
        template_id
        for item in (raw_disabled if isinstance(raw_disabled, list) else [])
        if (template_id := _text(item, 80)) and template_id in templates
    ]
    disabled_template_ids = list(dict.fromkeys(disabled_template_ids))
    if len(disabled_template_ids) >= len(templates):
        disabled_template_ids = []
    try:
        analysis_path = image_studio._safe_channel_path(stored.get("analysis_path")) or ECOM_SETTINGS_DEFAULTS["analysis_path"]
    except image_studio.ImageStudioError:
        analysis_path = ECOM_SETTINGS_DEFAULTS["analysis_path"]
    try:
        default_candidate_count = int(stored.get("default_candidate_count", 1) or 1)
    except (TypeError, ValueError):
        default_candidate_count = 1
    custom_packages = _normalize_custom_packages(stored.get("custom_packages"), templates)
    disabled_package_keys = _normalize_disabled_package_keys(
        stored.get("disabled_package_keys"),
        custom_packages,
    )
    stored_capabilities = (
        stored.get("assistant_capabilities")
        if isinstance(stored.get("assistant_capabilities"), dict)
        else {}
    )
    settings = {
        "default_package_key": _text(stored.get("default_package_key"), 64),
        "default_candidate_count": max(1, min(image_studio.IMAGE_COUNT_MAX, default_candidate_count)),
        "analysis_channel_id": _text(stored.get("analysis_channel_id"), 64),
        "analysis_model": _text(stored.get("analysis_model"), 200),
        "vision_channel_id": _text(stored.get("vision_channel_id"), 64),
        "vision_model": _text(stored.get("vision_model"), 200),
        "analysis_path": analysis_path,
        "assistant_capabilities": {
            key: bool(value)
            for key, value in stored_capabilities.items()
            if key in {"tools", "vision", "stream"} and isinstance(value, bool)
        },
        "qa_enabled": stored.get("qa_enabled", True) is not False,
        "disabled_template_ids": disabled_template_ids,
        "disabled_package_keys": disabled_package_keys,
        "template_overrides": template_overrides,
        "custom_templates": custom_templates,
        "custom_packages": custom_packages,
        "platform_rules": _normalize_platform_rules(stored.get("platform_rules")),
    }
    enabled_template_ids = set(templates) - set(disabled_template_ids)
    packages = _effective_packages(settings)
    available_keys = [
        key for key, package in packages.items()
        if key != "custom" and _package_slots(key, enabled_template_ids, packages)
    ]
    if not available_keys:
        settings["disabled_package_keys"] = []
        packages = _effective_packages(settings)
        available_keys = [
            key for key, package in packages.items()
            if key != "custom" and _package_slots(key, enabled_template_ids, packages)
        ]
    default_package_key = settings["default_package_key"]
    if default_package_key not in available_keys:
        default_package_key = (
            ECOM_SETTINGS_DEFAULTS["default_package_key"]
            if ECOM_SETTINGS_DEFAULTS["default_package_key"] in available_keys
            else available_keys[0] if available_keys else "full"
        )
    settings["default_package_key"] = default_package_key
    return settings


def _assistant_state(session, settings: dict) -> tuple[dict, Optional[ImageChannel]]:
    channel_id = settings.get("analysis_channel_id", "")
    model = settings.get("analysis_model", "")
    channel = session.get(ImageChannel, channel_id) if channel_id else None
    reason = ""
    if not channel_id or not model:
        reason = "管理员尚未配置电商策划模型。"
    elif channel is None:
        reason = "电商策划模型绑定的渠道已不存在。"
    elif not channel.enabled:
        reason = "电商策划模型绑定的渠道已停用。"
    elif channel.provider not in {"fake", "openai-compatible"}:
        reason = "当前渠道类型不支持电商策划。"
    elif channel.provider != "fake" and (
        not channel.base_url
        or (channel.protocol or "openai") == "stable-diffusion"
    ):
        reason = "电商策划模型需要 OpenAI 兼容渠道。"
    try:
        skill_state = {"available": True, **ecom_skill.metadata()}
    except (OSError, ValueError) as exc:
        skill_state = {
            "available": False,
            "error": str(exc)[:240],
        }
    return (
        {
            "configured": not reason,
            "reason": reason,
            "model": model,
            "vision_channel_id": settings.get("vision_channel_id", ""),
            "vision_model": settings.get("vision_model") or model,
            "capabilities": dict(settings.get("assistant_capabilities") or {}),
            "runtime": "pi",
            "pi_available": pi_agent.available(),
            "skill": skill_state,
        },
        channel,
    )


def _assistant_channel_payload(channel: ImageChannel) -> dict:
    try:
        api_key = (
            image_studio.credential_cipher.decrypt(channel.api_key_ciphertext)
            if channel.api_key_ciphertext
            else ""
        )
    except image_studio.credential_cipher.CredentialError as exc:
        raise image_studio.ImageStudioError(
            "渠道密钥无法解密，请管理员重新保存渠道密钥。",
            "IMAGE_ECOM_AI_CHANNEL_INVALID",
        ) from exc
    return {
        "provider": channel.provider,
        "base_url": channel.base_url or "",
        "auth_mode": channel.auth_mode or "bearer",
        "auth_header": channel.auth_header or "",
        "auth_prefix": channel.auth_prefix or "",
        "api_key": api_key,
    }


def _vision_model_for_channel(
    session,
    settings: dict,
    channel: ImageChannel,
    fallback: Optional[ImageChannel] = None,
) -> str:
    models = image_studio._channel_models(channel)
    explicit = _text(settings.get("vision_model"), 200)
    analysis_model = _text(settings.get("analysis_model"), 200)
    same_as_analysis = bool(fallback is not None and channel.id == fallback.id)
    categories, _ = image_studio._channel_model_categories(
        channel,
        image_studio._model_category_overrides(session),
    )
    if explicit:
        if explicit not in models:
            return ""
        if same_as_analysis and explicit == analysis_model:
            return explicit
        return explicit if (categories.get(explicit) or {}).get("category") == "vision" else ""
    if same_as_analysis and analysis_model in models:
        return analysis_model
    return next(
        (
            model
            for model in models
            if (categories.get(model) or {}).get("category") == "vision"
        ),
        "",
    )


def _vision_route(
    session,
    settings: dict,
    fallback: ImageChannel,
) -> tuple[ImageChannel, str]:
    channel_id = settings.get("vision_channel_id", "")
    channel = session.get(ImageChannel, channel_id) if channel_id else None
    if (
        channel is not None
        and channel.enabled
        and channel.provider in {"fake", "openai-compatible"}
        and (
            channel.provider == "fake"
            or (
                channel.base_url
                and (channel.protocol or "openai") != "stable-diffusion"
            )
        )
    ):
        model = _vision_model_for_channel(session, settings, channel, fallback)
        if model:
            return channel, model
        logger.warning(
            "视觉模型渠道“%s”没有可用视觉模型，回退到策划模型渠道。",
            channel.name,
        )
    elif channel_id:
        logger.warning("视觉模型渠道不可用，回退到策划模型渠道。")
    model = _vision_model_for_channel(session, settings, fallback, fallback)
    if not model:
        raise image_studio.ImageStudioError(
            "尚未配置可用的视觉模型，请先将策划模型渠道中的视觉模型分类为“视觉模型”。",
            "IMAGE_ECOM_VISION_MODEL_INVALID",
        )
    return fallback, model


def _vision_channel(
    session,
    settings: dict,
    fallback: ImageChannel,
) -> ImageChannel:
    channel, _ = _vision_route(session, settings, fallback)
    return channel


def _record_assistant_capabilities(updates: Optional[dict]) -> None:
    if not isinstance(updates, dict):
        return
    clean = {
        key: bool(value)
        for key, value in updates.items()
        if key in {"tools", "vision", "stream"} and isinstance(value, bool)
    }
    if not clean:
        return
    try:
        with SessionLocal.begin() as session:
            row = session.get(AppSetting, (SYSTEM_COMPANY_ID, ECOM_SETTINGS_KEY))
            if row is None:
                return
            stored = _json(row.value, {})
            stored = dict(stored) if isinstance(stored, dict) else {}
            current = stored.get("assistant_capabilities")
            current = dict(current) if isinstance(current, dict) else {}
            if all(current.get(key) is value for key, value in clean.items()):
                return
            current.update(clean)
            stored["assistant_capabilities"] = current
            row.value = json.dumps(stored, ensure_ascii=False)
            row.updated_at = image_studio.now()
    except Exception as exc:  # noqa: BLE001 - 能力缓存失败不能影响生图对话
        logger.warning("记录策划渠道能力失败：%s", type(exc).__name__)


def get_admin_settings() -> dict:
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, _ = _assistant_state(session, settings)
        channels = session.scalars(
            select(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at)
        ).all()
        model_category_overrides = image_studio._model_category_overrides(session)
    _, _, template_map = _resolve_template_config(settings)
    disabled_ids = set(settings["disabled_template_ids"])
    templates = []
    for template in template_map.values():
        templates.append({
            "id": template["id"],
            "name": template["name"],
            "groups": list(template["groups"]),
            "enabled": template["id"] not in disabled_ids,
            "custom": bool(template.get("_custom")),
            "overridden": bool(template.get("_overridden")),
            "keywords": list(template.get("keywords") or []),
            "trigger_phrases": list(template.get("trigger_phrases") or []),
            "prompt_template": deepcopy(template.get("prompt_template") or {}),
            "defaults": deepcopy(template.get("defaults") or {}),
            "variants": deepcopy(template.get("variants") or {}),
            "category_tips": deepcopy(template.get("category_tips") or {}),
            "examples": list(template.get("examples") or []),
            "anti_ai_tips": template.get("anti_ai_tips") or "",
            "supports_image_reference": template.get("supports_image_reference", True) is not False,
            "structure_spec": deepcopy(
                template.get("structure_spec")
                if isinstance(template.get("structure_spec"), dict)
                else {}
            ),
            "version": template["version"],
        })
    templates.sort(key=lambda item: (item["groups"][0], item["name"]))
    disabled_packages = set(settings["disabled_package_keys"])
    packages = []
    for key, package in _build_package_map(settings["custom_packages"]).items():
        slots = []
        for raw_slot in package["slots"]:
            slot = {
                **raw_slot,
                "section": raw_slot.get("section") or (
                    "detail" if raw_slot["slot_key"].startswith("detail") else "hero"
                ),
            }
            template = template_map.get(slot["template_id"])
            slot["template_name"] = template["name"] if template else slot["template_id"]
            slots.append(slot)
        packages.append({
            "key": key,
            "name": package["name"],
            "description": package["description"],
            "enabled": key not in disabled_packages,
            "builtin": bool(package.get("builtin")),
            "slots": slots,
        })
    channel_items = []
    for channel in channels:
        if (
            channel.provider not in {"fake", "openai-compatible"}
            or (channel.protocol or "openai") == "stable-diffusion"
        ):
            continue
        model_categories, manual_categories = image_studio._channel_model_categories(
            channel,
            model_category_overrides,
        )
        channel_items.append({
            "id": channel.id,
            "name": channel.name,
            "provider": channel.provider,
            "protocol": channel.protocol or "openai",
            "enabled": bool(channel.enabled),
            "models": image_studio._channel_models(channel),
            "model_categories": model_categories,
            "model_category_overrides": manual_categories,
            "has_api_key": bool(channel.api_key_ciphertext),
        })
    return {
        **settings,
        "assistant": assistant,
        "templates": templates,
        "packages": packages,
        "channels": channel_items,
    }


def save_admin_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("电商套图配置格式无效。", "IMAGE_ECOM_SETTINGS_INVALID")
    try:
        default_candidate_count = int(payload.get("default_candidate_count", 1))
    except (TypeError, ValueError) as exc:
        raise image_studio.ImageStudioError("默认候选数量必须是整数。", "IMAGE_ECOM_CANDIDATE_COUNT_INVALID") from exc
    if not 1 <= default_candidate_count <= image_studio.IMAGE_COUNT_MAX:
        raise image_studio.ImageStudioError(
            f"默认候选数量必须在 1–{image_studio.IMAGE_COUNT_MAX} 之间。",
            "IMAGE_ECOM_CANDIDATE_COUNT_INVALID",
        )
    platform_rules = _normalize_platform_rules(payload.get("platform_rules"))
    channel_id = _text(payload.get("analysis_channel_id"), 64)
    analysis_model = _text(payload.get("analysis_model"), 200)
    vision_channel_id = _text(payload.get("vision_channel_id"), 64)
    vision_model = _text(payload.get("vision_model"), 200)
    try:
        analysis_path = image_studio._safe_channel_path(payload.get("analysis_path")) or ECOM_SETTINGS_DEFAULTS["analysis_path"]
    except image_studio.ImageStudioError as exc:
        raise image_studio.ImageStudioError("策划模型接口路径无效。", "IMAGE_ECOM_AI_PATH_INVALID") from exc
    with SessionLocal.begin() as session:
        existing = _read_ecom_settings(session)
        if "vision_model" not in payload:
            vision_model = existing.get("vision_model", "")
        if "vision_channel_id" not in payload:
            vision_channel_id = existing.get("vision_channel_id", "")
        if vision_channel_id:
            vision_channel = session.get(ImageChannel, vision_channel_id)
            if (
                vision_channel is None
                or not vision_channel.enabled
                or vision_channel.provider not in {"fake", "openai-compatible"}
                or (
                    vision_channel.provider != "fake"
                    and (
                        not vision_channel.base_url
                        or (vision_channel.protocol or "openai") == "stable-diffusion"
                    )
                )
            ):
                raise image_studio.ImageStudioError(
                    "视觉模型渠道不可用，请选择已启用的 OpenAI 兼容渠道。",
                    "IMAGE_ECOM_VISION_CHANNEL_INVALID",
                )
            analysis_channel = session.get(ImageChannel, channel_id) if channel_id else None
            resolved_vision_model = _vision_model_for_channel(
                session,
                {
                    "analysis_model": analysis_model,
                    "vision_model": vision_model,
                },
                vision_channel,
                analysis_channel,
            )
            if not resolved_vision_model:
                message = (
                    f"模型「{vision_model}」不是视觉模型或不在所选渠道目录中。"
                    if vision_model
                    else "所选视觉模型渠道没有已分类为“视觉模型”的模型。"
                )
                raise image_studio.ImageStudioError(
                    message,
                    "IMAGE_ECOM_VISION_MODEL_INVALID",
                )
            if not vision_model:
                vision_model = resolved_vision_model
        elif vision_model:
            analysis_channel = session.get(ImageChannel, channel_id) if channel_id else None
            if analysis_channel is None or _vision_model_for_channel(
                session,
                {
                    "analysis_model": analysis_model,
                    "vision_model": vision_model,
                },
                analysis_channel,
                analysis_channel,
            ) != vision_model:
                raise image_studio.ImageStudioError(
                    "视觉模型不在策划渠道目录中，或尚未分类为“视觉模型”。",
                    "IMAGE_ECOM_VISION_MODEL_INVALID",
                )
        raw_capabilities = payload.get("assistant_capabilities")
        capabilities = existing.get("assistant_capabilities", {})
        if isinstance(raw_capabilities, dict):
            capabilities = {
                key: bool(value)
                for key, value in raw_capabilities.items()
                if key in {"tools", "vision", "stream"} and isinstance(value, bool)
            }
        _, _, templates = _resolve_template_config(existing)
        raw_disabled = payload.get("disabled_template_ids", [])
        if not isinstance(raw_disabled, list):
            raise image_studio.ImageStudioError("模板停用配置格式无效。", "IMAGE_ECOM_TEMPLATE_SETTINGS_INVALID")
        disabled_template_ids = []
        for item in raw_disabled:
            template_id = _text(item, 80)
            if not template_id:
                continue
            if template_id not in templates:
                raise image_studio.ImageStudioError("包含不存在的电商模板。", "IMAGE_ECOM_TEMPLATE_INVALID")
            if template_id not in disabled_template_ids:
                disabled_template_ids.append(template_id)
        if len(disabled_template_ids) >= len(templates):
            raise image_studio.ImageStudioError("至少需要保留一个启用的电商模板。", "IMAGE_ECOM_TEMPLATE_EMPTY")
        custom_packages = _normalize_custom_packages(
            payload.get("custom_packages", existing["custom_packages"]),
            templates,
            strict=True,
        )
        disabled_package_keys = _normalize_disabled_package_keys(
            payload.get("disabled_package_keys", existing["disabled_package_keys"]),
            custom_packages,
            strict=True,
        )
        settings = {
            "default_package_key": _text(payload.get("default_package_key"), 64)
            or existing["default_package_key"]
            or ECOM_SETTINGS_DEFAULTS["default_package_key"],
            "default_candidate_count": default_candidate_count,
            "analysis_channel_id": channel_id,
            "analysis_model": analysis_model,
            "vision_channel_id": vision_channel_id,
            "vision_model": vision_model,
            "analysis_path": analysis_path,
            "assistant_capabilities": capabilities,
            "qa_enabled": payload.get("qa_enabled", existing.get("qa_enabled", True)) is not False,
            "disabled_template_ids": disabled_template_ids,
            "disabled_package_keys": disabled_package_keys,
            "template_overrides": deepcopy(existing["template_overrides"]),
            "custom_templates": deepcopy(existing["custom_templates"]),
            "custom_packages": custom_packages,
            "platform_rules": platform_rules,
        }
        enabled_ids = set(templates) - set(disabled_template_ids)
        packages = _effective_packages(settings)
        default_package_key = settings["default_package_key"]
        if default_package_key not in packages or default_package_key == "custom":
            raise image_studio.ImageStudioError("默认套图方案无效。", "IMAGE_ECOM_PACKAGE_INVALID")
        if not _package_slots(default_package_key, enabled_ids, packages):
            raise image_studio.ImageStudioError("所选默认方案没有可用槽位，请启用对应模板或方案。", "IMAGE_ECOM_PACKAGE_EMPTY")
        if channel_id:
            channel = session.get(ImageChannel, channel_id)
            if channel is None:
                raise image_studio.ImageStudioError("电商策划模型绑定的渠道不存在。", "IMAGE_ECOM_AI_CHANNEL_INVALID")
            if channel.provider not in {"fake", "openai-compatible"}:
                raise image_studio.ImageStudioError("电商策划模型需要 OpenAI 兼容渠道。", "IMAGE_ECOM_AI_CHANNEL_INVALID")
            if (channel.protocol or "openai") == "stable-diffusion" or (
                channel.provider != "fake" and not channel.base_url
            ):
                raise image_studio.ImageStudioError("电商策划模型需要带 Base URL 的 OpenAI 兼容渠道。", "IMAGE_ECOM_AI_CHANNEL_INVALID")
            if not analysis_model:
                raise image_studio.ImageStudioError("请填写电商策划模型名称。", "IMAGE_ECOM_AI_MODEL_REQUIRED")
        _write_ecom_settings(session, settings)
    return get_admin_settings()


def save_admin_template(payload: dict, template_id: Optional[str] = None) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("电商模板格式无效。", "IMAGE_ECOM_TEMPLATE_INVALID")
    with SessionLocal.begin() as session:
        existing = _read_ecom_settings(session)
        overrides = deepcopy(existing["template_overrides"])
        custom_templates = deepcopy(existing["custom_templates"])
        builtins = _builtin_templates()
        if template_id is None:
            target_id = _template_slug(payload.get("id"))
            if target_id in builtins or any(item["id"] == target_id for item in custom_templates):
                raise image_studio.ImageStudioError(f"电商模板 ID 已存在：{target_id}。", "IMAGE_ECOM_TEMPLATE_ID_EXISTS")
            custom_templates.append(_normalize_template_definition(payload, target_id))
            target_id = _template_slug(target_id)
        else:
            target_id = _template_slug(template_id)
            if target_id in builtins:
                base = builtins[target_id]
                current = overrides.get(target_id, base)
                merged = {**current, **payload, "id": target_id}
                overrides[target_id] = _normalize_template_definition(merged, target_id, base=base)
            else:
                index = next(
                    (position for position, item in enumerate(custom_templates) if item["id"] == target_id),
                    None,
                )
                if index is None:
                    raise image_studio.ImageStudioError("电商模板不存在。", "IMAGE_ECOM_TEMPLATE_NOT_FOUND")
                merged = {**custom_templates[index], **payload, "id": target_id}
                custom_templates[index] = _normalize_template_definition(merged, target_id)
        template_config = {
            "template_overrides": overrides,
            "custom_templates": custom_templates,
        }
        _, _, templates = _resolve_template_config(template_config, strict=True)
        changed_template = templates[target_id]
        _validate_package_template_variants(target_id, changed_template, existing["custom_packages"])
        existing["template_overrides"] = overrides
        existing["custom_templates"] = custom_templates
        _write_ecom_settings(session, existing)
    return get_admin_settings()


def create_admin_template(payload: dict) -> dict:
    return save_admin_template(payload)


def update_admin_template(template_id: str, payload: dict) -> dict:
    return save_admin_template(payload, template_id)


def delete_admin_template(template_id: str) -> dict:
    target_id = _template_slug(template_id)
    with SessionLocal.begin() as session:
        existing = _read_ecom_settings(session)
        overrides = deepcopy(existing["template_overrides"])
        custom_templates = deepcopy(existing["custom_templates"])
        changed = False
        if target_id in _builtin_templates():
            if target_id in overrides:
                _, _, restored_templates = _resolve_template_config({
                    "template_overrides": {key: value for key, value in overrides.items() if key != target_id},
                    "custom_templates": custom_templates,
                }, strict=True)
                _validate_package_template_variants(
                    target_id,
                    restored_templates[target_id],
                    existing["custom_packages"],
                )
                overrides.pop(target_id, None)
                changed = True
        else:
            index = next(
                (position for position, item in enumerate(custom_templates) if item["id"] == target_id),
                None,
            )
            if index is None:
                raise image_studio.ImageStudioError("电商模板不存在。", "IMAGE_ECOM_TEMPLATE_NOT_FOUND")
            for package in _build_package_map(existing["custom_packages"]).values():
                if any(slot["template_id"] == target_id for slot in package["slots"]):
                    raise image_studio.ImageStudioError(
                        f"请先从套图方案「{package['name']}」移除该模板。",
                        "IMAGE_ECOM_TEMPLATE_IN_USE",
                    )
            custom_templates.pop(index)
            existing["disabled_template_ids"] = [
                item for item in existing["disabled_template_ids"] if item != target_id
            ]
            changed = True
        if changed:
            existing["template_overrides"] = overrides
            existing["custom_templates"] = custom_templates
            _write_ecom_settings(session, existing)
    return get_admin_settings()


def _current_ecom_settings() -> dict:
    with SessionLocal() as session:
        return _read_ecom_settings(session)


def _platform_profile(settings: dict, platform: str) -> dict:
    rules = settings.get("platform_rules")
    if not isinstance(rules, dict):
        rules = ECOM_SETTINGS_DEFAULTS["platform_rules"]
    selected = rules.get(platform) if isinstance(rules.get(platform), dict) else rules.get("通用电商")
    if not isinstance(selected, dict):
        selected = ECOM_SETTINGS_DEFAULTS["platform_rules"]["通用电商"]
    canvas = _normalize_reserved_canvas(selected.get("reserved_canvas"))
    return {
        "hero_size": _text(selected.get("hero_size"), 32) or "1:1",
        "detail_size": _text(selected.get("detail_size"), 32) or "3:4",
        "safe_margin_pct": max(0, min(15, int(selected.get("safe_margin_pct", 4)))),
        "whitespace_pct": max(0, min(50, int(selected.get("whitespace_pct", 20)))),
        "reserved_canvas": canvas,
        "reserved_zones": _normalize_reserved_zones(selected.get("reserved_zones"), canvas),
    }


def _normalize_hex(value: str) -> str:
    raw = value.strip().upper()
    if re.fullmatch(r"#[0-9A-F]{6}", raw):
        return raw
    if re.fullmatch(r"#[0-9A-F]{3}", raw):
        return "#" + "".join(char * 2 for char in raw[1:])
    return ""


def _templates() -> dict[str, dict]:
    with SessionLocal() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, ECOM_SETTINGS_KEY))
        stored = _json(row.value, {}) if row else {}
        _, _, templates = _resolve_template_config(stored if isinstance(stored, dict) else {})
    return templates


def _template(template_id: str) -> dict:
    template = _templates().get(template_id)
    if template is None:
        raise image_studio.ImageStudioError(f"电商模板不存在：{template_id}", "IMAGE_ECOM_TEMPLATE_INVALID")
    return template


_STRUCTURE_TEXT_LIMITS = {
    "name": 160,
    "purpose": 500,
    "image_type": 160,
    "layout": 500,
    "composition": 500,
    "scene": 220,
    "background": 220,
    "lighting": 180,
    "props": 220,
    "focus": 240,
    "visual_direction": 320,
    "presentation": 32,
}
_STRUCTURE_PRESENTATIONS = {
    "poster",
    "comparison",
    "pain-points",
    "infographic",
    "callouts",
    "steps",
    "social",
    "benefits",
    "badges",
    "coverage",
    "dimensions",
    "closing",
}


def _structure_spec_has_content(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    text_fields = sum(
        1
        for key in ("image_type", "purpose", "layout", "composition")
        if _text(value.get(key), 500)
    )
    list_fields = sum(
        1
        for key in ("required_elements", "information_elements", "quality_rubric")
        if _text_list(value.get(key), 8, 240)
    )
    return text_fields + list_fields >= 2


def _normalize_structure_spec(
    value: object,
    *,
    template_basis: Optional[list[str]] = None,
    category: str = "",
) -> dict:
    raw = value if isinstance(value, dict) else {}
    basis = [
        item for item in (template_basis or [])
        if item and item != DYNAMIC_TEMPLATE_ID
    ]
    fallback_targets = _TEMPLATE_COMPOSITION_TARGETS.get(basis[0], (38, 45, 32, 14)) if basis else (38, 45, 32, 14)
    fallback_angles = (
        list(_TEMPLATE_ALLOWED_CATEGORIES.get(basis[0], ("front", "side")))
        if basis else ["front", "side"]
    )
    raw_angles = raw.get("allowed_camera_angles")
    if isinstance(raw_angles, str):
        raw_angles = re.split(r"[\s,，]+", raw_angles)
    allowed_angles: list[str] = []
    for item in raw_angles if isinstance(raw_angles, list) else []:
        normalized_angle = _visual_key(item)
        if normalized_angle in _VISUAL_CATEGORIES and normalized_angle not in allowed_angles:
            allowed_angles.append(normalized_angle)
    if not allowed_angles:
        allowed_angles = fallback_angles
    default_framing = _visual_key(raw.get("default_framing"))
    if default_framing not in _VISUAL_FRAMINGS:
        default_framing = _TEMPLATE_FRAMING.get(basis[0], "full") if basis else "full"
    raw_presentation = _visual_key(raw.get("presentation"))
    if raw_presentation == "none":
        presentation = ""
    elif raw_presentation in _STRUCTURE_PRESENTATIONS:
        presentation = raw_presentation
    else:
        intent_text = " ".join(str(value or "") for value in (
            raw.get("image_type"),
            raw.get("purpose"),
            raw.get("layout"),
            raw.get("composition"),
            *(_text_list(raw.get("information_elements"), 8, 240)),
        )).casefold()
        if raw.get("identity_mode") == "comparison_competitor" or any(
            token in intent_text for token in ("comparison", "before after", "对比")
        ):
            presentation = "comparison"
        elif any(token in intent_text for token in ("size spec", "dimension", "measure", "尺寸")):
            presentation = "dimensions"
        elif any(token in intent_text for token in ("step", "instruction", "how to", "步骤")):
            presentation = "steps"
        elif any(token in intent_text for token in ("social", "ugc", "livestream", "社媒", "买家秀")):
            presentation = "social"
        elif any(token in intent_text for token in ("poster", "banner", "campaign", "海报")):
            presentation = "poster"
        elif _text_list(raw.get("information_elements"), 8, 240):
            presentation = "infographic"
        else:
            presentation = ""

    def clean_text(key: str, limit: Optional[int] = None) -> str:
        return _text(
            _sanitize_creative_prompt(raw.get(key)),
            limit or _STRUCTURE_TEXT_LIMITS[key],
        )

    def clean_list(key: str, limit: int, max_items: int = 8) -> list[str]:
        result: list[str] = []
        for item in _text_list(raw.get(key), max_items, limit):
            cleaned = _text(_sanitize_creative_prompt(item), limit)
            if cleaned and cleaned not in result:
                result.append(cleaned)
        return result

    spec: dict = {
        "version": 1,
        "name": clean_text("name") or DYNAMIC_TEMPLATE_NAME,
        "purpose": clean_text("purpose"),
        "image_type": clean_text("image_type"),
        "required_elements": clean_list("required_elements", 240),
        "information_elements": clean_list("information_elements", 240),
        "layout": clean_text("layout"),
        "composition": clean_text("composition"),
        "scene": clean_text("scene", 220),
        "background": clean_text("background", 220),
        "background_hex": _normalize_hex(str(raw.get("background_hex") or "")),
        "lighting": _text(_sanitize_creative_prompt(raw.get("lighting")), 180),
        "props": clean_text("props", _STRUCTURE_TEXT_LIMITS["props"]),
        "focus": clean_text("focus"),
        "visual_direction": clean_text("visual_direction"),
        "presentation": presentation,
        "allowed_camera_angles": allowed_angles,
        "default_framing": default_framing,
        "framing_flexible": raw.get("framing_flexible") is True,
        "subject_ratio_pct": fallback_targets[0],
        "whitespace_pct": fallback_targets[1],
        "headline_pt": fallback_targets[2],
        "label_pt": fallback_targets[3],
        "avoid": clean_list("avoid", 200),
        "quality_rubric": clean_list("quality_rubric", 240),
        "identity_mode": (
            _text(raw.get("identity_mode"), 40)
            if _text(raw.get("identity_mode"), 40) in {"same_product", "comparison_competitor", "multi_component"}
            else "same_product"
        ),
    }
    for key, (low, high) in _VISUAL_PLAN_NUMERIC_LIMITS.items():
        raw_number = raw.get(key)
        if raw_number in (None, ""):
            continue
        try:
            number = int(round(float(raw_number)))
        except (TypeError, ValueError):
            continue
        spec[key] = max(low, min(high, number))
    return spec


def _dynamic_template_from_structure(
    structure_spec: dict,
    basis_templates: Optional[list[dict]] = None,
    *,
    template_id: str = DYNAMIC_TEMPLATE_ID,
    name: str = "",
    groups: Optional[list[str]] = None,
    variants: Optional[dict] = None,
    category_tips: Optional[dict] = None,
) -> dict:
    basis = [item for item in (basis_templates or []) if isinstance(item, dict)]
    spec = structure_spec if isinstance(structure_spec, dict) else {}
    prompt_template = {
        "type": spec.get("image_type") or "custom e-commerce visual structure",
    }
    category_map = dict(category_tips or {})
    anti_ai_tips = []
    for item in basis:
        if not category_map and isinstance(item.get("category_tips"), dict):
            category_map.update(item["category_tips"])
        tip = _text(item.get("anti_ai_tips"), 1000)
        if tip:
            anti_ai_tips.append(tip)
    return {
        "id": template_id,
        "name": name or _text(spec.get("name"), 160) or DYNAMIC_TEMPLATE_NAME,
        "groups": list(groups or ["hero", "detail", "marketing"]),
        "keywords": [],
        "trigger_phrases": [],
        "prompt_template": prompt_template,
        "defaults": {
            "background": _text(spec.get("background"), 220),
        },
        "variants": deepcopy(variants or {}),
        "category_tips": category_map,
        "examples": [],
        "anti_ai_tips": " ".join(dict.fromkeys(anti_ai_tips))[:2000],
        "supports_image_reference": True,
        "version": "1",
        "_structure_spec": deepcopy(spec),
        "identity_mode": _text(spec.get("identity_mode"), 40) or "same_product",
    }


def _resolve_template_with_structure(
    template_id: str,
    structure_spec: object,
    template_basis: list[str],
    enabled_template_ids: set[str],
) -> Optional[dict]:
    """返回普通模板或带自定义结构的模板副本；动态模板不进入公共模板目录。"""
    if template_id == DYNAMIC_TEMPLATE_ID:
        if not _structure_spec_has_content(structure_spec):
            return None
        all_templates = _templates()
        basis_templates = [
            all_templates[item]
            for item in template_basis
            if item in all_templates and item in enabled_template_ids
        ]
        spec = _normalize_structure_spec(
            structure_spec,
            template_basis=[item["id"] for item in basis_templates],
        )
        return _dynamic_template_from_structure(spec, basis_templates)
    if template_id not in enabled_template_ids:
        return None
    template = _template(template_id)
    if not _structure_spec_has_content(structure_spec):
        return template
    all_templates = _templates()
    basis_ids = template_basis or [template_id]
    basis_templates = [
        all_templates[item]
        for item in basis_ids
        if item in all_templates and item in enabled_template_ids
    ]
    spec = _normalize_structure_spec(
        structure_spec,
        template_basis=[item["id"] for item in basis_templates] or [template_id],
    )
    return _dynamic_template_from_structure(
        spec,
        basis_templates or [template],
        template_id=template_id,
        name=template["name"],
        groups=list(template.get("groups") or []),
        variants=template.get("variants") or {},
        category_tips=template.get("category_tips") or {},
    )


def _normalize_template_basis(
    value: object,
    valid_ids: set[str],
    fallback: str = "",
) -> list[str]:
    result = [
        item
        for item in _text_list(value, 6, 80)
        if item in valid_ids and item != DYNAMIC_TEMPLATE_ID
    ]
    if not result and fallback in valid_ids and fallback != DYNAMIC_TEMPLATE_ID:
        result = [fallback]
    return list(dict.fromkeys(result))


def _normalize_style_lock(value: object, brand_colors: list[str]) -> dict:
    raw = value if isinstance(value, dict) else {}
    palette_raw = raw.get("palette")
    if isinstance(palette_raw, str):
        palette_raw = re.split(r"[\s,，]+", palette_raw)
    palette = [color for item in (palette_raw or []) if (color := _normalize_hex(str(item)))]
    if not palette:
        palette = list(brand_colors or DEFAULT_STYLE_LOCK["palette"])
    return {
        "visual_direction": _text(raw.get("visual_direction"), 500) or DEFAULT_STYLE_LOCK["visual_direction"],
        "palette": list(dict.fromkeys(palette))[:8],
        "color_temperature": _text(raw.get("color_temperature"), 500) or DEFAULT_STYLE_LOCK["color_temperature"],
        "lighting": _text(raw.get("lighting"), 500) or DEFAULT_STYLE_LOCK["lighting"],
        "background": _text(raw.get("background"), 500) or DEFAULT_STYLE_LOCK["background"],
        "typography": _text(raw.get("typography"), 500) or DEFAULT_STYLE_LOCK["typography"],
        "layout_system": _text(raw.get("layout_system"), 500) or DEFAULT_STYLE_LOCK["layout_system"],
        "icon_system": _text(raw.get("icon_system"), 500) or DEFAULT_STYLE_LOCK["icon_system"],
        "product_presentation": _text(raw.get("product_presentation"), 500) or DEFAULT_STYLE_LOCK["product_presentation"],
        "camera": _text(raw.get("camera"), 500) or DEFAULT_STYLE_LOCK["camera"],
        "negative": _text(raw.get("negative"), 1200) or DEFAULT_STYLE_LOCK["negative"],
    }


def _normalize_conversion_driver(value: object) -> str:
    key = _text(value, 24).lower()
    aliases = {
        "视觉": "visual",
        "视觉驱动": "visual",
        "痛点": "pain",
        "痛点驱动": "pain",
        "情绪": "emotion",
        "情感": "emotion",
        "情感价值": "emotion",
        "情感价值驱动": "emotion",
    }
    key = aliases.get(key, key)
    return key if key in CONVERSION_DRIVER_KEYS else "auto"


def _resolve_conversion_driver(payload: dict, product: dict) -> dict:
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    requested = _normalize_conversion_driver(
        payload.get("conversion_driver")
        or raw_product.get("conversion_driver")
        or "auto"
    )
    if requested != "auto":
        return {
            "key": requested,
            "source": "manual",
            "reason": "已手动指定",
            "scores": {},
        }
    text = " ".join((
        _text(product.get("name"), 160),
        _text(product.get("description"), 2000),
        _text(product.get("material"), 500),
        " ".join(str(item) for item in product.get("selling_points") or []),
        _text(payload.get("category"), 80),
        _text(payload.get("brief"), 1000),
    ))
    pain_score = sum(text.count(term) for term in _PAIN_DRIVER_TERMS)
    emotion_score = sum(text.count(term) for term in _EMOTION_DRIVER_TERMS)
    if pain_score > emotion_score and pain_score > 0:
        driver = "pain"
        reason = "商品信息以功能、效率、防护或问题解决为主"
    elif emotion_score > pain_score and emotion_score > 0:
        driver = "emotion"
        reason = "商品信息以氛围、身份、礼赠或情绪价值为主"
    else:
        driver = "visual"
        reason = "商品信息以外观、质感、场景和直观卖点为主"
    return {
        "key": driver,
        "source": "auto",
        "reason": reason,
        "scores": {"visual": 0, "pain": pain_score, "emotion": emotion_score},
    }


def _normalize_reference_views(value: object) -> list[str]:
    allowed = {"front", "side", "top", "rear", "low", "macro", "scene", "model"}
    values = _text_list(value, 12, 24)
    normalized = []
    for item in values:
        key = str(item).strip().lower()
        if key in allowed:
            normalized.append(key)
    return list(dict.fromkeys(normalized))


def _visual_key(value: object, limit: int = 40) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return raw[:limit]


def _normalize_reference_states(
    value: object,
    reference_count: int = 0,
) -> list[dict]:
    """识别参考图中明确出现的不同商品形态，供槽位分别选用。"""
    if not isinstance(value, list):
        return []
    states: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(value[:8]):
        if isinstance(item, str):
            label = _text(item, 80)
            key = _visual_key(label) or f"state-{index + 1}"
            description = ""
            indexes: list[int] = []
        elif isinstance(item, dict):
            label = _text(item.get("label") or item.get("name"), 80)
            key = _visual_key(
                item.get("key") or item.get("id") or item.get("state") or label
            )
            description = _text(item.get("description"), 300)
            raw_indexes = item.get("reference_indexes")
            if not isinstance(raw_indexes, list):
                raw_indexes = [item.get("reference_index")] if item.get("reference_index") else []
            indexes = []
            for raw in raw_indexes:
                try:
                    number = int(raw)
                except (TypeError, ValueError):
                    continue
                if number >= 1 and (not reference_count or number <= reference_count):
                    indexes.append(number)
        else:
            continue
        key = key or f"state-{index + 1}"
        label = label or key
        if key in seen or label in seen:
            continue
        seen.add(key)
        seen.add(label)
        states.append({
            "key": key[:40],
            "label": label,
            "description": description,
            "reference_indexes": sorted(set(indexes)),
        })
    return states


_VISUAL_PLAN_TEXT_LIMITS = {
    "scene": 220,
    "pose": 220,
    "composition": 260,
    "background": 180,
    "lighting": 180,
    "props": 140,
    "focus": 180,
    "copy_space": 160,
    "creative_direction": 320,
    "category_direction": 180,
    "creative_prompt": 1800,
    "final_prompt": ECOM_FINAL_PROMPT_TEXT_MAX,
    "director_note": 520,
}
_VISUAL_PLAN_NUMERIC_LIMITS = {
    "subject_ratio_pct": (20, 65),
    "whitespace_pct": (20, 60),
    "headline_pt": (24, 48),
    "label_pt": (10, 18),
}
_DIRECTOR_VISUAL_TEXT_FIELDS = {
    "scene": 220,
    "pose": 220,
    "composition": 260,
    "background": 180,
    "lighting": 180,
    "props": 140,
    "focus": 180,
    "copy_space": 160,
    "creative_direction": 320,
    "category_direction": 180,
    "creative_prompt": 1800,
    "final_prompt": ECOM_FINAL_PROMPT_TEXT_MAX,
}
_SLOT_COMPOSITION_TARGETS = {
    "hero-01": {"subject_ratio_pct": 38, "whitespace_pct": 45, "headline_pt": 32, "label_pt": 14},
    "hero-02": {"subject_ratio_pct": 30, "whitespace_pct": 45, "headline_pt": 30, "label_pt": 13},
    "hero-03": {"subject_ratio_pct": 24, "whitespace_pct": 50, "headline_pt": 32, "label_pt": 14},
    "hero-04": {"subject_ratio_pct": 40, "whitespace_pct": 45, "headline_pt": 30, "label_pt": 13},
    "hero-05": {"subject_ratio_pct": 38, "whitespace_pct": 45, "headline_pt": 38, "label_pt": 15},
    "detail-01": {"subject_ratio_pct": 35, "whitespace_pct": 48, "headline_pt": 32, "label_pt": 14},
    "detail-02": {"subject_ratio_pct": 30, "whitespace_pct": 48, "headline_pt": 30, "label_pt": 13},
    "detail-03": {"subject_ratio_pct": 40, "whitespace_pct": 45, "headline_pt": 32, "label_pt": 14},
    "detail-04": {"subject_ratio_pct": 35, "whitespace_pct": 48, "headline_pt": 32, "label_pt": 14},
    "detail-05": {"subject_ratio_pct": 30, "whitespace_pct": 48, "headline_pt": 32, "label_pt": 14},
    "detail-06": {"subject_ratio_pct": 60, "whitespace_pct": 25, "headline_pt": 32, "label_pt": 13},
    "detail-07": {"subject_ratio_pct": 40, "whitespace_pct": 45, "headline_pt": 32, "label_pt": 14},
    "detail-08": {"subject_ratio_pct": 32, "whitespace_pct": 48, "headline_pt": 38, "label_pt": 15},
}
_TEMPLATE_COMPOSITION_TARGETS = {
    "hero-image": (38, 45, 32, 14),
    "lifestyle-scene": (24, 50, 32, 14),
    "flat-lay": (55, 25, 30, 13),
    "detail-macro": (50, 35, 30, 13),
    "poster-banner": (38, 45, 38, 15),
    "social-media": (35, 42, 32, 14),
    "ugc-style": (35, 40, 28, 13),
    "model-showcase": (35, 42, 32, 14),
    "before-after": (40, 45, 30, 13),
    "packaging": (45, 35, 32, 14),
    "infographic": (35, 48, 32, 14),
    "creative-concept": (38, 42, 34, 14),
    "size-spec": (38, 38, 30, 13),
    "multi-product": (60, 25, 32, 13),
    "livestream": (35, 35, 30, 13),
    "try-on-virtual": (35, 40, 30, 13),
    "exploded-view": (55, 25, 30, 12),
    "ghost-mannequin": (40, 35, 30, 13),
    "multi-angle-grid": (65, 20, 28, 12),
    "magazine-editorial": (38, 40, 36, 14),
    "seasonal-campaign": (30, 45, 34, 14),
    "luxury-atmospherics": (35, 40, 36, 14),
    "device-mockup": (45, 30, 30, 12),
    "storefront": (32, 40, 34, 14),
    "sports-campaign": (35, 40, 36, 14),
}
_TEMPLATE_STRUCTURE_RULES = {
    "hero-image": "clean white or plain-background packshot with the complete product silhouette and consistent scale",
    "lifestyle-scene": "believable real-world usage environment with the product recognizable at true scale and natural contact shadows",
    "flat-lay": "true 90-degree overhead flat-lay with neatly arranged product and restrained supporting props",
    "detail-macro": "macro product photography with an extreme close-up on the selected visible detail and real material texture",
    "poster-banner": "commercial poster hierarchy with confirmed headline and subtitle, a calm typographic zone and no CTA button",
    "social-media": "platform-native social lifestyle composition with restrained short copy and an authentic editorial mood",
    "ugc-style": "candid phone-camera UGC with natural imperfections, real environment and no polished studio look",
    "model-showcase": "realistic model presentation with the exact product clearly visible and unobstructed by hands or body",
    "before-after": (
        "before/after comparison visualization with explicit before state, after state, confirmed data points, "
        "a clear center divider and matched presentation"
    ),
    "packaging": "packaging design visualization showing the product with its specified packaging components and presentation",
    "infographic": "structured e-commerce infographic with a clear headline, short icon or label callouts and readable information hierarchy",
    "creative-concept": "commercial concept built from confirmed product benefits while preserving the exact silhouette and components",
    "size-spec": "dimension infographic with thin measurement lines and arrowheads tied to confirmed values; omit unknown measurements and include supplied usage steps",
    "multi-product": "organized set or bundle showing only the real included components and respecting their relative scale",
    "livestream": "believable livestream presentation with a host showing the exact product and no fake platform UI, sales data or CTA",
    "try-on-virtual": "realistic worn, held or in-use presentation preserving exact product shape, color and construction",
    "exploded-view": "technical exploded view using only confirmed real components and never inventing hidden internal parts",
    "ghost-mannequin": "invisible-mannequin garment presentation preserving exact cut, seams, fabric behavior and construction",
    "multi-angle-grid": "structured grid of distinct angles of the same SKU with matched scale, lighting and product identity",
    "magazine-editorial": "editorial magazine composition with deliberate crop, typographic hierarchy and exact product identity",
    "seasonal-campaign": "coherent seasonal campaign mood with restrained props while preserving exact product geometry",
    "luxury-atmospherics": "controlled luxury atmosphere and lighting with restrained props and unchanged product geometry",
    "device-mockup": "accurate device or interface mockup that preserves the supplied product visuals without invented readable claims",
    "storefront": "believable physical retail or storefront environment appropriate to the product category without unsupported brand claims",
    "sports-campaign": "dynamic sports campaign with motion cues while keeping product structure and proportions undistorted",
}
_LAYOUT_STRUCTURE_RULES = {
    "comparison": "matched split comparison with short labels, identical camera scale and a same-category ordinary alternative on the left",
    "poster": "confirmed headline and subtitle in a calm typographic zone with no CTA button or extra marketing claims",
    "infographic": "one clear headline plus 2-4 short icon or label callouts tied to confirmed facts",
    "pain-points": "2-3 concise pain-point rows or labels that lead directly to the visible product benefit",
    "benefits": "two-column benefit infographic with the product on one side and 3-4 short icon or label rows on the other",
    "steps": "3-4 numbered usage steps with short labels and the finished product, using only supplied instructions",
    "coverage": "three distinct usage scenes or cards for the same SKU with concise scene labels",
    "badges": "macro or craftsmanship detail with 3-4 trust labels grounded in visible facts and no fabricated badges",
}
_VISUAL_PLAN_DEFAULTS = {
    "hero-01": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "minimal seamless product studio",
        "composition": "one centered product with wide clean margins; no second state or second unit",
        "background": "pure white #FFFFFF seamless sweep",
        "lighting": "soft diffused daylight from upper left with a gentle contact shadow",
        "props": "none",
        "focus": "complete silhouette and all visible product components",
    },
    "hero-02": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean studio macro setup",
        "composition": "one dominant detail crop around half of the frame with clean negative space",
        "background": "clean light studio background",
        "lighting": "directional side light revealing genuine material texture",
        "props": "none",
        "focus": "one genuine material, joint or construction detail of this exact product",
    },
    "hero-03": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "restrained real-world environment appropriate to the product use",
        "composition": "single product at natural scale with the environment clearly readable around it",
        "background": "natural lived-in setting",
        "lighting": "natural window light with realistic contextual shadows",
        "props": "one or two restrained context props only when relevant",
        "focus": "product in realistic use while preserving its exact identity",
    },
    "hero-04": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean neutral comparison studio",
        "composition": "vertical split comparison: one ordinary competitor on the left and one reference product on the right",
        "background": "clean light neutral studio sweep",
        "lighting": "matched soft studio lighting on both sides",
        "props": "none",
        "focus": "clear silhouette and construction difference between the two sides",
    },
    "hero-05": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "premium dark campaign stage",
        "composition": "one product hero with a calm uncluttered copy zone and generous negative space",
        "background": "deep brand-dark seamless stage",
        "lighting": "controlled warm rim light from upper left and deep soft shadows",
        "props": "none",
        "focus": "single product and campaign hierarchy",
    },
    "detail-01": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean light e-commerce infographic studio",
        "composition": "one product hero with calm top and bottom information zones",
        "background": "clean light neutral studio background",
        "lighting": "soft balanced studio light",
        "props": "none",
        "focus": "complete product as the central visual anchor",
    },
    "detail-02": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean light comparison infographic studio",
        "composition": "left pain-point column and one reference product on the right",
        "background": "clean light neutral studio background",
        "lighting": "soft balanced studio light",
        "props": "none",
        "focus": "single reference product in side profile",
    },
    "detail-03": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean technical mechanism studio",
        "composition": "one product view plus two genuine magnified detail insets connected by leader lines",
        "background": "clean light neutral studio background",
        "lighting": "crisp soft directional studio lighting",
        "props": "none",
        "focus": "visible functional construction or surface mechanism, never invented internals",
    },
    "detail-04": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean overhead benefits infographic studio",
        "composition": "product on the left with a calm right-hand benefit panel",
        "background": "clean light neutral studio background",
        "lighting": "even soft studio light with a grounded shadow",
        "props": "none",
        "focus": "top surface and complete product silhouette",
    },
    "detail-05": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean usage-guide studio",
        "composition": "timeline and step labels above a single finished-product view lower right",
        "background": "clean light neutral studio background",
        "lighting": "soft studio light with subtle warm edge",
        "props": "none",
        "focus": "single completed product result",
    },
    "detail-06": {
        "subject_state": "primary",
        "instances": 3,
        "scene": "three distinct realistic use environments",
        "composition": "three equal vertical scene cards, one intentional product instance per card",
        "background": "three different natural environments matched to each use case",
        "lighting": "natural scene lighting while keeping product identity and scale stable",
        "props": "only environment details needed to distinguish the three scenes",
        "focus": "the same product in three distinct use contexts",
    },
    "detail-07": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "clean craftsmanship macro studio",
        "composition": "one extreme material detail on the left with a calm trust panel on the right",
        "background": "clean light neutral studio background",
        "lighting": "warm neutral studio light emphasizing real surface texture",
        "props": "none",
        "focus": "body material, finish or seam detail different from the mechanism slot",
    },
    "detail-08": {
        "subject_state": "primary",
        "instances": 1,
        "scene": "premium dark closing campaign stage",
        "composition": "one product left of center with calm closing-copy space",
        "background": "deep brand-dark seamless stage",
        "lighting": "strong warm rim light from upper left with soft falloff",
        "props": "none",
        "focus": "single product hero with a clear closing hierarchy",
    },
}
_VISUAL_CATEGORIES = {"front", "side", "top", "rear", "low", "macro", "scene", "model"}
_VISUAL_FRAMINGS = {"full", "mid", "close", "macro"}


def _resolve_reference_state(value: object, states: list[dict]) -> tuple[str, str]:
    raw = _text(value, 80)
    key = _visual_key(raw)
    lowered = raw.casefold()
    if key in {"both", "all", "multi", "multiple"} or lowered in {"双形态", "全部", "两种"}:
        labels = " / ".join(str(item["label"]) for item in states[:3])
        return "both", labels or "stated product variants"
    if key in {"primary", "main", "auto", "detail"}:
        return key or "primary", ""
    for item in states:
        if key == item["key"] or lowered == str(item["label"]).casefold():
            return item["key"], item["label"]
    return key or "primary", raw if key not in {"", "primary"} else ""


def _scene_background(style_lock: dict) -> str:
    background = _text(style_lock.get("background"), 500)
    studio_tokens = ("无缝", "棚拍", "纯白", "纯色", "seamless", "studio sweep", "plain background")
    if background and not any(token in background.casefold() for token in studio_tokens):
        return background
    return "natural lived-in environment appropriate to the product use"


def _composition_targets(template_id: str, profile: Optional[dict], slot_key: str) -> dict:
    if profile and slot_key in _SLOT_COMPOSITION_TARGETS:
        return dict(_SLOT_COMPOSITION_TARGETS[slot_key])
    values = _TEMPLATE_COMPOSITION_TARGETS.get(
        template_id,
        (38, 40, 32, 14),
    )
    return {
        "subject_ratio_pct": values[0],
        "whitespace_pct": values[1],
        "headline_pt": values[2],
        "label_pt": values[3],
    }


def _required_template_structure(template: dict, profile: Optional[dict]) -> str:
    template_id = _text(template.get("id"), 80)
    rules = []
    template_rule = _TEMPLATE_STRUCTURE_RULES.get(template_id)
    if template_rule:
        rules.append(template_rule)
    layout = _text(profile.get("layout"), 32) if isinstance(profile, dict) else ""
    layout_rule = _LAYOUT_STRUCTURE_RULES.get(layout)
    if layout_rule:
        rules.append(layout_rule)
    structure_spec = template.get("_structure_spec") if isinstance(template.get("_structure_spec"), dict) else {}
    if structure_spec:
        purpose = _text(structure_spec.get("purpose"), 500)
        if purpose:
            rules.append(f"purpose: {purpose}")
        required_elements = _text_list(structure_spec.get("required_elements"), 8, 240)
        if required_elements:
            rules.append("mandatory elements: " + "; ".join(required_elements))
        information_elements = _text_list(structure_spec.get("information_elements"), 8, 240)
        if information_elements:
            rules.append("information elements: " + "; ".join(information_elements))
        layout_text = _text(structure_spec.get("layout") or structure_spec.get("composition"), 500)
        if layout_text:
            rules.append(f"layout: {layout_text}")
        avoid = _text_list(structure_spec.get("avoid"), 8, 200)
        if avoid:
            rules.append("avoid: " + "; ".join(avoid))
        rubric = _text_list(structure_spec.get("quality_rubric"), 8, 240)
        if rubric:
            rules.append("acceptance criteria: " + "; ".join(rubric))
    return "; ".join(rules)


def _default_visual_plan(
    item: dict,
    template: dict,
    profile: Optional[dict],
    style_lock: dict,
    shot_category: str,
    framing: str,
    reference_count: int,
) -> dict:
    slot_key = _text(item.get("slot_key"), 80)
    structure_spec = item.get("structure_spec") if isinstance(item.get("structure_spec"), dict) else {}
    defaults = dict((_VISUAL_PLAN_DEFAULTS.get(slot_key) if profile else None) or {
        "subject_state": "primary",
        "instances": 1,
        "scene": (
            _text(structure_spec.get("scene"), 220)
            or _text(template.get("defaults", {}).get("background"), 220)
            or "clean commercial product setting"
        ),
        "composition": (
            _text(structure_spec.get("composition"), 500)
            or _text(structure_spec.get("layout"), 500)
            or f"single clear product presentation for {template['name']}"
        ),
        "background": (
            _text(structure_spec.get("background"), 220)
            or (_scene_background(style_lock) if shot_category == "scene" else "clean commercial studio background")
        ),
        "lighting": (
            _text(structure_spec.get("lighting"), 180)
            or style_lock.get("lighting")
            or DEFAULT_STYLE_LOCK["lighting"]
        ),
        "props": (
            _text(structure_spec.get("props"), 220)
            or "only props explicitly required by the template"
        ),
        "focus": (
            _text(structure_spec.get("focus"), 240)
            or "exact product identity and the primary purpose of this slot"
        ),
    })
    if structure_spec:
        if structure_spec.get("background_hex"):
            defaults["background_hex"] = structure_spec["background_hex"]
        if structure_spec.get("visual_direction"):
            defaults["creative_direction"] = structure_spec["visual_direction"]
    if profile and slot_key == "hero-03":
        defaults["scene"] = _scene_background(style_lock)
        defaults["background"] = _scene_background(style_lock)
    if slot_key.startswith("detail-custom-") and template["id"] == "infographic":
        defaults["subject_state"] = "primary"
        defaults["instances"] = 1
    targets = _composition_targets(template["id"], profile, slot_key)
    if structure_spec:
        for key in _VISUAL_PLAN_NUMERIC_LIMITS:
            if structure_spec.get(key) not in (None, ""):
                targets[key] = structure_spec[key]
    defaults.update(targets)
    plan = {
        **defaults,
        "camera_angle": shot_category,
        "framing": framing,
        "pose": _angle_direction(shot_category),
    }
    if reference_count and item.get("use_reference", True) is not False:
        plan["reference_indexes"] = list(range(1, min(reference_count, 8) + 1))
    else:
        plan["reference_indexes"] = []
    plan["origin"] = (
        "ai"
        if template.get("id") == DYNAMIC_TEMPLATE_ID or isinstance(template.get("_structure_spec"), dict)
        else "template"
    )
    return plan


def _normalize_visual_plan(
    value: object,
    base: dict,
    reference_states: list[dict],
    reference_count: int,
    use_reference: bool,
    allowed_categories: Optional[set[str]] = None,
) -> dict:
    raw = value if isinstance(value, dict) else {}
    plan = dict(base)
    declared_origin = _visual_key(raw.get("origin"))
    preserve_template = declared_origin == "template"
    changed = declared_origin == "ai"
    for field, limit in _VISUAL_PLAN_TEXT_LIMITS.items():
        if field in {"creative_prompt", "final_prompt"}:
            continue
        candidate = _text(raw.get(field), limit)
        if candidate:
            plan[field] = candidate
            if not preserve_template and field != "director_note":
                changed = True
    prompt_mode = _text(raw.get("prompt_mode") or base.get("prompt_mode"), 16).lower()
    if prompt_mode not in _VISUAL_PLAN_PROMPT_MODES:
        prompt_mode = ""
    creative_prompt = _sanitize_creative_prompt(raw.get("creative_prompt"))
    if creative_prompt:
        plan["creative_prompt"] = creative_prompt
        if not preserve_template:
            changed = True
    final_prompt = (
        _sanitize_creative_prompt(
            raw.get("final_prompt"),
            max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
        )
        if prompt_mode == "direct"
        else _sanitize_final_prompt(raw.get("final_prompt"))
    )
    if final_prompt:
        plan["final_prompt"] = final_prompt
        if prompt_mode:
            plan["prompt_mode"] = prompt_mode
        if not preserve_template:
            changed = True
    for field, (low, high) in _VISUAL_PLAN_NUMERIC_LIMITS.items():
        raw_value = raw.get(field)
        if raw_value in (None, ""):
            continue
        try:
            value = int(round(float(raw_value)))
        except (TypeError, ValueError):
            continue
        plan[field] = max(low, min(high, value))
        if not preserve_template:
            changed = True
    state_key, state_label = _resolve_reference_state(raw.get("subject_state"), reference_states)
    if state_key:
        plan["subject_state"] = state_key
        if raw.get("subject_state") and not preserve_template:
            changed = True
    if state_label:
        plan["subject_state_label"] = state_label
    try:
        instances = int(raw.get("instances", plan.get("instances", 1)))
    except (TypeError, ValueError):
        instances = int(plan.get("instances", 1))
    plan["instances"] = max(1, min(6, instances))
    category = _visual_key(raw.get("camera_angle"))
    if category in _VISUAL_CATEGORIES and (
        not allowed_categories or category in allowed_categories
    ):
        plan["camera_angle"] = category
        if not preserve_template:
            changed = True
    framing = _visual_key(raw.get("framing"))
    if framing in _VISUAL_FRAMINGS:
        plan["framing"] = framing
        if not preserve_template:
            changed = True
    background_hex = _normalize_hex(str(raw.get("background_hex") or ""))
    if background_hex:
        plan["background_hex"] = background_hex
        if not preserve_template:
            changed = True
    raw_indexes = raw.get("reference_indexes")
    indexes: list[int] = []
    if use_reference and isinstance(raw_indexes, list):
        for entry in raw_indexes:
            try:
                number = int(entry)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= reference_count:
                indexes.append(number)
    if not use_reference:
        indexes = []
    elif not indexes:
        indexes = list(range(1, min(reference_count, 8) + 1))
    plan["reference_indexes"] = list(dict.fromkeys(indexes))
    plan["subject_state"] = str(plan.get("subject_state") or "primary")
    if changed:
        plan["origin"] = "ai"
    elif preserve_template:
        plan["origin"] = "template"
    return plan


def _semantic_text(value: object) -> str:
    return re.sub(r"[^\w]+", " ", str(value or "").casefold(), flags=re.UNICODE).strip()


def _visual_plan_rule(plan: dict, *, coverage_text: str = "") -> str:
    if not isinstance(plan, dict):
        return ""
    fields = (
        ("scene", "scene"),
        ("pose", "pose"),
        ("camera_angle", "camera angle"),
        ("framing", "framing"),
        ("composition", "composition"),
        ("background", "background"),
        ("lighting", "lighting"),
        ("props", "props"),
        ("focus", "focus"),
        ("copy_space", "copy space"),
        ("creative_direction", "creative direction"),
        ("category_direction", "category direction"),
        ("director_note", "adaptive director note"),
    )
    parts = []
    state = _text(plan.get("subject_state_label") or plan.get("subject_state"), 80)
    if state:
        parts.append(f"product state {state}")
    instances = int(plan.get("instances") or 1)
    if instances > 1:
        parts.append(f"intentional instances {instances}")
    covered = _semantic_text(coverage_text)
    for field, label in fields:
        value = _text(plan.get(field), 260)
        if value:
            normalized_value = _semantic_text(value)
            if len(normalized_value) >= 12 and normalized_value in covered:
                continue
            parts.append(f"{label} {value}")
    background_hex = _text(plan.get("background_hex"), 16)
    if background_hex and background_hex not in " ".join(parts):
        parts.append(f"background hex {background_hex}")
    if not parts:
        return ""
    return (
        "Slot visual plan (unique to this image; highest-priority composition direction, "
        "do not reuse another slot's pose, grouping or layout): "
        + "; ".join(parts)
        + "."
    )


def _sanitize_creative_prompt(value: object, *, max_length: int = 1800) -> str:
    text = _text(value, max_length)
    if not text:
        return ""
    segments = re.split(r"(?<=[.!?。！？])\s+|\n+", text)
    forbidden = re.compile(
        r"\b(?:shop now|buy now|cta|call[- ]to[- ]action|guaranteed|certified|"
        r"clinically proven|fda approved|ce mark)\b|立即购买|马上抢购|购物车|保证认证",
        re.IGNORECASE,
    )
    negative = re.compile(r"\b(?:no|without|avoid|never|do not)\b|不要|禁止|无", re.IGNORECASE)
    kept = [
        segment.strip()
        for segment in segments
        if segment.strip()
        and (not forbidden.search(segment) or negative.search(segment))
    ]
    return " ".join(kept)[:max_length].strip()


def _strip_campaign_style_lock(value: str) -> str:
    return re.sub(
        r"(?is)\bCampaign Style Lock\s*:.*?(?:\.\s+|$)",
        "",
        value,
        count=1,
    ).strip()


def _sanitize_final_prompt(value: object) -> str:
    cleaned = _sanitize_creative_prompt(
        value,
        max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
    )
    if not cleaned:
        return ""
    cleaned = _strip_campaign_style_lock(cleaned)
    return _text(cleaned, ECOM_FINAL_PROMPT_TEXT_MAX)


def _reconciled_creative_prompt(
    plan: dict,
    *,
    background_mode: str = "",
    visible_text_allowed: bool = True,
    max_length: int = 1800,
) -> str:
    prompt_text = (
        _sanitize_creative_prompt(plan.get("creative_prompt"), max_length=max_length)
        if isinstance(plan, dict)
        else ""
    )
    if not prompt_text:
        return ""
    negative = re.compile(r"\b(?:no|without|avoid|never|do not)\b|不要|禁止|无", re.IGNORECASE)
    white_conflicts = re.compile(
        r"\b(?:dark|black|colored|colourful|colorful|gradient|patterned|textured|"
        r"wood|stone|marble|fabric|outdoor|garden|street)\s+(?:background|backdrop|surface|setting)\b",
        re.IGNORECASE,
    )
    dark_conflicts = re.compile(
        r"\b(?:pure white|white|bright|pastel|light)\s+(?:background|backdrop|surface|setting)\b",
        re.IGNORECASE,
    )
    text_conflicts = re.compile(
        r"\b(?:headline|caption|captions|typography|text overlay|text block|callout label|"
        r"headline text|subtitle|price tag|badge|labels?)\b|标题|文案|文字排版|卖点标签|价格标签",
        re.IGNORECASE,
    )
    segments = re.split(r"(?<=[.!?。！？])\s+|\n+", prompt_text)
    kept = []
    for segment in segments:
        value = segment.strip()
        if not value:
            continue
        if (
            background_mode == "white"
            and white_conflicts.search(value)
            and not negative.search(value)
        ):
            continue
        if (
            background_mode == "dark"
            and dark_conflicts.search(value)
            and not negative.search(value)
        ):
            continue
        if (
            not visible_text_allowed
            and text_conflicts.search(value)
            and not negative.search(value)
        ):
            continue
        kept.append(value)
    return " ".join(kept)[:max_length].strip()


def _reconciled_final_prompt(
    plan: dict,
    *,
    background_mode: str = "",
    visible_text_allowed: bool = True,
) -> str:
    if not isinstance(plan, dict):
        return ""
    if plan.get("prompt_mode") == "direct":
        return _sanitize_creative_prompt(
            plan.get("final_prompt"),
            max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
        )
    return _reconciled_creative_prompt(
        {"creative_prompt": plan.get("final_prompt")},
        background_mode=background_mode,
        visible_text_allowed=visible_text_allowed,
        max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
    )


def _plan_background_mode(plan: object) -> str:
    if not isinstance(plan, dict):
        return ""
    background_hex = _normalize_hex(str(plan.get("background_hex") or ""))
    if background_hex:
        luminance = _hex_luminance(background_hex)
        if luminance >= 0.97:
            return "white"
        if luminance <= 0.35:
            return "dark"
        return "light"
    background_text = str(plan.get("background") or "").casefold()
    if any(token in background_text for token in ("pure white", "#ffffff", "白底", "纯白")):
        return "white"
    if any(token in background_text for token in ("black background", "dark background", "黑底", "深色背景")):
        return "dark"
    return ""


def _creative_prompt_rule_from_text(prompt_text: str) -> str:
    prompt_text = _text(prompt_text, 1600)
    if not prompt_text:
        return ""
    return (
        "AI-authored creative prompt for this slot (apply it together with all mandatory identity, "
        f"template, text, platform and exclusion rules): {prompt_text}"
    )


def _creative_prompt_rule(plan: dict) -> str:
    return _creative_prompt_rule_from_text(_reconciled_creative_prompt(plan))


def _final_prompt_rule_from_text(prompt_text: str) -> str:
    prompt_text = _text(prompt_text, ECOM_FINAL_PROMPT_TEXT_MAX)
    if not prompt_text:
        return ""
    return (
        "Final execution prompt authored for this slot (apply it together with the mandatory "
        f"identity, template, text, platform and exclusion rules): {prompt_text}"
    )


def _detail_infographic_rule(
    slot_section: str,
    *,
    overlay_text: bool = False,
    visible_text: bool = True,
) -> str:
    if slot_section != "detail":
        return ""
    if overlay_text:
        text_tail = (
            "reserve these zones and keep the base image completely free of text; "
            "typography will be composited afterward."
        )
    elif visible_text:
        text_tail = "render only supplied text."
    else:
        text_tail = "reserve these zones and do not add unsupplied text."
    return (
        "E-commerce infographic detail-page structure: structured information layout with a "
        "clear headline zone and 2-4 short benefit labels, icon callouts, steps, comparison or "
        "trust modules; "
        + text_tail
        + " Keep the product inside the layout and never reduce this screen to a plain product photo."
    )


def _compose_prompt_parts(
    parts: list[tuple[str, str, int]],
    max_length: int,
) -> tuple[str, list[str]]:
    seen: set[str] = set()
    active: list[tuple[str, str, int]] = []
    dropped: list[str] = []
    for name, value, priority in parts:
        text_value = str(value or "").strip()
        if not text_value:
            continue
        normalized = _semantic_text(text_value)
        if not normalized or normalized in seen:
            dropped.append(name)
            continue
        seen.add(normalized)
        active.append((name, text_value, priority))
    prompt = "\n".join(item[1] for item in active)
    for priority in (2, 1):
        while len(prompt) > max_length:
            index = next(
                (
                    position
                    for position in range(len(active) - 1, -1, -1)
                    if active[position][2] == priority
                ),
                None,
            )
            if index is None:
                break
            dropped.append(active[index][0])
            active.pop(index)
            prompt = "\n".join(item[1] for item in active)
    return prompt, dropped


_TEMPLATE_STRUCTURE_GUARD_FIELDS = ("composition", "camera", "focus_area")
_TEMPLATE_COPY_PROMPT_FIELDS = {
    "cta",
    "cta_text",
    "feature_list",
    "features",
    "headline",
    "headline_text",
    "labels",
    "price",
    "price_info",
    "subtitle",
    "subtitle_text",
}


def _template_structure_guardrail(fields: dict, context: dict[str, str]) -> str:
    parts = []
    for key in _TEMPLATE_STRUCTURE_GUARD_FIELDS:
        resolved = _resolve_placeholders(fields.get(key) or "", context)
        if resolved:
            parts.append(f"{key.replace('_', ' ')} {resolved}")
    if not parts:
        return ""
    return (
        "Template structure guardrails (preserve these template cues alongside the slot visual plan): "
        + "; ".join(parts)
        + "."
    )


def _template_fidelity_rule(
    fields: dict,
    context: dict[str, str],
    *,
    coverage_text: str = "",
    skip_fields: Optional[set[str]] = None,
) -> str:
    """Preserve template-specific prompt fields that the slot plan does not own."""
    if not isinstance(fields, dict):
        return ""
    skipped = set(_PLAN_OWNED_PROMPT_FIELDS) | _TEMPLATE_COPY_PROMPT_FIELDS | set(skip_fields or ())
    covered = _semantic_text(coverage_text)
    seen: set[str] = set()
    cues: list[str] = []
    total = 0
    for raw_key, raw_value in fields.items():
        key = str(raw_key)
        if key in skipped:
            continue
        resolved = _text(_resolve_placeholders(raw_value, context), 420)
        normalized = _semantic_text(resolved)
        if not resolved or len(normalized) < 3 or normalized in seen:
            continue
        if len(normalized) >= 18 and normalized in covered:
            continue
        label = key.replace("_", " ").strip()
        cue = resolved if label == "type" else f"{label}: {resolved}"
        if total + len(cue) > 1400:
            break
        cues.append(cue)
        seen.add(normalized)
        total += len(cue)
    if not cues:
        return ""
    return (
        "Template fidelity cues (preserve these template-specific requirements while following "
        "the slot visual plan): "
        + "; ".join(cues)
        + "."
    )


def _director_note_rule(plan: dict) -> str:
    note = _text(plan.get("director_note"), 360) if isinstance(plan, dict) else ""
    return f"Adaptive correction for this image: {note}." if note else ""


def _composition_constraint_rule(plan: dict, language: str) -> str:
    if not isinstance(plan, dict):
        return ""
    parts = []
    subject_ratio = plan.get("subject_ratio_pct")
    if isinstance(subject_ratio, (int, float)):
        parts.append(f"product occupies about {int(subject_ratio)}% of the frame")
    whitespace = plan.get("whitespace_pct")
    if isinstance(whitespace, (int, float)):
        parts.append(f"keep at least {int(whitespace)}% clean uncluttered whitespace")
    if language != "none":
        headline_pt = plan.get("headline_pt")
        if isinstance(headline_pt, (int, float)):
            parts.append(f"headline around {int(headline_pt)}pt")
        label_pt = plan.get("label_pt")
        if isinstance(label_pt, (int, float)):
            parts.append(f"labels around {int(label_pt)}pt")
    if not parts:
        return ""
    return "Quantitative composition requirements: " + "; ".join(parts) + "."


def _reference_state_rule(
    plan: dict,
    reference_states: list[dict],
    *,
    use_reference: bool,
    slot_key: str,
    comparison_competitor: bool,
) -> str:
    if not use_reference or not isinstance(plan, dict):
        return ""
    state_key = str(plan.get("subject_state") or "primary")
    state_label = _text(plan.get("subject_state_label"), 80)
    instances = max(1, int(plan.get("instances") or 1))
    if comparison_competitor:
        subject = "right-hand reference product"
    elif slot_key == "detail-06":
        subject = "reference product in each scene card"
    else:
        subject = "product"
    if state_key in {"both", "all"}:
        labels = state_label or " / ".join(item["label"] for item in reference_states[:3])
        return (
            f"State control: show only the planned product states ({labels}) as separate intentional instances; "
            "do not add any other state or accidental duplicate."
        )
    if state_key not in {"primary", "detail"}:
        label = state_label or next(
            (item["label"] for item in reference_states if item["key"] == state_key),
            state_key,
        )
        return (
            f"State control: depict only the {label} version of the {subject}. "
            "The reference may show several configurations together; omit every other state and never copy "
            "the multi-state arrangement from the reference. "
            + (f"Repeat the same selected state intentionally {instances} times only where the composition requires it."
               if instances > 1 else "Show exactly one instance unless the layout explicitly separates comparison sides or scene cards.")
        )
    if len(reference_states) > 1:
        return (
            f"State control: the reference shows multiple product states; choose one primary usable state for the {subject}, "
            "render that state alone and omit the others. Never reproduce all reference states side by side."
        )
    return (
        f"State control: show one primary usable state of the {subject}; "
        "do not duplicate the product unless the composition explicitly requires multiple cards or comparison sides."
    )


def _conversion_driver_rule(driver: str) -> str:
    rules = {
        "visual": (
            "Conversion driver: visual-first. Lead with silhouette, authentic material and construction, "
            "then one restrained use context."
        ),
        "pain": (
            "Conversion driver: pain-point-led. Move from a recognizable everyday problem to the visible "
            "mechanism, concrete benefit evidence and trust proof."
        ),
        "emotion": (
            "Conversion driver: emotional-value-led. Open with a mood hook, show lifestyle aspiration and "
            "present the product as the enabler of that emotional payoff."
        ),
    }
    return rules.get(driver, rules["visual"])


def _hex_luminance(value: str) -> float:
    raw = _normalize_hex(value).lstrip("#")
    if len(raw) != 6:
        return 1.0
    red, green, blue = (int(raw[index:index + 2], 16) / 255 for index in (0, 2, 4))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _profile_background(mode: str, style_lock: dict) -> str:
    palette = [
        color
        for item in (style_lock.get("palette") or [])
        if (color := _normalize_hex(str(item)))
    ]
    if mode == "white":
        return "#FFFFFF"
    if mode == "dark":
        dark = [color for color in palette if _hex_luminance(color) <= 0.30]
        return min(dark, key=_hex_luminance) if dark else "#2B241F"
    if mode == "light":
        light = []
        for color in palette:
            raw = color.lstrip("#")
            red, green, blue = (int(raw[index:index + 2], 16) for index in (0, 2, 4))
            if (
                color != "#FFFFFF"
                and 0.82 <= _hex_luminance(color) <= 0.97
                and red >= green >= blue
            ):
                light.append(color)
        return max(light, key=_hex_luminance) if light else "#F7F4EF"
    return style_lock.get("background") or DEFAULT_STYLE_LOCK["background"]


def _normalize_product(
    payload: dict,
    style_lock: dict,
    copy_language: str = "zh",
    text_render_mode: str = "ai",
) -> dict:
    raw = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    product_name = _text(payload.get("product_name") or raw.get("name"), 160)
    if not product_name:
        raise image_studio.ImageStudioError("请输入商品名称。", "IMAGE_ECOM_PRODUCT_REQUIRED")
    colors = [color for item in _text_list(raw.get("brand_colors") or style_lock.get("palette"), 8, 16) if (color := _normalize_hex(item))]
    if not colors:
        colors = list(style_lock["palette"])
    return {
        "name": product_name,
        "description": _text(raw.get("description"), 2000),
        "material": _text(raw.get("material"), 500),
        "selling_points": _text_list(raw.get("selling_points"), 8, 240),
        "brand_colors": colors,
        "dimensions": _text(raw.get("dimensions"), 500),
        "headline": _plain_text(raw.get("headline"), 80),
        "subtitle": _plain_text(raw.get("subtitle"), 160),
        "cta": "",
        "price": _text(raw.get("price"), 80),
        "usage_steps": _text(raw.get("usage_steps"), 800),
        "target_audience": _text(raw.get("target_audience"), 500),
        "usage_scenario": _text(raw.get("usage_scenario"), 1000),
        "brand_restrictions": _text(raw.get("brand_restrictions"), 1000),
        "before_state": _text(raw.get("before_state"), 300),
        "after_state": _text(raw.get("after_state"), 300),
        "copy_language": copy_language if copy_language in {"zh", "en", "none"} else "zh",
        "text_render_mode": text_render_mode if text_render_mode in TEXT_RENDER_MODES else "ai",
    }


def _localize_product_copy(product: dict) -> dict:
    language = product.get("copy_language", "zh")
    if language == "none":
        product.update({
            "selling_points": [],
            "headline": "",
            "subtitle": "",
            "cta": "",
            "price": "",
            "dimensions": "",
            "usage_steps": "",
        })
        return product
    if language != "en":
        return product
    product["selling_points"] = [
        item
        for item in (product.get("selling_points") or [])
        if not _has_cjk(item) and re.search(r"[A-Za-z]", item)
    ]
    for key in ("headline", "subtitle", "cta", "usage_steps"):
        value = _text(product.get(key), 800)
        product[key] = "" if _has_cjk(value) else value
    for key in ("price", "dimensions"):
        value = _text(product.get(key), 500)
        product[key] = value if not _has_cjk(value) else ""
    return product


def _placeholder_context(product: dict, style_lock: dict, platform: str, category: str, has_reference: bool) -> dict[str, str]:
    language = product.get("copy_language", "zh")
    is_zh = language == "zh"

    def localized(english: str, chinese: str) -> str:
        return chinese if is_zh else english

    points = _copy_list(product["selling_points"], [], language)
    description = product["description"]
    product_summary = localized(" — ", "，").join(part for part in (product["name"], description) if part)
    features = "" if language == "none" else localized("; ", "；").join(points)
    colors = localized(", ", "、").join(style_lock["palette"])
    headline = _copy_text(product["headline"], "", language)
    subtitle = _copy_text(product["subtitle"], "", language)
    cta = ""
    price = _copy_text(product["price"], "", language, allow_numeric=True)
    dimensions = _copy_text(product["dimensions"], "", language, allow_numeric=True)
    usage_steps = _copy_text(product["usage_steps"], "", language)
    before_label = _copy_text(
        product.get("before_state"),
        localized("dull, dry, uneven appearance", "暗沉、干燥、不均匀的外观"),
        language,
    )
    after_label = _copy_text(
        product.get("after_state"),
        localized("radiant, smooth, healthy appearance", "明亮、光滑、健康的外观"),
        language,
    )
    exact_points = [] if language == "none" else [item for item in points if item]
    exact_points = (exact_points + ["", "", "", ""])[:4]
    base = {
        "product": product["name"],
        "product_description": product_summary,
        "product_list": product["name"],
        "product_set_description": product["name"],
        "category": category or localized("e-commerce product", "电商商品"),
        "material_description": product["material"] or localized(
            "match the exact material and surface texture shown in the references",
            "准确呈现参考图中的材质与表面纹理",
        ),
        "texture_description": product["material"] or localized(
            "match the exact material texture shown in the references",
            "准确呈现材质纹理",
        ),
        "feature_list": features,
        "f1": exact_points[0],
        "f2": exact_points[1],
        "f3": exact_points[2],
        "f4": exact_points[3],
        "headline": headline,
        "headline_text": headline,
        "subtitle": subtitle,
        "subtitle_text": subtitle,
        "cta": cta,
        "cta_text": cta,
        "price": price,
        "price_info": price,
        "brand_colors": colors,
        "colors": colors,
        "color_scheme": colors,
        "color": style_lock["palette"][0],
        "background": style_lock["background"],
        "background_description": style_lock["background"],
        "background_material": style_lock["background"],
        "lighting": style_lock["lighting"],
        "lighting_style": style_lock["lighting"],
        "visual_style": style_lock["camera"],
        "style": style_lock["camera"],
        "camera_setup": style_lock["camera"],
        "dimensions": dimensions,
        "size_annotations": dimensions,
        "measurements": dimensions,
        "usage_steps": usage_steps,
        "n": "3",
        "platform_style": platform or localized("general e-commerce", "通用电商"),
        "props": localized(
            "a minimal set of relevant supporting props that never obscure or replace the product",
            "少量与商品用途相关的辅助道具，不能遮挡或抢夺主体",
        ),
        "prop_list": localized(
            "a minimal set of relevant supporting props that never obscure or replace the product",
            "少量与商品用途相关的辅助道具，不能遮挡或抢夺主体",
        ),
        "decorative_elements": localized(
            "restrained brand-consistent decorative elements",
            "克制的品牌装饰元素",
        ),
        "packaging_components": localized(
            "full spread: product, outer box, tissue, ribbon, brand card",
            "完整陈列：商品、外盒、包装纸、丝带和品牌卡",
        ),
        "component_list": localized(
            "only the actual components of this exact product; never add, remove or substitute parts",
            "准确展示已确认的商品组件，不增加不存在的配件",
        ),
        "materials": product["material"] or localized(
            "render the exact material shown in the references",
            "根据参考图准确呈现材料",
        ),
        "surface": style_lock["background"],
        "scene": style_lock["background"],
        "scene_description": style_lock["background"],
        "detailed_scene": style_lock["background"],
        "setting": style_lock["background"],
        "interior": style_lock["background"],
        "location": style_lock["background"],
        "mood_description": localized(
            "clear, trustworthy and consistent with the brand tone",
            "清晰、可信、符合品牌气质",
        ),
        "mood_and_lighting": style_lock["lighting"],
        "time_of_day": localized("natural daylight", "自然光时段"),
        "composition_style": localized(
            "clear focal subject, generous whitespace and a clean visual hierarchy",
            "主体明确，留白充足，层次清晰",
        ),
        "focus_area": localized(
            "material, craftsmanship and core construction",
            "材质、做工与核心结构",
        ),
        "before": before_label,
        "after": after_label,
        "before_description": before_label,
        "after_description": after_label,
        "before_state": before_label,
        "after_state": after_label,
        "effects": localized(
            "a restrained and believable visual demonstration without invented claims",
            "克制且可信的效果展示",
        ),
        "data_elements": localized(
            "simple icons and short English labels only; never invent statistics or certifications",
            "简洁图标和短标签，不展示未经确认的数据",
        ),
        "data": localized(
            "use only confirmed specifications and selling points",
            "仅使用已确认的规格与卖点",
        ),
        "data_points": features,
        "art_style": style_lock["camera"],
        "creative_concept": localized(
            "a clear, commercially usable concept built around the product's confirmed benefits",
            "围绕核心卖点构建清晰、可商用视觉概念",
        ),
        "special_effects": localized(
            "subtle and natural visual effects that preserve the product geometry",
            "克制、自然的视觉效果",
        ),
        "dramatic_environment": style_lock["background"],
        "person": localized("a natural, realistic human model", "自然真实的人物模特"),
        "person_description": localized(
            "a natural-looking person matched to the product's use scenario",
            "自然真实、与商品使用场景匹配的人物",
        ),
        "expression_description": localized("a relaxed, natural expression", "放松自然的表情"),
        "outfit": localized(
            "simple neutral clothing that does not compete with the product",
            "简洁中性、与商品协调的服装",
        ),
        "host_description": localized("a natural and credible livestream host", "自然真实的主播人物"),
        "product_demonstration": localized(
            "clearly demonstrate the exact product's purpose and confirmed benefits",
            "清晰展示商品用途与核心卖点",
        ),
        "additional_info": localized(
            "use confirmed product information only; never invent certifications or data",
            "只使用已确认的商品信息，不虚构认证或数据",
        ),
        "business": product["name"],
        "business_description": description or product["name"],
        "overlay_elements": localized(
            "only confirmed short copy and clean labels; no additional words",
            "只使用已确认的短文案和简洁标签",
        ),
    }
    if has_reference:
        base["product_description"] += localized(
            " — the exact product and appearance must match the attached references",
            "，商品外观以参考图为准",
        )
    return base


def _resolve_placeholders(value: object, context: dict[str, str]) -> str:
    return re.sub(r"\{([A-Za-z0-9_]+)\}", lambda match: context.get(match.group(1), ""), str(value or "")).strip()


def _shot_direction(template_id: str, variant: str) -> str:
    directions = {
        "hero-image": "eye-level front view with a slight 3/4 turn, showing the complete product silhouette",
        "lifestyle-scene": "eye-level lifestyle view with the product recognizable at natural scale",
        "flat-lay": "90-degree overhead flat-lay of this exact product",
        "detail-macro": "extreme close-up macro view focused on the selected visible product detail",
        "poster-banner": "clean commercial hero composition with strong visual separation between product and copy",
        "social-media": "casual handheld smartphone perspective, slightly off-center",
        "ugc-style": "authentic user-generated phone-camera perspective",
        "model-showcase": "natural model-use or held-product view with the product unobstructed",
        "before-after": "matched before/after presentation with consistent scale and clear comparison across the divider",
        "packaging": "packaging design presentation showing the product and specified packaging components together",
        "infographic": "clean structured information layout with the product as the focal element",
        "creative-concept": "conceptual campaign angle that preserves the exact product silhouette",
        "size-spec": "front or side orthographic-style product view suitable for dimension callouts",
        "multi-product": "organized composition using the exact product and its real set components",
        "livestream": "natural livestream camera perspective with the host presenting the exact product",
        "try-on-virtual": "natural in-use lifestyle composition with the exact product worn or integrated",
        "exploded-view": "technical exploded view of only this product's actual components",
        "ghost-mannequin": "invisible-mannequin presentation preserving exact shape and construction",
        "multi-angle-grid": "structured grid showing multiple distinct views of the same exact product",
        "magazine-editorial": "editorial magazine composition with a deliberate flattering angle",
        "seasonal-campaign": "seasonal campaign composition with restrained props",
        "luxury-atmospherics": "dramatic luxury angle with the exact product geometry unchanged",
        "device-mockup": "angled device presentation showing the exact product appearance",
        "storefront": "architectural storefront perspective with the exact product as the hero",
        "sports-campaign": "dynamic sports campaign angle with the product structure intact",
    }
    direction = directions.get(template_id, "consistent commercial product camera angle")
    if template_id == "detail-macro" and variant in {"formula", "craftsmanship"}:
        direction = (
            "tight macro close-up of a genuine formula or craftsmanship detail of this same product"
            if variant == "formula"
            else "tight macro close-up of seams, joints and construction details of this same product"
        )
    return direction


def _shot_category(template_id: str) -> str:
    categories = {
        "hero-image": "front",
        "lifestyle-scene": "scene",
        "flat-lay": "top",
        "detail-macro": "macro",
        "poster-banner": "front",
        "social-media": "scene",
        "ugc-style": "scene",
        "model-showcase": "model",
        "before-after": "front",
        "packaging": "front",
        "infographic": "front",
        "creative-concept": "front",
        "size-spec": "side",
        "multi-product": "front",
        "livestream": "model",
        "try-on-virtual": "model",
        "exploded-view": "top",
        "ghost-mannequin": "front",
        "multi-angle-grid": "top",
        "magazine-editorial": "side",
        "seasonal-campaign": "front",
        "luxury-atmospherics": "low",
        "device-mockup": "side",
        "storefront": "scene",
        "sports-campaign": "low",
    }
    return categories.get(template_id, "front")


def _angle_direction(category: str) -> str:
    directions = {
        "front": "eye-level three-quarter front view showing the complete product silhouette",
        "side": "clean side-profile view showing the exact product thickness and construction",
        "top": "directly overhead 90-degree top-down view of the exact product",
        "rear": "rear three-quarter view showing only construction details supported by the reference images",
        "low": "controlled low-angle hero view without distorting the product proportions",
        "macro": "tight macro close-up of a genuine material or construction detail of this same product",
        "scene": "eye-level environmental view with the product recognizable at natural scale",
        "model": "natural in-use or held-product view with the complete product clearly visible",
    }
    return directions.get(category, directions["front"])


ANGLE_LABELS = {
    "front": "正面",
    "side": "侧面",
    "top": "俯视",
    "rear": "背面",
    "low": "低角度",
    "macro": "特写",
    "scene": "场景",
    "model": "模特",
}
_SAFE_ANGLES = ("side", "top", "front", "scene", "model", "macro", "low")
_SLOT_ALLOWED_CATEGORIES = {
    "hero-01": ("front", "side"),
    "hero-02": ("macro",),
    "hero-03": ("scene", "model", "top"),
    "hero-04": ("front", "side"),
    "hero-05": ("front", "low"),
    "detail-01": ("front", "side"),
    "detail-02": ("side", "front", "top"),
    "detail-03": ("top", "side"),
    "detail-04": ("top", "front"),
    "detail-05": ("low", "front", "side"),
    "detail-06": ("scene", "model"),
    "detail-07": ("macro",),
    "detail-08": ("front", "low", "side"),
}
_TEMPLATE_ALLOWED_CATEGORIES = {
    "hero-image": ("front", "side", "top", "macro", "low"),
    "lifestyle-scene": ("scene", "model", "front"),
    "flat-lay": ("top",),
    "detail-macro": ("macro",),
    "poster-banner": ("front", "side", "low"),
    "social-media": ("scene", "model"),
    "ugc-style": ("scene", "model"),
    "model-showcase": ("model", "scene"),
    "before-after": ("front", "side"),
    "packaging": ("front", "top", "side"),
    "infographic": ("front", "side", "top"),
    "creative-concept": ("front", "side", "low", "macro"),
    "size-spec": ("front", "side", "top"),
    "multi-product": ("front", "top"),
    "livestream": ("model", "scene"),
    "try-on-virtual": ("model", "scene"),
    "exploded-view": ("top", "macro"),
    "ghost-mannequin": ("front", "side"),
    "multi-angle-grid": ("top", "front"),
    "magazine-editorial": ("side", "front", "low"),
    "seasonal-campaign": ("scene", "front"),
    "luxury-atmospherics": ("low", "side", "front"),
    "device-mockup": ("side", "front", "top"),
    "storefront": ("scene", "front"),
    "sports-campaign": ("low", "side"),
}
_SLOT_FRAMING = {
    "hero-01": "full",
    "hero-02": "macro",
    "hero-03": "mid",
    "hero-04": "mid",
    "hero-05": "full",
    "detail-01": "full",
    "detail-02": "mid",
    "detail-03": "close",
    "detail-04": "mid",
    "detail-05": "full",
    "detail-06": "mid",
    "detail-07": "macro",
    "detail-08": "full",
}
_TEMPLATE_FRAMING = {
    "hero-image": "full",
    "lifestyle-scene": "mid",
    "flat-lay": "full",
    "detail-macro": "macro",
    "poster-banner": "full",
    "social-media": "mid",
    "ugc-style": "mid",
    "model-showcase": "full",
    "before-after": "mid",
    "packaging": "full",
    "infographic": "mid",
    "creative-concept": "full",
    "size-spec": "full",
    "multi-product": "full",
    "livestream": "mid",
    "try-on-virtual": "full",
    "exploded-view": "full",
    "ghost-mannequin": "full",
    "multi-angle-grid": "full",
    "magazine-editorial": "full",
    "seasonal-campaign": "mid",
    "luxury-atmospherics": "full",
    "device-mockup": "full",
    "storefront": "mid",
    "sports-campaign": "full",
}
_FRAMING_FLEXIBLE_SLOTS = {"hero-03", "hero-04", "detail-04", "detail-06"}
_FRAMING_FLEXIBLE_TEMPLATES = {
    "hero-image", "lifestyle-scene", "poster-banner", "social-media", "ugc-style",
    "packaging", "creative-concept", "seasonal-campaign", "storefront", "device-mockup",
}
_FRAMING_DIRECTIONS = {
    "full": "full-product framing with the complete silhouette clearly visible",
    "mid": "medium framing with the product clearly legible at natural scale",
    "close": "tight close-up on a meaningful product detail",
    "macro": "extreme macro focus on genuine texture or construction",
}


def _slot_allowed_categories(item: dict) -> tuple[str, ...]:
    structure_spec = item.get("structure_spec")
    if isinstance(structure_spec, dict):
        configured = [
            item for item in _text_list(
                structure_spec.get("allowed_camera_angles"),
                8,
                40,
            )
            if _visual_key(item) in _VISUAL_CATEGORIES
        ]
        if configured:
            return tuple(dict.fromkeys(_visual_key(entry) for entry in configured))
    slot_key = _text(item.get("slot_key"), 80)
    template_id = _text(item.get("template_id"), 80)
    if _active_slot_profile(slot_key, template_id) and slot_key in _SLOT_ALLOWED_CATEGORIES:
        return _SLOT_ALLOWED_CATEGORIES[slot_key]
    return _TEMPLATE_ALLOWED_CATEGORIES.get(template_id, ("front", "side"))


def _slot_initial_framing(item: dict) -> str:
    structure_spec = item.get("structure_spec")
    if isinstance(structure_spec, dict):
        configured = _visual_key(structure_spec.get("default_framing"))
        if configured in _VISUAL_FRAMINGS:
            return configured
    slot_key = _text(item.get("slot_key"), 80)
    template_id = _text(item.get("template_id"), 80)
    if _active_slot_profile(slot_key, template_id) and slot_key in _SLOT_FRAMING:
        return _SLOT_FRAMING[slot_key]
    return _TEMPLATE_FRAMING.get(template_id, "full")


def _slot_is_framing_flexible(item: dict) -> bool:
    structure_spec = item.get("structure_spec")
    if isinstance(structure_spec, dict) and structure_spec.get("framing_flexible") is True:
        return True
    slot_key = _text(item.get("slot_key"), 80)
    template_id = _text(item.get("template_id"), 80)
    return (
        (_active_slot_profile(slot_key, template_id) is not None and slot_key in _FRAMING_FLEXIBLE_SLOTS)
        or template_id in _FRAMING_FLEXIBLE_TEMPLATES
    )


def _reference_angle_warnings(
    categories: list[str],
    slots: list[dict],
    reference_views: list[str],
) -> list[str]:
    """参考图视角元数据存在时，只提示当前套图确实需要的特殊角度。"""
    available = set(reference_views)
    if not available:
        return []
    required = {"top", "low", "rear"}
    warnings = []
    for category in sorted(set(categories) & required):
        if category in available:
            continue
        titles = [
            _text(slot.get("title"), 80) or _text(slot.get("slot_key"), 80)
            for slot, current in zip(slots, categories)
            if current == category
        ]
        warnings.append(
            f"参考图未确认{ANGLE_LABELS.get(category, category)}视角：{'、'.join(titles[:3])}"
        )
    return warnings


def _plan_shot_sequence(
    slots: list[dict],
    reference_views: Optional[list[str]] = None,
) -> tuple[list[str], list[str], dict]:
    if not slots:
        return [], [], {
            "categories": [],
            "framing": [],
            "distinct": 0,
            "full_ratio": 0.0,
            "macro_count": 0,
            "warnings": [],
        }
    categories: list[str] = []
    framing: list[str] = []
    allowed: list[tuple[str, ...]] = []
    original_categories: list[str] = []
    for item in slots:
        profile = _active_slot_profile(
            _text(item.get("slot_key"), 80),
            _text(item.get("template_id"), 80),
        )
        options = _slot_allowed_categories(item)
        raw_plan = item.get("visual_plan") if isinstance(item.get("visual_plan"), dict) else {}
        planned = _visual_key(raw_plan.get("camera_angle"))
        initial = planned if planned in options else (
            str(profile["category"]) if profile else _shot_category(_text(item.get("template_id"), 80))
        )
        if initial not in options:
            options = (initial, *options)
        original_categories.append(initial)
        categories.append(initial)
        planned_framing = _visual_key(raw_plan.get("framing"))
        framing.append(
            planned_framing
            if planned_framing in _VISUAL_FRAMINGS
            else _slot_initial_framing(item)
        )
        allowed.append(tuple(dict.fromkeys(options)))

    def local_angles_valid(values: list[str], index: int) -> bool:
        start = max(0, index - 2)
        end = min(len(values), index + 3)
        return not any(
            values[pos] == values[pos + 1] == values[pos + 2]
            for pos in range(start, end - 2)
        )

    def replace_angle(index: int, category: str) -> bool:
        trial = list(categories)
        trial[index] = category
        if local_angles_valid(trial, index):
            categories[index] = category
            return True
        return False

    # 先消除连续三张同角度。
    for index in range(2, len(categories)):
        if categories[index] != categories[index - 1] or categories[index] != categories[index - 2]:
            continue
        for target_index in (index, index - 1, index - 2):
            replacement = next(
                (item for item in allowed[target_index] if item != categories[target_index]),
                "",
            )
            if replacement and replace_angle(target_index, replacement):
                break

    def ensure_distinct(indices: list[int], target: int) -> None:
        if len(indices) < target:
            return
        while len({categories[index] for index in indices}) < target:
            current_distinct = len({categories[index] for index in indices})
            missing = [item for item in _SAFE_ANGLES if item not in {categories[index] for index in indices}]
            replaced = False
            for candidate in missing:
                candidates = [
                    index for index in indices
                    if candidate in allowed[index] and categories[index] != candidate
                ]
                candidates.sort(key=lambda index: (
                    categories[index] == original_categories[index],
                    framing[index] in {"full", "macro"},
                ))
                for index in candidates:
                    trial = list(categories)
                    trial[index] = candidate
                    if (
                        local_angles_valid(trial, index)
                        and len({trial[pos] for pos in indices}) > current_distinct
                    ):
                        categories[:] = trial
                        replaced = True
                        break
                if replaced:
                    break
            if not replaced:
                break

    hero_indices = [index for index, item in enumerate(slots) if item.get("section", "hero") == "hero"]
    detail_indices = [index for index, item in enumerate(slots) if item.get("section") == "detail"]
    ensure_distinct(hero_indices, 3)
    ensure_distinct(detail_indices, 4 if len(detail_indices) >= 5 else min(3, len(detail_indices)))
    if len(slots) >= 3:
        ensure_distinct(list(range(len(slots))), 3)

    def ensure_presence(category: str, indices: list[int], target_distinct: int) -> None:
        if not indices or category in {categories[index] for index in indices}:
            return
        candidates = [
            index for index in indices
            if category in allowed[index] and categories[index] != category
        ]
        current_counts = {value: categories.count(value) for value in set(categories)}
        candidates.sort(key=lambda index: (
            current_counts.get(categories[index], 0) <= 1,
            category not in allowed[index],
            framing[index] in {"macro", "full"},
            index,
        ))
        for index in candidates:
            trial = list(categories)
            trial[index] = category
            if not local_angles_valid(trial, index):
                continue
            before_distinct = len({categories[pos] for pos in indices})
            after_distinct = len({trial[pos] for pos in indices})
            if after_distinct < min(before_distinct, target_distinct):
                continue
            categories[:] = trial
            return

    if len(slots) >= 5:
        ensure_presence("top", list(range(len(slots))), 3)
        ensure_presence("low", list(range(len(slots))), 3)

    # 宏观特写不足时，只在允许近景的槽位中补足，不把平铺或尺寸图强改成微距。
    for index, category in enumerate(categories):
        if category == "macro":
            framing[index] = "macro"
    required_close_macro = 2 if len(detail_indices) >= 5 else 1 if len(slots) >= 5 else 0
    close_macro_count = sum(
        1 for index in detail_indices if framing[index] in {"close", "macro"}
    ) if len(detail_indices) >= 5 else sum(
        1 for frame in framing if frame in {"close", "macro"}
    )
    if close_macro_count < required_close_macro:
        candidates = detail_indices if len(detail_indices) >= 5 else list(range(len(slots)))
        for index in candidates:
            if close_macro_count >= required_close_macro:
                break
            if "macro" not in allowed[index] or categories[index] == "macro":
                continue
            if replace_angle(index, "macro"):
                framing[index] = "macro"
                close_macro_count += 1

    # 全景图不超过 40%；优先把允许中景/近景的普通槽位收紧。
    if len(slots) >= 3:
        max_full = int(len(slots) * 0.4)
        full_indices = [index for index, value in enumerate(framing) if value == "full"]
        for index in full_indices:
            if len([item for item in framing if item == "full"]) <= max_full:
                break
            if not _slot_is_framing_flexible(slots[index]):
                continue
            framing[index] = "close" if categories[index] == "side" else "mid"

    for index, category in enumerate(categories):
        if category == "macro":
            framing[index] = "macro"
        elif framing[index] == "macro":
            framing[index] = "close"
        elif framing[index] == "full" and category in {"scene", "model"}:
            framing[index] = "mid"

    directions: list[str] = []
    for index, (item, category) in enumerate(zip(slots, categories)):
        slot_key = _text(item.get("slot_key"), 80)
        template_id = _text(item.get("template_id"), 80)
        variant = _text(item.get("variant"), 80)
        profile = _active_slot_profile(slot_key, template_id)
        raw_plan = item.get("visual_plan") if isinstance(item.get("visual_plan"), dict) else {}
        ai_planned_camera = (
            raw_plan.get("origin") == "ai"
            and (
                _visual_key(raw_plan.get("camera_angle")) in _SAFE_ANGLES
                or _visual_key(raw_plan.get("framing")) in _VISUAL_FRAMINGS
            )
        )
        if category != original_categories[index] or ai_planned_camera:
            angle = _angle_direction(category)
        elif profile:
            angle = str(profile["shot"])
        else:
            angle = _shot_direction(template_id, variant)
        directions.append(f"{angle}; {_FRAMING_DIRECTIONS[framing[index]]}")

    warnings: list[str] = []
    if len(hero_indices) >= 3 and len({categories[index] for index in hero_indices}) < 3:
        warnings.append("当前主图模板不支持足够的镜头变化")
    if len(detail_indices) >= 5 and len({categories[index] for index in detail_indices}) < 4:
        warnings.append("当前详情页模板不支持足够的镜头变化")
    if len(slots) >= 5 and "top" not in categories:
        warnings.append("当前模板组合没有可用的俯视视角")
    if len(slots) >= 5 and "low" not in categories:
        warnings.append("当前模板组合没有可用的低角度视角")
    if close_macro_count < required_close_macro:
        warnings.append("当前模板组合缺少足够的特写或微距镜头")
    if len(slots) >= 3 and sum(1 for item in framing if item == "full") > int(len(slots) * 0.4):
        warnings.append("当前模板组合无法把全景图控制在 40% 以内")
    known_reference_views = [
        item for item in (reference_views or [])
        if item in {"front", "side", "top", "rear", "low", "macro", "scene", "model"}
    ]
    warnings.extend(_reference_angle_warnings(categories, slots, known_reference_views))
    return directions, categories, {
        "categories": categories,
        "framing": framing,
        "distinct": len(set(categories)),
        "top_count": categories.count("top"),
        "low_count": categories.count("low"),
        "full_ratio": round(sum(1 for item in framing if item == "full") / len(slots), 3),
        "macro_count": sum(1 for item in framing if item == "macro"),
        "warnings": warnings,
        "reference_views": known_reference_views,
    }


_AUTO_SHOT_LABELS = {
    "top": "补充俯视图",
    "low": "补充低角度视图",
    "macro": "补充微距细节图",
}
_SHOT_GAP_LABELS = {
    "top": "俯视视角",
    "low": "低角度视角",
    "macro": "足够的特写或微距镜头",
    "mid": "全景图不超过 40%",
}
_AUTO_SHOT_PURPOSES = {
    "top": "补充全套图的俯视视角，清晰展示商品顶部结构和整体轮廓",
    "low": "补充全套图的低角度视角，展示商品底部结构和体积感",
    "macro": "补充全套图的微距细节，展示商品真实材质、接缝或工艺",
}
_AUTO_SHOT_REQUIRED = {
    "top": (
        "the exact product seen from directly above",
        "complete product silhouette and all major components visible",
    ),
    "low": (
        "the exact product seen from a low three-quarter angle",
        "stable product silhouette with no invented parts",
    ),
    "macro": (
        "a genuine macro detail of the exact product",
        "one clearly visible material, seam, joint or construction detail",
    ),
}
_AUTO_SHOT_SCENES = {
    "top": "clean overhead product studio",
    "low": "clean low-angle product studio",
    "macro": "clean macro detail studio",
}
_AUTO_SHOT_COMPOSITIONS = {
    "top": "centered overhead composition with the complete product silhouette and calm surrounding space",
    "low": "centered low-angle three-quarter composition with the product grounded in the frame",
    "macro": "tight diagonal macro composition focused on one authentic material or construction detail",
}
_AUTO_SHOT_FOCUS = {
    "top": "complete top-down product silhouette and structural layout",
    "low": "lower product structure, base and three-dimensional volume",
    "macro": "real material grain, seam, joint or finish",
}


def _shot_constraint_gaps(slots: list[dict], shot_plan: dict) -> list[str]:
    """返回尚未满足的套图镜头硬约束，供补充动态槽位和最终校验使用。"""
    if not slots:
        return []
    categories = list(shot_plan.get("categories") or [])
    framing = list(shot_plan.get("framing") or [])
    gaps: list[str] = []
    if len(slots) >= 5:
        if "top" not in categories:
            gaps.append("top")
        if "low" not in categories:
            gaps.append("low")
    detail_indices = [
        index for index, item in enumerate(slots)
        if item.get("section") == "detail" or _text(item.get("slot_key"), 80).startswith("detail-")
    ]
    required_close = 2 if len(detail_indices) >= 5 else 1 if len(slots) >= 5 else 0
    close_count = sum(
        1
        for index, frame in enumerate(framing)
        if frame in {"close", "macro"}
        and (index in detail_indices if len(detail_indices) >= 5 else True)
    )
    if close_count < required_close:
        gaps.append("macro")
    if len(slots) >= 3:
        max_full = int(len(slots) * 0.4)
        if sum(1 for frame in framing if frame == "full") > max_full:
            gaps.append("mid")
    return gaps


def _auto_shot_slot(
    slots: list[dict],
    kind: str,
    *,
    platform_rule: dict,
    settings: dict,
    reference_count: int,
) -> dict:
    existing_keys = {_text(item.get("slot_key"), 80) for item in slots}
    base_key = f"auto-{kind}"
    slot_key = base_key
    suffix = 2
    while slot_key in existing_keys:
        slot_key = f"{base_key}-{suffix}"
        suffix += 1
    category = kind
    framing = "macro" if kind == "macro" else "mid"
    subject_ratio = 50 if kind == "macro" else 38
    whitespace = 45 if kind == "macro" else 48
    scene = _AUTO_SHOT_SCENES[kind]
    composition = _AUTO_SHOT_COMPOSITIONS[kind]
    focus = _AUTO_SHOT_FOCUS[kind]
    title = _AUTO_SHOT_LABELS[kind]
    purpose = _AUTO_SHOT_PURPOSES[kind]
    return {
        "slot_key": slot_key,
        "title": title,
        "section": "hero",
        "template_id": DYNAMIC_TEMPLATE_ID,
        "template_name": title,
        "template_basis": [],
        "structure_spec": {
            "name": title,
            "purpose": purpose,
            "image_type": "supplemental product angle view",
            "required_elements": list(_AUTO_SHOT_REQUIRED[kind]),
            "information_elements": [],
            "layout": "single-product composition with clean negative space",
            "composition": composition,
            "scene": scene,
            "background": "clean neutral studio background",
            "lighting": "soft even studio light with clear product edges",
            "visual_direction": "clear product view consistent with the Campaign Style Lock",
            "allowed_camera_angles": [category],
            "default_framing": framing,
            "framing_flexible": False,
            "subject_ratio_pct": subject_ratio,
            "whitespace_pct": whitespace,
            "quality_rubric": [
                "the exact product is clearly visible from the requested angle",
                "no invented parts, duplicate products or unrelated objects",
                "product edges remain inside the frame with generous clean space",
            ],
        },
        "visual_plan": {
            "origin": "ai",
            "camera_angle": category,
            "framing": framing,
            "subject_ratio_pct": subject_ratio,
            "whitespace_pct": whitespace,
            "scene": scene,
            "pose": f"the exact product presented from a {kind} camera angle",
            "composition": composition,
            "background": "clean neutral studio background",
            "lighting": "soft even studio light with clear product edges",
            "focus": focus,
            "creative_direction": "supplemental angle coverage for the same product identity",
        },
        "variant": "",
        "size": _text(platform_rule.get("hero_size"), 32) or "1:1",
        "candidate_count": settings.get("default_candidate_count", 1),
        "enabled": True,
        "use_reference": bool(reference_count),
    }


def _supplement_required_shot_slots(
    slots: list[dict],
    *,
    platform_rule: dict,
    settings: dict,
    reference_count: int,
    reference_views: Optional[list[str]] = None,
) -> list[dict]:
    """缺少俯视、低角度或微距时，自动加入动态槽位，避免套图千篇一律。"""
    result = list(slots)
    added: set[str] = set()
    while len(result) < image_studio.IMAGE_ECOM_SLOT_MAX:
        _, _, plan = _plan_shot_sequence(result, reference_views)
        gap = next(
            (
                item for item in _shot_constraint_gaps(result, plan)
                if item in _AUTO_SHOT_LABELS and item not in added
            ),
            "",
        )
        if not gap:
            break
        result.append(_auto_shot_slot(
            result,
            gap,
            platform_rule=platform_rule,
            settings=settings,
            reference_count=reference_count,
        ))
        added.add(gap)
    return result


def _overlay_layout(template_id: str) -> str:
    return OVERLAY_LAYOUTS.get(template_id, "")


def _profile_labels(
    profile: Optional[dict],
    language: str,
    context: dict[str, str],
    override: Optional[list[str]] = None,
) -> list[str]:
    if language == "none":
        return []
    if override:
        custom = _copy_list(override, [], language)
        if custom:
            return custom[:3]
    if profile:
        keys = ("labels_en",) if language == "en" else ("labels_zh", "labels_en")
        for key in keys:
            values = profile.get(key)
            if isinstance(values, list) and values:
                return [_text(item, 60) for item in values if _text(item, 60)][:3]
        return []
    return [
        _text(context.get("before_description"), 60),
        _text(context.get("after_description"), 60),
    ]


def _parse_steps(value: object) -> list[str]:
    raw = _text(value, 800)
    if not raw:
        return []
    parts = [item.strip(" -•\t") for item in re.split(r"[\n;；]+", raw) if item.strip(" -•\t")]
    if len(parts) == 1:
        numbered = [
            item.strip()
            for item in re.split(r"(?:^|\s+)\d+\s*[.、:：)]\s*", raw)
            if item.strip()
        ]
        if len(numbered) > 1:
            parts = numbered
    if len(parts) == 1:
        sentences = [
            item.strip()
            for item in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|(?<=[。！？])", raw)
            if item.strip()
        ]
        if len(sentences) > 1:
            parts = sentences
    return [
        re.sub(r"^\d+\s*[.、:：)-]\s*", "", item).strip()
        for item in parts
        if re.sub(r"^\d+\s*[.、:：)-]\s*", "", item).strip()
    ][:4]


def _build_overlay_spec(
    template_id: str,
    context: dict[str, str],
    style_lock: dict,
    product: dict,
    platform_rule: dict,
    slot_key: str,
    profile: Optional[dict] = None,
    slot_copy: Optional[dict] = None,
    slot_section: str = "",
) -> dict:
    layout = _text(profile.get("layout"), 32) if profile else _overlay_layout(template_id)
    if product.get("copy_language") == "none":
        layout = ""
    if not layout and not platform_rule.get("reserved_zones"):
        return {}
    presentation = (_text(profile.get("presentation"), 32) if profile else "") or layout
    language = product.get("copy_language", "zh")
    headline = _text(context.get("headline_text") or context.get("headline"), 160)
    subtitle = _text(context.get("subtitle_text") or context.get("subtitle"), 320)
    cta = ""
    price = _text(context.get("price_info"), 80)
    features = [
        item.strip()
        for item in re.split(r"\s*[;；]\s*", context.get("feature_list", ""))
        if item.strip()
    ][:5]
    steps = _parse_steps(context.get("usage_steps"))
    dimensions = [
        item.strip()
        for item in re.split(r"[\n;；，]+", context.get("size_annotations", ""))
        if item.strip()
    ][:5]
    labels = _profile_labels(
        profile,
        language,
        context,
        slot_copy.get("labels") if isinstance(slot_copy, dict) else None,
    )
    if presentation == "comparison":
        features = []
        cta = ""
        price = ""
        steps = []
        headline = ""
        subtitle = ""
    elif presentation == "pain-points":
        features = features[:3]
        cta = ""
        price = ""
        steps = []
    elif presentation in {"infographic", "callouts", "benefits", "badges", "coverage", "steps", "dimensions"}:
        cta = ""
        price = ""
        if presentation != "steps":
            steps = []
        if presentation in {"coverage", "steps"}:
            features = []
    elif presentation == "poster":
        features = []
        steps = []
    elif presentation == "closing":
        steps = []
    elif presentation == "social":
        steps = []
        price = ""
    has_content = {
        "comparison": bool(headline or subtitle or labels),
        "pain-points": bool(headline or subtitle or features or labels),
        "infographic": bool(headline or subtitle or features),
        "callouts": bool(headline or subtitle or features),
        "steps": bool(headline or subtitle or steps),
        "social": bool(headline or subtitle or features or cta),
        "benefits": bool(headline or subtitle or features),
        "badges": bool(headline or subtitle or features),
        "coverage": bool(headline or subtitle or labels),
        "dimensions": bool(headline or subtitle or dimensions or features),
        "poster": bool(headline or subtitle or cta or price),
        "closing": bool(headline or subtitle or cta or price or features),
    }.get(presentation, bool(headline or subtitle or cta or price))
    if not has_content or not any((headline, subtitle, cta, features, steps, labels, price, dimensions)):
        return {}
    background_mode = _text(profile.get("background_mode"), 24) if profile else ""
    return {
        "version": 1,
        "mode": "fixed_overlay",
        "layout": layout,
        "presentation": presentation or layout,
        "slot_key": slot_key,
        "language": language,
        "headline": headline,
        "subtitle": subtitle,
        "cta": cta,
        "price": price,
        "features": features,
        "steps": steps,
        "labels": labels,
        "dimensions": dimensions,
        "surface": "dark" if background_mode == "dark" else "light",
        "palette": list(style_lock.get("palette") or []),
        "platform_rule": {
            "safe_margin_pct": int(platform_rule.get("safe_margin_pct", 4)),
            "whitespace_pct": int(platform_rule.get("whitespace_pct", 20)),
            "reserved_canvas": _normalize_reserved_canvas(platform_rule.get("reserved_canvas")),
            "reserved_zones": _matching_reserved_zones(
                platform_rule.get("reserved_zones"),
                slot_section,
            ),
        },
        "section": slot_section,
    }


def _is_copy_prompt_field(key: object, raw_value: object) -> bool:
    tokens = set(re.findall(r"\{([A-Za-z0-9_]+)\}", str(raw_value or "")))
    return str(key) in {"features", "dimensions", "steps", "extras", "overlay", "metrics"} or bool(
        tokens & EXACT_COPY_CONTEXT_KEYS
    )


def _identity_lock(
    product: dict,
    use_reference: bool,
    slot_key: str = "",
    category: str = "",
    comparison_competitor: bool = False,
    visual_plan: Optional[dict] = None,
    reference_states: Optional[list[dict]] = None,
) -> str:
    description = _text(product.get("description"), 700) or "use the exact structure shown in the references"
    material = product["material"] or "match the exact material shown in the references"
    features = "; ".join(product["selling_points"]) or "preserve every visible product detail"
    dimensions = product["dimensions"] or "preserve the reference proportions exactly"
    reference_rule = (
        "Attached references are identity evidence for the same exact SKU and may contain several product states or angles. "
        "Preserve the selected state's silhouette, components, proportions, colors, material and surface details. "
        "Do not redesign, substitute, simplify or invent parts. Never copy the reference background, crop, pose, "
        "lighting, camera angle, layout or multi-state grouping; rebuild them from this slot's visual plan."
        if use_reference
        else "No product reference image was supplied: treat this identity description as a strict product contract and do not invent variants, parts or accessories."
    )
    is_comparison_competitor = comparison_competitor
    scope = {
        "detail-06": "the same single SKU appears once in each of the three scene cards",
    }.get(slot_key, "every image in this set must depict the same single SKU")
    if is_comparison_competitor:
        scope = "the right-hand product must be the same single SKU"
    exception = ""
    if is_comparison_competitor:
        category_note = f" (category: {category})" if category else ""
        exception = (
            f" Comparison exception: the left half must show one ordinary competing model in the same product category and intended use as "
            f"{product['name']}{category_note}, with a simpler conventional construction and a visibly different silhouette or component layout. "
            "It must remain unmistakably the same type of product and never become an unrelated object. "
            "Never duplicate the reference product on the left; this identity lock applies to the right-hand product only."
        )
    elif slot_key == "detail-06":
        exception = (
            " Scene-card exception: three intentional instances of the product are required, one per card; "
            "keep all three identical in identity, proportions and visible details."
        )
    state_rule = _reference_state_rule(
        visual_plan or {},
        reference_states or [],
        use_reference=use_reference,
        slot_key=slot_key,
        comparison_competitor=is_comparison_competitor,
    )
    return (
        f"Product Identity Lock — {scope}:\n"
        f"Guidance only, never print it. Product name (do not render as text): {product['name']}. "
        f"Structure: {description}. Material: {material}. Visible details: {features}. Proportions: {dimensions}. "
        f"{reference_rule} Close-ups must show a genuine detail of this same product."
        f"{exception}{(' ' + state_rule) if state_rule else ''}"
    )


def _visible_text_values(raw_fields: str, context: dict[str, str]) -> list[str]:
    token_keys = (
        ("{headline}", "headline"),
        ("{headline_text}", "headline_text"),
        ("{subtitle}", "subtitle"),
        ("{subtitle_text}", "subtitle_text"),
        ("{cta}", "cta"),
        ("{cta_text}", "cta_text"),
        ("{price}", "price"),
        ("{price_info}", "price_info"),
        ("{feature_list}", "feature_list"),
        ("{f1}", "f1"),
        ("{f2}", "f2"),
        ("{f3}", "f3"),
        ("{f4}", "f4"),
        ("{data_points}", "data_points"),
        ("{usage_steps}", "usage_steps"),
        ("{size_annotations}", "size_annotations"),
        ("{measurements}", "measurements"),
        ("{before}", "before"),
        ("{after}", "after"),
        ("{before_state}", "before"),
        ("{after_state}", "after"),
        ("{before_description}", "before_description"),
        ("{after_description}", "after_description"),
    )
    values: list[str] = []
    for token, key in token_keys:
        if token not in raw_fields:
            continue
        value = context.get(key, "")
        if not value:
            continue
        parts = re.split(r"\s*[;；]\s*", value) if key in {"feature_list", "data_points"} else [value]
        for part in parts:
            part = part.strip()
            if part and part not in values:
                values.append(part)
    return values[:16]


def _profile_visible_text_values(
    layout: str,
    context: dict[str, str],
    labels: list[str],
    profile: Optional[dict] = None,
) -> list[str]:
    if not layout:
        return []
    presentation = (_text(profile.get("presentation"), 32) if profile else "") or layout
    values: list[str] = []

    def add(value: object, *, split: bool = False) -> None:
        text_value = _text(value, 320)
        parts = re.split(r"\s*[;；]\s*", text_value) if split else [text_value]
        for part in parts:
            part = part.strip()
            if part and part not in values:
                values.append(part)

    if presentation == "comparison":
        pass
    elif presentation == "pain-points":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        for item in re.split(r"\s*[;；]\s*", context.get("feature_list", ""))[:3]:
            add(item)
    elif presentation in {"infographic", "callouts", "benefits", "badges"}:
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        add(context.get("feature_list"), split=True)
    elif presentation == "steps":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        for step in _parse_steps(context.get("usage_steps")):
            add(step)
    elif presentation == "coverage":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
    elif presentation == "poster":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        add(context.get("price_info"))
    elif presentation == "closing":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        add(context.get("price_info"))
        add(context.get("feature_list"), split=True)
    elif presentation == "social":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        add(context.get("feature_list"), split=True)
    elif presentation == "dimensions":
        add(context.get("headline_text"))
        add(context.get("subtitle_text"))
        add(context.get("feature_list"), split=True)
        for item in re.split(r"[\n;；，]+", _text(context.get("size_annotations"), 320)):
            add(item)
    for label in labels:
        add(label)
    return values[:16]


def _exact_text_rule(values: list[str], language: str) -> str:
    if not values:
        return (
            "Strictly no visible text anywhere in the image: no letters, words, numbers, captions, labels, logos, typography, stamps or watermarks."
        )
    if language == "en":
        return (
            "Typography language: natural English only. Render only the confirmed English text below with accurate spelling; "
            "do not render Chinese characters, other languages, extra slogans, extra words, extra badges, extra CTA buttons, extra icons, "
            "invented claims or numbers not listed: "
            + " / ".join(f"「{value}」" for value in values)
            + ". Do not render any CTA button or call-to-action button."
        )
    if language == "zh":
        return (
            "Typography language: Simplified Chinese only. Render only the confirmed Chinese text below, preserving every character exactly; "
            "do not render unrelated English slogans, extra words, extra badges, extra CTA buttons, extra icons, invented claims or numbers not listed: "
            + " / ".join(f"「{value}」" for value in values)
            + "。不要生成任何 CTA 按钮或立即购买按钮。"
        )
    return "Strictly no visible text anywhere in the image."


def _reserve_instruction(layout: str, spec: Optional[dict] = None) -> str:
    spec = spec if isinstance(spec, dict) else {}
    has_headline = bool(_text(spec.get("headline"), 1) or _text(spec.get("subtitle"), 1))
    has_features = bool(spec.get("features"))
    has_steps = bool(spec.get("steps"))
    has_cta = bool(_text(spec.get("cta"), 1))
    has_price = bool(_text(spec.get("price"), 1))
    has_labels = bool(spec.get("labels"))
    parts: list[str] = []
    if layout == "poster":
        if has_headline or has_cta or has_price or has_features:
            parts.append("Reserve the bottom 30% as a calm, uniform, uncluttered panel with no product-critical detail for fixed typography compositing; do not draw a CTA button.")
    elif layout == "comparison":
        if has_headline:
            parts.append("Reserve the top 20% for a fixed headline and two comparison labels.")
        elif has_labels:
            parts.append("Reserve the top 16% for two fixed labels.")
        parts.append("Keep a clear vertical split.")
    elif layout == "pain-points":
        if has_headline:
            parts.append("Reserve the top 20% as a calm panel for the fixed headline.")
        if has_features:
            parts.append("Keep the left 44% of the frame as a calm, uniform empty column for three fixed pain-point rows.")
        parts.append("Keep the bottom edge clean and open.")
    elif layout == "infographic":
        if has_headline:
            parts.append("Reserve the top 20% as a calm, uncluttered panel for fixed typography compositing.")
        if has_features:
            parts.append("Reserve the bottom 24% as a calm, uncluttered panel for fixed benefit labels.")
    elif layout == "callouts":
        if has_headline:
            parts.append("Reserve the top 20% as a calm, uncluttered panel for the fixed headline.")
        if has_features:
            parts.append("Reserve the bottom 26% as a calm, uncluttered panel for fixed mechanism callouts.")
    elif layout in {"benefits", "badges"}:
        parts.append(
            "Keep the right 38% as a calm, uniform panel for fixed trust badges; keep the designated product area unobstructed."
            if layout == "badges"
            else "Keep the right 38% as a calm, uniform panel for fixed benefit rows; keep the designated product area unobstructed."
        )
    elif layout == "steps":
        if has_headline:
            parts.append("Reserve the top 16% as an uncluttered panel for the fixed heading.")
        if has_steps:
            parts.append("Reserve the bottom 28% as an uncluttered panel for fixed numbered steps.")
    elif layout == "coverage":
        if has_headline:
            parts.append("Reserve the top 20% as a calm panel for the fixed headline.")
        if has_labels:
            parts.append("Reserve the bottom 22% as a calm panel for three fixed scene labels; keep three equal vertical cards clear.")
        if not has_headline and not has_labels:
            parts.append("Keep three equal vertical scene cards clear and the top edge open.")
    elif layout == "social":
        if has_headline:
            parts.append("Reserve the top-left area for fixed social copy.")
        if has_features or has_cta:
            parts.append("Reserve the bottom area for fixed social labels and keep the product unobstructed.")
    elif layout == "closing":
        if has_headline:
            parts.append("Reserve the top 16% for a fixed headline.")
        if has_features or has_price:
            parts.append("Reserve the bottom 24% for fixed benefit labels and closing typography, keeping the product stage clear; do not draw a CTA button.")
    elif layout == "dimensions":
        if has_headline:
            parts.append("Reserve the top 16% as a calm panel for the fixed spec headline.")
        if spec.get("dimensions") or has_features:
            parts.append("Reserve the bottom 20% as a calm panel for fixed measurement and specification labels.")
    return " ".join(parts)


def _style_roles(style_lock: dict) -> tuple[str, str]:
    colors = [
        color
        for item in (style_lock.get("palette") or [])
        if (color := _normalize_hex(str(item)))
    ]
    darks = [color for color in colors if _hex_luminance(color) <= 0.35]
    text = min(darks, key=_hex_luminance) if darks else "#2D2D2D"
    colored = []
    for color in colors:
        raw = color.lstrip("#")
        values = [int(raw[index:index + 2], 16) for index in (0, 2, 4)]
        if max(values) - min(values) >= 12 and 0.20 <= _hex_luminance(color) <= 0.82 and color != text:
            colored.append(color)
    accent = colored[0] if colored else "#B08350"
    return text, accent


def _campaign_style_rule(style_lock: dict, language: str) -> str:
    typography = style_lock["typography"]
    if language == "en" and _has_cjk(typography):
        typography = "modern geometric sans-serif typography with a clear, restrained hierarchy"
    text_color, accent_color = _style_roles(style_lock)
    return (
        "Campaign Style Lock: "
        f"visual direction {style_lock['visual_direction']}; "
        f"palette {', '.join(style_lock['palette'])}; "
        f"color temperature {style_lock['color_temperature']}; "
        f"default lighting {style_lock['lighting']}; "
        f"typography {typography}; layout system {style_lock['layout_system']}; "
        f"icon system {style_lock['icon_system']}; product presentation {style_lock['product_presentation']}; "
        f"camera {style_lock['camera']}; text {text_color}; accent {accent_color}; "
        f"avoid {style_lock['negative']}. Keep brand palette, fonts and icon grammar shared; "
        "vary product state, pose, scene, framing and composition per slot."
    )


def _negative_terms(value: object) -> list[str]:
    return [part.strip() for part in re.split(r"[,，;；]+", str(value or "")) if part.strip()]


def _compile_negative(
    style_lock: dict,
    profile: Optional[dict],
    slot_key: str,
    rendered_text_values: list[str],
    language: str,
    comparison_competitor: bool = False,
) -> str:
    general_negative = [
        "deformed product",
        "wrong product count",
        "redesigned product",
        "substitute product",
        "changed product silhouette",
        "changed component count",
        "missing product component",
        "extra product variant",
        "altered product colors",
        "CTA button",
        "Shop Now button",
        "call-to-action button",
        "blurry",
        "low resolution",
        "malformed geometry",
    ]
    if comparison_competitor:
        identity_negative = [
            "different product type on left",
            "unrelated object on left",
            "mismatched product category between comparison sides",
            "deformed right-hand reference product",
            "redesigned right-hand reference product",
            "changed right-hand product silhouette",
            "changed right-hand component count",
            "missing right-hand product component",
            "altered right-hand product colors",
            "reference product duplicated on both sides",
            "mismatched perspective between comparison sides",
            "CTA button",
            "Shop Now button",
            "call-to-action button",
        ]
        suppressed = (
            "duplicate product",
            "wrong product count",
            "substitute product",
            "extra product variant",
        )
    elif slot_key == "detail-06":
        identity_negative = [
            term
            for term in general_negative
            if term not in {"wrong product count"}
        ] + ["changed product identity between scene cards", "inconsistent product scale between scene cards"]
        suppressed = ("duplicate product", "wrong product count")
    else:
        identity_negative = general_negative
        suppressed = ()

    if not rendered_text_values:
        text_negative = [
            "text", "letters", "numbers", "Chinese characters", "watermark", "logo",
        ]
    elif language == "en":
        text_negative = [
            "gibberish text", "misspelled text", "Chinese characters", "non-English text", "extra text", "watermark",
        ]
    elif language == "zh":
        text_negative = [
            "gibberish text", "misspelled Chinese characters", "unrelated English slogan", "extra text", "watermark",
        ]
    else:
        text_negative = ["extra text", "watermark"]

    terms: list[str] = []
    profile_negative = profile.get("negative", "") if profile else ""
    for raw in (style_lock.get("negative", ""), profile_negative):
        for term in _negative_terms(raw):
            lowered = term.lower()
            if any(token in lowered for token in suppressed):
                continue
            if term not in terms:
                terms.append(term)
    for term in (*identity_negative, *text_negative):
        if term not in terms:
            terms.append(term)
    return ", ".join(terms)[:4000]


_CATEGORY_TIP_ALIASES = {
    "beauty": ("美妆", "护肤", "美容", "化妆", "个护"),
    "food": ("食品", "零食", "饮料", "餐饮", "生鲜", "食品饮料"),
    "fashion": ("服装", "服饰", "时尚", "女装", "男装", "鞋包"),
    "electronics": ("数码", "电子", "3c", "科技", "电器"),
    "home": ("家居", "家用", "收纳", "厨房", "家具", "生活用品"),
    "jewelry": ("珠宝", "首饰", "戒指", "项链", "耳环", "手链", "jewelry"),
    "accessories": ("配饰", "饰品", "围巾", "帽子", "包袋", "accessories"),
    "sports": ("运动", "运动用品", "球类", "户外运动", "sports"),
    "fitness": ("健身", "健身器材", "蛋白粉", "运动饮料", "fitness"),
    "automotive": ("汽车", "车载", "车用", "汽配", "automotive"),
    "furniture": ("家具", "沙发", "桌椅", "床垫", "furniture"),
    "audio": ("耳机", "音响", "音箱", "音频", "audio"),
    "wearables": ("手表", "手环", "穿戴设备", "智能穿戴", "wearables"),
    "home_appliance": ("家电", "家用电器", "厨房电器", "吸尘器", "咖啡机", "home appliance"),
    "phone_accessories": ("手机壳", "手机配件", "充电器", "数据线", "移动电源", "phone accessories"),
    "camera": ("相机", "摄影", "镜头", "三脚架", "camera"),
    "shirts": ("衬衫", "衬衣", "shirt"),
    "dresses": ("连衣裙", "裙子", "dress"),
    "coats": ("外套", "大衣", "夹克", "coat"),
    "knitwear": ("针织", "毛衣", "开衫", "knitwear"),
    "tshirts": ("t恤", "短袖", "tshirt"),
    "activewear": ("运动服", "瑜伽服", "健身服", "activewear"),
    "skincare": ("护肤", "面霜", "精华", "面膜", "洁面", "skincare"),
    "fragrance": ("香水", "香氛", "fragrance"),
    "haircare": ("护发", "洗发", "发油", "haircare"),
    "makeup": ("彩妆", "口红", "粉底", "睫毛膏", "makeup"),
    "candles": ("香薰", "蜡烛", "candle"),
    "wine": ("葡萄酒", "红酒", "wine"),
    "chocolate": ("巧克力", "chocolate"),
    "watch": ("手表", "腕表", "watch"),
    "saas": ("saas", "软件服务", "企业软件"),
    "mobile_app": ("移动应用", "手机应用", "mobile app"),
    "ecommerce_platform": ("电商平台", "电商系统", "ecommerce platform"),
    "fintech": ("金融科技", "支付", "fintech"),
    "health_app": ("健康应用", "医疗应用", "health app"),
    "ai_product": ("ai产品", "人工智能", "ai 产品"),
    "coffee_shop": ("咖啡店", "咖啡馆", "coffee shop"),
    "beauty_store": ("美容院", "美妆店", "beauty store"),
    "fashion_boutique": ("服装店", "精品店", "fashion boutique"),
    "restaurant": ("餐厅", "饭店", "restaurant"),
    "gym_studio": ("健身房", "瑜伽馆", "gym"),
    "pop_up": ("快闪店", "快闪活动", "pop up"),
    "running_shoes": ("跑鞋", "运动鞋", "running shoes"),
    "basketball": ("篮球", "篮球鞋", "basketball"),
    "fitness_equipment": ("健身器材", "哑铃", "跑步机", "fitness equipment"),
    "sportswear": ("运动服", "运动衣", "sportswear"),
    "protein_supplements": ("蛋白粉", "营养补剂", "protein supplement"),
    "sports_drink": ("运动饮料", "功能饮料", "sports drink"),
}

_CATEGORY_TIP_PARENTS = {
    "skincare": ("beauty",),
    "makeup": ("beauty",),
    "fragrance": ("beauty",),
    "haircare": ("beauty",),
    "beauty_store": ("beauty",),
    "shirts": ("fashion",),
    "dresses": ("fashion",),
    "coats": ("fashion",),
    "knitwear": ("fashion",),
    "tshirts": ("fashion",),
    "fashion_boutique": ("fashion",),
    "activewear": ("fashion", "sports"),
    "sportswear": ("sports", "fashion"),
    "running_shoes": ("sports", "fashion"),
    "basketball": ("sports",),
    "fitness_equipment": ("fitness", "sports"),
    "protein_supplements": ("fitness", "food"),
    "sports_drink": ("fitness", "food"),
    "gym_studio": ("fitness",),
    "audio": ("electronics",),
    "camera": ("electronics",),
    "wearables": ("electronics",),
    "phone_accessories": ("electronics", "accessories"),
    "home_appliance": ("home", "electronics"),
    "jewelry": ("accessories", "fashion"),
    "watch": ("wearables", "accessories"),
    "furniture": ("home",),
    "candles": ("home",),
    "wine": ("food",),
    "chocolate": ("food",),
    "coffee_shop": ("food",),
    "restaurant": ("food",),
    "ecommerce_platform": ("saas",),
    "fintech": ("saas",),
    "health_app": ("mobile_app", "saas"),
    "mobile_app": ("saas",),
    "ai_product": ("saas", "electronics"),
}


def _matched_category_tip(template: dict, category: str) -> str:
    tips = template.get("category_tips")
    if not isinstance(tips, dict) or not tips:
        return ""
    normalized = category.strip().casefold()
    direct_key = next(
        (key for key in tips if str(key).casefold() == normalized),
        "",
    )
    if direct_key:
        return _text(tips.get(direct_key), 500)

    def parent_chain(key: str) -> list[str]:
        chain: list[str] = []
        pending = list(_CATEGORY_TIP_PARENTS.get(key, ()))
        seen = {key}
        while pending:
            parent = pending.pop(0)
            if parent in seen:
                continue
            seen.add(parent)
            chain.append(parent)
            pending.extend(_CATEGORY_TIP_PARENTS.get(parent, ()))
        return chain

    scored: list[tuple[tuple[int, int, int], str]] = []
    for order, (key, aliases) in enumerate(_CATEGORY_TIP_ALIASES.items()):
        matched_alias = max(
            (len(alias) for alias in aliases if alias and alias.casefold() in normalized),
            default=0,
        )
        if matched_alias:
            scored.append(((matched_alias, len(key), -order), key))
    tips_by_key = {str(key).casefold(): key for key in tips}
    for _, matched_key in sorted(scored, reverse=True):
        for candidate in (matched_key, *parent_chain(matched_key)):
            actual_key = tips_by_key.get(candidate)
            if actual_key:
                return _text(tips.get(actual_key), 500)
    return ""


def _template_guidance(template: dict, category: str) -> list[str]:
    guidance = []
    category_tip = _matched_category_tip(template, category)
    if category_tip:
        guidance.append(f"Category-specific direction: {category_tip}.")
    anti_ai_tips = _text(template.get("anti_ai_tips"), 2000)
    if anti_ai_tips:
        guidance.append(f"Realism constraints: {anti_ai_tips}")
    return guidance


def _resolved_slot_section(template: dict, slot_key: str) -> str:
    if slot_key.startswith("detail-"):
        return "detail"
    groups = template.get("groups") if isinstance(template.get("groups"), list) else []
    if "hero" in groups:
        return "hero"
    if "marketing" in groups:
        return "marketing"
    return "detail" if "detail" in groups else "hero"


def _reserved_zone_rule(platform_rule: dict, section: str) -> str:
    zones = _matching_reserved_zones(platform_rule.get("reserved_zones"), section)
    if not zones:
        return ""
    canvas = _normalize_reserved_canvas(platform_rule.get("reserved_canvas"))
    items = []
    for zone in zones[:6]:
        x1 = round(zone["x"] / canvas[0] * 100, 2)
        y1 = round(zone["y"] / canvas[1] * 100, 2)
        x2 = round((zone["x"] + zone["width"]) / canvas[0] * 100, 2)
        y2 = round((zone["y"] + zone["height"]) / canvas[1] * 100, 2)
        items.append(
            f"{zone['name']} ({zone['position']}, pixels x={zone['x']}, y={zone['y']}, "
            f"w={zone['width']}, h={zone['height']} on a {canvas[0]}x{canvas[1]} reference canvas; "
            f"normalized box {x1}%..{x2}% x {y1}%..{y2}% "
            f"[left={100 - x2:.2f}%, right={x2:.2f}%, top={y1:.2f}%, bottom={100 - y2:.2f}%])"
        )
    return (
        "Fixed reserved zones: keep these regions completely empty of product, text, icons and props; "
        + "; ".join(items)
        + "."
    )


def _brand_asset_prompt_rule(brand_assets: Optional[dict]) -> str:
    if not isinstance(brand_assets, dict):
        return ""
    parts: list[str] = []
    font_name = _text(brand_assets.get("font_name") or brand_assets.get("font_family"), 100)
    if font_name:
        parts.append(
            f"Brand typography reference: {font_name}. Keep the same visual weight and character across every image."
        )
    icon_names = _text_list(brand_assets.get("icon_names"), 8, 80)
    if icon_names:
        parts.append(
            "Brand icon set elements: " + "、".join(icon_names) + ". Use icons only as restrained functional markers."
        )
    if _text(brand_assets.get("logo_id"), 64):
        parts.append(
            "A verified brand logo will be composited after generation. Do not draw, invent or imitate any logo, "
            "wordmark or watermark; keep the configured logo zone clean."
        )
    return " ".join(parts)


def _variant_direction_rule(
    template: dict,
    variant_key: str,
    context: dict[str, str],
    profile: Optional[dict],
) -> str:
    variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
    variant = variants.get(variant_key) if variant_key else None
    if not isinstance(variant, dict):
        return ""
    description = _text(variant.get("description"), 120)
    overrides = variant.get("overrides") if isinstance(variant.get("overrides"), dict) else {}
    parts = []
    for raw_key, raw_value in overrides.items():
        key = str(raw_key).strip()
        if not key or _is_copy_prompt_field(key, raw_value):
            continue
        if profile and profile.get("background_mode") == "white" and key == "background":
            continue
        resolved = _resolve_placeholders(raw_value, context)
        if not resolved or resolved in parts:
            continue
        parts.append(f"{key.replace('_', ' ')} {resolved}")
    if not description and not parts:
        return ""
    label = description or variant_key
    return f"Variant direction ({label}): " + "; ".join(parts) + ("." if parts else "")


def _inline_negative_rule(negative: str) -> str:
    terms = []
    for term in _negative_terms(negative):
        cleaned = term.strip().strip(".")
        if "shop now" in cleaned.casefold():
            continue
        if cleaned and cleaned not in terms:
            terms.append(cleaned)
        if len(terms) >= 18:
            break
    if not terms:
        return ""
    text = "; ".join(terms)
    return "Required exclusions inside the image: " + text[:1200] + "."


_PLAN_OWNED_PROMPT_FIELDS = {
    "background",
    "background_material",
    "camera",
    "composition",
    "environment",
    "focus_area",
    "lighting",
    "lighting_style",
    "props",
    "setting",
}


def _dynamic_profile_from_template(template: dict) -> Optional[dict]:
    spec = template.get("_structure_spec")
    if not isinstance(spec, dict):
        return None
    presentation = _visual_key(spec.get("presentation"))
    if presentation not in _STRUCTURE_PRESENTATIONS:
        presentation = ""
    background_hex = _normalize_hex(str(spec.get("background_hex") or ""))
    background_text = str(spec.get("background") or "").casefold()
    if background_hex:
        luminance = _hex_luminance(background_hex)
        if luminance >= 0.97:
            background_mode = "white"
        elif luminance <= 0.35:
            background_mode = "dark"
        elif luminance >= 0.72:
            background_mode = "light"
        else:
            background_mode = "scene"
    elif any(token in background_text for token in ("pure white", "白底", "纯白", "#ffffff")):
        background_mode = "white"
    elif any(token in background_text for token in ("black background", "dark background", "深色", "黑底")):
        background_mode = "dark"
    else:
        background_mode = "scene"
    return {
        "layout": presentation,
        "presentation": presentation,
        "background_mode": background_mode,
        "content_fields": (),
    }


def _compile_prompt(
    template: dict,
    variant_key: str,
    product: dict,
    style_lock: dict,
    platform: str,
    category: str,
    use_reference: bool,
    platform_rule: dict,
    slot_key: str,
    shot_direction: Optional[str] = None,
    slot_copy: Optional[dict] = None,
    conversion_driver: str = "visual",
    brand_assets: Optional[dict] = None,
    visual_plan: Optional[dict] = None,
    reference_states: Optional[list[dict]] = None,
) -> tuple[str, str, dict]:
    profile = _active_slot_profile(slot_key, _text(template.get("id"), 80)) or _dynamic_profile_from_template(template)
    identity_mode = _text(template.get("identity_mode"), 40)
    visual_plan = visual_plan if isinstance(visual_plan, dict) else {}
    reference_states = reference_states if isinstance(reference_states, list) else []
    context = _placeholder_context(product, style_lock, platform, category, use_reference)
    language = product.get("copy_language", "zh")
    render_mode = product.get("text_render_mode", "ai")
    platform_label = platform or "通用电商"
    language_label = {"en": "English", "zh": "Simplified Chinese", "none": "no visible text"}.get(language, language)
    safe_margin = int(platform_rule.get("safe_margin_pct", 4))
    whitespace = int(platform_rule.get("whitespace_pct", 20))
    slot_section = _resolved_slot_section(template, slot_key)
    platform_rule_text = (
        f"Platform framing: keep at least {safe_margin}% clear safe margin on all four edges, "
        f"reserve at least {whitespace}% clean whitespace, and keep the product mobile-friendly. "
        f"Target marketplace: {platform_label}. Required on-image language: {language_label}."
    )
    reserved_zone_rule = _reserved_zone_rule(platform_rule, slot_section)
    if reserved_zone_rule:
        platform_rule_text = f"{platform_rule_text} {reserved_zone_rule}"
    brand_asset_rule = _brand_asset_prompt_rule(brand_assets)
    template_guidance = _template_guidance(template, category)
    variant_rule = _variant_direction_rule(template, variant_key, context, profile)
    ai_planned = (
        visual_plan.get("origin") == "ai"
        or template.get("id") == DYNAMIC_TEMPLATE_ID
        or isinstance(template.get("_structure_spec"), dict)
    )
    if ai_planned:
        variant_rule = ""
    plan_rule = _visual_plan_rule(visual_plan) if ai_planned else ""
    director_rule = "" if ai_planned else _director_note_rule(visual_plan)
    creative_prompt_rule = _creative_prompt_rule(visual_plan)
    template_guard_fields = dict(template.get("prompt_template") or {})
    template_variant = (template.get("variants") or {}).get(variant_key) if variant_key else None
    if isinstance(template_variant, dict):
        template_guard_fields.update(template_variant.get("overrides") or {})
    template_guardrail = (
        _template_structure_guardrail(template_guard_fields, context)
        if ai_planned
        else ""
    )
    structure_text = _required_template_structure(template, profile) if ai_planned or not profile else ""
    structure_rule = f"Required template structure: {structure_text}." if structure_text else ""
    composition_rule = (
        _composition_constraint_rule(visual_plan, language)
        if ai_planned or not profile
        else ""
    )
    if profile:
        background_mode = _text(profile.get("background_mode"), 24) or "scene"
        background_hex = _profile_background(background_mode, style_lock)
        planned_hex = _normalize_hex(str(visual_plan.get("background_hex") or ""))
        if planned_hex:
            luminance = _hex_luminance(planned_hex)
            if background_mode == "white":
                planned_hex = ""
            elif background_mode == "dark" and luminance > 0.35:
                planned_hex = ""
            elif background_mode == "light" and luminance < 0.72:
                planned_hex = ""
        if planned_hex:
            background_hex = planned_hex
        layout = _text(profile.get("layout"), 32)
        labels = _profile_labels(
            profile,
            language,
            context,
            slot_copy.get("labels") if isinstance(slot_copy, dict) else None,
        )
        visible_text_values = (
            _profile_visible_text_values(layout, context, labels, profile=profile)
            if layout and language != "none"
            else []
        )
        render_spec = (
            _build_overlay_spec(
                template["id"],
                context,
                style_lock,
                product,
                platform_rule,
                slot_key,
                profile=profile,
                slot_copy=slot_copy,
                slot_section=slot_section,
            )
            if layout and render_mode == "overlay"
            else {}
        )
        content_fields = profile.get("content_fields") or ()
        has_profile_content = any(_text(context.get(field), 1) for field in content_fields)
        if profile.get("directive_no_copy") and not has_profile_content:
            directive_key = "directive_no_copy"
        elif render_mode == "ai" and visible_text_values and profile.get("directive_ai"):
            directive_key = "directive_ai"
        else:
            directive_key = "directive"
        directive_context = {**context, "bg": background_hex, "background": background_hex}
        if slot_key == "detail-06":
            scene_labels = labels or _profile_labels(profile, "en", context)
            for label_index, label in enumerate(scene_labels[:3], 1):
                directive_context[f"scene_{label_index}"] = label.lower() if language == "en" else label
        directive = (
            f"Template intent: {template['name']}."
            if ai_planned
            else _resolve_placeholders(profile[directive_key], directive_context)
        )
        if slot_key == "hero-03" and not ai_planned:
            scene_direction = _text(visual_plan.get("background"), 180) or _scene_background(style_lock)
            directive = f"{directive} Environment direction: {scene_direction}."
        rendered_text_values = visible_text_values if render_mode == "ai" else []
        creative_text = _reconciled_creative_prompt(
            visual_plan,
            background_mode=background_mode,
            visible_text_allowed=bool(visible_text_values),
        )
        creative_prompt_rule = _creative_prompt_rule_from_text(creative_text)
        final_text = _reconciled_final_prompt(
            visual_plan,
            background_mode=background_mode,
            visible_text_allowed=bool(visible_text_values),
        )
        final_prompt_rule = _final_prompt_rule_from_text(final_text)
        use_final_prompt = bool(final_prompt_rule and ai_planned)
        direct_prompt_mode = (
            ai_planned
            and visual_plan.get("prompt_mode") == "direct"
            and bool(final_text)
            and not render_spec
        )
        if ai_planned:
            plan_rule = _visual_plan_rule(
                visual_plan,
                coverage_text=final_text if use_final_prompt else creative_text,
            )
        template_fidelity_rule = (
            _template_fidelity_rule(
                template_guard_fields,
                directive_context,
                coverage_text=" ".join(
                    part
                    for part in (
                        final_text if use_final_prompt else creative_text,
                        plan_rule,
                    )
                    if part
                ),
                skip_fields=set(_TEMPLATE_STRUCTURE_GUARD_FIELDS),
            )
            if ai_planned
            else ""
        )
        if render_spec:
            presentation = _text(profile.get("presentation"), 32) or layout
            text_rule = (
                "Strictly no visible text in the generated base image. "
                + _reserve_instruction(presentation, render_spec)
                + " Do not draw captions, badges, labels, numbers, logos, letters or watermarks; typography will be composited afterward."
            )
        elif rendered_text_values:
            text_rule = _exact_text_rule(rendered_text_values, language)
        else:
            text_rule = _exact_text_rule([], language)
        shot_direction = shot_direction or _text(profile.get("shot"), 500) or _shot_direction(template["id"], variant_key)
        identity_rule = _identity_lock(
            product,
            use_reference,
            slot_key,
            category,
            comparison_competitor=identity_mode == "comparison_competitor",
            visual_plan=visual_plan,
            reference_states=reference_states,
        )
        negative = _compile_negative(
            style_lock,
            profile,
            slot_key,
            rendered_text_values,
            language,
            comparison_competitor=identity_mode == "comparison_competitor",
        )
        if direct_prompt_mode:
            campaign_style = _campaign_style_rule(style_lock, language)
            prompt_body = _strip_campaign_style_lock(final_text)
            body_limit = max(0, ECOM_FINAL_PROMPT_TEXT_MAX - len(campaign_style) - 1)
            prompt_body = prompt_body[:body_limit].rstrip()
            return (
                f"{campaign_style}\n{prompt_body}".strip(),
                negative,
                render_spec,
            )
        detail_infographic_rule = _detail_infographic_rule(
            slot_section,
            overlay_text=bool(render_spec),
            visible_text=bool(rendered_text_values),
        )
        if use_final_prompt:
            parts: list[tuple[str, str, int]] = [
                ("campaign_style", _campaign_style_rule(style_lock, language), 0),
                ("detail_infographic", detail_infographic_rule, 0),
                ("final_prompt", final_prompt_rule, 0),
                ("template_fidelity", template_fidelity_rule, 0),
                ("visual_plan_gaps", plan_rule, 1),
                ("template_guardrail", template_guardrail, 0),
                ("director_note", director_rule, 0),
                ("structure", structure_rule, 0),
                ("composition", composition_rule, 0),
                ("conversion_driver", _conversion_driver_rule(conversion_driver), 2),
                ("identity", identity_rule, 0),
                ("template_intent", directive, 2),
                ("shot", f"Shot direction: {shot_direction}.", 0),
                *[("template_guidance", item, 2) for item in template_guidance],
                ("variant", variant_rule, 2),
                ("text_policy", text_rule, 0),
                ("brand_assets", brand_asset_rule, 1),
                ("platform", platform_rule_text, 0),
                ("negative", _inline_negative_rule(negative), 0),
            ]
            prompt_limit = ECOM_FINAL_PROMPT_TARGET_MAX
        else:
            parts = [
                ("campaign_style", _campaign_style_rule(style_lock, language), 0),
                ("detail_infographic", detail_infographic_rule, 0),
                ("template_fidelity", template_fidelity_rule, 0),
                ("creative_prompt", creative_prompt_rule, 1),
                ("visual_plan", plan_rule, 1),
                ("template_guardrail", template_guardrail, 0),
                ("director_note", director_rule, 0),
                ("structure", structure_rule, 0),
                ("composition", composition_rule, 0),
                ("conversion_driver", _conversion_driver_rule(conversion_driver), 2),
                ("identity", identity_rule, 0),
                ("template_intent", directive, 1),
                ("shot", f"Shot direction: {shot_direction}.", 0),
                *[("template_guidance", item, 2) for item in template_guidance],
                ("variant", variant_rule, 2),
                ("text_policy", text_rule, 0),
                ("brand_assets", brand_asset_rule, 1),
                ("platform", platform_rule_text, 0),
                ("negative", _inline_negative_rule(negative), 0),
            ]
            prompt_limit = ECOM_PROMPT_TARGET_MAX
        prompt, _ = _compose_prompt_parts(
            parts,
            min(image_studio.IMAGE_PROMPT_MAX, prompt_limit),
        )
        if len(prompt) > image_studio.IMAGE_PROMPT_MAX:
            raise image_studio.ImageStudioError(f"模板「{template['name']}」编译后的提示词过长。", "IMAGE_ECOM_PROMPT_TOO_LONG")
        return prompt, negative, render_spec

    variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
    variant = variants.get(variant_key) if variant_key else None
    if variant_key and not isinstance(variant, dict):
        raise image_studio.ImageStudioError(f"模板「{template['name']}」不存在风格变体：{variant_key}", "IMAGE_ECOM_VARIANT_INVALID")
    for key, value in (template.get("defaults") or {}).items():
        if str(key) in EXACT_COPY_CONTEXT_KEYS or str(key) in {"before_state", "after_state", "features", "metrics", "steps"}:
            continue
        if not context.get(str(key)):
            context[str(key)] = str(value)
    fields = deepcopy(template.get("prompt_template") or {})
    if isinstance(variant, dict):
        for key, value in (variant.get("overrides") or {}).items():
            fields[key] = value
    raw_fields = " ".join(str(value or "") for value in fields.values())
    overlay_layout = _overlay_layout(template["id"]) if render_mode == "overlay" else ""
    uses_image_text = any(f"{{{key}}}" in raw_fields for key in EXACT_COPY_CONTEXT_KEYS)
    text_values = _visible_text_values(raw_fields, context) if language != "none" else []
    render_spec = (
        _build_overlay_spec(
            template["id"],
            context,
            style_lock,
            product,
            platform_rule,
            slot_key,
            slot_copy=slot_copy,
            slot_section=slot_section,
        )
        if overlay_layout and text_values
        else {}
    )
    prompt_parts = []
    for key, raw_value in fields.items():
        if overlay_layout and _is_copy_prompt_field(key, raw_value):
            continue
        if ai_planned and str(key) in _PLAN_OWNED_PROMPT_FIELDS:
            continue
        resolved = _resolve_placeholders(raw_value, context)
        if not resolved:
            continue
        label = str(key).replace("_", " ").strip()
        prompt_parts.append(resolved if label == "type" else f"{label}: {resolved}")
    rendered_text_values = text_values if uses_image_text and render_mode == "ai" else []
    resolved_background = _resolve_placeholders(
        fields.get("background") or fields.get("background_material") or fields.get("setting") or "",
        context,
    )
    resolved_lighting = _resolve_placeholders(
        fields.get("lighting") or fields.get("lighting_style") or "",
        context,
    )
    effective_visual_plan = dict(visual_plan)
    if resolved_background and not ai_planned:
        effective_visual_plan["background"] = resolved_background
        if effective_visual_plan.get("origin") != "ai" or not effective_visual_plan.get("scene"):
            effective_visual_plan["scene"] = resolved_background
    if resolved_lighting and not ai_planned:
        effective_visual_plan["lighting"] = resolved_lighting
    plan_rule = (
        _visual_plan_rule(effective_visual_plan)
        if effective_visual_plan.get("origin") == "ai"
        else _director_note_rule(effective_visual_plan)
    )
    creative_text = _reconciled_creative_prompt(
        effective_visual_plan,
        background_mode=_plan_background_mode(effective_visual_plan),
        visible_text_allowed=bool(rendered_text_values),
    )
    creative_prompt_rule = _creative_prompt_rule_from_text(creative_text)
    final_text = _reconciled_final_prompt(
        effective_visual_plan,
        background_mode=_plan_background_mode(effective_visual_plan),
        visible_text_allowed=bool(rendered_text_values),
    )
    final_prompt_rule = _final_prompt_rule_from_text(final_text)
    use_final_prompt = bool(final_prompt_rule and effective_visual_plan.get("origin") == "ai")
    direct_prompt_mode = (
        effective_visual_plan.get("origin") == "ai"
        and effective_visual_plan.get("prompt_mode") == "direct"
        and bool(final_text)
        and not render_spec
    )
    if effective_visual_plan.get("origin") == "ai":
        plan_rule = _visual_plan_rule(
            effective_visual_plan,
            coverage_text=final_text if use_final_prompt else creative_text,
        )
    template_fidelity_rule = (
        _template_fidelity_rule(
            fields,
            context,
            coverage_text=" ".join(
                part
                for part in (
                    final_text if use_final_prompt else creative_text,
                    plan_rule,
                )
                if part
            ),
            skip_fields=set(_TEMPLATE_STRUCTURE_GUARD_FIELDS),
        )
        if use_final_prompt
        else ""
    )
    if render_spec:
        text_rule = (
            "Strictly no visible text in the generated base image. "
            + _reserve_instruction(overlay_layout, render_spec)
            + " Do not draw captions, badges, labels, numbers, logos, letters or watermarks; typography will be composited afterward."
        )
    elif rendered_text_values:
        text_rule = _exact_text_rule(rendered_text_values, language)
    else:
        text_rule = _exact_text_rule([], language)
    comparison_competitor = identity_mode == "comparison_competitor"
    identity_rule = _identity_lock(
        product,
        use_reference,
        slot_key,
        category,
        comparison_competitor=comparison_competitor,
        visual_plan=effective_visual_plan,
        reference_states=reference_states,
    )
    shot_direction = shot_direction or _shot_direction(template["id"], variant_key)
    negative = _compile_negative(
        style_lock,
        profile=None,
        slot_key=slot_key,
        rendered_text_values=rendered_text_values,
        language=language,
        comparison_competitor=comparison_competitor,
    )
    if direct_prompt_mode:
        campaign_style = _campaign_style_rule(style_lock, language)
        prompt_body = _strip_campaign_style_lock(final_text)
        body_limit = max(0, ECOM_FINAL_PROMPT_TEXT_MAX - len(campaign_style) - 1)
        prompt_body = prompt_body[:body_limit].rstrip()
        return (
            f"{campaign_style}\n{prompt_body}".strip(),
            negative,
            render_spec,
        )
    detail_infographic_rule = _detail_infographic_rule(
        slot_section,
        overlay_text=bool(render_spec),
        visible_text=bool(rendered_text_values),
    )
    if use_final_prompt:
        parts: list[tuple[str, str, int]] = [
            ("campaign_style", _campaign_style_rule(style_lock, language), 0),
            ("detail_infographic", detail_infographic_rule, 0),
            ("final_prompt", final_prompt_rule, 0),
            ("template_fidelity", template_fidelity_rule, 0),
            ("visual_plan_gaps", plan_rule, 1),
            ("template_guardrail", template_guardrail, 0),
            ("structure", structure_rule, 0),
            ("composition", composition_rule, 0),
            ("conversion_driver", _conversion_driver_rule(conversion_driver), 2),
            ("identity", identity_rule, 0),
            ("shot", f"Shot direction: {shot_direction}.", 0),
            *[("template_guidance", item, 2) for item in template_guidance],
            ("text_policy", text_rule, 0),
            ("brand_assets", brand_asset_rule, 1),
            ("platform", platform_rule_text, 0),
            ("negative", _inline_negative_rule(negative), 0),
        ]
        prompt_limit = ECOM_FINAL_PROMPT_TARGET_MAX
    else:
        parts = [
            ("campaign_style", _campaign_style_rule(style_lock, language), 0),
            ("detail_infographic", detail_infographic_rule, 0),
            ("creative_prompt", creative_prompt_rule, 1),
            ("visual_plan", plan_rule, 1),
            ("template_guardrail", template_guardrail, 1),
            ("structure", structure_rule, 0),
            ("composition", composition_rule, 0),
            ("conversion_driver", _conversion_driver_rule(conversion_driver), 2),
            ("identity", identity_rule, 0),
            ("template_fields", " ".join(prompt_parts), 0),
            ("shot", f"Shot direction: {shot_direction}.", 0),
            *[("template_guidance", item, 2) for item in template_guidance],
            ("text_policy", text_rule, 0),
            ("brand_assets", brand_asset_rule, 1),
            ("platform", platform_rule_text, 0),
            ("negative", _inline_negative_rule(negative), 0),
        ]
        prompt_limit = ECOM_PROMPT_TARGET_MAX
    prompt, _ = _compose_prompt_parts(
        parts,
        min(image_studio.IMAGE_PROMPT_MAX, prompt_limit),
    )
    if len(prompt) > image_studio.IMAGE_PROMPT_MAX:
        raise image_studio.ImageStudioError(f"模板「{template['name']}」编译后的提示词过长。", "IMAGE_ECOM_PROMPT_TOO_LONG")
    return prompt, negative, render_spec


def _normalize_slot_copy(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    result: dict = {}
    for key, limit in (("headline", 80), ("subtitle", 160), ("price", 80)):
        text_value = _plain_text(value.get(key), limit)
        if text_value:
            result[key] = text_value
    steps = _text(value.get("usage_steps"), 800)
    if steps:
        result["usage_steps"] = steps
    dimensions = _text(value.get("dimensions"), 500)
    if dimensions:
        result["dimensions"] = dimensions
    points = _text_list(value.get("selling_points"), 8, 240)
    if points:
        result["selling_points"] = points
    labels = _text_list(value.get("labels"), 3, 60)
    if labels:
        result["labels"] = labels
    return result


def _attach_brand_render_spec(
    render_spec: object,
    brand_assets: Optional[dict],
    platform_rule: dict,
    slot_section: str,
) -> dict:
    spec = deepcopy(render_spec) if isinstance(render_spec, dict) else {}
    if not isinstance(brand_assets, dict):
        return spec
    reference = {
        "logo_id": _text(brand_assets.get("logo_id"), 64),
        "font_id": _text(brand_assets.get("font_id"), 64),
        "icon_ids": list(brand_assets.get("icon_ids") or [])[:8],
    }
    if not any((reference["logo_id"], reference["font_id"], reference["icon_ids"])):
        return spec
    spec.setdefault("mode", "brand_only")
    spec["brand_assets"] = reference
    spec["platform_rule"] = {
        "safe_margin_pct": int(platform_rule.get("safe_margin_pct", 4)),
        "whitespace_pct": int(platform_rule.get("whitespace_pct", 20)),
        "reserved_canvas": _normalize_reserved_canvas(platform_rule.get("reserved_canvas")),
        "reserved_zones": _matching_reserved_zones(
            platform_rule.get("reserved_zones"),
            slot_section,
        ),
    }
    spec["section"] = slot_section
    return spec


def _localize_slot_copy(value: object, language: str) -> dict:
    copy = _normalize_slot_copy(value)
    if not copy or language == "none":
        return {}
    if language == "zh":
        return copy
    transformed = {
        "copy_language": language,
        "headline": copy.get("headline", ""),
        "subtitle": copy.get("subtitle", ""),
        "price": copy.get("price", ""),
        "usage_steps": copy.get("usage_steps", ""),
        "selling_points": copy.get("selling_points", []),
        "dimensions": copy.get("dimensions", ""),
    }
    _localize_product_copy(transformed)
    result = _normalize_slot_copy(transformed)
    labels = _copy_list(copy.get("labels"), [], language)
    if labels:
        result["labels"] = labels[:3]
    return result


def _raw_assistant_slot_copy(item: dict) -> dict:
    raw: dict = {}
    for key in ("copy", "copywriting", "copy_plan"):
        value = item.get(key)
        if isinstance(value, dict):
            raw.update(value)
            break
    for key in ("headline", "subtitle", "selling_points", "usage_steps", "labels", "dimensions", "price"):
        if key in item and raw.get(key) in (None, "", []):
            raw[key] = item[key]
    return raw


def _default_scene_labels(category: str, product: dict, language: str) -> list[str]:
    if language == "none":
        return []
    text = " ".join(
        str(value or "")
        for value in (category, product.get("name"), product.get("description"))
    ).lower()
    if any(token in text for token in ("stroller", "pushchair", "baby", "婴儿车", "推车", "童车")):
        return ["Home", "Park", "Travel"] if language == "en" else ["居家", "公园", "出行"]
    if any(token in text for token in ("coffee", "dripper", "滤杯", "咖啡", "tumbler", "bottle", "cup", "水杯", "保温杯", "杯子")):
        return ["Home", "Office", "Outdoors"] if language == "en" else ["居家", "办公", "户外"]
    return ["Home", "Work", "Outdoors"] if language == "en" else ["居家", "办公", "户外"]


def _default_slot_copy(slot_key: str, product: dict, category: str) -> dict:
    language = product.get("copy_language", "zh")
    if language == "none" or slot_key not in SLOT_PROFILES:
        return {}
    if slot_key == "hero-05":
        result = {}
        for key in ("headline", "subtitle"):
            if product.get(key):
                result[key] = product[key]
        return result
    headlines = {
        "detail-01": ("Product Overview", "商品亮点"),
        "detail-03": ("How It Works", "核心机制"),
        "detail-04": ("Key Benefits", "核心利益"),
        "detail-05": ("How to Use", "使用步骤"),
        "detail-06": ("Made for Every Scene", "多场景适用"),
        "detail-07": ("Craft and Details", "工艺与细节"),
        "detail-08": ("Ready to Explore", "现在入手"),
    }
    result = {}
    points = list(product.get("selling_points") or [])
    if slot_key in {"detail-01", "detail-04", "detail-07"} and points:
        result["selling_points"] = points[:5]
    elif slot_key in {"detail-03", "detail-08"} and points:
        result["selling_points"] = points[:3]
    if slot_key == "detail-05" and product.get("usage_steps"):
        result["usage_steps"] = product["usage_steps"]
    if slot_key == "detail-06":
        labels = _default_scene_labels(category, product, language)
        if labels:
            result["labels"] = labels
    headline_pair = headlines.get(slot_key)
    if headline_pair and (
        slot_key in {"detail-01", "detail-02", "detail-06"}
        or any(result.get(key) for key in ("selling_points", "usage_steps"))
    ):
        result["headline"] = headline_pair[0] if language == "en" else headline_pair[1]
    return result


def _normalize_slot(
    item: dict,
    product: dict,
    style_lock: dict,
    platform: str,
    category: str,
    references: list[str],
    enabled_template_ids: set[str],
    platform_rule: dict,
    shot_direction: Optional[str] = None,
    shot_metadata: Optional[dict] = None,
    conversion_driver: str = "visual",
    brand_assets: Optional[dict] = None,
    reference_states: Optional[list[dict]] = None,
) -> dict:
    slot_key = _text(item.get("slot_key"), 80) or uuid.uuid4().hex[:12]
    template_id = _text(item.get("template_id"), 80)
    raw_structure_spec = item.get("structure_spec")
    template_basis = _normalize_template_basis(
        item.get("template_basis"),
        enabled_template_ids,
        fallback="" if template_id == DYNAMIC_TEMPLATE_ID else template_id,
    )
    if template_id == DYNAMIC_TEMPLATE_ID and not _structure_spec_has_content(raw_structure_spec):
        raise image_studio.ImageStudioError(
            "AI 动态槽位缺少可执行的结构定义。",
            "IMAGE_ECOM_STRUCTURE_INVALID",
        )
    template = _resolve_template_with_structure(
        template_id,
        raw_structure_spec,
        template_basis,
        enabled_template_ids,
    )
    if template is None:
        raise image_studio.ImageStudioError(
            f"电商模板已停用：{template_id or '未填写'}",
            "IMAGE_ECOM_TEMPLATE_DISABLED",
        )
    structure_spec = (
        deepcopy(template.get("_structure_spec"))
        if isinstance(template.get("_structure_spec"), dict)
        else {}
    )
    profile = _active_slot_profile(slot_key, template_id)
    variant = _text(item.get("variant"), 80)
    if template_id == DYNAMIC_TEMPLATE_ID:
        variant = ""
    try:
        size = image_studio._normalize_size(item.get("size") or "1:1")
    except image_studio.ImageStudioError as exc:
        raise image_studio.ImageStudioError(f"槽位「{item.get('title') or template['name']}」画幅比例无效。", "IMAGE_ECOM_SIZE_INVALID") from exc
    raw_count = item.get("candidate_count", 1)
    if isinstance(raw_count, bool):
        raise image_studio.ImageStudioError("候选数量必须是整数。", "IMAGE_ECOM_COUNT_INVALID")
    try:
        candidate_count = int(raw_count)
    except (TypeError, ValueError) as exc:
        raise image_studio.ImageStudioError("候选数量必须是整数。", "IMAGE_ECOM_COUNT_INVALID") from exc
    if not 1 <= candidate_count <= image_studio.IMAGE_COUNT_MAX:
        raise image_studio.ImageStudioError(f"每个槽位候选数量必须在 1–{image_studio.IMAGE_COUNT_MAX} 张之间。", "IMAGE_ECOM_COUNT_INVALID")
    use_reference = bool(item.get("use_reference", bool(references))) and bool(references) and template.get("supports_image_reference", True) is not False
    explicit_copy = _normalize_slot_copy(item.get("copy"))
    slot_product = dict(product)
    if profile and slot_key.startswith("detail-"):
        if "headline" not in explicit_copy:
            slot_product["headline"] = ""
        if "subtitle" not in explicit_copy:
            slot_product["subtitle"] = ""
    effective_copy = {
        **(_default_slot_copy(slot_key, slot_product, category) if profile else {}),
        **explicit_copy,
    }
    if effective_copy:
        slot_product.update(effective_copy)
        slot_product = _localize_product_copy(slot_product)
    reference_states = reference_states if isinstance(reference_states, list) else []
    shot_metadata = dict(shot_metadata or {})
    shot_category = _text(shot_metadata.get("category"), 24) or _shot_category(template_id)
    framing = _text(shot_metadata.get("framing"), 24) or _slot_initial_framing(item)
    default_plan = _default_visual_plan(
        {
            **item,
            "slot_key": slot_key,
            "use_reference": use_reference,
            "structure_spec": structure_spec,
        },
        template,
        profile,
        style_lock,
        shot_category,
        framing,
        len(references),
    )
    visual_plan = _normalize_visual_plan(
        item.get("visual_plan"),
        default_plan,
        reference_states,
        len(references),
        use_reference,
        set(_slot_allowed_categories({
            "slot_key": slot_key,
            "template_id": template_id,
            "structure_spec": structure_spec,
        })),
    )
    reference_ids = [
        references[index - 1]
        for index in visual_plan.get("reference_indexes", [])
        if 0 < int(index) <= len(references)
    ] if use_reference else []
    prompt, negative, render_spec = _compile_prompt(
        template,
        variant,
        slot_product,
        style_lock,
        platform,
        category,
        use_reference,
        platform_rule,
        slot_key,
        shot_direction,
        slot_copy=effective_copy,
        conversion_driver=conversion_driver,
        brand_assets=brand_assets,
        visual_plan=visual_plan,
        reference_states=reference_states,
    )
    if effective_copy:
        render_spec = {**render_spec, "slot_copy": effective_copy}
    if structure_spec:
        render_spec = {
            **render_spec,
            "structure_spec": structure_spec,
            "template_basis": template_basis,
        }
    render_spec = _attach_brand_render_spec(
        render_spec,
        brand_assets,
        platform_rule,
        _resolved_slot_section(template, slot_key),
    )
    return {
        "slot_key": slot_key,
        "section": _text(item.get("section"), 24) or template["groups"][0],
        "title": _text(item.get("title"), 160) or template["name"],
        "template_id": template["id"],
        "template_name": (
            SLOT_TEMPLATE_LABELS.get(slot_key)
            if profile else None
        ) or template["name"],
        "template_basis": template_basis,
        "structure_spec": structure_spec,
        "template_version": template["version"],
        "variant": variant,
        "size": size,
        "candidate_count": candidate_count,
        "use_reference": use_reference,
        "reference_ids": reference_ids,
        "visual_plan": visual_plan,
        "compiled_prompt": prompt,
        "negative_prompt": negative,
        "render_spec": render_spec,
        "planning": {
            **shot_metadata,
            "category": visual_plan["camera_angle"],
            "framing": visual_plan["framing"],
        },
    }


_PRODUCT_TRANSLATION_FIELDS = (
    "name",
    "description",
    "material",
    "selling_points",
    "dimensions",
    "headline",
    "subtitle",
    "price",
    "usage_steps",
)


def _product_has_cjk(product: dict) -> bool:
    for key in _PRODUCT_TRANSLATION_FIELDS:
        value = product.get(key)
        if isinstance(value, list):
            if any(_has_cjk(str(item)) for item in value):
                return True
        elif _has_cjk(str(value or "")):
            return True
    return False


def _translation_channel_payload(settings: dict) -> Optional[dict]:
    with SessionLocal() as session:
        assistant, channel = _assistant_state(session, settings)
        if not assistant["configured"] or channel is None or channel.provider == "fake":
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


def _translate_product_fields_to_english(
    product: dict,
    category: str,
    platform: str,
    settings: dict,
) -> dict:
    channel_payload = _translation_channel_payload(settings)
    if channel_payload is None:
        return {}
    source: dict = {}
    for key in _PRODUCT_TRANSLATION_FIELDS:
        value = product.get(key)
        if value in (None, "", []):
            continue
        if isinstance(value, list):
            if any(_has_cjk(str(item)) for item in value):
                source[key] = value
        elif _has_cjk(str(value)):
            source[key] = value
    if not source:
        return {}
    messages = [
        {
            "role": "system",
            "content": (
                "你是资深跨境电商本地化编辑。只输出一个可解析的 JSON 对象，不要输出 Markdown 或解释文字。"
                "把中文商品资料翻译成自然、简洁的英文电商文案。"
                "必须保留全部数字、尺寸、价格、材质和事实，不得新增卖点、认证、数据或 CTA。"
                "selling_points 必须保持原文条数并逐条对应。"
            ),
        },
        {
            "role": "user",
            "content": (
                '返回结构：{"product":{"name":"","description":"","material":"","selling_points":[""],'
                '"dimensions":"","headline":"","subtitle":"","price":"","usage_steps":"",'
                '"target_audience":"","usage_scenario":"","brand_restrictions":"",'
                '"before_state":"","after_state":""}}。\n'
                f"目标平台：{platform}；商品类目：{category or '未填写'}。\n"
                f"原始商品资料：{json.dumps(source, ensure_ascii=False)}"
            ),
        },
    ]
    try:
        raw = _extract_json_object(_assistant_chat(channel_payload, settings, messages))
    except image_studio.ImageStudioError as exc:
        logger.warning("ecom english localization failed: %s", exc.code)
        return {}
    translated_raw = raw.get("product") if isinstance(raw.get("product"), dict) else {}
    limits = {
        "name": 160,
        "description": 2000,
        "material": 500,
        "dimensions": 500,
        "headline": 80,
        "subtitle": 160,
        "price": 80,
        "usage_steps": 800,
    }
    translated: dict = {}
    for key, original in source.items():
        if key == "selling_points":
            original_items = _text_list(original, 8, 240)
            items = _text_list(translated_raw.get(key), 8, 240)
            if (
                not items
                or len(items) != len(original_items)
                or any(_has_cjk(item) or not re.search(r"[A-Za-z]", item) for item in items)
            ):
                return {}
            translated[key] = items
            continue
        value = _plain_text(translated_raw.get(key), limits.get(key, 500))
        if not value or _has_cjk(value):
            return {}
        translated[key] = value
    return translated


def _localize_product_for_target(
    product: dict,
    category: str,
    platform: str,
    copy_language: str,
    settings: dict,
) -> dict:
    localized = dict(product)
    localized["copy_language"] = copy_language
    if copy_language == "en" and _product_has_cjk(localized):
        translated = _translate_product_fields_to_english(localized, category, platform, settings)
        if translated:
            localized.update(translated)
        else:
            logger.warning("ecom english localization unavailable; Chinese image copy will be omitted")
    return _localize_product_copy(localized)


def _prepare_payload(
    payload: dict,
    settings: Optional[dict] = None,
    owner_id: Optional[int] = None,
) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("电商套图参数无效。", "IMAGE_ECOM_INVALID")
    settings = settings or _current_ecom_settings()
    product_name = _text(payload.get("product_name") or (payload.get("product") or {}).get("name"), 160)
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    platform = _text(payload.get("platform"), 40) or "通用电商"
    platform_rule = _platform_profile(settings, platform)
    copy_language = _resolve_copy_language(
        payload.get("copy_language") or raw_product.get("copy_language"),
        platform,
    )
    text_render_mode = _text(
        payload.get("text_render_mode") or raw_product.get("text_render_mode"),
        16,
    ) or "ai"
    if text_render_mode not in TEXT_RENDER_MODES:
        text_render_mode = "ai"
    brand_colors_raw = _text_list(raw_product.get("brand_colors"), 8, 16)
    brand_colors = [color for item in brand_colors_raw if (color := _normalize_hex(item))]
    style_lock = _normalize_style_lock(payload.get("style_lock"), brand_colors)
    brand_assets = image_brand_assets.normalize_selection(owner_id, payload.get("brand_assets"))
    category = _text(payload.get("category"), 80)
    base_product = _normalize_product(
        {**payload, "product_name": product_name},
        style_lock,
        copy_language,
        text_render_mode,
    )
    driver_info = _resolve_conversion_driver(payload, base_product)
    conversion_driver = driver_info["key"]
    product = _localize_product_for_target(
        base_product,
        category,
        platform,
        copy_language,
        settings,
    )
    references = list(dict.fromkeys(_text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)))
    if len(references) > image_studio.IMAGE_REFERENCE_MAX:
        raise image_studio.ImageStudioError(f"商品参考图最多 {image_studio.IMAGE_REFERENCE_MAX} 张。", "IMAGE_ECOM_REFERENCE_LIMIT")
    reference_states = _normalize_reference_states(payload.get("reference_states"), len(references))
    allow_text_only = payload.get("allow_text_only") is True
    if not references and not allow_text_only:
        raise image_studio.ImageStudioError(
            "为了保证整套图片中的商品一致，请至少上传一张商品参考图；如只生成文字概念图，请显式开启纯文字生成。",
            "IMAGE_ECOM_REFERENCE_REQUIRED",
        )
    packages = _effective_packages(settings)
    package_key = _text(payload.get("package_key"), 64) or settings["default_package_key"]
    if package_key not in packages:
        raise image_studio.ImageStudioError("电商套图方案不存在。", "IMAGE_ECOM_PACKAGE_INVALID")
    enabled_template_ids = set(_templates()) - set(settings["disabled_template_ids"])
    raw_slots = payload.get("slots")
    if not isinstance(raw_slots, list) or not raw_slots:
        raw_slots = _package_slots(package_key, enabled_template_ids, packages)
        custom_package = packages.get(package_key, {}).get("builtin") is False
        for item in raw_slots:
            if not custom_package:
                item["size"] = platform_rule["detail_size"] if item.get("section") == "detail" else platform_rule["hero_size"]
            item["candidate_count"] = settings["default_candidate_count"]
    else:
        raw_slots = [
            {
                **item,
                "candidate_count": item.get("candidate_count", settings["default_candidate_count"]),
            }
            for item in raw_slots
            if isinstance(item, dict)
        ]
    selected_slots = [item for item in raw_slots if isinstance(item, dict) and item.get("enabled", True) is not False]
    if not selected_slots:
        raise image_studio.ImageStudioError("请至少选择一个电商图片槽位。", "IMAGE_ECOM_SLOT_EMPTY")
    if len(selected_slots) > image_studio.IMAGE_ECOM_SLOT_MAX:
        raise image_studio.ImageStudioError(f"单个电商套图最多包含 {image_studio.IMAGE_ECOM_SLOT_MAX} 个槽位。", "IMAGE_ECOM_SLOT_LIMIT")
    reference_views = _normalize_reference_views(payload.get("reference_views"))
    selected_slots = _supplement_required_shot_slots(
        selected_slots,
        platform_rule=platform_rule,
        settings=settings,
        reference_count=len(references),
        reference_views=reference_views,
    )
    shot_directions, shot_categories, shot_plan = _plan_shot_sequence(selected_slots, reference_views)
    slots = [
        _normalize_slot(
            item,
            product,
            style_lock,
            platform,
            category,
            references,
            enabled_template_ids,
            platform_rule,
            shot_directions[index],
            {
                "category": shot_categories[index],
                "framing": shot_plan["framing"][index],
                "conversion_driver": conversion_driver,
            },
            conversion_driver,
            brand_assets,
            reference_states=reference_states,
        )
        for index, item in enumerate(selected_slots)
    ]
    actual_categories = [slot["visual_plan"]["camera_angle"] for slot in slots]
    actual_framing = [slot["visual_plan"]["framing"] for slot in slots]
    shot_plan = {
        **shot_plan,
        "categories": actual_categories,
        "framing": actual_framing,
        "distinct": len(set(actual_categories)),
        "top_count": actual_categories.count("top"),
        "low_count": actual_categories.count("low"),
        "full_ratio": round(actual_framing.count("full") / len(slots), 3),
        "macro_count": actual_framing.count("macro"),
    }
    shot_gaps = _shot_constraint_gaps(slots, shot_plan)
    if shot_gaps:
        missing = "、".join(_SHOT_GAP_LABELS.get(item, item) for item in shot_gaps)
        raise image_studio.ImageStudioError(
            f"当前套图槽位无法满足镜头硬约束：缺少{missing}。请调整槽位模板或减少槽位后重试。",
            "IMAGE_ECOM_SHOT_CONSTRAINT_UNMET",
        )
    seen_keys: set[str] = set()
    for slot in slots:
        if slot["slot_key"] in seen_keys:
            slot["slot_key"] = f"{slot['slot_key']}-{uuid.uuid4().hex[:6]}"
        seen_keys.add(slot["slot_key"])
    workflow_mode = _normalize_workflow_mode(payload.get("workflow_mode"))
    if workflow_mode != "batch":
        for slot in slots:
            slot["candidate_count"] = 1
    if workflow_mode == "auto":
        with SessionLocal() as probe_session:
            assistant, assistant_channel = _assistant_state(probe_session, settings)
        if not assistant["configured"] or assistant_channel is None or assistant_channel.provider == "fake":
            raise image_studio.ImageStudioError(
                "自动迭代需要先配置可用的电商策划模型。",
                "IMAGE_ECOM_WORKFLOW_AI_REQUIRED",
            )
    model = _text(payload.get("model"), 200)
    quality = _text(payload.get("quality"), 16) or "auto"
    output_format = (_text(payload.get("output_format"), 8) or "png").lower()
    image_studio.normalize_request({
        "prompt": slots[0]["compiled_prompt"],
        "negative_prompt": slots[0]["negative_prompt"],
        "model": model,
        "size": slots[0]["size"],
        "quality": quality,
        "output_format": output_format,
        "count": 1,
        "references": references,
    })
    style_hash = hashlib.sha256(json.dumps(style_lock, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    title = _text(payload.get("title"), 160) or f"{product['name']} · 电商套图"
    return {
        "title": title,
        "platform": platform,
        "category": category,
        "product_name": product["name"],
        "product": product,
        "style_lock": style_lock,
        "style_lock_hash": style_hash,
        "package_key": package_key,
        "conversion_driver": conversion_driver,
        "conversion_driver_source": driver_info["source"],
        "conversion_driver_reason": driver_info["reason"],
        "conversion_driver_scores": driver_info.get("scores") or {},
        "reference_views": reference_views,
        "reference_states": reference_states,
        "params": {
            "model": model,
            "quality": quality,
            "output_format": output_format,
            "references": references,
            "reference_states": reference_states,
            "copy_language": copy_language,
            "allow_text_only": allow_text_only,
            "text_render_mode": text_render_mode,
            "platform_rule": platform_rule,
            "conversion_driver": conversion_driver,
            "conversion_driver_source": driver_info["source"],
            "conversion_driver_reason": driver_info["reason"],
            "shot_sequence": shot_plan,
            "brand_assets": brand_assets,
            "workflow_mode": workflow_mode,
            **({"workflow": _initial_workflow(workflow_mode)} if workflow_mode != "batch" else {}),
        },
        "slots": slots,
    }


def _assistant_template_directory(
    enabled_template_ids: set[str],
    category: str = "",
    quality_hints: Optional[dict] = None,
    *,
    compact: bool = False,
) -> str:
    lines = []
    for template in _templates().values():
        if template["id"] not in enabled_template_ids:
            continue
        variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
        variant_text = "、".join(
            f"{key}（{_text(value.get('description') if isinstance(value, dict) else '', 80)}）"
            for key, value in variants.items()
        ) or "无"
        keywords = "、".join(_text_list(template.get("keywords"), 8, 80)) or "无"
        triggers = "、".join(_text_list(template.get("trigger_phrases"), 8, 120)) or "无"
        hint = quality_hints.get(template["id"]) if isinstance(quality_hints, dict) else None
        if compact:
            pieces = [
                f"- {template['id']} | {template['name']} | 变体：{'、'.join(variants) or '无'}",
                f"关键词：{keywords}",
            ]
            if isinstance(hint, dict):
                status = _text(hint.get("learning_status"), 24)
                if status in {"recommended", "stable", "watch"}:
                    pieces.append(
                        f"历史质量：{status} {hint.get('quality_score') if hint.get('quality_score') is not None else '—'}"
                    )
                feedback_counts = hint.get("feedback_issue_counts")
                if isinstance(feedback_counts, dict) and feedback_counts:
                    top_feedback = sorted(
                        (
                            (_text(code, 80).upper(), int(count))
                            for code, count in feedback_counts.items()
                            if _text(code, 80)
                        ),
                        key=lambda item: (-item[1], item[0]),
                    )[:2]
                    if top_feedback:
                        pieces.append(
                            "高频问题："
                            + "、".join(f"{code}×{count}" for code, count in top_feedback)
                        )
            lines.append(" | ".join(pieces))
            continue
        category_tip = _matched_category_tip(template, category)
        examples = template.get("examples")
        example = _text(examples[0], 220) if isinstance(examples, list) and examples else ""
        pieces = [
            f"- {template['id']} | {template['name']} | 变体：{variant_text}",
            f"关键词：{keywords}",
            f"触发短语：{triggers}",
        ]
        structure_spec = (
            template.get("structure_spec")
            if isinstance(template.get("structure_spec"), dict)
            else {}
        )
        if _structure_spec_has_content(structure_spec):
            structure_bits = [
                _text(structure_spec.get("purpose"), 160),
                _text(structure_spec.get("composition") or structure_spec.get("layout"), 200),
            ]
            required_elements = _text_list(structure_spec.get("required_elements"), 4, 100)
            if required_elements:
                structure_bits.append("必需元素：" + "、".join(required_elements))
            structure_summary = "；".join(item for item in structure_bits if item)
            if structure_summary:
                pieces.append(f"动态结构：{structure_summary}")
        if category_tip:
            pieces.append(f"类目方向：{category_tip}")
        if example:
            pieces.append(f"参考示例摘要：{example}")
        if isinstance(hint, dict):
            status = _text(hint.get("learning_status"), 24)
            if status in {"recommended", "stable", "watch"}:
                score = hint.get("quality_score")
                pieces.append(
                    f"历史质量：{status}，评分 {score if score is not None else '—'}，"
                    f"质检样本 {int(hint.get('qa_checked') or 0)}"
                )
            feedback_counts = hint.get("feedback_issue_counts")
            if isinstance(feedback_counts, dict) and feedback_counts:
                top_feedback = sorted(
                    (
                        (_text(code, 80).upper(), int(count))
                        for code, count in feedback_counts.items()
                        if _text(code, 80)
                    ),
                    key=lambda item: (-item[1], item[0]),
                )[:3]
                if top_feedback:
                    pieces.append(
                        "历史审片高频问题："
                        + "、".join(f"{code}×{count}" for code, count in top_feedback)
                    )
            topic_counts = hint.get("feedback_topic_counts")
            if isinstance(topic_counts, dict) and topic_counts:
                top_topics = sorted(
                    (
                        (_text(topic, 80), int(count))
                        for topic, count in topic_counts.items()
                        if _text(topic, 80)
                    ),
                    key=lambda item: (-item[1], item[0]),
                )[:3]
                if top_topics:
                    pieces.append(
                        "人工审片高频方向："
                        + "、".join(f"{topic}×{count}" for topic, count in top_topics)
                    )
            phrase_counts = hint.get("feedback_phrase_counts")
            if isinstance(phrase_counts, dict) and phrase_counts:
                top_phrases = sorted(
                    (
                        (_text(phrase, 180), int(count))
                        for phrase, count in phrase_counts.items()
                        if _text(phrase, 180)
                    ),
                    key=lambda item: (-item[1], item[0]),
                )[:4]
                if top_phrases:
                    pieces.append(
                        "历史审片原话："
                        + " / ".join(f"「{phrase}」×{count}" for phrase, count in top_phrases)
                    )
            replan_attempts = int(hint.get("replan_attempts") or 0)
            if replan_attempts:
                pieces.append(
                    f"重新规划改善 {int(hint.get('replan_improved') or 0)}/{replan_attempts}，"
                    f"恶化 {int(hint.get('replan_worsened') or 0)}"
                )
        lines.append(" | ".join(pieces))
    return "\n".join(lines)


def _assistant_dynamic_structure_hints(quality_hints: Optional[dict]) -> str:
    if not isinstance(quality_hints, dict):
        return ""
    lines: list[str] = []
    ranked = sorted(
        (
            (key, value)
            for key, value in quality_hints.items()
            if str(key).startswith(f"{DYNAMIC_TEMPLATE_ID}:") and isinstance(value, dict)
        ),
        key=lambda item: (
            -int(item[1].get("qa_checked") or 0),
            str(item[0]),
        ),
    )
    for key, hint in ranked[:6]:
        name = _text(hint.get("template_name"), 120) or key
        pieces = [f"- {name}"]
        status = _text(hint.get("learning_status"), 24)
        if status in {"recommended", "stable", "watch"}:
            score = hint.get("quality_score")
            pieces.append(f"历史质量：{status} {score if score is not None else '—'}")
        feedback_counts = hint.get("feedback_issue_counts")
        if isinstance(feedback_counts, dict) and feedback_counts:
            top_feedback = sorted(
                (
                    (_text(code, 80).upper(), int(count))
                    for code, count in feedback_counts.items()
                    if _text(code, 80)
                ),
                key=lambda item: (-item[1], item[0]),
            )[:3]
            if top_feedback:
                pieces.append("高频问题：" + "、".join(f"{code}×{count}" for code, count in top_feedback))
        topic_counts = hint.get("feedback_topic_counts")
        if isinstance(topic_counts, dict) and topic_counts:
            top_topics = sorted(
                (
                    (_text(topic, 80), int(count))
                    for topic, count in topic_counts.items()
                    if _text(topic, 80)
                ),
                key=lambda item: (-item[1], item[0]),
            )[:3]
            if top_topics:
                pieces.append("高频方向：" + "、".join(f"{topic}×{count}" for topic, count in top_topics))
        replan_attempts = int(hint.get("replan_attempts") or 0)
        if replan_attempts:
            pieces.append(
                f"重规划改善 {int(hint.get('replan_improved') or 0)}/{replan_attempts}"
            )
        lines.append(" | ".join(pieces))
    return "\n".join(lines)


def _assistant_package_directory(
    enabled_template_ids: set[str],
    packages: Optional[dict[str, dict]] = None,
) -> str:
    lines = []
    package_map = packages or _effective_packages(_current_ecom_settings())
    for package_key, package in package_map.items():
        if package_key == "custom":
            continue
        slots = [
            f"{slot['slot_key']}->{slot['template_id']}[{slot['size']}]"
            for slot in _package_slots(package_key, enabled_template_ids, package_map)
        ]
        if slots:
            lines.append(
                f"- {package_key} | {package['name']} | {package['description']} | {', '.join(slots)}"
            )
    return "\n".join(lines)


def _strip_json_comments_and_trailing_commas(text: str) -> str:
    result: list[str] = []
    in_string = False
    escaped = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length:
            next_char = text[index + 1]
            if next_char == "/":
                index += 2
                while index < length and text[index] not in "\r\n":
                    index += 1
                continue
            if next_char == "*":
                index += 2
                while index + 1 < length and not (
                    text[index] == "*" and text[index + 1] == "/"
                ):
                    index += 1
                index += 2
                continue
        if char == ",":
            lookahead = index + 1
            while lookahead < length and text[lookahead].isspace():
                lookahead += 1
            if lookahead < length and text[lookahead] in "}]":
                index += 1
                continue
        result.append(char)
        index += 1
    return "".join(result)


def _decode_json_object_candidate(candidate: str) -> Optional[dict]:
    variants = (candidate, _strip_json_comments_and_trailing_commas(candidate))
    for variant in variants:
        if not variant.strip():
            continue
        try:
            parsed = json.loads(variant, strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    for variant in variants:
        if not variant.strip():
            continue
        try:
            parsed = ast.literal_eval(variant)
        except (SyntaxError, ValueError):
            continue
        if isinstance(parsed, dict):
            try:
                normalized = json.loads(json.dumps(parsed, ensure_ascii=False, default=str))
            except (TypeError, ValueError):
                continue
            if isinstance(normalized, dict):
                return normalized
    return None


def _decode_trailing_json_objects(text: str) -> Optional[dict]:
    decoder = json.JSONDecoder(strict=False)
    parsed_objects: list[dict] = []
    starts: list[int] = []
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            if depth == 0 and char == "{":
                starts.append(index)
            depth += 1
        elif char in "}]" and depth > 0:
            depth -= 1
    for start in starts:
        try:
            parsed, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            parsed_objects.append(parsed)
    return parsed_objects[-1] if parsed_objects else None


def _extract_json_object(text: str) -> dict:
    raw = re.sub(r"[\ufeff\u200b\u200c\u200d\u2060]", "", _text(text, 200_000)).strip()
    if not raw:
        raise image_studio.ImageStudioError(
            "策划模型没有返回有效 JSON。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    candidates: list[str] = []
    fenced_blocks = [
        match.group(1).strip()
        for match in re.finditer(
            r"```(?:json)?\s*(.*?)```",
            raw,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match.group(1).strip()
    ]
    candidates.extend(reversed(fenced_blocks))
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end >= start:
        candidates.append(raw[start:end + 1])
    candidates.append(raw)
    for candidate in candidates:
        parsed = _decode_json_object_candidate(candidate)
        if parsed is not None:
            return parsed
    for candidate in (raw, _strip_json_comments_and_trailing_commas(raw)):
        parsed = _decode_trailing_json_objects(candidate)
        if parsed is not None:
            return parsed
    logger.warning("电商策划模型 JSON 解析失败：字符数=%s", len(raw))
    raise image_studio.ImageStudioError(
        "策划模型返回的 JSON 无法解析，请重试。",
        "IMAGE_ECOM_AI_INVALID_RESPONSE",
    )


def _assistant_text_content(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text_value = item.get("text")
                if isinstance(text_value, dict):
                    text_value = text_value.get("value")
                if isinstance(text_value, str):
                    parts.append(text_value)
        return "\n".join(parts)
    return ""


def _assistant_tool_calls(value) -> list[dict]:
    calls = []
    for index, item in enumerate(value if isinstance(value, list) else []):
        if not isinstance(item, dict):
            continue
        function = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = function.get("name") or item.get("name")
        arguments = function.get("arguments")
        if arguments is None:
            arguments = item.get("arguments")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if not isinstance(name, str) or not name.strip():
            continue
        calls.append({
            "id": str(item.get("id") or f"call_{index}_{uuid.uuid4().hex[:10]}"),
            "type": "function",
            "function": {
                "name": name.strip(),
                "arguments": arguments if isinstance(arguments, str) else "{}",
            },
        })
    return calls


def _assistant_message_from_payload(payload: dict) -> dict:
    choices = payload.get("choices") if isinstance(payload.get("choices"), list) else []
    message: dict = {}
    if choices and isinstance(choices[0], dict):
        candidate = choices[0].get("message")
        message = candidate if isinstance(candidate, dict) else {}
    content = _assistant_text_content(message.get("content")).strip()
    if not content:
        for key in ("output_text", "text"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                content = value.strip()
                break
    raw_tool_calls = message.get("tool_calls")
    if not raw_tool_calls and isinstance(message.get("function_call"), dict):
        raw_tool_calls = [message["function_call"]]
    tool_calls = _assistant_tool_calls(raw_tool_calls)
    if not tool_calls and not content:
        raise image_studio.ImageStudioError(
            "策划模型没有返回文本或工具调用。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": tool_calls,
    }


def _assistant_content_from_response(payload: dict) -> str:
    message = _assistant_message_from_payload(payload)
    if message["content"]:
        return message["content"]
    for key in ("output_text", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise image_studio.ImageStudioError(
        "策划模型没有返回文本内容。",
        "IMAGE_ECOM_AI_INVALID_RESPONSE",
    )


def _assistant_http_error(exc: urllib.error.HTTPError, api_key: str) -> str:
    detail = ""
    try:
        raw = exc.read(16_384).decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            error = parsed.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or error.get("code") or "")
            elif error:
                detail = str(error)
            detail = detail or str(parsed.get("message") or parsed.get("detail") or "")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        detail = ""
    detail = re.sub(r"\s+", " ", detail).strip()[:300]
    if api_key:
        detail = detail.replace(api_key, "***")
    return detail or f"HTTP {exc.code}"


def _merge_assistant_usage(sink: Optional[dict], raw_usage: object) -> None:
    if not isinstance(sink, dict) or not isinstance(raw_usage, dict):
        return
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        try:
            value = int(raw_usage.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            sink[key] = int(sink.get(key) or 0) + value
    for key in ("cost", "cost_usd"):
        try:
            value = float(raw_usage.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            sink[key] = round(float(sink.get(key) or 0) + value, 8)


def _read_limited_response(
    response,
    max_bytes: int,
    deadline: float,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )
        if time.monotonic() > deadline:
            raise socket.timeout("AI upstream total deadline exceeded")
        chunk = response.read(min(64 * 1024, max_bytes - total + 1))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise image_studio.ImageStudioError(
                "策划模型响应超过大小限制。",
                "IMAGE_ECOM_AI_INVALID_RESPONSE",
            )
        chunks.append(chunk)
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )
        if time.monotonic() > deadline:
            raise socket.timeout("AI upstream total deadline exceeded")


def _watch_response_cancel(response, cancel_check: Callable[[], bool], done: threading.Event) -> None:
    while not done.wait(0.2):
        if cancel_check():
            try:
                response.close()
            except Exception as exc:  # noqa: BLE001 - 关闭上游连接时连接可能已结束
                logger.debug("关闭已取消的策划模型响应失败：%s", type(exc).__name__)
            return


def _read_assistant_stream(
    response,
    max_bytes: int,
    deadline: float,
    on_delta,
    cancel_check: Optional[Callable[[], bool]] = None,
    usage_sink: Optional[dict] = None,
) -> dict:
    raw_lines: list[bytes] = []
    saw_sse = False
    content_parts: list[str] = []
    calls: dict[int, dict] = {}
    total = 0
    pending: list[str] = []
    pending_chars = 0
    last_flush = time.monotonic()

    def flush(force: bool = False) -> None:
        nonlocal pending, pending_chars, last_flush
        if not pending:
            return
        if not force and pending_chars < 48 and time.monotonic() - last_flush < 0.25:
            return
        delta = "".join(pending)
        pending = []
        pending_chars = 0
        last_flush = time.monotonic()
        on_delta(delta)

    def merge_call(index: int, item: dict) -> None:
        current = calls.setdefault(index, {
            "id": "",
            "type": "function",
            "function": {"name": "", "arguments": ""},
        })
        if item.get("id"):
            current["id"] = str(item["id"])
        function = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = function.get("name") or item.get("name")
        if isinstance(name, str) and name:
            existing = current["function"]["name"]
            if not existing or name.startswith(existing):
                current["function"]["name"] = name
            elif name != existing:
                current["function"]["name"] = existing + name
        arguments = function.get("arguments")
        if arguments is None:
            arguments = item.get("arguments")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if isinstance(arguments, str):
            current["function"]["arguments"] += arguments

    for raw_line in response:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )
        if time.monotonic() > deadline:
            raise socket.timeout("AI upstream total deadline exceeded")
        total += len(raw_line)
        if total > max_bytes:
            raise image_studio.ImageStudioError(
                "策划模型响应超过大小限制。",
                "IMAGE_ECOM_AI_INVALID_RESPONSE",
            )
        line = raw_line.decode("utf-8", errors="replace").strip()
        if line.startswith("data:"):
            saw_sse = True
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            _merge_assistant_usage(usage_sink, payload.get("usage"))
            if isinstance(payload.get("error"), dict):
                detail = _text(payload["error"].get("message") or payload["error"].get("code"), 300)
                raise image_studio.ImageStudioError(
                    f"策划模型流式响应失败：{detail or '未知错误'}",
                    "IMAGE_ECOM_AI_UPSTREAM_FAILED",
                )
            choices = payload.get("choices") if isinstance(payload.get("choices"), list) else []
            if not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            if not delta and isinstance(choice.get("message"), dict):
                delta = choice["message"]
            text = _assistant_text_content(delta.get("content"))
            if text:
                content_parts.append(text)
                pending.append(text)
                pending_chars += len(text)
            for position, item in enumerate(delta.get("tool_calls") or []):
                if not isinstance(item, dict):
                    continue
                index = item.get("index")
                merge_call(index if isinstance(index, int) else position, item)
            legacy_call = delta.get("function_call")
            if isinstance(legacy_call, dict):
                merge_call(0, {"function": legacy_call})
            flush()
        elif not saw_sse and line:
            raw_lines.append(raw_line)
    if not saw_sse:
        payload = json.loads(b"".join(raw_lines).decode("utf-8"))
        if not isinstance(payload, dict):
            raise image_studio.ImageStudioError(
                "策划模型响应格式无效。",
                "IMAGE_ECOM_AI_INVALID_RESPONSE",
            )
        message = _assistant_message_from_payload(payload)
        if message.get("content"):
            on_delta(message["content"])
        return message
    flush(force=True)
    normalized_calls = []
    for index in sorted(calls):
        item = calls[index]
        if not item["function"]["name"]:
            continue
        if not item["id"]:
            item["id"] = f"call_{index}_{uuid.uuid4().hex[:10]}"
        normalized_calls.append(item)
    content = "".join(content_parts).strip()
    if not content and not normalized_calls:
        raise image_studio.ImageStudioError(
            "策划模型没有返回文本或工具调用。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return {"role": "assistant", "content": content, "tool_calls": normalized_calls}


def _assistant_messages_have_images(messages: list[dict]) -> bool:
    return any(
        isinstance(message.get("content"), list)
        and any(
            isinstance(item, dict) and item.get("type") == "image_url"
            for item in message["content"]
        )
        for message in messages
        if isinstance(message, dict)
    )


def _assistant_text_only_messages(messages: list[dict]) -> list[dict]:
    result = deepcopy(messages)
    for message in result:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        text = "\n".join(
            _text(item.get("text"), ECOM_CHAT_HISTORY_ITEM_MAX)
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        ).strip()
        if text:
            message["content"] = (
                text
                + "\n\n参考图视觉分析当前不可用，请按文字继续对话；"
                "用户已上传的参考图仍会用于生图。"
            )
    return result


def _assistant_chat(
    channel_payload: dict,
    settings: dict,
    messages: list[dict],
    *,
    max_tokens: int = ECOM_AI_DEFAULT_MAX_TOKENS,
    tools: Optional[list[dict]] = None,
    tool_choice: str = "auto",
    on_delta: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    model_override: Optional[str] = None,
    usage_sink: Optional[dict] = None,
) -> str | dict:
    if cancel_check and cancel_check():
        raise image_studio.ImageStudioError(
            "已停止生成。",
            "IMAGE_ECOM_AI_CANCELLED",
        )
    base_url = _text(channel_payload.get("base_url"), 1024)
    endpoint = image_studio._channel_endpoint(
        base_url,
        settings.get("analysis_path") or ECOM_SETTINGS_DEFAULTS["analysis_path"],
        "chat/completions",
    )
    parsed = image_studio.urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.query
    ):
        raise image_studio.ImageStudioError(
            "电商策划接口地址无效。",
            "IMAGE_ECOM_AI_CHANNEL_INVALID",
        )
    api_key = channel_payload.get("api_key") or ""
    headers = image_studio._upstream_request_headers()
    headers["Content-Type"] = "application/json"
    headers.update(image_studio._channel_auth_headers(
        api_key,
        channel_payload.get("auth_mode") or "bearer",
        channel_payload.get("auth_header") or "",
        channel_payload.get("auth_prefix") or "",
    ))
    request_payload = {
        "model": model_override or settings["analysis_model"],
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "stream": on_delta is not None,
    }
    if tools:
        request_payload["tools"] = tools
        request_payload["tool_choice"] = tool_choice
    body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    deadline = time.monotonic() + ECOM_AI_TOTAL_TIMEOUT_SECONDS
    cancel_done = threading.Event()
    cancel_watcher: Optional[threading.Thread] = None
    try:
        opener = urllib.request.build_opener(image_studio._NoRedirectHandler())
        with opener.open(request, timeout=ECOM_AI_TIMEOUT_SECONDS) as response:
            if cancel_check:
                cancel_watcher = threading.Thread(
                    target=_watch_response_cancel,
                    args=(response, cancel_check, cancel_done),
                    daemon=True,
                    name="ecom-ai-cancel-watch",
                )
                cancel_watcher.start()
            if on_delta is not None:
                message = _read_assistant_stream(
                    response,
                    ECOM_AI_RESPONSE_MAX_BYTES,
                    deadline,
                    on_delta,
                    cancel_check,
                    usage_sink,
                )
            else:
                content = _read_limited_response(
                    response,
                    ECOM_AI_RESPONSE_MAX_BYTES,
                    deadline,
                    cancel_check,
                )
                payload = json.loads(content.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise image_studio.ImageStudioError(
                        "策划模型响应格式无效。",
                        "IMAGE_ECOM_AI_INVALID_RESPONSE",
                    )
                _merge_assistant_usage(usage_sink, payload.get("usage"))
                message = _assistant_message_from_payload(payload)
    except urllib.error.HTTPError as exc:
        detail = _assistant_http_error(exc, api_key)
        code = "IMAGE_ECOM_AI_UPSTREAM_FAILED"
        if exc.code in {400, 404, 422} and _assistant_messages_have_images(messages):
            code = "IMAGE_ECOM_AI_VISION_UNSUPPORTED"
        if (
            tools
            and exc.code in {400, 404, 422}
        ):
            code = "IMAGE_ECOM_AI_TOOLS_UNSUPPORTED"
        raise image_studio.ImageStudioError(
            f"策划模型请求失败：{detail}",
            code,
        ) from exc
    except image_studio.ImageStudioError as exc:
        if (
            exc.code == "IMAGE_ECOM_AI_UPSTREAM_FAILED"
            and _assistant_messages_have_images(messages)
        ):
            raise image_studio.ImageStudioError(
                str(exc),
                "IMAGE_ECOM_AI_VISION_UNSUPPORTED",
            ) from exc
        raise
    except (socket.timeout, TimeoutError) as exc:
        raise image_studio.ImageStudioError(
            "策划模型响应超时，请稍后重试。",
            "IMAGE_ECOM_AI_TIMEOUT",
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise image_studio.ImageStudioError(
                "策划模型响应超时，请稍后重试。",
                "IMAGE_ECOM_AI_TIMEOUT",
            ) from exc
        raise image_studio.ImageStudioError(
            "无法连接电商策划模型，请检查渠道 Base URL。",
            "IMAGE_ECOM_AI_UPSTREAM_FAILED",
        ) from exc
    except (OSError, http.client.HTTPException) as exc:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            ) from exc
        raise image_studio.ImageStudioError(
            "无法连接电商策划模型，请检查渠道 Base URL。",
            "IMAGE_ECOM_AI_UPSTREAM_FAILED",
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise image_studio.ImageStudioError(
            "策划模型返回了无法解析的响应。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        ) from exc
    except ValueError as exc:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            ) from exc
        raise image_studio.ImageStudioError(
            "策划模型返回了无法解析的响应。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        ) from exc
    finally:
        cancel_done.set()
        if cancel_watcher is not None:
            cancel_watcher.join(timeout=0.5)
    if cancel_check and cancel_check():
        raise image_studio.ImageStudioError(
            "已停止生成。",
            "IMAGE_ECOM_AI_CANCELLED",
        )
    if tools:
        return message
    content = message.get("content") if isinstance(message.get("content"), str) else ""
    if not content:
        raise image_studio.ImageStudioError(
            "策划模型没有返回文本内容。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return content


def _assistant_json_object(
    channel_payload: dict,
    settings: dict,
    messages: list[dict],
    *,
    max_tokens: int = ECOM_AI_DEFAULT_MAX_TOKENS,
    cancel_check: Optional[Callable[[], bool]] = None,
    model_override: Optional[str] = None,
    retry_note: str = "",
) -> dict:
    def request(extra_note: str = "") -> dict:
        request_messages = list(messages)
        if extra_note:
            request_messages.append({"role": "user", "content": extra_note})
        response = _assistant_chat(
            channel_payload,
            settings,
            request_messages,
            max_tokens=max_tokens,
            cancel_check=cancel_check,
            model_override=model_override,
        )
        return _extract_json_object(response)

    try:
        return request()
    except image_studio.ImageStudioError as exc:
        if exc.code != "IMAGE_ECOM_AI_INVALID_RESPONSE":
            raise
        note = retry_note or (
            "上一次输出的 JSON 无法解析。请重新返回完整、严格合法的单个 JSON 对象，"
            "确保所有字符串、数组和对象都正确闭合，不要输出 Markdown 代码围栏、"
            "解释文字、注释或尾随逗号。"
        )
        logger.warning("电商策划模型返回无效 JSON，自动重试一次")
        return request(note)


def _vision_content_urls(images: list[dict]) -> list[str]:
    import base64

    from PIL import Image, ImageOps

    data_urls = []
    for item in images:
        try:
            with Image.open(io.BytesIO(item["bytes"])) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail(
                    (ECOM_AI_IMAGE_MAX_SIDE, ECOM_AI_IMAGE_MAX_SIDE),
                    Image.Resampling.LANCZOS,
                )
                output = io.BytesIO()
                image.save(output, format="JPEG", quality=ECOM_AI_IMAGE_QUALITY, optimize=True)
        except Exception as exc:  # noqa: BLE001 - Pillow exposes multiple decoder exceptions
            raise image_studio.ImageStudioError(
                "参考图无法解析，请更换图片后重试。",
                "IMAGE_ECOM_REFERENCE_INVALID",
            ) from exc
        data_urls.append(
            "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
        )
    return data_urls


def _vision_image_urls(owner_id: int, references: list[str]) -> list[str]:
    selected = list(dict.fromkeys(references))[:ECOM_AI_IMAGE_MAX_COUNT]
    if not selected:
        raise image_studio.ImageStudioError(
            "请先上传至少一张商品参考图。",
            "IMAGE_ECOM_REFERENCE_REQUIRED",
        )
    images = [image_studio._load_image_upload(owner_id, upload_id) for upload_id in selected]
    if sum(len(item["bytes"]) for item in images) > image_studio.IMAGE_REFERENCE_TOTAL_MAX_BYTES:
        raise image_studio.ImageStudioError(
            "用于识别的参考图合计不能超过 40 MB。",
            "IMAGE_ECOM_REFERENCE_TOO_LARGE",
        )
    return _vision_content_urls(images)


def _vision_generated_asset_urls(owner_id: int, asset_ids: list[str]) -> list[str]:
    selected = list(dict.fromkeys(asset_ids))[:2]
    images: list[dict] = []
    for asset_id in selected:
        item = image_studio.get_asset(asset_id, owner_id)
        if not item:
            continue
        content = image_studio.read_asset_bytes(item)
        if len(content) > image_studio.IMAGE_UPLOAD_MAX_BYTES:
            continue
        images.append({
            "bytes": content,
            "mime": item.get("mime") or "image/png",
            "filename": item.get("filename") or f"{asset_id}.png",
        })
    if not images:
        return []
    return _vision_content_urls(images)


def _vision_analyze_chat_inputs(
    owner_id: int,
    references: list[str],
    result_asset_ids: list[str],
    channel_payload: dict,
    settings: dict,
    *,
    progress: Optional[Callable[[str, str, dict], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    usage_sink: Optional[dict] = None,
    capabilities_sink: Optional[dict] = None,
) -> tuple[str, Optional[dict]]:
    started = time.monotonic()
    image_urls: list[str] = []
    reference_count = 0
    result_count = 0
    if references:
        try:
            urls = _vision_image_urls(owner_id, references[:4])
            image_urls.extend(urls)
            reference_count = len(urls)
        except image_studio.ImageStudioError as exc:
            logger.warning("电商对话参考图分析输入跳过：%s", exc.code)
    if result_asset_ids:
        try:
            urls = _vision_generated_asset_urls(owner_id, result_asset_ids)
            image_urls.extend(urls)
            result_count = len(urls)
        except image_studio.ImageStudioError as exc:
            logger.warning("电商对话生成结果分析输入跳过：%s", exc.code)
    if not image_urls:
        return "", None
    if progress:
        progress("tool", "分析参考图", {
            "tool": "vision_analyze",
            "reference_count": reference_count,
            "result_count": result_count,
        })
    prompt = (
        "你是电商视觉分析器。请只根据图片中真实可见的内容，用简体中文输出精炼的视觉简报。"
        "区分商品参考图和最近生成结果，说明商品类型、颜色、材质、轮廓和可见部件，"
        "以及构图、镜头、光线、背景、文字和需要修改的问题。"
        "无法确认的规格、认证、价格或功效直接省略，不要编造，不要输出 Markdown 标题。"
    )
    messages = [
        {"role": "system", "content": "只输出可供视觉策划使用的客观图片观察。"},
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"{prompt}\n"
                        f"输入图片：参考图 {reference_count} 张，最近生成结果 {result_count} 张。"
                    ),
                },
                *[
                    {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
                    for url in image_urls
                ],
            ],
        },
    ]
    model = settings.get("vision_model") or settings.get("analysis_model") or ""
    try:
        analysis = _assistant_chat(
            channel_payload,
            settings,
            messages,
            max_tokens=ECOM_AI_VISION_MAX_TOKENS,
            cancel_check=cancel_check,
            model_override=model,
            usage_sink=usage_sink,
        )
        analysis = _text(analysis, 3000)
        trace = {
            "id": f"vision_{uuid.uuid4().hex[:10]}",
            "name": "vision_analyze",
            "status": "done" if analysis else "error",
            "detail": (
                f"已分析参考图 {reference_count} 张、生成结果 {result_count} 张"
                if analysis else "视觉分析未返回有效内容"
            ),
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }
        if capabilities_sink is not None:
            capabilities_sink["vision"] = bool(analysis)
        return analysis, trace
    except image_studio.ImageStudioError as exc:
        if exc.code == "IMAGE_ECOM_AI_CANCELLED":
            raise
        if capabilities_sink is not None and exc.code == "IMAGE_ECOM_AI_VISION_UNSUPPORTED":
            capabilities_sink["vision"] = False
        logger.warning("电商对话视觉分析失败，继续文字对话：%s", exc.code)
        return "", {
            "id": f"vision_{uuid.uuid4().hex[:10]}",
            "name": "vision_analyze",
            "status": "error",
            "detail": _text(str(exc), 300) or "视觉分析不可用",
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }


def _fake_assistant_result(mode: str, payload: dict, settings: dict) -> dict:
    product_raw = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    product_name = _text(payload.get("product_name") or product_raw.get("name"), 160)
    if mode == "analyze" and not product_name:
        product_name = "参考图商品"
    style = _normalize_style_lock(
        payload.get("style_lock"),
        [color for item in _text_list(product_raw.get("brand_colors"), 8, 16) if (color := _normalize_hex(item))],
    )
    points = _copy_list(product_raw.get("selling_points"), [], "zh")
    product = {
        "name": product_name,
        "description": _text(product_raw.get("description"), 2000),
        "material": _text(product_raw.get("material"), 500),
        "selling_points": points,
        "brand_colors": [color for item in style["palette"] if (color := _normalize_hex(item))],
        "dimensions": _text(product_raw.get("dimensions"), 500),
        "headline": _copy_text(product_raw.get("headline"), "", "zh"),
        "subtitle": _copy_text(product_raw.get("subtitle"), "", "zh"),
        "cta": "",
        "price": _text(product_raw.get("price"), 80),
        "usage_steps": _copy_text(product_raw.get("usage_steps"), "", "zh"),
        "copy_language": "zh",
    }
    driver_info = _resolve_conversion_driver(payload, product)
    if mode == "analyze":
        return {
            "title": _chinese_project_title("", product_name),
            "product": product,
            "style_lock": style,
            "conversion_driver": driver_info["key"],
            "reference_views": [],
            "reference_states": [],
            "reason": "当前为本地模拟策划渠道，未实际识别图片内容；仅保留已填写的资料，请按实物补充卖点与文案。",
        }
    enabled_ids = set(_templates()) - set(settings["disabled_template_ids"])
    packages = _effective_packages(settings)
    package_key = settings["default_package_key"]
    slots = [
        {
            **slot,
            "template_name": SLOT_TEMPLATE_LABELS.get(slot["slot_key"]) or _template(slot["template_id"])["name"],
            "candidate_count": 1,
            "enabled": True,
            "use_reference": bool(payload.get("references")),
        }
        for slot in _package_slots(package_key, enabled_ids, packages)
    ]
    return {
        "package_key": package_key,
        "title": _text(payload.get("title"), 160) or _chinese_project_title("", product_name),
        "product": product,
        "style_lock": style,
        "conversion_driver": driver_info["key"],
        "reference_states": _normalize_reference_states(
            payload.get("reference_states"),
            len(_text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)),
        ),
        "slots": slots,
        "reason": "已按当前默认方案整理主图与详情页结构，可继续增删槽位。",
    }


def _merge_product_input(payload: dict, suggested: object) -> dict:
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    model_product = suggested if isinstance(suggested, dict) else {}
    merged = dict(raw_product)
    for key in (
        "name", "description", "material", "selling_points", "brand_colors",
        "dimensions", "headline", "subtitle", "cta", "price", "usage_steps",
    ):
        if key in model_product and model_product[key] not in (None, "", []):
            merged[key] = model_product[key]
    if payload.get("product_name"):
        merged["name"] = _text(model_product.get("name"), 160) or _text(payload.get("product_name"), 160)
    return merged


def _merge_style_input(payload: dict, suggested: object) -> object:
    base = payload.get("style_lock") if isinstance(payload.get("style_lock"), dict) else {}
    model_style = suggested if isinstance(suggested, dict) else {}
    return {**base, **{
        key: value
        for key, value in model_style.items()
        if value not in (None, "", [])
    }}


def _normalize_assistant_plan(
    payload: dict,
    raw: dict,
    settings: dict,
    enabled_template_ids: set[str],
) -> dict:
    raw_product_payload = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    platform = _text(payload.get("platform"), 40) or "通用电商"
    platform_rule = _platform_profile(settings, platform)
    copy_language = _resolve_copy_language(
        payload.get("copy_language") or raw_product_payload.get("copy_language"),
        platform,
    )
    text_render_mode = _text(
        payload.get("text_render_mode") or raw_product_payload.get("text_render_mode"),
        16,
    ) or "ai"
    if text_render_mode not in TEXT_RENDER_MODES:
        text_render_mode = "ai"
    reference_count = len(list(dict.fromkeys(
        _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    )))
    reference_states = _normalize_reference_states(
        raw.get("reference_states") or payload.get("reference_states"),
        reference_count,
    )
    existing_slots = {
        _text(item.get("slot_key"), 80): item
        for item in (payload.get("slots") if isinstance(payload.get("slots"), list) else [])
        if isinstance(item, dict)
    }
    packages = _effective_packages(settings)
    available_package_slots: dict[str, list[dict]] = {}
    for key, package in packages.items():
        if key == "custom":
            continue
        slots = _package_slots(key, enabled_template_ids, packages)
        if slots:
            available_package_slots[key] = slots
    package_key = _text(raw.get("package_key"), 64)
    if package_key not in available_package_slots:
        package_key = settings["default_package_key"]
    if package_key not in available_package_slots:
        package_key = next(iter(available_package_slots), "")
    if not package_key:
        raise image_studio.ImageStudioError(
            "当前没有可用的电商套图方案。",
            "IMAGE_ECOM_PACKAGE_EMPTY",
        )
    base_slots = {slot["slot_key"]: dict(slot) for slot in available_package_slots[package_key]}
    raw_slots = raw.get("slots") if isinstance(raw.get("slots"), list) else []
    selected_slots: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_slots):
        if not isinstance(item, dict):
            continue
        if len(selected_slots) >= image_studio.IMAGE_ECOM_SLOT_MAX:
            continue
        raw_slot_key = _text(item.get("slot_key"), 80)
        base = base_slots.get(raw_slot_key, {})
        existing = existing_slots.get(raw_slot_key, {})
        requested_template_id = (
            _text(item.get("template_id"), 80)
            or _text(existing.get("template_id"), 80)
            or _text(base.get("template_id"), 80)
        )
        raw_structure_spec = item.get("structure_spec")
        if not isinstance(raw_structure_spec, dict) and isinstance(existing.get("structure_spec"), dict):
            raw_structure_spec = existing.get("structure_spec")
        if (
            not requested_template_id
            and _structure_spec_has_content(raw_structure_spec)
        ):
            requested_template_id = DYNAMIC_TEMPLATE_ID
        template_basis = _normalize_template_basis(
            item.get("template_basis")
            or existing.get("template_basis")
            or (
                [requested_template_id]
                if requested_template_id in enabled_template_ids
                else []
            ),
            enabled_template_ids,
            fallback=requested_template_id if requested_template_id in enabled_template_ids else "",
        )
        template = _resolve_template_with_structure(
            requested_template_id,
            raw_structure_spec,
            template_basis,
            enabled_template_ids,
        )
        if template is None and requested_template_id not in enabled_template_ids:
            fallback_template_id = _text(base.get("template_id"), 80)
            if fallback_template_id in enabled_template_ids:
                requested_template_id = fallback_template_id
                template_basis = [fallback_template_id]
                template = _template(fallback_template_id)
        if template is None:
            continue
        requested_template_id = template["id"]
        normalized_structure = (
            deepcopy(template.get("_structure_spec"))
            if isinstance(template.get("_structure_spec"), dict)
            else {}
        )
        section = _text(item.get("section"), 24)
        if section not in {"hero", "detail", "marketing"}:
            section = _text(base.get("section"), 24)
        if section not in {"hero", "detail", "marketing"}:
            section = template["groups"][0] if template.get("groups") else "hero"
        slot_key = raw_slot_key if re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,79}", raw_slot_key or "") else (
            f"{section}-plan-{index + 1}"
        )
        while slot_key in seen:
            slot_key = f"{slot_key[:70]}-{len(seen) + 1}"
        raw_size = _text(item.get("size"), 32)
        if not raw_size and template["id"] == _text(base.get("template_id"), 80):
            raw_size = _text(base.get("size"), 32)
        if not raw_size:
            raw_size = platform_rule["detail_size"] if section == "detail" else platform_rule["hero_size"]
        try:
            size = image_studio._normalize_size(raw_size)
        except image_studio.ImageStudioError:
            size = platform_rule["detail_size"] if section == "detail" else platform_rule["hero_size"]
        variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
        variant = _text(item.get("variant"), 80)
        if variant not in variants:
            variant = ""
        if requested_template_id == DYNAMIC_TEMPLATE_ID:
            variant = ""
        try:
            candidate_count = int(item.get("candidate_count", settings["default_candidate_count"]))
        except (TypeError, ValueError):
            candidate_count = settings["default_candidate_count"]
        slot_copy = _localize_slot_copy(_raw_assistant_slot_copy(item), copy_language)
        use_reference = bool(item.get("use_reference", bool(payload.get("references"))))
        raw_plan = item.get("visual_plan")
        if not isinstance(raw_plan, dict) or not raw_plan:
            raw_plan = existing.get("visual_plan") if isinstance(existing.get("visual_plan"), dict) else {}
        visual_plan = (
            _normalize_visual_plan(
                raw_plan,
                {},
                reference_states,
                reference_count,
                use_reference,
                set(_slot_allowed_categories({
                    "slot_key": slot_key,
                    "template_id": requested_template_id,
                    "structure_spec": normalized_structure,
                })),
            )
            if raw_plan else {}
        )
        profile = _active_slot_profile(slot_key, template["id"])
        title = _text(item.get("title"), 160)
        if not title:
            title = _text(base.get("title"), 160) if template["id"] == _text(base.get("template_id"), 80) else ""
        slot_payload = {
            **base,
            "slot_key": slot_key,
            "section": section,
            "title": title or template["name"],
            "template_id": template["id"],
            "template_name": (
                SLOT_TEMPLATE_LABELS.get(slot_key)
                if profile else None
            ) or template["name"],
            "template_basis": template_basis,
            "structure_spec": normalized_structure,
            "variant": variant,
            "size": size,
            "candidate_count": max(1, min(image_studio.IMAGE_COUNT_MAX, candidate_count)),
            "enabled": bool(item.get("enabled", True)),
            "use_reference": use_reference,
            "purpose": _text(item.get("purpose"), 240),
        }
        if slot_copy:
            slot_payload["copy"] = slot_copy
        if visual_plan:
            slot_payload["visual_plan"] = visual_plan
        selected_slots.append(slot_payload)
        seen.add(slot_key)
    if not selected_slots:
        selected_slots = [
            {
                **slot,
                "template_name": SLOT_TEMPLATE_LABELS.get(slot["slot_key"]) or _template(slot["template_id"])["name"],
                "candidate_count": settings["default_candidate_count"],
                "enabled": True,
                "use_reference": bool(payload.get("references")),
            }
            for slot in available_package_slots[package_key]
        ]
    if not any(slot["enabled"] for slot in selected_slots):
        selected_slots[0]["enabled"] = True
    requested_driver = _normalize_conversion_driver(
        payload.get("conversion_driver")
        or raw_product_payload.get("conversion_driver")
        or "auto"
    )
    suggested_driver = _normalize_conversion_driver(raw.get("conversion_driver"))
    style_lock = _normalize_style_lock(
        _merge_style_input(payload, raw.get("style_lock")),
        [
            color
            for item in _text_list(
                (_merge_product_input(payload, raw.get("product")) or {}).get("brand_colors"),
                8,
                16,
            )
            if (color := _normalize_hex(item))
        ],
    )
    product_input = {
        **payload,
        "product_name": (
            _text((raw.get("product") if isinstance(raw.get("product"), dict) else {}).get("name"), 160)
            or _text(payload.get("product_name"), 160)
        ),
        "product": _merge_product_input(payload, raw.get("product")),
    }
    product = _normalize_product(product_input, style_lock, "zh", text_render_mode)
    raw_title = _text(raw.get("title"), 160)
    title = (
        raw_title
        if _text(payload.get("mode"), 24) == "chat" and raw_title
        else (
            _text(payload.get("title"), 160)
            or _chinese_project_title(raw_title, product["name"])
        )
    )
    reason = _text(raw.get("reason"), 500) or "已按商品特点推荐套图结构与统一视觉风格。"
    if requested_driver != "auto":
        driver = requested_driver
    elif suggested_driver != "auto":
        driver = suggested_driver
    else:
        driver = _resolve_conversion_driver(payload, product)["key"]
    selected_slots = _supplement_required_shot_slots(
        selected_slots,
        platform_rule=platform_rule,
        settings=settings,
        reference_count=reference_count,
        reference_views=_normalize_reference_views(payload.get("reference_views")),
    )
    return {
        "package_key": package_key,
        "title": title,
        "product": product,
        "style_lock": style_lock,
        "conversion_driver": driver,
        "reference_states": reference_states,
        "slots": selected_slots,
        "reason": reason,
    }


def _planning_template_bundle(slot_blueprints: list[dict], category: str) -> list[dict]:
    """只加载模型已经选中的模板，模拟参考项目 get_template 后再写 Prompt。"""
    templates = _templates()
    result = []
    seen_template_ids: set[str] = set()
    selected_variants: dict[str, set[str]] = {}
    for slot in slot_blueprints:
        template_id = _text(slot.get("template_id"), 80)
        variant = _text(slot.get("variant"), 80)
        if template_id and variant:
            selected_variants.setdefault(template_id, set()).add(variant)
    for slot in slot_blueprints:
        template_id = _text(slot.get("template_id"), 80)
        structure_spec = (
            slot.get("structure_spec")
            if isinstance(slot.get("structure_spec"), dict)
            else {}
        )
        if template_id == DYNAMIC_TEMPLATE_ID or _structure_spec_has_content(structure_spec):
            basis_ids = _text_list(slot.get("template_basis"), 6, 80)
            basis_templates = [
                templates[item]
                for item in basis_ids
                if item in templates and item != DYNAMIC_TEMPLATE_ID
            ]
            base = templates.get(template_id) if template_id != DYNAMIC_TEMPLATE_ID else None
            template = _dynamic_template_from_structure(
                structure_spec,
                basis_templates or ([base] if base else []),
                template_id=template_id,
                name=_text(slot.get("template_name"), 160) or _text(structure_spec.get("name"), 160),
                groups=list((base or {}).get("groups") or []),
                variants=(base or {}).get("variants") or {},
                category_tips=(base or {}).get("category_tips") or {},
            )
            unique_key = f"{template_id}:{_text(slot.get('slot_key'), 80)}"
        else:
            if template_id in seen_template_ids:
                continue
            seen_template_ids.add(template_id)
            template = templates.get(template_id)
            unique_key = template_id
        if not template:
            continue
        variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
        requested_variant = _text(slot.get("variant"), 80)
        used_variants = (
            {requested_variant}
            if template_id == DYNAMIC_TEMPLATE_ID or _structure_spec_has_content(structure_spec)
            else selected_variants.get(template_id, set())
        )
        selected = {
            key: deepcopy(value)
            for key, value in variants.items()
            if key in used_variants
        }
        examples = template.get("examples") if isinstance(template.get("examples"), list) else []
        result.append({
            "bundle_key": unique_key,
            "id": template["id"],
            "name": template["name"],
            "groups": template.get("groups") or [],
            "prompt_template": deepcopy(template.get("prompt_template") or {}),
            "structure_spec": deepcopy(template.get("_structure_spec") or {}),
            "defaults": deepcopy(template.get("defaults") or {}),
            "variants": selected,
            "category_tip": _matched_category_tip(template, category),
            "anti_ai_tips": _text(template.get("anti_ai_tips"), 1200),
            "example": _text(examples[0], 500) if examples else "",
        })
    return result


def _merge_planning_stages(
    blueprint_raw: dict,
    detail_raw: dict,
    blueprint_slots: list[dict],
) -> dict:
    detail_slots = {
        _text(item.get("slot_key"), 80): item
        for item in (detail_raw.get("slots") if isinstance(detail_raw.get("slots"), list) else [])
        if isinstance(item, dict) and item.get("slot_key")
    }
    merged_slots = []
    for base in blueprint_slots:
        key = _text(base.get("slot_key"), 80)
        detail = detail_slots.get(key, {})
        slot = {
            **base,
            "template_id": base.get("template_id"),
            "title": base.get("title"),
            "section": base.get("section"),
            "size": base.get("size"),
            "variant": base.get("variant"),
            "candidate_count": base.get("candidate_count"),
            "enabled": base.get("enabled", True),
            "use_reference": base.get("use_reference", False),
        }
        if isinstance(detail.get("copy"), dict) and detail["copy"]:
            slot["copy"] = detail["copy"]
        elif isinstance(base.get("copy"), dict) and base["copy"]:
            slot["copy"] = base["copy"]
        base_plan = base.get("visual_plan") if isinstance(base.get("visual_plan"), dict) else {}
        detail_plan = detail.get("visual_plan") if isinstance(detail.get("visual_plan"), dict) else {}
        if base_plan or detail_plan:
            slot["visual_plan"] = {**base_plan, **detail_plan}
        merged_slots.append(slot)
    merged = dict(blueprint_raw)
    merged["slots"] = merged_slots
    for key in ("package_key", "title", "product", "style_lock", "conversion_driver", "reference_states", "reason"):
        value = detail_raw.get(key)
        if value not in (None, "", [], {}):
            merged[key] = value
    if not merged.get("package_key") and detail_raw.get("package_key"):
        merged["package_key"] = detail_raw["package_key"]
    return merged


def _missing_information(
    product: dict,
    category: str,
    slots: Optional[list[dict]] = None,
) -> list[dict]:
    gaps: list[dict] = []

    def add(field: str, label: str) -> None:
        gaps.append({"field": field, "label": label})

    if not _text(category, 80):
        add("category", "商品类目")
    if not _text(product.get("material"), 500):
        add("material", "材质与表面")
    if not product.get("selling_points"):
        add("selling_points", "核心卖点")
    if slots is not None:
        description_label = ""
        needs_dimensions = False
        needs_usage_steps = False
        needs_audience = False
        needs_scenario = False
        needs_brand_restrictions = False
        needs_before_state = False
        needs_after_state = False
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            template_id = _text(slot.get("template_id"), 80)
            slot_key = _text(slot.get("slot_key"), 80)
            if template_id == "size-spec":
                if slot_key == "detail-05":
                    needs_usage_steps = True
                elif slot_key:
                    needs_dimensions = True
                else:
                    needs_dimensions = True
                    needs_usage_steps = True
            if template_id == "packaging":
                description_label = description_label or "包装内容与商品说明"
            elif template_id == "before-after":
                description_label = description_label or "商品与对比说明"
                needs_before_state = True
                needs_after_state = True
            elif template_id in {
                "lifestyle-scene",
                "social-media",
                "ugc-style",
                "model-showcase",
                "livestream",
                "try-on-virtual",
                "storefront",
                "seasonal-campaign",
                "sports-campaign",
            }:
                description_label = description_label or "使用场景与目标用户"
                needs_scenario = True
                needs_audience = True
            if template_id in {
                "poster-banner",
                "magazine-editorial",
                "seasonal-campaign",
                "luxury-atmospherics",
                "sports-campaign",
            }:
                needs_brand_restrictions = True
        if description_label and not _text(product.get("description"), 2000):
            add("description", description_label)
        if needs_dimensions and not _text(product.get("dimensions"), 500):
            add("dimensions", "尺寸规格")
        if needs_usage_steps and not _text(product.get("usage_steps"), 800):
            add("usage_steps", "使用步骤")
        if needs_audience and not _text(product.get("target_audience"), 500):
            add("target_audience", "目标受众")
        if needs_scenario and not _text(product.get("usage_scenario"), 1000):
            add("usage_scenario", "使用场景")
        if needs_brand_restrictions and not _text(product.get("brand_restrictions"), 1000):
            add("brand_restrictions", "品牌限制")
        if needs_before_state and not _text(product.get("before_state"), 300):
            add("before_state", "使用前状态")
        if needs_after_state and not _text(product.get("after_state"), 300):
            add("after_state", "使用后状态")
    return gaps


def _fake_assistant_chat_result(payload: dict) -> dict:
    return {
        "reply": "当前为本地模拟策划渠道，已保留现有套图方案。",
        "title": _text(payload.get("title"), 160),
        "package_key": _text(payload.get("package_key"), 64),
        "product": payload.get("product") if isinstance(payload.get("product"), dict) else {},
        "style_lock": payload.get("style_lock") if isinstance(payload.get("style_lock"), dict) else {},
        "conversion_driver": _normalize_conversion_driver(payload.get("conversion_driver")),
        "reference_states": payload.get("reference_states") if isinstance(payload.get("reference_states"), list) else [],
        "slots": payload.get("slots") if isinstance(payload.get("slots"), list) else [],
        "generate_slot_key": "",
        "reason": "本地模拟对话调整",
    }


def _assistant_slot_plan_item(slot: dict, status: str = "") -> dict:
    visual_plan = slot.get("visual_plan") if isinstance(slot.get("visual_plan"), dict) else {}
    template_id = _text(slot.get("template_id"), 80)
    template_name = _text(slot.get("template_name"), 160) or (
        _template(template_id)["name"] if template_id in _templates() else template_id
    )
    prompt = _text(
        slot.get("compiled_prompt")
        or visual_plan.get("final_prompt")
        or visual_plan.get("creative_prompt"),
        6000,
    )
    return {
        "slot_key": _text(slot.get("slot_key"), 120),
        "title": _text(slot.get("title"), 160),
        "section": _text(slot.get("section"), 32),
        "template_id": template_id,
        "template_name": template_name,
        "variant": _text(slot.get("variant"), 80),
        "size": _text(slot.get("size"), 24),
        "purpose": _text(slot.get("purpose"), 400),
        "status": _text(status or slot.get("status"), 40),
        "prompt_ready": bool(prompt),
        "prompt": prompt,
        "negative_prompt": _text(slot.get("negative_prompt"), 2000),
    }


def _assistant_presentation(
    payload: dict,
    plan: dict,
    artifacts: list[dict],
) -> dict:
    product = plan.get("product") if isinstance(plan.get("product"), dict) else {}
    style_lock = plan.get("style_lock") if isinstance(plan.get("style_lock"), dict) else {}
    available_slots = {
        _text(slot.get("slot_key"), 120): slot
        for slot in (payload.get("active_project") or {}).get("slots", [])
        if isinstance(slot, dict) and _text(slot.get("slot_key"), 120)
    } if isinstance(payload.get("active_project"), dict) else {}
    artifact_by_slot = {
        _text(item.get("slot_key"), 120): item
        for item in artifacts
        if isinstance(item, dict) and item.get("kind") == "slot" and _text(item.get("slot_key"), 120)
    }
    plan_items = []
    for slot in plan.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        slot_key = _text(slot.get("slot_key"), 120)
        status = _text((available_slots.get(slot_key) or {}).get("status"), 40)
        item = _assistant_slot_plan_item(slot, status=status)
        artifact = artifact_by_slot.get(slot_key)
        if artifact:
            item.update({
                "status": _text(artifact.get("status"), 40) or item["status"],
                "prompt": _text(artifact.get("prompt"), 6000),
                "negative_prompt": _text(artifact.get("negative_prompt"), 2000),
                "prompt_ready": bool(_text(artifact.get("prompt"), 6000)),
                "assets": artifact.get("assets") if isinstance(artifact.get("assets"), list) else [],
            })
        plan_items.append(item)
    results = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        slot_key = _text(artifact.get("slot_key"), 120)
        slot_item = next(
            (item for item in plan_items if item["slot_key"] == slot_key),
            None,
        ) if slot_key else None
        prompt = _text(artifact.get("prompt"), 6000) or (slot_item or {}).get("prompt", "")
        if not prompt and artifact.get("kind") == "standalone":
            prompt = _text(plan.get("standalone", {}).get("prompt"), 6000) if isinstance(plan.get("standalone"), dict) else ""
        results.append({
            "kind": _text(artifact.get("kind"), 24) or "standalone",
            "slot_key": slot_key,
            "title": _text(artifact.get("title"), 160) or (slot_item or {}).get("title", ""),
            "template_id": _text(artifact.get("template_id"), 80) or (slot_item or {}).get("template_id", ""),
            "template_name": _text(artifact.get("template_name"), 160) or (slot_item or {}).get("template_name", ""),
            "variant": _text(artifact.get("variant"), 80) or (slot_item or {}).get("variant", ""),
            "size": _text(artifact.get("size"), 24) or (slot_item or {}).get("size", ""),
            "quality": _text(artifact.get("quality"), 24),
            "output_format": _text(artifact.get("output_format"), 24),
            "model": _text(artifact.get("model"), 200),
            "status": _text(artifact.get("status"), 40),
            "prompt": prompt,
            "negative_prompt": _text(artifact.get("negative_prompt"), 2000),
            "assets": artifact.get("assets") if isinstance(artifact.get("assets"), list) else [],
        })
    driver_key = _normalize_conversion_driver(plan.get("conversion_driver"))
    driver_info = _resolve_conversion_driver({"conversion_driver": driver_key}, product)
    assumptions = []
    platform = _text(payload.get("platform"), 40) or "通用电商"
    assumptions.append(f"目标平台：{platform}")
    copy_language = _text(product.get("copy_language"), 16)
    if copy_language:
        assumptions.append({
            "en": "图片文案使用英文",
            "zh": "图片文案使用简体中文",
            "none": "图片不显示文字",
        }.get(copy_language, f"图片文案语言：{copy_language}"))
    if not payload.get("references"):
        assumptions.append("未提供商品参考图，商品身份依据当前商品资料")
    return {
        "visual_brief": {
            "product_name": _text(product.get("name"), 160),
            "description": _text(product.get("description"), 1000),
            "visual_direction": _text(style_lock.get("visual_direction"), 500),
            "palette": list(style_lock.get("palette") or [])[:8],
            "color_temperature": _text(style_lock.get("color_temperature"), 500),
            "lighting": _text(style_lock.get("lighting"), 500),
            "background": _text(style_lock.get("background"), 500),
            "camera": _text(style_lock.get("camera"), 500),
        },
        "conversion_driver": driver_key if driver_key != "auto" else "",
        "conversion_driver_reason": driver_info.get("reason") or "",
        "assumptions": assumptions,
        "plan": plan_items,
        "results": results,
    }


def _normalize_agent_presentation(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    brief = value.get("visual_brief") if isinstance(value.get("visual_brief"), dict) else {}
    palette = value.get("palette")
    normalized_brief = {
        "product_name": _text(brief.get("product_name"), 160),
        "description": _text(brief.get("description"), 1000),
        "visual_direction": _text(brief.get("visual_direction"), 500),
        "palette": [
            color
            for item in (palette if isinstance(palette, list) else [])[:8]
            if (color := _normalize_hex(str(item)))
        ],
        "color_temperature": _text(brief.get("color_temperature"), 500),
        "lighting": _text(brief.get("lighting"), 500),
        "background": _text(brief.get("background"), 500),
        "camera": _text(brief.get("camera"), 500),
    }

    def assets(value_items: object) -> list[dict]:
        result = []
        for item in (value_items if isinstance(value_items, list) else [])[:8]:
            if not isinstance(item, dict) or not _text(item.get("url"), 500):
                continue
            result.append({
                "id": _text(item.get("id"), 80),
                "url": _text(item.get("url"), 500),
                "thumbnail_url": _text(item.get("thumbnail_url"), 500),
                "mime": _text(item.get("mime"), 80),
                "filename": _text(item.get("filename"), 200),
                "width": item.get("width") if isinstance(item.get("width"), (int, float)) else None,
                "height": item.get("height") if isinstance(item.get("height"), (int, float)) else None,
            })
        return result

    plan_items = []
    for item in (value.get("plan") if isinstance(value.get("plan"), list) else [])[:40]:
        if not isinstance(item, dict):
            continue
        slot_key = _text(item.get("slot_key"), 120)
        if not slot_key:
            continue
        plan_items.append({
            "slot_key": slot_key,
            "title": _text(item.get("title"), 160),
            "section": _text(item.get("section"), 32),
            "template_id": _text(item.get("template_id"), 80),
            "template_name": _text(item.get("template_name"), 160),
            "variant": _text(item.get("variant"), 80),
            "size": _text(item.get("size"), 24),
            "purpose": _text(item.get("purpose"), 400),
            "status": _text(item.get("status"), 40),
            "prompt_ready": bool(item.get("prompt_ready")),
            "prompt": _text(item.get("prompt"), 6000),
            "negative_prompt": _text(item.get("negative_prompt"), 2000),
            "assets": assets(item.get("assets")),
        })

    results = []
    for item in (value.get("results") if isinstance(value.get("results"), list) else [])[:40]:
        if not isinstance(item, dict):
            continue
        results.append({
            "kind": "slot" if item.get("kind") == "slot" else "standalone",
            "slot_key": _text(item.get("slot_key"), 120),
            "title": _text(item.get("title"), 160),
            "template_id": _text(item.get("template_id"), 80),
            "template_name": _text(item.get("template_name"), 160),
            "variant": _text(item.get("variant"), 80),
            "size": _text(item.get("size"), 24),
            "quality": _text(item.get("quality"), 24),
            "output_format": _text(item.get("output_format"), 24),
            "model": _text(item.get("model"), 200),
            "status": _text(item.get("status"), 40),
            "prompt": _text(item.get("prompt"), 6000),
            "negative_prompt": _text(item.get("negative_prompt"), 2000),
            "assets": assets(item.get("assets")),
        })

    return {
        "visual_brief": normalized_brief,
        "conversion_driver": _normalize_conversion_driver(value.get("conversion_driver")),
        "conversion_driver_reason": _text(value.get("conversion_driver_reason"), 500),
        "assumptions": _text_list(value.get("assumptions"), 12, 300),
        "plan": plan_items,
        "results": results,
    }


def _normalize_product_context_id(value: object) -> str:
    context_id = _text(value, 180)
    if not context_id or not re.fullmatch(r"[A-Za-z0-9._:-]{1,180}", context_id):
        return ""
    return context_id


def _normalize_chat_history(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    result: list[dict] = []
    for item in value[-ECOM_CHAT_HISTORY_STORAGE_LIMIT:]:
        if not isinstance(item, dict):
            continue
        role = _text(item.get("role"), 16)
        content = _text(item.get("content"), 2000)
        tool_name = _text(item.get("toolName") or item.get("tool_name"), 80)
        tool_detail = _text(item.get("toolDetail") or item.get("tool_detail"), 2000)
        presentation = (
            _normalize_agent_presentation(item.get("presentation"))
            if role == "assistant"
            else None
        )
        if role not in {"user", "assistant", "tool", "system"}:
            continue
        if role == "user" and not content:
            continue
        if role == "assistant" and not content and not presentation:
            continue
        if role in {"tool", "system"} and not content and not tool_name and not tool_detail:
            continue
        message: dict = {"role": role, "content": content}
        try:
            created_at = int(item.get("createdAt") or item.get("created_at") or 0)
        except (TypeError, ValueError):
            created_at = 0
        if created_at > 0:
            message["createdAt"] = created_at
        product_context_id = _normalize_product_context_id(
            item.get("productContextId") or item.get("product_context_id")
        )
        if product_context_id:
            message["productContextId"] = product_context_id
        if role == "system" and bool(item.get("contextBreak") or item.get("context_break")):
            message["contextBreak"] = True
        if role == "user":
            explicit_attachments = isinstance(item.get("attachments"), list)
            raw_attachments = (
                item.get("attachments")
                if explicit_attachments
                else [item.get("attachment")] if isinstance(item.get("attachment"), dict) else []
            )
            attachments = []
            for attachment in raw_attachments[:image_studio.IMAGE_REFERENCE_MAX]:
                if not isinstance(attachment, dict):
                    continue
                attachment_id = _text(attachment.get("id"), 120)
                attachment_url = _text(attachment.get("url"), 500)
                if attachment_id and attachment_url:
                    attachments.append({
                        "id": attachment_id,
                        "url": attachment_url,
                        "filename": _text(attachment.get("filename"), 200) or attachment_id,
                    })
            if attachments:
                message["attachment"] = attachments[0]
                if explicit_attachments or len(attachments) > 1:
                    message["attachments"] = attachments
        if role == "assistant":
            if presentation:
                encoded_presentation = json.dumps(presentation, ensure_ascii=False).encode("utf-8")
                if len(encoded_presentation) <= ECOM_CHAT_PRESENTATION_MAX_BYTES:
                    message["presentation"] = presentation
            try:
                duration_ms = max(0, int(item.get("durationMs") or item.get("duration_ms") or 0))
            except (TypeError, ValueError):
                duration_ms = 0
            if duration_ms:
                message["durationMs"] = duration_ms
            raw_usage = item.get("usage") if isinstance(item.get("usage"), dict) else None
            if raw_usage:
                usage: dict = {}
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    try:
                        value = int(raw_usage.get(key) or 0)
                    except (TypeError, ValueError):
                        value = 0
                    if value > 0:
                        usage[key] = value
                for key in ("cost", "cost_usd"):
                    try:
                        value = float(raw_usage.get(key) or 0)
                    except (TypeError, ValueError):
                        value = 0
                    if value > 0:
                        usage[key] = round(value, 8)
                if usage:
                    message["usage"] = usage
        if role in {"tool", "system"}:
            tool_status = _text(item.get("toolStatus") or item.get("tool_status"), 24)
            tool_call_id = _text(item.get("toolCallId") or item.get("tool_call_id"), 120)
            if tool_name:
                message["toolName"] = tool_name
            if tool_status in {"running", "done", "error"}:
                message["toolStatus"] = tool_status
            if tool_detail:
                message["toolDetail"] = tool_detail
            if tool_call_id:
                message["toolCallId"] = tool_call_id
            try:
                duration_ms = max(0, int(item.get("durationMs") or item.get("duration_ms") or 0))
            except (TypeError, ValueError):
                duration_ms = 0
            if duration_ms:
                message["durationMs"] = duration_ms
        if role == "system":
            retry_task_id = _text(
                item.get("retryTaskId") or item.get("retry_task_id"),
                80,
            )
            if retry_task_id:
                message["retryTaskId"] = retry_task_id
        project_id = _text(item.get("projectId") or item.get("project_id"), 80)
        slot_key = _text(item.get("slotKey") or item.get("slot_key"), 120)
        review_key = _text(item.get("reviewKey") or item.get("review_key"), 200)
        standalone_job_id = _text(item.get("standaloneJobId") or item.get("standalone_job_id"), 80)
        if project_id:
            message["projectId"] = project_id
        if slot_key:
            message["slotKey"] = slot_key
        if review_key:
            message["reviewKey"] = review_key
        if standalone_job_id:
            message["standaloneJobId"] = standalone_job_id
        result.append(message)
    return result


def _normalize_chat_summary_state(value: object) -> dict:
    raw = value if isinstance(value, dict) else {}
    try:
        count = max(0, int(raw.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    return {
        "summary": _text(raw.get("summary"), ECOM_CHAT_SUMMARY_MAX),
        "count": count,
        "anchor": _text(raw.get("anchor"), ECOM_CHAT_HISTORY_ITEM_MAX),
        "product_context_id": _normalize_product_context_id(
            raw.get("product_context_id") or raw.get("productContextId")
        ),
    }


def _chat_history_anchor(item: dict) -> str:
    content = item.get("content") or item.get("toolDetail") or item.get("toolName") or ""
    return _text(f"{item.get('role') or ''}|{content}", ECOM_CHAT_HISTORY_ITEM_MAX)


def _chat_summary_matches_context(state: dict, context_id: str) -> bool:
    if not context_id:
        return True
    state_context_id = _normalize_product_context_id(state.get("product_context_id"))
    if state_context_id == context_id:
        return True
    return context_id == "legacy" and not state_context_id


def _chat_summary_setting_key(owner_id: int, context_id: str) -> str:
    if not context_id or context_id == "legacy":
        return f"{ECOM_CHAT_SUMMARY_KEY}:{int(owner_id)}"
    digest = hashlib.sha256(context_id.encode("utf-8")).hexdigest()[:24]
    return f"{ECOM_CHAT_SUMMARY_KEY}:{int(owner_id)}:{digest}"


def _load_chat_summary_state(
    owner_id: int,
    project_id: str = "",
    product_context_id: str = "",
) -> dict:
    context_id = _normalize_product_context_id(product_context_id)
    if project_id:
        with SessionLocal() as session:
            project = session.scalar(select(ImageEcomProject).where(
                ImageEcomProject.id == project_id,
                ImageEcomProject.owner_id == int(owner_id),
                ImageEcomProject.deleted_at.is_(None),
            ))
            if project is not None:
                params = _json(project.params_json, {})
                if isinstance(params, dict):
                    summaries = params.get("chat_summaries")
                    if context_id and isinstance(summaries, dict):
                        scoped = _normalize_chat_summary_state(summaries.get(context_id))
                        if scoped["summary"] and _chat_summary_matches_context(scoped, context_id):
                            return scoped
                    state = _normalize_chat_summary_state(params.get("chat_summary"))
                    if state["summary"] and _chat_summary_matches_context(state, context_id):
                        return state
    key = _chat_summary_setting_key(int(owner_id), context_id)
    with SessionLocal() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        state = _normalize_chat_summary_state(_json(row.value, {}) if row else {})
        if state["summary"] and _chat_summary_matches_context(state, context_id):
            return state
    state = _normalize_chat_summary_state({})
    state["product_context_id"] = context_id
    return state


def _save_chat_summary_state(
    owner_id: int,
    project_id: str,
    summary: str,
    count: int,
    anchor: str = "",
    product_context_id: str = "",
) -> None:
    context_id = _normalize_product_context_id(product_context_id)
    state = {
        "summary": _text(summary, ECOM_CHAT_SUMMARY_MAX),
        "count": max(0, int(count)),
        "anchor": _text(anchor, ECOM_CHAT_HISTORY_ITEM_MAX),
        "product_context_id": context_id,
    }
    if project_id:
        with SessionLocal.begin() as session:
            project = session.scalar(select(ImageEcomProject).where(
                ImageEcomProject.id == project_id,
                ImageEcomProject.owner_id == int(owner_id),
                ImageEcomProject.deleted_at.is_(None),
            ).with_for_update())
            if project is not None:
                params = _json(project.params_json, {})
                params = dict(params) if isinstance(params, dict) else {}
                if context_id:
                    summaries = params.get("chat_summaries")
                    summaries = dict(summaries) if isinstance(summaries, dict) else {}
                    summaries[context_id] = state
                    params["chat_summaries"] = summaries
                params["chat_summary"] = state
                project.params_json = json.dumps(params, ensure_ascii=False)
                project.updated_at = image_studio.now()
    key = _chat_summary_setting_key(int(owner_id), context_id)
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        value = json.dumps(state, ensure_ascii=False)
        if row is None:
            session.add(AppSetting(
                company_id=SYSTEM_COMPANY_ID,
                key=key,
                value=value,
                updated_at=image_studio.now(),
            ))
        else:
            row.value = value
            row.updated_at = image_studio.now()


def _fallback_chat_summary(previous: str, messages: list[dict]) -> str:
    lines = [previous] if previous else []
    for item in messages[-12:]:
        content = _text(item.get("content"), 300)
        if content:
            lines.append(f"{'用户' if item.get('role') == 'user' else '助手'}：{content}")
    return _text("\n".join(lines), ECOM_CHAT_SUMMARY_MAX)


def _summarize_chat_messages(
    channel_payload: dict,
    settings: dict,
    messages: list[dict],
    previous_summary: str,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> str:
    transcript = "\n".join(
        f"{'用户' if item.get('role') == 'user' else '助手'}：{_text(item.get('content'), 1200)}"
        for item in messages
        if item.get("role") in {"user", "assistant"} and _text(item.get("content"), 1200)
    )[-18000:]
    if not transcript:
        return previous_summary
    try:
        raw = _assistant_chat(
            channel_payload,
            settings,
            [
                {
                    "role": "system",
                    "content": (
                        "你负责压缩电商生图对话历史。保留用户明确提出的产品事实、品牌限制、"
                        "视觉偏好、修改意见、已确认方案、失败原因和待办，删除寒暄与重复内容。"
                        "只输出简体中文摘要，不输出 Markdown 标题，不超过 1200 字。"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"已有摘要：\n{previous_summary or '无'}\n\n"
                        f"新增历史：\n{transcript}"
                    ),
                },
            ],
            max_tokens=900,
            cancel_check=cancel_check,
        )
    except image_studio.ImageStudioError as exc:
        if exc.code == "IMAGE_ECOM_AI_CANCELLED":
            raise
        logger.warning("电商对话历史摘要失败，使用本地压缩：%s", exc.code)
        return _fallback_chat_summary(previous_summary, messages)
    summary = raw if isinstance(raw, str) else ""
    return _text(summary, ECOM_CHAT_SUMMARY_MAX) or _fallback_chat_summary(previous_summary, messages)


def _compile_agent_standalone_generation(
    plan: dict,
    args: dict,
    context: dict,
) -> tuple[dict, dict]:
    """为 Agent 独立生图补齐与套图一致的结构、身份和平台护栏。"""
    payload = context.get("payload") if isinstance(context.get("payload"), dict) else {}
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    raw_style_lock = payload.get("style_lock") if isinstance(payload.get("style_lock"), dict) else {}
    brand_colors = [
        color
        for item in _text_list(
            raw_product.get("brand_colors") or raw_style_lock.get("palette"),
            8,
            16,
        )
        if (color := _normalize_hex(item))
    ]
    style_lock = _normalize_style_lock(raw_style_lock, brand_colors)
    copy_language = _text(payload.get("copy_language") or raw_product.get("copy_language"), 16)
    if copy_language not in {"zh", "en", "none"}:
        copy_language = "zh"
    platform = _text(payload.get("platform"), 40) or "通用电商"
    try:
        settings = _current_ecom_settings()
        platform_rule = _platform_profile(settings, platform)
    except Exception:  # noqa: BLE001 - 独立生图在配置读取失败时仍使用内建平台默认值
        platform_rule = {
            "safe_margin_pct": 4,
            "whitespace_pct": 20,
            "reserved_zones": [],
        }
    template_id = _text(args.get("template_id"), 80)
    enabled_template_ids = {
        _text(item, 80)
        for item in context.get("enabled_template_ids") or []
        if _text(item, 80)
    }
    template = None
    if template_id and template_id != DYNAMIC_TEMPLATE_ID and template_id in enabled_template_ids:
        try:
            template = _template(template_id)
        except image_studio.ImageStudioError:
            template = None
    section = "detail" if template_id in {"infographic", "size-spec"} else "hero"

    body = _strip_campaign_style_lock(plan["prompt"])
    campaign_style = _campaign_style_rule(style_lock, copy_language)
    platform_label = platform or "通用电商"
    language_label = {
        "en": "English",
        "zh": "Simplified Chinese",
        "none": "no visible text",
    }.get(copy_language, copy_language)
    safe_margin = int(platform_rule.get("safe_margin_pct", 4))
    whitespace = int(platform_rule.get("whitespace_pct", 20))
    platform_text = (
        f"Platform framing: keep at least {safe_margin}% clear safe margin on all four edges, "
        f"reserve at least {whitespace}% clean whitespace, and keep the product mobile-friendly. "
        f"Target marketplace: {platform_label}. Required on-image language: {language_label}."
    )
    reserved = _reserved_zone_rule(platform_rule, section)
    if reserved:
        platform_text = f"{platform_text} {reserved}"
    qa_platform_rule = {
        **platform_rule,
        "reserved_zones": _matching_reserved_zones(
            platform_rule.get("reserved_zones"),
            section,
        ),
    }

    references = _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    reference_states = _normalize_reference_states(
        payload.get("reference_states") or raw_product.get("reference_states"),
        len(references),
    )
    product_name = _text(
        payload.get("product_name")
        or raw_product.get("name")
        or payload.get("title"),
        160,
    )
    product = {
        "name": product_name,
        "description": _text(raw_product.get("description"), 700),
        "material": _text(raw_product.get("material"), 500),
        "selling_points": _text_list(raw_product.get("selling_points"), 8, 240),
        "dimensions": _text(raw_product.get("dimensions"), 500),
    }
    identity_text = ""
    if references or product_name:
        identity_text = _identity_lock(
            product,
            bool(references),
            slot_key="standalone",
            category=_text(payload.get("category"), 80),
            reference_states=reference_states,
        )

    visible_raw = args.get("visible_text")
    visible_text_known = isinstance(visible_raw, list)
    visible_text = _text_list(visible_raw, 20, 160) if visible_text_known else []
    visual_plan: dict = {
        "background": style_lock.get("background") or "",
        "lighting": style_lock.get("lighting") or "",
    }
    for field, low, high in (
        ("subject_ratio_pct", 20, 65),
        ("whitespace_pct", 20, 60),
    ):
        try:
            number = int(round(float(args.get(field))))
        except (TypeError, ValueError):
            continue
        visual_plan[field] = max(low, min(high, number))
    text_guard = (
        _exact_text_rule(visible_text, copy_language)
        if visible_text_known
        else ""
    )
    template_rule = ""
    if template is not None:
        structure = _required_template_structure(template, None)
        if structure:
            template_rule = f"Template structure requirement: {structure}"

    parts = [
        ("campaign_style", campaign_style, 0),
        ("standalone_prompt", body, 0),
        ("identity", identity_text, 0),
        ("template_structure", template_rule, 0),
        ("platform", platform_text, 0),
        ("visible_text", text_guard, 0),
    ]
    compiled, _ = _compose_prompt_parts(parts, ECOM_FINAL_PROMPT_TEXT_MAX)
    negative_parts = [
        _text(plan.get("negative_prompt"), 4000),
        _compile_negative(
            style_lock,
            None,
            "standalone",
            visible_text if visible_text_known else ["text specified by the final prompt"],
            copy_language,
        ),
    ]
    negative = ", ".join(dict.fromkeys(part for part in negative_parts if part))
    metadata = {
        "slot_key": "standalone",
        "title": template["name"] if template is not None else "独立图片",
        "section": section,
        "template_id": template["id"] if template is not None else DYNAMIC_TEMPLATE_ID,
        "template_name": template["name"] if template is not None else DYNAMIC_TEMPLATE_NAME,
        "size": plan["size"],
        "compiled_prompt": compiled,
        "negative_prompt": negative,
        "visual_plan": visual_plan,
        "structure_spec": {},
        "template_basis": [template["id"]] if template is not None else [],
        "copy": {
            "labels": visible_text,
        } if visible_text_known else {},
        "product": product,
        "style_lock": style_lock,
        "copy_language": copy_language,
        "text_render_mode": "ai",
        "reference_states": reference_states,
        "platform_rule": qa_platform_rule,
        "visible_text_known": visible_text_known,
    }
    return {
        **plan,
        "prompt": compiled,
        "negative_prompt": negative,
    }, metadata


def _normalize_standalone_plan(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    prompt = _sanitize_creative_prompt(
        value.get("prompt") or value.get("final_prompt"),
        max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
    )
    if not prompt:
        return None
    try:
        size = image_studio._normalize_size(value.get("size") or "1:1")
    except image_studio.ImageStudioError:
        size = "1:1"
    quality = _text(value.get("quality"), 16).lower() or "auto"
    if quality not in {"auto", "low", "medium", "high"}:
        quality = "auto"
    output_format = _text(value.get("output_format") or value.get("format"), 8).lower() or "png"
    if output_format not in {"png", "jpeg", "webp"}:
        output_format = "png"
    try:
        count = int(value.get("count") or 1)
    except (TypeError, ValueError):
        count = 1
    result = {
        "prompt": prompt,
        "negative_prompt": _sanitize_creative_prompt(
            value.get("negative_prompt"),
            max_length=4000,
        ),
        "size": size,
        "quality": quality,
        "output_format": output_format,
        "count": max(1, min(4, count)),
    }
    image_key = _text(value.get("image_key") or value.get("imageKey"), 120)
    if image_key:
        result["image_key"] = image_key
    return result


def get_chat_draft(owner_id: int) -> dict:
    key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
    with SessionLocal() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        raw = _json(row.value, {}) if row else {}
        raw = raw if isinstance(raw, dict) else {}
        state = raw.get("state") if isinstance(raw.get("state"), dict) else {}
        result = {
            "messages": _normalize_chat_history(raw.get("messages")),
            "state": state,
            "updated_at": _text(raw.get("updated_at"), 80),
        }
        conversation_id = _normalize_agent_conversation_id(state.get("conversation_id"))
        if conversation_id:
            conversation_row = session.get(
                AppSetting,
                (SYSTEM_COMPANY_ID, _agent_conversation_item_key(owner_id, conversation_id)),
            )
            if conversation_row is not None:
                record = _normalize_agent_conversation_record(
                    _json(conversation_row.value, {}),
                    conversation_id,
                )
                result["conversation"] = _agent_conversation_summary(record)
        return result


def _normalize_agent_conversation_id(value: object) -> str:
    conversation_id = _text(value, 80)
    if not conversation_id or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", conversation_id):
        return ""
    return conversation_id


def _agent_conversation_index_key(owner_id: int) -> str:
    return f"{ECOM_AGENT_CONVERSATION_INDEX_KEY}:{int(owner_id)}"


def _agent_conversation_item_key(owner_id: int, conversation_id: str) -> str:
    return f"{ECOM_AGENT_CONVERSATION_KEY}:{int(owner_id)}:{conversation_id}"


def _normalize_agent_conversation_title(value: object, fallback: str = "新对话") -> str:
    title = re.sub(r"\s+", " ", _text(value, 120)).strip()
    return title or fallback


def _agent_conversation_auto_title(messages: list[dict]) -> str:
    for item in messages:
        if item.get("role") != "user":
            continue
        content = _text(item.get("content"), 120)
        if content:
            return _normalize_agent_conversation_title(content)
    return "新对话"


def _read_agent_conversation_ids(session, owner_id: int) -> list[str]:
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, _agent_conversation_index_key(owner_id)))
    raw = _json(row.value, []) if row else []
    result: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        conversation_id = _normalize_agent_conversation_id(item)
        if conversation_id and conversation_id not in result:
            result.append(conversation_id)
    return result[:ECOM_AGENT_CONVERSATION_LIMIT]


def _write_agent_conversation_ids(session, owner_id: int, conversation_ids: list[str]) -> None:
    key = _agent_conversation_index_key(owner_id)
    value = json.dumps(
        list(dict.fromkeys(
            item for item in conversation_ids
            if _normalize_agent_conversation_id(item)
        ))[:ECOM_AGENT_CONVERSATION_LIMIT],
        ensure_ascii=False,
    )
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
    if row is None:
        session.add(AppSetting(
            company_id=SYSTEM_COMPANY_ID,
            key=key,
            value=value,
            updated_at=image_studio.now(),
        ))
    else:
        row.value = value
        row.updated_at = image_studio.now()


def _normalize_agent_conversation_record(raw: object, conversation_id: str) -> dict:
    source = raw if isinstance(raw, dict) else {}
    messages = _normalize_chat_history(source.get("messages"))
    raw_state = source.get("state") if isinstance(source.get("state"), dict) else {}
    try:
        state = _normalize_chat_state(raw_state)
    except image_studio.ImageStudioError:
        state = {}
    state["conversation_id"] = conversation_id
    title_is_custom = bool(source.get("title_custom"))
    stored_title = _normalize_agent_conversation_title(source.get("title"), "")
    title = (
        stored_title
        if title_is_custom and stored_title
        else _agent_conversation_auto_title(messages)
    )
    moment = image_studio.now().isoformat()
    try:
        revision = max(1, int(source.get("revision") or 1))
    except (TypeError, ValueError):
        revision = 1
    return {
        "id": conversation_id,
        "title": title or stored_title or "新对话",
        "title_custom": title_is_custom,
        "revision": revision,
        "created_at": _text(source.get("created_at"), 80) or moment,
        "updated_at": _text(source.get("updated_at"), 80) or moment,
        "messages": messages,
        "state": state,
    }


def _agent_conversation_summary(record: dict) -> dict:
    return {
        "id": record["id"],
        "title": record["title"],
        "revision": int(record.get("revision") or 1),
        "created_at": record["created_at"],
        "updated_at": record["updated_at"],
        "message_count": sum(
            1 for item in record.get("messages") or []
            if item.get("role") in {"user", "assistant"} and _text(item.get("content"), 80)
        ),
    }


def _persist_agent_conversation(
    session,
    owner_id: int,
    conversation_id: str,
    messages: list[dict],
    state: dict,
    *,
    title: Optional[str] = None,
    title_custom: Optional[bool] = None,
    touch: bool = True,
    move_to_front: bool = True,
    expected_revision: Optional[int] = None,
) -> dict:
    key = _agent_conversation_item_key(owner_id, conversation_id)
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
    existing = _normalize_agent_conversation_record(
        _json(row.value, {}) if row else {},
        conversation_id,
    )
    current_revision = int(existing.get("revision") or 1) if row else 0
    if expected_revision is not None and int(expected_revision) != current_revision:
        raise image_studio.ImageStudioError(
            "对话已在其他窗口更新，请加载最新内容后重试。",
            "IMAGE_ECOM_CONVERSATION_CONFLICT",
        )
    custom = existing["title_custom"] if title_custom is None else bool(title_custom)
    if title is not None:
        resolved_title = _normalize_agent_conversation_title(title)
    elif custom:
        resolved_title = existing["title"]
    else:
        resolved_title = _agent_conversation_auto_title(messages)
    normalized_state = dict(state) if isinstance(state, dict) else {}
    normalized_state["conversation_id"] = conversation_id
    moment = image_studio.now().isoformat()
    record = {
        "id": conversation_id,
        "title": resolved_title,
        "title_custom": custom,
        "revision": current_revision + 1 if row else 1,
        "created_at": existing["created_at"] if row else moment,
        "updated_at": moment if touch or not row else existing["updated_at"],
        "messages": messages,
        "state": normalized_state,
    }
    value = json.dumps(record, ensure_ascii=False)
    if row is None:
        session.add(AppSetting(
            company_id=SYSTEM_COMPANY_ID,
            key=key,
            value=value,
            updated_at=image_studio.now(),
        ))
    else:
        row.value = value
        row.updated_at = image_studio.now()
    conversation_ids = _read_agent_conversation_ids(session, owner_id)
    if conversation_id in conversation_ids:
        if move_to_front:
            conversation_ids.remove(conversation_id)
            conversation_ids.insert(0, conversation_id)
    elif move_to_front:
        conversation_ids.insert(0, conversation_id)
    else:
        conversation_ids.append(conversation_id)
    _write_agent_conversation_ids(session, owner_id, conversation_ids)
    return record


def _write_chat_draft_row(
    session,
    owner_id: int,
    messages: list[dict],
    state: dict,
    updated_at: str,
) -> None:
    key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
    value = json.dumps({
        "messages": messages,
        "state": state,
        "updated_at": updated_at,
    }, ensure_ascii=False)
    row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
    if row is None:
        session.add(AppSetting(
            company_id=SYSTEM_COMPANY_ID,
            key=key,
            value=value,
            updated_at=image_studio.now(),
        ))
    else:
        row.value = value
        row.updated_at = image_studio.now()


def list_agent_conversations(owner_id: int, limit: int = 50, offset: int = 0) -> dict:
    page_limit = max(1, min(ECOM_AGENT_CONVERSATION_LIMIT, int(limit)))
    page_offset = max(0, int(offset))
    with SessionLocal.begin() as session:
        conversation_ids = _read_agent_conversation_ids(session, owner_id)
        draft_key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
        draft_row = session.get(AppSetting, (SYSTEM_COMPANY_ID, draft_key))
        draft_raw = _json(draft_row.value, {}) if draft_row else {}
        draft_raw = draft_raw if isinstance(draft_raw, dict) else {}
        draft_messages = _normalize_chat_history(draft_raw.get("messages"))
        draft_state_raw = draft_raw.get("state") if isinstance(draft_raw.get("state"), dict) else {}
        try:
            draft_state = _normalize_chat_state(draft_state_raw)
        except image_studio.ImageStudioError:
            draft_state = {}
        active_id = _normalize_agent_conversation_id(draft_state.get("conversation_id"))
        migrated_record: Optional[dict] = None
        if not conversation_ids and draft_messages:
            conversation_id = active_id or uuid.uuid4().hex
            draft_state["conversation_id"] = conversation_id
            migrated_record = _persist_agent_conversation(
                session,
                owner_id,
                conversation_id,
                draft_messages,
                draft_state,
            )
            _write_chat_draft_row(
                session,
                owner_id,
                draft_messages,
                draft_state,
                _text(draft_raw.get("updated_at"), 80) or image_studio.now().isoformat(),
            )
            conversation_ids = [conversation_id]
            active_id = conversation_id
        records: list[dict] = []
        valid_ids: list[str] = []
        if migrated_record is not None:
            records.append(migrated_record)
            valid_ids.append(migrated_record["id"])
        else:
            for conversation_id in conversation_ids:
                row = session.get(
                    AppSetting,
                    (SYSTEM_COMPANY_ID, _agent_conversation_item_key(owner_id, conversation_id)),
                )
                if row is None:
                    continue
                records.append(_normalize_agent_conversation_record(_json(row.value, {}), conversation_id))
                valid_ids.append(conversation_id)
        if valid_ids != conversation_ids:
            _write_agent_conversation_ids(session, owner_id, valid_ids)
        records.sort(key=lambda item: item["updated_at"], reverse=True)
        total = len(records)
        page = records[page_offset:page_offset + page_limit]
        task_rows = session.scalars(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.owner_id == int(owner_id),
            ImageEcomAssistTask.action == "chat",
        ).order_by(ImageEcomAssistTask.created_at.desc()).limit(1000)).all()
        running_task_ids: dict[str, str] = {}
        latest_tasks: dict[str, ImageEcomAssistTask] = {}
        for task in task_rows:
            task_payload = _json(task.payload_json, {})
            task_payload = task_payload if isinstance(task_payload, dict) else {}
            conversation_id = _normalize_agent_conversation_id(
                task_payload.get("conversation_id")
            )
            if conversation_id:
                latest_tasks.setdefault(conversation_id, task)
                if task.status in {"queued", "running"}:
                    running_task_ids.setdefault(conversation_id, task.id)
        summaries = []
        for item in page:
            summary = _agent_conversation_summary(item)
            running_task_id = running_task_ids.get(item["id"])
            if running_task_id:
                summary["running_task_id"] = running_task_id
            latest_task = latest_tasks.get(item["id"])
            if latest_task is not None:
                summary["latest_task_id"] = latest_task.id
                summary["latest_task_status"] = latest_task.status
                if latest_task.finished_at is not None:
                    summary["latest_task_finished_at"] = latest_task.finished_at.isoformat()
            summaries.append(summary)
        return {
            "items": summaries,
            "active_id": active_id,
            "has_more": page_offset + len(page) < total,
            "total": total,
        }


def get_agent_conversation(owner_id: int, conversation_id: str) -> dict:
    normalized_id = _normalize_agent_conversation_id(conversation_id)
    if not normalized_id:
        raise image_studio.ImageStudioError(
            "对话不存在。",
            "IMAGE_ECOM_CONVERSATION_NOT_FOUND",
        )
    key = _agent_conversation_item_key(owner_id, normalized_id)
    with SessionLocal() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        if row is None:
            raise image_studio.ImageStudioError(
                "对话不存在。",
                "IMAGE_ECOM_CONVERSATION_NOT_FOUND",
            )
        record = _normalize_agent_conversation_record(_json(row.value, {}), normalized_id)
    return {"conversation": record}


def save_agent_conversation(owner_id: int, conversation_id: str, payload: dict) -> dict:
    normalized_id = _normalize_agent_conversation_id(conversation_id)
    if not normalized_id:
        raise image_studio.ImageStudioError(
            "对话不存在。",
            "IMAGE_ECOM_CONVERSATION_NOT_FOUND",
        )
    source = payload if isinstance(payload, dict) else {}
    messages = _normalize_chat_history(source.get("messages"))
    state = _normalize_chat_state(source.get("state") or {})
    expected_revision = source.get("expected_revision")
    if expected_revision is not None:
        try:
            expected_revision = int(expected_revision)
        except (TypeError, ValueError) as exc:
            raise image_studio.ImageStudioError(
                "对话版本参数无效。",
                "IMAGE_ECOM_CONVERSATION_REVISION_INVALID",
            ) from exc
    state["conversation_id"] = normalized_id
    key = _agent_conversation_item_key(owner_id, normalized_id)
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        if row is None:
            raise image_studio.ImageStudioError(
                "对话不存在。",
                "IMAGE_ECOM_CONVERSATION_NOT_FOUND",
            )
        record = _persist_agent_conversation(
            session,
            owner_id,
            normalized_id,
            messages,
            state,
            expected_revision=expected_revision,
        )
        draft_key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
        draft_row = session.get(AppSetting, (SYSTEM_COMPANY_ID, draft_key))
        if draft_row is not None:
            draft_raw = _json(draft_row.value, {})
            draft_raw = draft_raw if isinstance(draft_raw, dict) else {}
            draft_state = _normalize_chat_state(draft_raw.get("state") or {})
            if _normalize_agent_conversation_id(draft_state.get("conversation_id")) == normalized_id:
                _write_chat_draft_row(
                    session,
                    owner_id,
                    messages,
                    state,
                    record["updated_at"],
                )
    return {
        "conversation": _agent_conversation_summary(record),
        "messages": messages,
        "state": state,
    }


def create_agent_conversation(owner_id: int, payload: Optional[dict] = None) -> dict:
    source = payload if isinstance(payload, dict) else {}
    conversation_id = uuid.uuid4().hex
    messages = _normalize_chat_history(source.get("messages"))
    state = _normalize_chat_state(source.get("state") or {})
    state["conversation_id"] = conversation_id
    title = _text(source.get("title"), 120)
    with SessionLocal.begin() as session:
        record = _persist_agent_conversation(
            session,
            owner_id,
            conversation_id,
            messages,
            state,
            title=title or "新对话",
            title_custom=False,
        )
        _write_chat_draft_row(
            session,
            owner_id,
            messages,
            state,
            record["updated_at"],
        )
    return {"conversation": _agent_conversation_summary(record)}


def rename_agent_conversation(owner_id: int, conversation_id: str, title: object) -> dict:
    normalized_id = _normalize_agent_conversation_id(conversation_id)
    normalized_title = _normalize_agent_conversation_title(title, "")
    if not normalized_id or not normalized_title:
        raise image_studio.ImageStudioError(
            "请输入对话标题。",
            "IMAGE_ECOM_CONVERSATION_TITLE_REQUIRED",
        )
    key = _agent_conversation_item_key(owner_id, normalized_id)
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        if row is None:
            raise image_studio.ImageStudioError(
                "对话不存在。",
                "IMAGE_ECOM_CONVERSATION_NOT_FOUND",
            )
        existing = _normalize_agent_conversation_record(_json(row.value, {}), normalized_id)
        record = _persist_agent_conversation(
            session,
            owner_id,
            normalized_id,
            existing["messages"],
            existing["state"],
            title=normalized_title,
            title_custom=True,
            touch=False,
            move_to_front=False,
        )
    return {"conversation": _agent_conversation_summary(record)}


def delete_agent_conversations(owner_id: int, values: object) -> dict:
    raw_ids = values if isinstance(values, list) else []
    conversation_ids = list(dict.fromkeys(
        item for item in (
            _normalize_agent_conversation_id(value)
            for value in raw_ids[:ECOM_AGENT_CONVERSATION_LIMIT]
        )
        if item
    ))
    if not conversation_ids:
        return {"deleted": 0}
    deleted = 0
    with SessionLocal.begin() as session:
        existing_ids = _read_agent_conversation_ids(session, owner_id)
        deleted_set = set(conversation_ids)
        for conversation_id in conversation_ids:
            key = _agent_conversation_item_key(owner_id, conversation_id)
            row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
            if row is not None:
                session.delete(row)
                deleted += 1
        _write_agent_conversation_ids(
            session,
            owner_id,
            [item for item in existing_ids if item not in deleted_set],
        )
        draft_key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
        draft_row = session.get(AppSetting, (SYSTEM_COMPANY_ID, draft_key))
        if draft_row is not None:
            draft_raw = _json(draft_row.value, {})
            draft_raw = draft_raw if isinstance(draft_raw, dict) else {}
            raw_state = draft_raw.get("state") if isinstance(draft_raw.get("state"), dict) else {}
            active_id = _normalize_agent_conversation_id(raw_state.get("conversation_id"))
            if active_id in deleted_set:
                _write_chat_draft_row(
                    session,
                    owner_id,
                    [],
                    {},
                    image_studio.now().isoformat(),
                )
    return {"deleted": deleted}


def _normalize_chat_state(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    state = {
        key: deepcopy(value[key])
        for key in ("plan", "active_project", "result_context")
        if isinstance(value.get(key), dict)
    }
    session_id = _text(value.get("session_id") or value.get("sessionId"), 180)
    if session_id:
        state["session_id"] = session_id
    product_context_id = _normalize_product_context_id(
        value.get("product_context_id") or value.get("productContextId")
    )
    if product_context_id:
        state["product_context_id"] = product_context_id
    conversation_id = _normalize_agent_conversation_id(value.get("conversation_id"))
    if conversation_id:
        state["conversation_id"] = conversation_id
    active_task_id = _text(value.get("active_assist_task_id"), 80)
    if active_task_id:
        state["active_assist_task_id"] = active_task_id
    raw_generation = value.get("generation_settings")
    if isinstance(raw_generation, dict):
        generation: dict = {}
        mode = _text(raw_generation.get("mode"), 24)
        if mode in {"auto", "image", "ecommerce"}:
            generation["mode"] = mode
        model = _text(raw_generation.get("model"), 200)
        if model:
            generation["model"] = model
        size = _text(raw_generation.get("size"), 32)
        if size:
            generation["size"] = size
        quality = _text(raw_generation.get("quality"), 24)
        if quality in {"auto", "low", "medium", "high"}:
            generation["quality"] = quality
        output_format = _text(raw_generation.get("output_format"), 24)
        if output_format in {"png", "jpeg", "webp"}:
            generation["output_format"] = output_format
        try:
            count = int(raw_generation.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        generation["count"] = max(1, min(4, count))
        if generation:
            state["generation_settings"] = generation
    if len(json.dumps(state, ensure_ascii=False).encode("utf-8")) > ECOM_CHAT_STATE_MAX_BYTES:
        raise image_studio.ImageStudioError(
            "Agent 对话状态过大，请新建对话后重试。",
            "IMAGE_ECOM_CHAT_STATE_TOO_LARGE",
        )
    return state


def save_chat_draft(
    owner_id: int,
    messages: object,
    state: object = None,
    expected_revision: object = None,
    persist_conversation: bool = True,
) -> dict:
    normalized = _normalize_chat_history(messages)
    updated_at = image_studio.now().isoformat()
    conversation_summary: Optional[dict] = None
    with SessionLocal.begin() as session:
        key = f"{ECOM_CHAT_DRAFT_KEY}:{int(owner_id)}"
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, key))
        stored = _json(row.value, {}) if row else {}
        stored = stored if isinstance(stored, dict) else {}
        if state is not None:
            normalized_state = _normalize_chat_state(state)
        elif normalized and isinstance(stored.get("state"), dict):
            normalized_state = _normalize_chat_state(stored.get("state"))
        else:
            normalized_state = {}
        conversation_id = _normalize_agent_conversation_id(
            normalized_state.get("conversation_id")
        )
        if normalized and conversation_id and persist_conversation:
            revision_value: Optional[int] = None
            if expected_revision is not None:
                try:
                    revision_value = int(expected_revision)
                except (TypeError, ValueError) as exc:
                    raise image_studio.ImageStudioError(
                        "对话版本参数无效。",
                        "IMAGE_ECOM_CONVERSATION_REVISION_INVALID",
                    ) from exc
            snapshot = _persist_agent_conversation(
                session,
                owner_id,
                conversation_id,
                normalized,
                normalized_state,
                expected_revision=revision_value,
            )
            conversation_summary = _agent_conversation_summary(snapshot)
        _write_chat_draft_row(session, owner_id, normalized, normalized_state, updated_at)
    if not normalized:
        summary_key = f"{ECOM_CHAT_SUMMARY_KEY}:{int(owner_id)}"
        with SessionLocal.begin() as session:
            row = session.get(AppSetting, (SYSTEM_COMPANY_ID, summary_key))
            if row is not None:
                session.delete(row)
    result = {"messages": normalized, "state": normalized_state, "updated_at": updated_at}
    if conversation_summary:
        result["conversation"] = conversation_summary
    return result


def _chat_generate_slot_key(
    message: str,
    slots: list[dict],
    project_progress: Optional[dict] = None,
) -> str:
    text = _text(message, 1000)
    if not text or not slots:
        return ""
    if not re.search(r"(生成|出图|画一|重做|重画|再生成|再来一张|开始生成)", text):
        return ""
    ordinal_map = {
        "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
        "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    }
    match = re.search(r"第\s*([0-9]+|[一二两三四五六七八九十]+)\s*(?:张|幅|个|槽位)", text)
    if match:
        raw_number = match.group(1)
        if raw_number.isdigit():
            number = int(raw_number)
        elif raw_number == "十":
            number = 10
        elif raw_number.startswith("十") and len(raw_number) == 2:
            number = 10 + ordinal_map.get(raw_number[1], 0)
        elif raw_number.endswith("十") and len(raw_number) == 2:
            number = ordinal_map.get(raw_number[0], 0) * 10
        elif len(raw_number) == 3 and raw_number[1] == "十":
            number = ordinal_map.get(raw_number[0], 0) * 10 + ordinal_map.get(raw_number[2], 0)
        else:
            number = ordinal_map.get(raw_number, 0)
        if 1 <= number <= len(slots):
            return _text(slots[number - 1].get("slot_key"), 120)
    if re.search(r"(下一张|下一个|继续生成)", text):
        progress_items = (
            project_progress.get("slots")
            if isinstance(project_progress, dict) and isinstance(project_progress.get("slots"), list)
            else []
        )
        progress_by_key = {
            _text(item.get("slot_key"), 120): item
            for item in progress_items
            if isinstance(item, dict) and _text(item.get("slot_key"), 120)
        }
        for slot in slots:
            slot_key = _text(slot.get("slot_key"), 120)
            if not slot_key:
                continue
            progress = progress_by_key.get(slot_key)
            if progress and (
                progress.get("has_assets") is True
                or _text(progress.get("status"), 40) in {"queued", "running", "succeeded"}
            ):
                continue
            return slot_key
    for slot in slots:
        title = _text(slot.get("title"), 160)
        if title and title in text:
            return _text(slot.get("slot_key"), 120)
    return ""


def _assistant_tool_arguments(value) -> dict:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _report_agent_wait_progress(
    progress: Optional[Callable[[str, str, dict], None]],
    tool: str,
    job_id: str,
    started: float,
    status: str,
    **extra,
) -> None:
    if progress is None:
        return
    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
    progress(
        "tool",
        f"{tool} 生成中 · {elapsed_ms // 1000}s",
        {
            "tool": tool,
            "job_id": job_id,
            "status": status,
            "elapsed_ms": elapsed_ms,
            **extra,
        },
    )


def _wait_for_agent_image_job(
    owner_id: int,
    job_id: str,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress: Optional[Callable[[str, str, dict], None]] = None,
) -> Optional[dict]:
    deadline = time.monotonic() + ECOM_CHAT_AGENT_IMAGE_WAIT_SECONDS
    started = time.monotonic()
    last_report = -1
    job = None
    while time.monotonic() < deadline:
        if cancel_check and cancel_check():
            image_studio.cancel_job(job_id, owner_id)
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )
        job = image_studio.get_job(job_id, owner_id)
        if job is None:
            return None
        if job.get("status") not in {"queued", "running"}:
            return job
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        if last_report < 0 or elapsed - last_report >= 2000:
            last_report = elapsed
            _report_agent_wait_progress(
                progress,
                "generate_image",
                job_id,
                started,
                job.get("status") or "running",
            )
        time.sleep(0.8)
    return job


def _wait_for_agent_project_slot(
    owner_id: int,
    project_id: str,
    slot_key: str,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress: Optional[Callable[[str, str, dict], None]] = None,
) -> tuple[Optional[dict], Optional[dict]]:
    deadline = time.monotonic() + ECOM_CHAT_AGENT_IMAGE_WAIT_SECONDS
    started = time.monotonic()
    last_report = -1
    project = None
    slot = None
    while time.monotonic() < deadline:
        if cancel_check and cancel_check():
            if slot and slot.get("job_id"):
                try:
                    image_studio.cancel_job(slot["job_id"], owner_id)
                except image_studio.ImageStudioError:
                    pass
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )
        project = get_project(project_id, owner_id)
        if project is None:
            return None, None
        slot = next(
            (item for item in project.get("slots") or [] if item.get("slot_key") == slot_key),
            None,
        )
        if slot and slot.get("status") not in {"queued", "running", "pending"}:
            return project, slot
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        if last_report < 0 or elapsed - last_report >= 2000:
            last_report = elapsed
            _report_agent_wait_progress(
                progress,
                "generate_slot",
                slot.get("job_id") if slot else "",
                started,
                slot.get("status") if slot else "running",
                slot_key=slot_key,
            )
        time.sleep(0.8)
    return project, slot


def _agent_generation_key(kind: str, job_id: str) -> str:
    return f"{_text(kind, 24)}:{_text(job_id, 120)}"


def _remember_agent_generation(value: dict) -> None:
    job_id = _text(value.get("job_id"), 120)
    if not job_id:
        return
    key = _agent_generation_key(_text(value.get("kind"), 24), job_id)
    with _AGENT_GENERATION_LOCK:
        if len(_AGENT_GENERATION_PENDING) >= _AGENT_GENERATION_LIMIT:
            overflow = max(1, len(_AGENT_GENERATION_PENDING) - _AGENT_GENERATION_LIMIT + 1)
            for old_key in list(_AGENT_GENERATION_PENDING)[:overflow]:
                _AGENT_GENERATION_PENDING.pop(old_key, None)
        _AGENT_GENERATION_PENDING[key] = dict(value)


def _get_agent_generation(kind: str, job_id: str) -> Optional[dict]:
    with _AGENT_GENERATION_LOCK:
        value = _AGENT_GENERATION_PENDING.get(_agent_generation_key(kind, job_id))
        return dict(value) if isinstance(value, dict) else None


def _cancel_agent_generations_for_task(owner_id: int, task_id: str) -> None:
    if not task_id:
        return
    with _AGENT_GENERATION_LOCK:
        job_ids = [
            _text(item.get("job_id"), 120)
            for item in _AGENT_GENERATION_PENDING.values()
            if int(item.get("owner_id") or 0) == int(owner_id)
            and _text(item.get("task_id"), 80) == task_id
        ]
    for job_id in dict.fromkeys(job_id for job_id in job_ids if job_id):
        try:
            image_studio.cancel_job(job_id, owner_id)
        except image_studio.ImageStudioError:
            pass


def _evaluate_agent_standalone_qa(
    job: dict,
    standalone_metadata: dict,
) -> Optional[dict]:
    if job.get("status") not in {"succeeded", "completed"} or not job.get("assets"):
        return None
    try:
        from app.services import image_ecom_quality

        return image_ecom_quality.evaluate_standalone_job(
            job["id"],
            slot=standalone_metadata,
            project=standalone_metadata,
        )
    except Exception as exc:  # noqa: BLE001 - 质检故障不丢弃已生成图片
        logger.warning("Agent 独立生图质检失败：%s (%s)", job["id"], type(exc).__name__)
        return {
            "status": "warning",
            "score": 0,
            "mode": "unavailable",
            "summary": "自动质检暂不可用，请人工检查生成结果。",
            "issues": [],
            "checked_at": image_studio.now().isoformat(),
        }


def _agent_standalone_artifact(
    job: dict,
    plan: dict,
    standalone_metadata: dict,
    qa: Optional[dict],
) -> dict:
    return {
        "kind": "standalone",
        "project_id": "",
        "slot_key": "",
        "job_id": job["id"],
        "status": job.get("status") or "",
        "assets": job.get("assets") or [],
        "error": job.get("error_message") or "",
        "title": standalone_metadata["title"],
        "model": _text(job.get("model"), 200),
        "size": plan["size"],
        "quality": plan["quality"],
        "output_format": plan["output_format"],
        "prompt": plan["prompt"],
        "negative_prompt": plan["negative_prompt"],
        "template_id": standalone_metadata["template_id"],
        "template_name": standalone_metadata["template_name"],
        "qa": qa,
    }


def _agent_slot_artifact(project: dict, slot: dict, slot_key: str) -> dict:
    return {
        "kind": "slot",
        "project_id": project["id"],
        "slot_key": slot_key,
        "job_id": slot.get("job_id") or "",
        "status": slot.get("status") or "",
        "assets": slot.get("assets") or [],
        "error": slot.get("error_message") or "",
        "title": _text(slot.get("title"), 160),
        "template_id": _text(slot.get("template_id"), 80),
        "template_name": _text(slot.get("template_name"), 160),
        "variant": _text(slot.get("variant"), 80),
        "model": _text(slot.get("model") or project.get("model"), 200),
        "size": _text(slot.get("size"), 24),
        "quality": _text(slot.get("quality"), 24),
        "output_format": _text(slot.get("output_format"), 24),
        "prompt": _text(slot.get("compiled_prompt"), 6000),
        "negative_prompt": _text(slot.get("negative_prompt"), 2000),
    }


def _agent_generation_status(
    owner_id: int,
    args: dict,
    context: dict,
) -> dict:
    kind = _text(args.get("kind"), 24)
    job_id = _text(args.get("job_id"), 120)
    if kind not in {"standalone", "slot"} or not job_id:
        return {"ok": False, "error": "生成任务状态参数无效。"}
    record = _get_agent_generation(kind, job_id)
    if record is not None and int(record.get("owner_id") or 0) != int(owner_id):
        return {"ok": False, "error": "生成任务不存在。"}
    if kind == "standalone":
        job = image_studio.get_job(job_id, owner_id)
        if job is None:
            return {"ok": False, "pending": False, "error": "独立图片任务不存在。"}
        status = _text(job.get("status"), 24)
        if status in {"queued", "running"}:
            if record and record.get("status") != status:
                _remember_agent_generation({**record, "status": status})
            return {
                "ok": True,
                "accepted": True,
                "pending": True,
                "kind": kind,
                "job_id": job_id,
                "status": status,
            }
        if record is None:
            return {"ok": False, "pending": False, "error": "生成任务上下文已失效，请重新生成。"}
        plan = record.get("plan") if isinstance(record.get("plan"), dict) else {}
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        qa = record.get("qa") if isinstance(record.get("qa"), dict) else None
        if status in {"succeeded", "completed"} and qa is None:
            qa = _evaluate_agent_standalone_qa(job, metadata)
        artifact = _agent_standalone_artifact(job, plan, metadata, qa)
        if status not in {"succeeded", "completed"}:
            return {
                "ok": False,
                "pending": False,
                "kind": kind,
                "job_id": job_id,
                "status": status,
                "error": job.get("error_message") or "图片生成失败。",
                "artifact": artifact,
            }
        return {
            "ok": True,
            "accepted": True,
            "pending": False,
            "kind": kind,
            "job_id": job_id,
            "status": status,
            "assets": job.get("assets") or [],
            "artifact": artifact,
            "qa": qa,
            "needs_retry": bool(qa and qa.get("status") == "failed"),
        }
    project_id = _text(args.get("project_id") or (record or {}).get("project_id"), 120)
    slot_key = _text(args.get("slot_key") or (record or {}).get("slot_key"), 120)
    project = get_project(project_id, owner_id) if project_id else None
    if project is None:
        return {"ok": False, "pending": False, "error": "套图项目不存在。"}
    slot = next(
        (item for item in project.get("slots") or [] if item.get("slot_key") == slot_key),
        None,
    )
    if slot is None:
        return {"ok": False, "pending": False, "error": "套图槽位不存在。"}
    status = _text(slot.get("status"), 24)
    if status in {"queued", "running", "pending"}:
        return {
            "ok": True,
            "accepted": True,
            "pending": True,
            "kind": kind,
            "project_id": project_id,
            "slot_key": slot_key,
            "job_id": slot.get("job_id") or job_id,
            "status": status,
        }
    artifact = _agent_slot_artifact(project, slot, slot_key)
    if status != "completed":
        return {
            "ok": False,
            "pending": False,
            "kind": kind,
            "project_id": project_id,
            "slot_key": slot_key,
            "job_id": slot.get("job_id") or job_id,
            "status": status,
            "error": slot.get("error_message") or "套图槽位生成失败。",
            "artifact": artifact,
        }
    return {
        "ok": True,
        "accepted": True,
        "pending": False,
        "kind": kind,
        "project_id": project_id,
        "slot_key": slot_key,
        "job_id": slot.get("job_id") or job_id,
        "status": status,
        "assets": slot.get("assets") or [],
        "artifact": artifact,
    }


def _execute_ecom_agent_tool(
    owner_id: int,
    name: str,
    raw_arguments: str,
    context: dict,
    progress: Optional[Callable[[str, str, dict], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    if cancel_check and cancel_check():
        raise image_studio.ImageStudioError(
            "已停止生成。",
            "IMAGE_ECOM_AI_CANCELLED",
        )
    args = _assistant_tool_arguments(raw_arguments)
    payload = context["payload"]
    if name in {"generate_image", "generate_slot"}:
        context["generation_attempted"] = True
    if name == "get_template":
        template_id = _text(args.get("template_id"), 80)
        if not template_id or template_id not in context["enabled_template_ids"]:
            return {"ok": False, "error": "模板不存在、已停用或不属于当前可用模板。"}
        template = _template(template_id)
        context.setdefault("read_template_ids", set()).add(template_id)
        if progress:
            progress("template", f"读取模板 {template['name']}", {
                "tool": "get_template",
                "template_id": template_id,
            })
        return {
            "ok": True,
            "template": {
                "id": template["id"],
                "name": template["name"],
                "groups": template.get("groups") or [],
                "prompt_template": template.get("prompt_template") or "",
                "variants": template.get("variants") or {},
                "category_tips": template.get("category_tips") or {},
                "examples": template.get("examples") or [],
                "anti_ai_tips": template.get("anti_ai_tips") or "",
                "structure_spec": template.get("structure_spec") or {},
            },
        }
    if name == "generate_image":
        plan = _normalize_standalone_plan({
            **args,
            "output_format": args.get("output_format") or args.get("format"),
            "count": 1,
        })
        if plan is None:
            return {"ok": False, "error": "独立图片参数无效，prompt 需要是自包含的最终英文提示词。"}
        available_references = _text_list(
            payload.get("references"),
            image_studio.IMAGE_REFERENCE_MAX,
            120,
        )
        image_key = _text(args.get("image_key") or args.get("imageKey"), 120)
        if image_key and image_key not in available_references:
            return {"ok": False, "error": "image_key 不在当前商品参考图中。"}
        selected_references = [image_key] if image_key else available_references
        plan, standalone_metadata = _compile_agent_standalone_generation(
            plan,
            args,
            context,
        )
        if progress:
            progress("tool", "调用生图工具", {
                "tool": "generate_image",
                "image_key": image_key,
            })
        try:
            job = image_studio.create_job(
                owner_id,
                {
                    "prompt": plan["prompt"],
                    "negative_prompt": plan["negative_prompt"],
                    "model": payload.get("model") or "",
                    "size": plan["size"],
                    "quality": plan["quality"],
                    "output_format": plan["output_format"],
                    "count": 1,
                    "references": selected_references,
                },
                request_key=f"ecom-agent:{uuid.uuid4().hex}",
                metadata={
                    "ecom_agent_standalone": True,
                },
            )
            if args.get("async") is True:
                _remember_agent_generation({
                    "owner_id": owner_id,
                    "task_id": _text(payload.get("_assist_task_id"), 80),
                    "kind": "standalone",
                    "job_id": job["id"],
                    "project_id": "",
                    "slot_key": "",
                    "status": job.get("status") or "queued",
                    "plan": plan,
                    "metadata": standalone_metadata,
                })
                return {
                    "ok": True,
                    "accepted": True,
                    "pending": True,
                    "kind": "standalone",
                    "job_id": job["id"],
                    "status": job.get("status") or "queued",
                }
            job = _wait_for_agent_image_job(
                owner_id,
                job["id"],
                cancel_check=cancel_check,
                progress=progress,
            ) or job
        except image_studio.ImageStudioError as exc:
            return {"ok": False, "error": _text(str(exc), 500), "code": exc.code}
        qa = _evaluate_agent_standalone_qa(job, standalone_metadata)
        artifact = _agent_standalone_artifact(job, plan, standalone_metadata, qa)
        context.setdefault("artifacts", []).append(artifact)
        if progress:
            progress(
                "file_output",
                "图片生成完成" if job.get("assets") else "图片生成失败",
                {
                    "tool": "generate_image",
                    "artifact": artifact,
                },
            )
        if job.get("status") not in {"succeeded", "completed"}:
            return {
                "ok": False,
                "job_id": job["id"],
                "status": job.get("status") or "",
                "error": job.get("error_message") or "图片仍在生成，结果会继续更新。",
                "artifact": artifact,
            }
        return {
            "ok": True,
            "job_id": job["id"],
            "status": job.get("status") or "",
            "assets": job.get("assets") or [],
            "artifact": artifact,
            "qa": qa,
            "needs_retry": bool(qa and qa.get("status") == "failed"),
        }
    if name == "generate_slot":
        slot_key = _text(args.get("slot_key"), 120)
        if not slot_key:
            return {"ok": False, "error": "缺少 slot_key。"}
        next_slots = [deepcopy(item) for item in context.get("current_slots") or [] if isinstance(item, dict)]
        candidate = args.get("slot") if isinstance(args.get("slot"), dict) else None
        if candidate is not None:
            candidate = deepcopy(candidate)
            candidate["slot_key"] = slot_key
            replaced = False
            for index, item in enumerate(next_slots):
                if item.get("slot_key") == slot_key:
                    next_slots[index] = candidate
                    replaced = True
                    break
            if not replaced:
                next_slots.append(candidate)
        else:
            candidate = next(
                (item for item in next_slots if item.get("slot_key") == slot_key),
                None,
            )
            if candidate is None:
                return {"ok": False, "error": "槽位不存在，缺少完整 slot 配置。"}
            prompt = _text(args.get("prompt"), ECOM_FINAL_PROMPT_TEXT_MAX)
            if prompt:
                visual_plan = dict(candidate.get("visual_plan") or {}) if isinstance(candidate.get("visual_plan"), dict) else {}
                visual_plan.update({"prompt_mode": "direct", "final_prompt": prompt})
                candidate["visual_plan"] = visual_plan
        if progress:
            progress("tool", f"调用套图生成 {slot_key}", {
                "tool": "generate_slot",
                "slot_key": slot_key,
            })
        try:
            project = generate_chat_slot(
                owner_id,
                {
                    **payload,
                    "slots": next_slots,
                    "chat_history": _normalize_chat_history(payload.get("chat_history")),
                },
                slot_key,
                project_id=_text(context.get("project_id"), 120),
                instruction=context.get("message") or "",
            )
            if args.get("async") is True:
                created_slot = next(
                    (
                        item
                        for item in project.get("slots") or []
                        if item.get("slot_key") == slot_key
                    ),
                    None,
                )
                job_id = _text((created_slot or {}).get("job_id"), 120)
                _remember_agent_generation({
                    "owner_id": owner_id,
                    "task_id": _text(payload.get("_assist_task_id"), 80),
                    "kind": "slot",
                    "job_id": job_id,
                    "project_id": project["id"],
                    "slot_key": slot_key,
                    "status": _text((created_slot or {}).get("status"), 24) or "queued",
                })
                return {
                    "ok": True,
                    "accepted": True,
                    "pending": True,
                    "kind": "slot",
                    "project_id": project["id"],
                    "slot_key": slot_key,
                    "job_id": job_id,
                    "status": _text((created_slot or {}).get("status"), 24) or "queued",
                }
            if cancel_check and cancel_check():
                created_slot = next(
                    (
                        item
                        for item in project.get("slots") or []
                        if item.get("slot_key") == slot_key and item.get("job_id")
                    ),
                    None,
                )
                if created_slot:
                    try:
                        image_studio.cancel_job(created_slot["job_id"], owner_id)
                    except image_studio.ImageStudioError:
                        pass
                raise image_studio.ImageStudioError(
                    "已停止生成。",
                    "IMAGE_ECOM_AI_CANCELLED",
                )
            project, slot = _wait_for_agent_project_slot(
                owner_id,
                project["id"],
                slot_key,
                cancel_check=cancel_check,
                progress=progress,
            )
        except image_studio.ImageStudioError as exc:
            return {"ok": False, "error": _text(str(exc), 500), "code": exc.code}
        if project is None or slot is None:
            return {"ok": False, "error": "套图槽位生成后无法读取结果。"}
        artifact = _agent_slot_artifact(project, slot, slot_key)
        context.setdefault("artifacts", []).append(artifact)
        if progress:
            progress(
                "file_output",
                "槽位图片生成完成" if slot.get("assets") else "槽位图片生成失败",
                {
                    "tool": "generate_slot",
                    "slot_key": slot_key,
                    "artifact": artifact,
                },
            )
        if slot.get("status") != "completed":
            return {
                "ok": False,
                "project_id": project["id"],
                "slot_key": slot_key,
                "job_id": slot.get("job_id") or "",
                "status": slot.get("status") or "",
                "error": slot.get("error_message") or "套图任务已创建，结果会继续更新。",
                "artifact": artifact,
            }
        return {
            "ok": True,
            "project_id": project["id"],
            "slot_key": slot_key,
            "job_id": slot.get("job_id") or "",
            "status": slot.get("status") or "",
            "assets": slot.get("assets") or [],
            "artifact": artifact,
        }
    return {"ok": False, "error": f"未知工具：{name}"}


def execute_pi_tool(payload: dict) -> dict:
    """供 Pi Agent sidecar 调用的受控工具入口。"""
    if not isinstance(payload, dict):
        return {"ok": False, "error": "工具参数无效。"}
    name = _text(payload.get("tool_name") or payload.get("name"), 80)
    if name not in {"get_template", "generate_image", "generate_slot", "generation_status"}:
        return {"ok": False, "error": f"不允许调用工具：{name or '空'}"}
    try:
        owner_id = int(payload.get("owner_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "工具调用缺少有效用户。"}
    if owner_id <= 0:
        return {"ok": False, "error": "工具调用缺少有效用户。"}
    raw_context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    context = dict(raw_context)
    context["payload"] = (
        dict(context.get("payload"))
        if isinstance(context.get("payload"), dict)
        else {}
    )
    context["current_slots"] = [
        item for item in context.get("current_slots") or []
        if isinstance(item, dict)
    ]
    context["enabled_template_ids"] = set(
        _text_list(context.get("enabled_template_ids"), 200, 80)
    )
    context["project_id"] = _text(context.get("project_id"), 120)
    context["message"] = _text(context.get("message"), ECOM_CHAT_MESSAGE_MAX)
    arguments = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
    try:
        if name == "generation_status":
            return _agent_generation_status(owner_id, arguments, context)
        return _execute_ecom_agent_tool(
            owner_id,
            name,
            json.dumps(arguments, ensure_ascii=False),
            context,
        )
    except image_studio.ImageStudioError as exc:
        return {"ok": False, "error": _text(str(exc), 500), "code": exc.code}


_ECOMMERCE_AGENT_KEYWORDS = (
    "电商", "商品", "产品", "主图", "白底", "详情页", "详情图", "卖点",
    "套图", "槽位", "电商模板", "商品模板", "平铺图", "flat-lay", "flat lay",
    "海报", "banner", "小红书", "社媒", "社交媒体", "ugc", "买家秀",
    "模特展示", "礼盒", "包装设计", "创意概念", "尺寸规格", "规格图",
    "爆炸图", "多角度", "角度网格", "杂志封面", "季节活动", "季节主题",
    "campaign", "促销图", "营销图", "信息图", "场景图", "商品识别",
    "商品资料", "listing", "ecommerce", "e-commerce", "product photo",
    "product image", "product photography", "packshot", "main image",
    "detail page", "hero image", "amazon", "temu", "shopify",
)

_CREATIVE_SMALLTALK_PATTERN = re.compile(
    r"^(你好|您好|嗨|哈喽|hello|hi|hey|在吗|谢谢|感谢|辛苦(?:了)?|"
    r"你能做什么|你会什么|怎么用|帮助|help)[\s,，。.!！?？~～]*$",
    re.IGNORECASE,
)

_ECOMMERCE_AGENT_CONTEXT_TERMS = (
    "第一张", "第二张", "第三张", "第四张", "第五张", "槽位", "套图",
    "画面", "构图", "标题", "卖点", "文案", "风格", "配色", "背景",
    "镜头", "光线", "版式", "文字", "重做", "重新生成", "修改",
)

_NEGATED_AGENT_CLAUSE = re.compile(
    r"(?:不要|不用|别按|别用|不是|不做|无需|不需要)[^，。,.!?！？\n]{0,40}",
    re.IGNORECASE,
)
_CREATIVE_ROUTE_OVERRIDE = re.compile(
    r"普通生图|自由生图|纯生图|自由创作|艺术照|插画|水彩|油画|动漫|二次元",
    re.IGNORECASE,
)
_STRONG_ECOMMERCE_ROUTE_TERMS = (
    "电商", "商品", "产品", "主图", "白底", "详情页", "详情图", "卖点",
    "套图", "槽位", "电商模板", "商品模板", "商品识别", "商品资料",
    "listing", "ecommerce", "e-commerce", "product photo", "product image",
    "product photography", "packshot", "main image", "detail page",
    "hero image", "amazon", "temu", "shopify",
)


def _is_ecommerce_agent_message(message: str, payload: Optional[dict] = None) -> bool:
    normalized = _NEGATED_AGENT_CLAUSE.sub(" ", message).casefold()
    creative_override = bool(_CREATIVE_ROUTE_OVERRIDE.search(normalized))
    if any(keyword in normalized for keyword in _STRONG_ECOMMERCE_ROUTE_TERMS):
        return True
    if not creative_override and any(
        keyword in normalized
        for keyword in _ECOMMERCE_AGENT_KEYWORDS
        if keyword not in _STRONG_ECOMMERCE_ROUTE_TERMS
    ):
        return True
    if not isinstance(payload, dict):
        return False
    product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    active_project = payload.get("active_project") if isinstance(payload.get("active_project"), dict) else {}
    has_ecom_context = bool(
        payload.get("slots")
        or _text(payload.get("product_name") or product.get("name"), 160)
        or _text(active_project.get("id") or payload.get("project_id"), 120)
    )
    return has_ecom_context and not creative_override and any(
        term in normalized for term in _ECOMMERCE_AGENT_CONTEXT_TERMS
    )


def _creative_size_from_message(message: str) -> str:
    ratio = re.search(r"(?<![\d:])(1:1|3:4|4:3|16:9|9:16|2:3|3:2)(?![\d:])", message)
    if ratio:
        return ratio.group(1)
    pixels = re.search(r"(?<!\d)(\d{3,5})\s*[xX×]\s*(\d{3,5})(?!\d)", message)
    if pixels:
        return f"{int(pixels.group(1))}x{int(pixels.group(2))}"
    return ""


def _creative_presentation(artifact: Optional[dict]) -> dict:
    return {
        "visual_brief": {
            "product_name": "",
            "description": "",
            "visual_direction": "",
            "palette": [],
            "color_temperature": "",
            "lighting": "",
            "background": "",
            "camera": "",
        },
        "conversion_driver": "visual",
        "conversion_driver_reason": "",
        "assumptions": [],
        "plan": [],
        "results": [artifact] if artifact else [],
    }


def _normalized_reference_aliases(payload: dict, references: list[str]) -> list[dict]:
    raw_items = payload.get("reference_aliases") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        return []
    reference_indexes = {reference: index for index, reference in enumerate(references)}
    aliases: list[dict] = []
    seen_tokens: set[str] = set()
    for item in raw_items[:image_studio.IMAGE_REFERENCE_MAX]:
        if not isinstance(item, dict):
            continue
        token = _text(item.get("token") or item.get("alias"), 32)
        reference_id = _text(item.get("reference_id") or item.get("referenceId"), 120)
        if (
            not re.fullmatch(r"@图片\d{1,2}", token)
            or token in seen_tokens
            or reference_id not in reference_indexes
        ):
            continue
        seen_tokens.add(token)
        aliases.append({
            "token": token,
            "reference_id": reference_id,
            "image": reference_indexes[reference_id] + 1,
        })
    return aliases


def _resolve_reference_alias_text(
    message: str,
    aliases: list[dict],
) -> str:
    if not aliases:
        return message
    alias_map = {item["token"]: item["image"] for item in aliases}
    return re.sub(
        r"@图片\d{1,2}",
        lambda match: f"参考图{alias_map[match.group(0)]}" if match.group(0) in alias_map else match.group(0),
        message,
    )


def _assist_creative_chat(
    owner_id: int,
    payload: dict,
    *,
    progress: Optional[Callable[[str, str, dict], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    started = time.monotonic()
    message = _text(payload.get("message"), ECOM_CHAT_MESSAGE_MAX)
    if _CREATIVE_SMALLTALK_PATTERN.match(message):
        if re.search(r"怎么用|你能做什么|你会什么|帮助|help", message, re.IGNORECASE):
            reply = "输入提示词直接生成图片。提到电商、主图、详情页、套图或模板时，会自动调用电商生图能力。"
        else:
            reply = "你好，直接输入提示词就能生成图片。"
        return {
            "mode": "chat",
            "agent_mode": "creative",
            "reply": reply,
            "product": {},
            "style_lock": {},
            "reason": "",
            "presentation": _creative_presentation(None),
            "trace": [],
            "usage": {},
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }
    references = _text_list(
        payload.get("references"),
        image_studio.IMAGE_REFERENCE_MAX,
        120,
    )
    reference_aliases = _normalized_reference_aliases(payload, references)
    resolved_message = _resolve_reference_alias_text(message, reference_aliases)
    request_payload: dict = {
        "prompt": resolved_message,
        "count": 1,
        "references": references,
    }
    model = _text(payload.get("model"), 160)
    if model:
        request_payload["model"] = model
    quality = _text(payload.get("quality"), 24)
    if quality:
        request_payload["quality"] = quality
    output_format = _text(payload.get("output_format"), 24)
    if output_format:
        request_payload["output_format"] = output_format
    count = payload.get("count")
    if count not in (None, ""):
        request_payload["count"] = count
    size = _text(payload.get("size"), 32) or _creative_size_from_message(message)
    if size:
        request_payload["size"] = size
    if progress:
        progress("generate", "正在生成图片", {
            "route": "image",
            "prompt_length": len(message),
        })
    try:
        job = image_studio.create_job(
            owner_id,
            request_payload,
            request_key=f"agent-creative:{uuid.uuid4().hex}",
            metadata={"agent_mode": "creative"},
        )
        if progress:
            progress("generate", "正在生成图片", {
                "route": "image",
                "job_id": job["id"],
            })
        job = _wait_for_agent_image_job(
            owner_id,
            job["id"],
            cancel_check=cancel_check,
            progress=progress,
        ) or job
    except image_studio.ImageStudioError:
        raise
    if job.get("status") not in {"succeeded", "completed"}:
        raise image_studio.ImageStudioError(
            _text(job.get("error_message"), 500) or "图片生成失败。",
            "IMAGE_CREATIVE_GENERATION_FAILED",
        )
    normalized = image_studio.normalize_request(request_payload)
    artifact = {
        "kind": "standalone",
        "project_id": "",
        "slot_key": "",
        "job_id": job["id"],
        "status": job.get("status") or "succeeded",
        "assets": job.get("assets") or [],
        "error": "",
        "title": "自由生图",
        "template_id": "creative",
        "template_name": "自由生图",
        "variant": "",
        "model": _text(job.get("model") or normalized.get("model"), 200),
        "size": normalized["size"],
        "quality": normalized["quality"],
        "output_format": normalized["output_format"],
        "prompt": normalized["prompt"],
        "negative_prompt": normalized["negative_prompt"],
    }
    if progress:
        progress("file_output", "图片生成完成", {
            "tool": "creative_image",
            "artifact": artifact,
        })
    return {
        "mode": "chat",
        "agent_mode": "creative",
        "reply": "图片已生成。",
        "product": {},
        "style_lock": {},
        "reason": "",
        "generated_results": [artifact],
        "presentation": _creative_presentation(artifact),
        "trace": [{
            "id": job["id"],
            "name": "generate_image",
            "status": "done",
            "detail": "自由生图",
        }],
        "usage": {},
        "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
    }


def optimize_agent_prompt(owner_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("提示词优化参数无效。", "IMAGE_ECOM_PROMPT_OPTIMIZE_INVALID")
    prompt = _text(payload.get("prompt"), ECOM_CHAT_MESSAGE_MAX)
    if not prompt:
        raise image_studio.ImageStudioError("请输入要优化的提示词。", "IMAGE_ECOM_PROMPT_REQUIRED")
    prompt = re.sub(
        r"(?:[,，;；]\s*)?(?:底部\s*|bottom\s*)?"
        r"(?:Shop Now|Buy Now|CTA button|CTA|立即购买|马上抢购|购买按钮)",
        "",
        prompt,
        flags=re.IGNORECASE,
    ).strip(" ,，;；")
    if not prompt:
        raise image_studio.ImageStudioError("请输入要优化的提示词。", "IMAGE_ECOM_PROMPT_REQUIRED")
    mode = _text(payload.get("mode"), 24) or "image"
    if mode not in {"image", "auto", "ecommerce"}:
        mode = "image"
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, channel = _assistant_state(session, settings)
        if not assistant["configured"] or channel is None:
            raise image_studio.ImageStudioError(assistant["reason"], "IMAGE_ECOM_AI_UNAVAILABLE")
        channel_payload = _assistant_channel_payload(channel)
    if channel_payload.get("provider") == "fake":
        optimized = f"{prompt}，主体清晰，构图完整，光线自然，细节丰富，高画质。"
    else:
        system_content = (
            "你负责优化图片生成提示词。保留用户的原始意图、主体和限制，补充主体细节、"
            "构图、镜头、光线、材质、背景和清晰度，使提示词可直接交给生图模型。"
            "只输出优化后的提示词正文，不解释，不加 Markdown。"
            "不要生成 CTA、Shop Now、立即购买、购买按钮、虚构认证或伪造参数。"
        )
        if mode == "ecommerce":
            system_content += (
                "这是电商生图：保持商品身份一致，画面留白清楚，若有文字则自然易读；"
                "禁止 CTA、Shop Now、购买按钮以及没有提供依据的规格、认证和功效。"
            )
        optimized = _sanitize_creative_prompt(
            _assistant_chat(
                channel_payload,
                settings,
                [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=900,
                model_override=assistant.get("model") or None,
            ),
            max_length=ECOM_CHAT_MESSAGE_MAX,
        )
        if not optimized:
            raise image_studio.ImageStudioError(
                "策划模型没有返回可用的提示词。",
                "IMAGE_ECOM_AI_INVALID_RESPONSE",
            )
    optimized = _sanitize_creative_prompt(optimized, max_length=ECOM_CHAT_MESSAGE_MAX)
    if not optimized:
        raise image_studio.ImageStudioError(
            "策划模型没有返回可用的提示词。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return {"prompt": optimized}


def assist_project(
    owner_id: int,
    payload: dict,
    *,
    progress: Optional[Callable[[str, str, dict], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("AI 策划参数无效。", "IMAGE_ECOM_AI_INVALID")
    def ensure_not_cancelled() -> None:
        if cancel_check and cancel_check():
            raise image_studio.ImageStudioError(
                "已停止生成。",
                "IMAGE_ECOM_AI_CANCELLED",
            )

    ensure_not_cancelled()
    mode = _text(payload.get("mode"), 24) or "analyze"
    if mode not in {"analyze", "plan", "chat"}:
        raise image_studio.ImageStudioError("AI 策划操作无效。", "IMAGE_ECOM_AI_ACTION_INVALID")
    if mode == "chat":
        chat_message = _text(payload.get("message"), ECOM_CHAT_MESSAGE_MAX)
        if not chat_message:
            raise image_studio.ImageStudioError(
                "请输入要调整的内容。",
                "IMAGE_ECOM_AI_MESSAGE_REQUIRED",
            )
        chat_mode = _text(payload.get("chat_mode"), 24) or "auto"
        if chat_mode not in {"auto", "image", "ecommerce"}:
            chat_mode = "auto"
        if chat_mode == "image" or (
            chat_mode == "auto" and not _is_ecommerce_agent_message(chat_message, payload)
        ):
            return _assist_creative_chat(
                owner_id,
                payload,
                progress=progress,
                cancel_check=cancel_check,
            )
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, channel = _assistant_state(session, settings)
        if not assistant["configured"] or channel is None:
            raise image_studio.ImageStudioError(assistant["reason"], "IMAGE_ECOM_AI_UNAVAILABLE")
        channel_payload = _assistant_channel_payload(channel)
        vision_channel, vision_model = _vision_route(session, settings, channel)
        vision_channel_payload = (
            channel_payload
            if vision_channel is channel
            else _assistant_channel_payload(vision_channel)
        )
        vision_settings = {**settings, "vision_model": vision_model}
    if progress:
        progress("prepare", "准备 AI 渠道", {"provider": channel_payload.get("provider") or ""})
    references = list(dict.fromkeys(
        _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    ))
    reference_aliases = _normalized_reference_aliases(payload, references)
    enabled_template_ids = set(_templates()) - set(settings["disabled_template_ids"])
    raw_style = payload.get("style_lock") if isinstance(payload.get("style_lock"), dict) else {}
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    platform = _text(payload.get("platform"), 40) or "通用电商"
    copy_language = _resolve_copy_language(
        payload.get("copy_language") or raw_product.get("copy_language"),
        platform,
    )
    text_render_mode = _text(
        payload.get("text_render_mode") or raw_product.get("text_render_mode"),
        16,
    ) or "ai"
    if text_render_mode not in TEXT_RENDER_MODES:
        text_render_mode = "ai"
    language_instruction = {
        "en": "所有 slots[].copy 中可直接出现在图片中的 marketing copy（headline、subtitle、selling_points、usage_steps、labels）必须使用自然、简洁的英文；不要输出中文图片文案。",
        "zh": "所有 slots[].copy 中可直接出现在图片中的 marketing copy 使用简洁自然的简体中文。",
        "none": "图片不显示任何文字，slots[].copy 中的文字字段保持为空字符串或空数组。",
    }[copy_language]
    brand_colors = [
        color
        for item in _text_list(
            (payload.get("product") if isinstance(payload.get("product"), dict) else {}).get("brand_colors")
            or raw_style.get("palette"),
            8,
            16,
        )
        if (color := _normalize_hex(item))
    ]
    style_lock = _normalize_style_lock(raw_style, brand_colors)
    requested_driver = _normalize_conversion_driver(
        payload.get("conversion_driver")
        or raw_product.get("conversion_driver")
        or "auto"
    )
    if mode == "chat":
        message = _text(payload.get("message"), ECOM_CHAT_MESSAGE_MAX)
        product_context_id = _normalize_product_context_id(
            payload.get("product_context_id") or payload.get("productContextId")
        )
        if not message:
            raise image_studio.ImageStudioError("请输入要调整的内容。", "IMAGE_ECOM_AI_MESSAGE_REQUIRED")
        if channel_payload["provider"] != "fake" and not pi_agent.available():
            raise image_studio.ImageStudioError(
                "Pi Agent 服务尚未配置，请检查 PI_AGENT_URL 和 PI_AGENT_TOKEN。",
                "IMAGE_ECOM_PI_UNAVAILABLE",
            )
        chat_started = time.monotonic()
        chat_usage: dict = {}
        chat_capabilities: dict = {}
        vision_analysis = ""
        vision_trace: Optional[dict] = None

        def attach_chat_stats(plan_result: dict) -> dict:
            trace = list(plan_result.get("trace") or [])
            if vision_trace:
                trace = [vision_trace, *trace]
            plan_result["trace"] = trace
            plan_result["usage"] = dict(chat_usage)
            plan_result["duration_ms"] = max(0, int((time.monotonic() - chat_started) * 1000))
            _record_assistant_capabilities(chat_capabilities)
            return plan_result

        current_slots = [
            item for item in (payload.get("slots") if isinstance(payload.get("slots"), list) else [])
            if isinstance(item, dict)
        ]
        current_product_name = _text(payload.get("product_name") or raw_product.get("name"), 160)
        standalone_request = bool(re.search(
            r"生成|出图|画一|画张|帮我画|直接画|设计一张|制作.{0,12}(图|海报|插画|封面)",
            message,
        ))
        product_placeholder = ""
        if not current_product_name:
            product_placeholder = "独立单图" if standalone_request else "对话"
        current_product = _normalize_product(
            {**payload, "product_name": current_product_name or product_placeholder},
            style_lock,
            copy_language,
            text_render_mode,
        )
        if not current_product_name:
            current_product["name"] = ""
        current_driver = (
            requested_driver
            if requested_driver != "auto"
            else _resolve_conversion_driver(payload, current_product)["key"]
        )
        current_reference_states = _normalize_reference_states(
            payload.get("reference_states"),
            len(references),
        )
        current_missing_info = _missing_information(
            current_product,
            _text(payload.get("category"), 80),
            current_slots or None,
        )
        current_reference_views = _normalize_reference_views(payload.get("reference_views"))
        result_context = (
            payload.get("result_context")
            if isinstance(payload.get("result_context"), dict)
            else {}
        )
        result_asset_ids = _text_list(result_context.get("asset_ids"), 4, 120)
        result_context_text = (
            "最近一次生成结果（用户说刚才那张、这张图时优先指代它）："
            + json.dumps({
                "slot_key": _text(result_context.get("slot_key"), 120),
                "title": _text(result_context.get("title"), 160),
                "status": _text(result_context.get("status"), 40),
                "quality": result_context.get("quality")
                if isinstance(result_context.get("quality"), dict)
                else None,
            }, ensure_ascii=False)
            + "\n"
            if result_context else ""
        )
        active_project = (
            payload.get("active_project")
            if isinstance(payload.get("active_project"), dict)
            else {}
        )
        summary_project_id = _text(
            active_project.get("id") or payload.get("project_id"),
            120,
        )
        full_history = _normalize_chat_history(payload.get("conversation"))
        if product_context_id:
            full_history = [
                item for item in full_history
                if item.get("productContextId") == product_context_id
            ]
        summary_state = _load_chat_summary_state(
            owner_id,
            summary_project_id,
            product_context_id,
        )
        summary_text = summary_state["summary"]
        summary_count = summary_state["count"]
        summary_anchor = summary_state.get("anchor") or ""
        summary_anchor_lost = False
        if summary_count > len(full_history):
            summary_text, summary_count, summary_anchor = "", 0, ""
        elif summary_count > 0 and summary_text:
            expected_anchor = _chat_history_anchor(full_history[summary_count - 1])
            if summary_anchor and expected_anchor == summary_anchor:
                pass
            elif summary_anchor:
                matching_index = next(
                    (
                        index for index in range(summary_count - 2, -1, -1)
                        if _chat_history_anchor(full_history[index]) == summary_anchor
                    ),
                    -1,
                )
                if matching_index >= 0:
                    summary_count = matching_index + 1
                else:
                    summary_count = 0
                    summary_anchor_lost = True
        cutoff = max(0, len(full_history) - ECOM_CHAT_ACTIVE_WINDOW)
        should_summarize = (
            cutoff > 0
            and (
                (not summary_text)
                or summary_anchor_lost
                or cutoff - summary_count >= ECOM_CHAT_SUMMARY_BATCH
            )
        )
        if should_summarize:
            pending_summary_messages = full_history[summary_count:cutoff]
            if pending_summary_messages:
                if progress:
                    progress("summary", "压缩较早对话", {
                        "from": summary_count,
                        "to": cutoff,
                    })
                if channel_payload.get("provider") == "fake":
                    summary_text = _fallback_chat_summary(
                        summary_text,
                        pending_summary_messages,
                    )
                else:
                    summary_text = _summarize_chat_messages(
                        channel_payload,
                        settings,
                        pending_summary_messages,
                        summary_text,
                        cancel_check,
                    )
                summary_count = cutoff
                summary_anchor = _chat_history_anchor(full_history[cutoff - 1])
                _save_chat_summary_state(
                    owner_id,
                    summary_project_id,
                    summary_text,
                    summary_count,
                    summary_anchor,
                    product_context_id,
                )
        ensure_not_cancelled()
        history = [
            {
                "role": item["role"],
                "content": _text(item.get("content"), ECOM_CHAT_HISTORY_ITEM_MAX),
            }
            for item in full_history[summary_count:]
            if item.get("role") in {"user", "assistant"}
            and _text(item.get("content"), ECOM_CHAT_HISTORY_ITEM_MAX)
        ][-ECOM_CHAT_ACTIVE_WINDOW:]
        template_quality_hints = quality_learning_hints().get("templates") or {}
        dynamic_structure_hints = _assistant_dynamic_structure_hints(template_quality_hints)
        chat_packages = _effective_packages(settings)
        template_directory = _assistant_template_directory(
            enabled_template_ids,
            payload.get("category") or "",
            template_quality_hints,
            compact=True,
        )
        package_directory = _assistant_package_directory(enabled_template_ids, chat_packages)
        platform_profile = _platform_profile(settings, platform)
        current_plan = {
            "title": _text(payload.get("title"), 160),
            "package_key": _text(payload.get("package_key"), 64) or settings["default_package_key"],
            "product": current_product,
            "style_lock": style_lock,
            "conversion_driver": current_driver,
            "reference_states": current_reference_states,
            "missing_info": current_missing_info,
            "copy_language": copy_language,
            "slots": current_slots,
            "project_progress": (
                payload.get("active_project")
                if isinstance(payload.get("active_project"), dict)
                else None
            ),
            "reference_images": [
                {"id": reference, "index": index + 1}
                for index, reference in enumerate(references)
            ],
        }
        if channel_payload["provider"] != "fake":
            vision_analysis, vision_trace = _vision_analyze_chat_inputs(
                owner_id,
                references,
                result_asset_ids,
                vision_channel_payload,
                vision_settings,
                progress=progress,
                cancel_check=cancel_check,
                usage_sink=chat_usage,
                capabilities_sink=chat_capabilities,
            )
        pi_runtime_context = "\n".join(
            part for part in (
                "本轮运行上下文：",
                f"当前商品上下文：{product_context_id or '默认'}",
                "只允许将当前商品资料、当前参考图和本轮结果作为商品身份依据；较早商品上下文中的身份、参考图和生成结果不得复用。",
                f"目标平台：{platform}",
                f"平台配置：{json.dumps(platform_profile, ensure_ascii=False)}",
                f"类目：{_text(payload.get('category'), 120) or '未指定'}",
                f"图片文案语言：{copy_language}",
                f"图片文字方式：{text_render_mode}",
                f"待确认信息：{json.dumps(current_missing_info, ensure_ascii=False)}",
                f"当前方案：{json.dumps(current_plan, ensure_ascii=False)}",
                (
                    f"本轮引用标记映射：{json.dumps(reference_aliases, ensure_ascii=False)}"
                    if reference_aliases else ""
                ),
                f"参考图与生成结果视觉分析：{vision_analysis or '当前没有可用的图片视觉分析。'}",
                result_context_text.strip(),
                f"较早对话摘要：{summary_text or '无'}",
                f"可用模板目录：\n{template_directory}",
                f"可用起始方案：\n{package_directory}",
                (
                    f"历史动态结构经验：\n{dynamic_structure_hints}"
                    if dynamic_structure_hints else ""
                ),
            )
            if part
        )
        if progress:
            progress("chat", "更新套图方案", {
                "tool": "assistant_chat",
                "operation": "plan_revision",
                "slot_count": len(current_slots),
                "template_count": len(enabled_template_ids),
            })
        if channel_payload["provider"] == "fake":
            raw = _fake_assistant_chat_result(payload)
            agent_reply = ""
            agent_artifacts: list[dict] = []
            agent_generation_attempted = False
            agent_traces: list[dict] = []
        else:
            if progress:
                progress("agent", "Pi Agent 正在规划", {
                    "tool": "pi_agent",
                    "runtime": "pi",
                })
            pi_result = pi_agent.run_agent(
                owner_id,
                payload,
                settings,
                channel_payload,
                current_slots=current_slots,
                enabled_template_ids=enabled_template_ids,
                project_id=_text(payload.get("active_project", {}).get("id") or payload.get("project_id"), 120)
                if isinstance(payload.get("active_project"), dict)
                else _text(payload.get("project_id"), 120),
                message=message,
                vision_analysis=vision_analysis,
                runtime_context=pi_runtime_context,
                conversation=history,
                progress=progress,
                cancel_check=cancel_check,
            )
            raw = pi_result.get("plan") if isinstance(pi_result.get("plan"), dict) else {}
            agent_reply = _text(pi_result.get("reply"), ECOM_CHAT_AGENT_REPLY_MAX)
            agent_artifacts = [
                item for item in pi_result.get("artifacts") or []
                if isinstance(item, dict)
            ]
            agent_traces = [
                item for item in pi_result.get("trace") or []
                if isinstance(item, dict)
            ]
            agent_generation_attempted = bool(agent_artifacts) or any(
                item.get("name") in {"generate_image", "generate_slot"}
                for item in agent_traces
            )
            _merge_assistant_usage(chat_usage, pi_result.get("usage") or {})
            chat_capabilities["tools"] = True
            chat_capabilities["stream"] = True
        ensure_not_cancelled()
        if not isinstance(raw, dict):
            raw = {}
        if not raw:
            plan = {
                "mode": "chat",
                "reply": agent_reply or "好的。",
                "title": _text(payload.get("title"), 160),
                "package_key": _text(payload.get("package_key"), 64) or settings["default_package_key"],
                "product": current_product,
                "style_lock": style_lock,
                "conversion_driver": current_driver,
                "reference_states": current_reference_states,
                "reference_views": current_reference_views,
                "slots": current_slots,
                "generate_slot_key": "",
                "standalone": None,
                "missing_info": _missing_information(
                    current_product,
                    payload.get("category") or "",
                    current_slots,
                ),
            }
            if agent_artifacts:
                plan["generated_results"] = agent_artifacts
            elif agent_generation_attempted:
                plan["generation_attempted"] = True
            plan["trace"] = agent_traces
            plan["presentation"] = _assistant_presentation(
                payload,
                plan,
                agent_artifacts,
            )
            return attach_chat_stats(plan)
        if not isinstance(raw.get("slots"), list) or not raw["slots"]:
            raw["slots"] = current_slots
        if not raw.get("package_key"):
            raw["package_key"] = payload.get("package_key") or settings["default_package_key"]
        if not raw.get("title"):
            raw["title"] = payload.get("title") or ""
        if not raw.get("conversion_driver"):
            raw["conversion_driver"] = current_driver
        if not raw.get("reference_states"):
            raw["reference_states"] = current_reference_states
        normalize_payload = {
            **payload,
            "mode": "chat",
            "conversion_driver": "auto",
        }
        plan = _normalize_assistant_plan(
            normalize_payload,
            raw,
            settings,
            enabled_template_ids,
        )
        plan["mode"] = "chat"
        plan["reply"] = (
            agent_reply
            or _text(raw.get("reply"), ECOM_CHAT_AGENT_REPLY_MAX)
            or "已更新套图方案。"
        )
        plan["trace"] = agent_traces
        valid_slot_keys = {
            _text(item.get("slot_key"), 120)
            for item in (plan.get("slots") or [])
            if isinstance(item, dict) and _text(item.get("slot_key"), 120)
        }
        standalone = _normalize_standalone_plan(raw.get("standalone"))
        generate_slot_key = _text(raw.get("generate_slot_key"), 120)
        if agent_artifacts or agent_generation_attempted:
            standalone = None
            generate_slot_key = ""
            if agent_artifacts:
                plan["generated_results"] = agent_artifacts
            else:
                plan["generation_attempted"] = True
        elif standalone:
            generate_slot_key = ""
        elif generate_slot_key not in valid_slot_keys:
            generate_slot_key = _chat_generate_slot_key(
                message,
                plan.get("slots") or [],
                payload.get("active_project") if isinstance(payload.get("active_project"), dict) else None,
            )
        plan["generate_slot_key"] = generate_slot_key if generate_slot_key in valid_slot_keys else ""
        plan["standalone"] = standalone
        plan["reference_views"] = current_reference_views
        plan["missing_info"] = _missing_information(
            plan.get("product") if isinstance(plan.get("product"), dict) else {},
            payload.get("category") or "",
            plan.get("slots") or [],
        )
        if progress:
            progress("compile", "整理槽位与 Prompt", {
                "event": "slots_compiled",
                "slot_count": len(plan.get("slots") or []),
                "generate_slot_key": plan.get("generate_slot_key") or "",
            })
        plan["presentation"] = _assistant_presentation(
            payload,
            plan,
            agent_artifacts,
        )
        return attach_chat_stats(plan)
    if mode == "analyze":
        image_urls = _vision_image_urls(owner_id, references)
        messages = [
            {
                "role": "system",
                "content": (
                    "你是资深电商视觉策划。只输出一个可解析的 JSON 对象，不要输出 Markdown 或解释文字。"
                    "根据参考图识别真实可见的信息；无法确认的规格、材质、认证、数据或价格必须留空，绝不编造。"
                    "颜色使用 #RRGGBB 十六进制。输出保持精炼，避免重复描述和空泛长句。"
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "分析这些商品参考图，并按以下结构返回："
                            '{"title":"","product":{"name":"","description":"","material":"","selling_points":[""],'
                            '"brand_colors":["#FFFFFF"],"dimensions":"","headline":"","subtitle":"",'
                            '"price":"","usage_steps":"","target_audience":"","usage_scenario":"","brand_restrictions":"",'
                            '"before_state":"","after_state":""},"style_lock":{"palette":["#FFFFFF"],"lighting":"","background":"",'
                            '"visual_direction":"","color_temperature":"","typography":"","layout_system":"","icon_system":"",'
                            '"product_presentation":"","camera":"","negative":""},"conversion_driver":"visual|pain|emotion",'
                            '"reference_views":["front"],"reference_states":[{"key":"unfolded","label":"","description":"",'
                            '"reference_indexes":[1]}],"reason":""}。'
                            "title 是中文项目名称，使用「商品名称 · 电商套图」的简洁格式。"
                            "返回结果中的 product 是给用户检查和修改的商品资料，name、description、material、selling_points、dimensions、"
                            "headline、subtitle、price、usage_steps 必须全部使用简体中文，不要按平台翻译成英文；reason 也使用简体中文。"
                            "target_audience、usage_scenario、brand_restrictions、before_state、after_state 仅在图片或输入中能确认时填写，无法确认时留空并加入 missing_info。"
                            "卖点返回 3–5 条，措辞简短；usage_steps 返回 3–4 条具体操作步骤，每行一步，不要用安全免责声明代替步骤；"
                            "brand_colors 返回 3–4 个 #RRGGBB，至少包含一个深色文字色和一个与商品协调的强调色，不要只返回灰阶配色；"
                            "不要输出 CTA 或 Shop Now 按钮文案；文案简洁、具体、可直接用于电商图片；不要加书名号或引号。"
                            "conversion_driver 只能是 visual、pain、emotion：视觉驱动用于外观/质感/场景决策，"
                            "痛点驱动用于效率/防护/问题解决，情感价值用于礼赠/氛围/身份或情绪回报。"
                            "reference_views 只填写参考图中真实可见的 front、side、top、rear、low、macro、scene、model，不要猜测未展示的视角。"
                            "reference_states 用来记录同一张参考图里明确出现的不同商品形态或配置，例如展开/折叠、开盖/合盖；"
                            "只有一张图中确实同时展示多个不同形态时才输出，单个商品只有不同拍摄角度时不要拆成多个状态。"
                            "key 用简短英文小写标识，label 用简体中文，reference_indexes 填从 1 开始的参考图序号；无法确认则返回空数组。"
                            "已有资料作为约束，不要与其明显冲突。\n"
                            f"已有资料：{json.dumps({k: payload.get(k) for k in ('product_name', 'platform', 'category', 'description') if payload.get(k)}, ensure_ascii=False)}"
                        ),
                    },
                    *[
                        {"type": "image_url", "image_url": {"url": image_url, "detail": "high"}}
                        for image_url in image_urls
                    ],
                ],
            },
        ]
        if progress:
            progress("analyze", "分析商品参考图", {
                "tool": "vision_analyze",
                "reference_count": len(references),
            })
        if channel_payload["provider"] == "fake":
            raw = _fake_assistant_result(mode, payload, settings)
        else:
            raw = _extract_json_object(_assistant_chat(
                vision_channel_payload,
                vision_settings,
                messages,
                max_tokens=ECOM_AI_ANALYZE_MAX_TOKENS,
                model_override=vision_model,
            ))
        final_style = _normalize_style_lock(
            _merge_style_input(payload, raw.get("style_lock")),
            brand_colors,
        )
        merged_product = _merge_product_input(payload, raw.get("product"))
        if not _text(merged_product.get("name"), 160):
            raise image_studio.ImageStudioError(
                "识别结果缺少商品名称，请补充文字资料后重试。",
                "IMAGE_ECOM_AI_INVALID_RESPONSE",
            )
        product = _normalize_product(
            {
                **payload,
                "product_name": merged_product.get("name"),
                "product": merged_product,
            },
            final_style,
            "zh",
            text_render_mode,
        )
        suggested_driver = _normalize_conversion_driver(raw.get("conversion_driver"))
        if requested_driver != "auto":
            driver_info = {
                "key": requested_driver,
                "source": "manual",
                "reason": "已手动指定",
            }
        elif suggested_driver != "auto":
            driver_info = {
                "key": suggested_driver,
                "source": "analyze",
                "reason": "根据参考图识别",
            }
        else:
            driver_info = _resolve_conversion_driver(payload, product)
        reference_views = _normalize_reference_views(raw.get("reference_views"))
        reference_states = _normalize_reference_states(
            raw.get("reference_states"),
            len(references),
        )
        if progress:
            progress("compile", "整理商品资料", {
                "event": "product_normalized",
                "product_name": product.get("name") or "",
            })
        return {
            "mode": "analyze",
            "title": _chinese_project_title(raw.get("title"), product["name"]),
            "product": product,
            "style_lock": final_style,
            "conversion_driver": driver_info["key"],
            "conversion_driver_source": driver_info["source"],
            "conversion_driver_reason": driver_info.get("reason", ""),
            "reference_views": reference_views,
            "reference_states": reference_states,
            "reason": _text(raw.get("reason"), 500) or "已根据商品参考图整理资料与视觉风格。",
            "missing_info": _missing_information(product, payload.get("category") or ""),
        }

    product_input = {
        **payload,
        "product_name": payload.get("product_name") or raw_product.get("name"),
    }
    planning_product = _normalize_product(product_input, style_lock, "zh")
    planning_driver = requested_driver if requested_driver != "auto" else _resolve_conversion_driver(payload, planning_product)["key"]
    packages = _effective_packages(settings)
    template_quality_hints = quality_learning_hints().get("templates") or {}
    dynamic_structure_hints = _assistant_dynamic_structure_hints(template_quality_hints)
    reference_states = _normalize_reference_states(
        payload.get("reference_states"),
        len(references),
    )
    blueprint_messages = [
        {
            "role": "system",
            "content": (
                "你是资深电商套图策划。只输出一个可解析的 JSON 对象，不要输出 Markdown 或解释文字。"
                "你的任务是根据商品实际情况先确定整套图要拍什么、用哪些模板和槽位，不写最终生图 Prompt。"
                "不得编造商品规格、认证、价格或性能数据。"
            ),
        },
        {
            "role": "user",
            "content": (
                "为当前商品设计整套电商图片结构。返回结构："
                '{"package_key":"hero|detail|full","slots":[{"slot_key":"","template_id":"","title":"",'
                '"section":"hero|detail|marketing","size":"1:1|3:4|4:3|3:2|2:3|16:9|9:16","variant":"",'
                '"candidate_count":1,"enabled":true,"use_reference":true,"purpose":"",'
                '"template_basis":[""],"structure_spec":{"name":"","purpose":"","image_type":"","required_elements":[""],'
                '"information_elements":[""],"layout":"","composition":"","scene":"","background":"","background_hex":"#FFFFFF",'
                '"lighting":"","props":"","focus":"","visual_direction":"","allowed_camera_angles":["front|side|top|rear|low|macro|scene|model"],'
                '"default_framing":"full|mid|close|macro","framing_flexible":false,'
                '"presentation":"none|poster|comparison|pain-points|infographic|callouts|steps|social|benefits|badges|coverage|dimensions|closing",'
                '"subject_ratio_pct":38,"whitespace_pct":45,'
                '"headline_pt":32,"label_pt":14,"avoid":[""],"quality_rubric":[""],"identity_mode":"same_product|comparison_competitor|multi_component"},'
                '"visual_plan":{"subject_state":"primary","instances":1,"reference_indexes":[1]}}],"reason":""}。'
                "slots 是本次实际生成的完整计划，数量 3–16 个；package_key 只选择起始参考方案。"
                "preferred_package 是用户当前选择的起始方案，可沿用也可按商品适配度替换。"
                "你必须根据商品实际情况重新决定套图结构：可以从模板目录自由选择或替换 template_id、增删槽位、调整顺序，"
                "不要机械保留起始方案里的固定槽位。每个槽位必须给出 slot_key、template_id、title、section、size、purpose。"
                "slot_key 使用 2–80 位小写字母数字连字符下划线；沿用默认角色时可保留 hero-xx/detail-xx，新增槽位用有语义的英文 key。"
                "section 只取 hero、detail、marketing；size 只能选模板允许的常用比例，未指定时主图 1:1、详情页 3:4。"
                "模板目录中的模板是经验库和可复用结构。结构完全匹配时选择现有 template_id 及其合法 variant，structure_spec 留空。"
                f"需要新画面、特殊卖点拆解或组合多个模板时，template_id 固定填写 {DYNAMIC_TEMPLATE_ID}，"
                "在 template_basis 中列出 0–4 个实际参考的模板 ID，并完整填写 structure_spec。"
                "动态结构要解决当前商品独有的表达问题，不得只给模板换名字。"
                "structure_spec.name、purpose、quality_rubric 使用简体中文；image_type、required_elements、information_elements、"
                "layout、composition、scene、background、lighting、props、focus、visual_direction、avoid 使用精炼英文。"
                "required_elements 写必须实际出现在画面中的 1–6 个视觉元素，information_elements 写需要表达的信息组件；"
                "allowed_camera_angles 只取给定枚举，default_framing 只能取 full|mid|close|macro；"
                "presentation 决定文字信息如何组织，纯视觉图填 none，其余按画面目的选择给定枚举；"
                "subject_ratio_pct 取 20–65，whitespace_pct 取 20–60，headline_pt 取 24–48，label_pt 取 10–18。"
                "quality_rubric 写 2–6 条可以直接从成图中判断是否满足的验收标准，不能要求虚构数据、认证或 CTA。"
                "同一套图不要大量重复使用 ai-dynamic，只有现有模板无法准确表达时才创建动态结构。"
                "purpose 用简体中文说明这张图解决什么问题，不要写空泛营销词。"
                "若商品资料给出 reference_states（参考图同时含多个商品形态/配置），"
                "每个槽位先在 visual_plan 中选一个 subject_state，通常不要选 both；"
                "只有多角度网格或明确要求同时展示多个形态时才设 instances 大于 1 或 subject_state=both。"
                "reference_indexes 只填 1 到参考图总数之间的序号，优先挑最能保留该槽位商品状态的参考图。"
                "没有参考图时 reference_indexes 返回空数组，subject_state 用 primary。"
                "conversion_driver 决定槽位顺序：visual 先展示外观、材质、工艺和场景；"
                "pain 按问题/摩擦→解决机制→利益证据→信任→收尾展示推进；"
                "emotion 按情绪钩子→身份/生活向往→商品作为实现方式→社交或礼赠回报推进。"
                "在 slots 数组中按这个推进顺序排列；手动指定的 conversion_driver 不得改写。"
                "同等适配度下，优先选择历史质量为 recommended 或 stable 的模板；watch 模板只有在主题高度匹配时使用。"
                f"商品资料：{json.dumps({'product_name': product_input['product_name'], 'product': raw_product, 'platform': platform, 'category': payload.get('category'), 'copy_language': copy_language, 'brief': payload.get('brief'), 'conversion_driver': planning_driver, 'reference_states': reference_states, 'reference_count': len(references), 'preferred_package': payload.get('package_key') or ''}, ensure_ascii=False)}\n"
                f"起始参考方案：\n{_assistant_package_directory(enabled_template_ids, packages)}\n"
                f"模板目录：\n{_assistant_template_directory(enabled_template_ids, payload.get('category') or '', template_quality_hints)}"
                + (
                    f"\n历史动态结构经验（可作为设计参考，不要求机械复刻）：\n{dynamic_structure_hints}"
                    if dynamic_structure_hints else ""
                )
            ),
        },
    ]
    if channel_payload["provider"] != "fake" and references:
        try:
            plan_image_urls = _vision_image_urls(owner_id, references[:4])
        except image_studio.ImageStudioError as exc:
            plan_image_urls = []
            logger.warning("ecom planning reference images skipped: %s", exc.code)
        if plan_image_urls:
            user_content = blueprint_messages[1].get("content")
            if isinstance(user_content, str):
                blueprint_messages[1]["content"] = [
                    {"type": "text", "text": user_content},
                    *[
                        {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
                        for url in plan_image_urls
                    ],
                ]
    if progress:
        progress("blueprint", "规划套图结构", {
            "tool": "template_directory",
            "template_count": len(enabled_template_ids),
            "reference_count": len(references),
        })
    if channel_payload["provider"] == "fake":
        raw = _fake_assistant_result(mode, payload, settings)
    else:
        blueprint_raw = _assistant_json_object(
            vision_channel_payload,
            vision_settings,
            blueprint_messages,
            max_tokens=ECOM_AI_BLUEPRINT_MAX_TOKENS,
            model_override=vision_model,
            retry_note=(
                "上一次输出的 JSON 无法解析或可能因过长被截断。"
                "请重新返回完整、严格合法的单个 JSON 对象，压缩非关键描述，"
                "槽位保持在 3–16 个内，并确保所有字符串、数组和对象完整闭合，"
                "不要输出 Markdown 代码围栏或解释文字。"
            ),
        )
        blueprint_plan = _normalize_assistant_plan(
            payload,
            blueprint_raw,
            settings,
            enabled_template_ids,
        )
        if progress:
            progress("detail", "生成逐图视觉方案", {
                "tool": "assistant_chat",
                "operation": "visual_director",
                "template_count": len(blueprint_plan.get("slots") or []),
            })
        template_bundle = _planning_template_bundle(
            blueprint_plan["slots"],
            payload.get("category") or "",
        )
        if progress:
            progress("tool", "加载模板", {
                "tool": "get_template",
                "template_ids": list(dict.fromkeys(
                    _text(slot.get("template_id"), 80)
                    for slot in blueprint_plan.get("slots") or []
                    if _text(slot.get("template_id"), 80)
                ))[:16],
                "loaded_count": len(template_bundle),
            })
        detail_blueprints = []
        for slot in blueprint_plan["slots"]:
            profile = _active_slot_profile(slot["slot_key"], slot["template_id"])
            template = _resolve_template_with_structure(
                slot["template_id"],
                slot.get("structure_spec"),
                list(slot.get("template_basis") or []),
                enabled_template_ids,
            ) or {}
            targets = _composition_targets(slot["template_id"], profile, slot["slot_key"])
            structure_spec = template.get("_structure_spec") if isinstance(template.get("_structure_spec"), dict) else {}
            for key in _VISUAL_PLAN_NUMERIC_LIMITS:
                if structure_spec.get(key) not in (None, ""):
                    targets[key] = structure_spec[key]
            detail_blueprints.append({
                **slot,
                "allowed_camera_angles": list(_slot_allowed_categories(slot)),
                "default_framing": _slot_initial_framing(slot),
                "required_structure": _required_template_structure(template, profile),
                "composition_targets": targets,
            })
        blueprint_globals = {
            key: blueprint_plan.get(key)
            for key in (
                "package_key",
                "title",
                "product",
                "style_lock",
                "conversion_driver",
                "reference_states",
                "reason",
            )
        }
        blueprint_directory = [
            {
                "slot_key": slot.get("slot_key"),
                "title": slot.get("title"),
                "template_id": slot.get("template_id"),
                "purpose": slot.get("purpose"),
            }
            for slot in detail_blueprints
        ]
        detail_batches = [
            detail_blueprints[index:index + ECOM_AI_PLAN_SLOTS_PER_BATCH]
            for index in range(0, len(detail_blueprints), ECOM_AI_PLAN_SLOTS_PER_BATCH)
        ]
        combined_detail: dict = {"slots": []}
        prior_detail_summary: list[dict] = []
        for batch_index, batch_blueprints in enumerate(detail_batches, start=1):
            batch_keys = [
                _text(item.get("slot_key"), 80)
                for item in batch_blueprints
                if _text(item.get("slot_key"), 80)
            ]
            batch_key_set = set(batch_keys)
            batch_template_keys: set[str] = set()
            for item in batch_blueprints:
                template_id = _text(item.get("template_id"), 80)
                if not template_id:
                    continue
                batch_template_keys.add(template_id)
                batch_template_keys.add(f"{template_id}:{_text(item.get('slot_key'), 80)}")
            batch_template_bundle = [
                item
                for item in template_bundle
                if _text(item.get("bundle_key"), 160) in batch_template_keys
                or _text(item.get("id"), 80) in batch_template_keys
            ]
            if progress:
                progress(
                    "detail",
                    f"生成逐图视觉方案 {batch_index}/{len(detail_batches)}",
                    {
                        "tool": "assistant_chat",
                        "operation": "visual_director",
                        "batch": batch_index,
                        "batch_count": len(detail_batches),
                        "slot_keys": batch_keys,
                    },
                )
            detail_messages = [
                {
                    "role": "system",
                    "content": (
                        "你是资深电商视觉总监。只输出一个可解析的 JSON 对象，不要输出 Markdown 或解释文字。"
                        "必须严格按照已确认的槽位蓝图和给定模板完整配置，为指定槽位编写最终视觉方案和文案。"
                        "不得改变模板、槽位用途；不得编造商品规格、认证、价格或性能数据。"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "读取本批槽位对应的完整模板配置，为这些槽位生成最终 copy 和 visual_plan。返回结构："
                        '{"title":"","product":{"name":"","description":"","material":"","selling_points":[""],'
                        '"brand_colors":["#FFFFFF"],"dimensions":"","headline":"","subtitle":"","price":"","usage_steps":"",'
                        '"target_audience":"","usage_scenario":"","brand_restrictions":"","before_state":"","after_state":""},'
                        '"style_lock":{"palette":["#FFFFFF"],"visual_direction":"","color_temperature":"","lighting":"",'
                        '"background":"","typography":"","layout_system":"","icon_system":"","product_presentation":"",'
                        '"camera":"","negative":""},"conversion_driver":"visual|pain|emotion",'
                        '"slots":[{"slot_key":"","copy":{"headline":"","subtitle":"","selling_points":[""],"usage_steps":"","labels":[""]},'
                        '"visual_plan":{"subject_state":"primary","instances":1,"scene":"","pose":"",'
                        '"camera_angle":"front|side|top|rear|low|macro|scene|model","framing":"full|mid|close|macro",'
                        '"composition":"","background":"","background_hex":"#FFFFFF","lighting":"","props":"","focus":"",'
                        '"copy_space":"","creative_direction":"","category_direction":"","creative_prompt":"","final_prompt":"","prompt_mode":"direct",'
                        '"subject_ratio_pct":38,"whitespace_pct":42,"headline_pt":32,"label_pt":14,'
                        '"reference_indexes":[1]}}],"reason":""}。'
                        "slots 只返回本批需要返回的 slot_key，必须与本批槽位蓝图逐项对应，slot_key、template_id、section 和 size 保持不变；只补充 copy、visual_plan 和文案。"
                        "visual_plan 是给生图模型执行的逐图方案，必须用精炼英文填写："
                        "scene 写具体新场景，pose 写产品状态与姿态，composition 写主体位置和构图，focus 写本图聚焦点，"
                        "props 写允许的少量道具或 none，copy_space 写文字区域的干净位置；不要把同一套 scene/composition/focus 复制给多个槽位。"
                        "visual_plan 除 creative_direction 外，每个字段用不超过 20 个英文词的短语，不要写长段落。"
                        "creative_direction 用一句不超过 25 个英文词的具体创意方向，让本槽位围绕商品实际特点展开，不能只重复模板名称，且必须服从 required_structure、Campaign Style Lock 和商品身份。"
                        "category_direction 只在模板配置 category_tip 为空时填写，用一句不超过 20 个英文词给出安全可执行的品类视觉规则；已有 category_tip 时留空，不得编造参数、认证、功效或数据。"
                        "creative_prompt 用 70–130 个英文词写本槽位可直接执行的完整视觉提示，具体描述场景、产品呈现、镜头、构图、光线、材质和视觉叙事，保持商品真实且不改变商品身份。"
                        "creative_prompt 不要写 CTA、Shop Now、价格、虚构认证或未确认功效，也不要重复负面清单，编译器会自动附加统一的身份、文字、平台和禁止项规则。"
                        "final_prompt 用 220–350 个英文词写成一份自包含、可直接提交生图模型的完整最终提示，prompt_mode 固定为 direct。"
                        "它必须完整写出 Campaign Style Lock、商品身份与参考图约束、模板关键结构、商品状态、场景、镜头、构图、光线、材质、道具、精确可见文案、平台留白与安全边距、负面约束和视觉重点，并与整套其他槽位形成明确差异。"
                        "direct 模式会原样使用 final_prompt，不再由编译器补写画面规则，因此不得依赖编译器补全任何画面要求。"
                        "subject_ratio_pct 取 20–65 的整数，whitespace_pct 取 20–60 的整数，headline_pt 取 24–48，label_pt 取 10–18；"
                        "优先参考蓝图 composition_targets，并根据模板必需结构微调。required_structure 必须落实到 composition、focus 和 props。"
                        "camera_angle 只能取该槽位 allowed_camera_angles 中的值；framing 只能取 full|mid|close|macro，默认参考 default_framing；相邻图不要重复同一组合，"
                        "5 张主图至少 3 种镜头角度，详情页至少 4 种并包含 2 张特写/微距。"
                        "background_hex 只能从已知品牌色板或安全的浅中性色中选择：白底槽位固定 #FFFFFF，深色活动槽位保持深色，"
                        "浅色棚拍槽位需与相邻信息图形成节奏变化。"
                        "若已有 reference_states，subject_state 优先从这些 key 中选择；reference_indexes 只能填合法参考图序号。"
                        "必须应用选中模板的 prompt_template 结构、variants 覆盖、category_tips、examples 和 anti_ai_tips，"
                        "但不能覆盖本次 visual_plan 明确决定的主体状态、场景、姿态、镜头和构图。"
                        "每个槽位必须生成独立 copy，不能所有详情页共用同一主标题或同一组文案。"
                        "图片文案保持移动端可读：中文主标题不超过 15 字，英文主标题 2–6 个词；"
                        "核心卖点或标签通常 2–3 条，每条用短语，不把长句塞进图片。"
                        "以下默认角色文案提示仅适用于蓝图保留对应默认角色时；当模板被替换或新增槽位时，按新目标重新编写。"
                        "detail-01 首屏用独立开场标题和 2–3 条核心卖点；"
                        "detail-02 痛点对比用独立痛点标题和 3 条痛点标签；"
                        "detail-03 核心机制用独立机制标题和 2–3 条可见结构或功能标注；"
                        "detail-04 核心利益用独立利益标题和 2–3 条利益点；"
                        "detail-05 使用步骤用独立标题和 3–4 条具体操作步骤；"
                        "detail-06 场景覆盖用独立标题和 2–3 个与商品用途匹配的场景 labels；"
                        "detail-07 工艺与信任用独立标题和 2–3 条有依据的材质、做工或保障标签；"
                        "detail-08 收尾展示用独立标题和 2–3 条短标签；"
                        "hero-05 用促销标题和副标题；hero-01、hero-02、hero-03、hero-04 的 copy 可留空。"
                        "所有槽位不要生成任何 CTA 或 Shop Now 按钮文案，cta 保持空字符串。"
                        "title、reason、style_lock 和 product 使用简体中文供用户检查和修改；product 的卖点、尺寸、材质等不要按平台翻译。"
                        "slots[].copy 使用目标图片语言。"
                        "槽位文案要短适合移动端：中文 headline 不超过 15 字，英文 headline 2–6 个词；"
                        "中文卖点和标签每条尽量不超过 12 字，英文每条尽量不超过 5 个英文词；"
                        f"{language_instruction}\n"
                        "标题和正文不要加书名号或引号。\n"
                        f"本批需要返回的 slot_key：{json.dumps(batch_keys, ensure_ascii=False)}\n"
                        f"整套槽位简表：{json.dumps(blueprint_directory, ensure_ascii=False)}\n"
                        f"整套蓝图全局信息：{json.dumps(blueprint_globals, ensure_ascii=False)}\n"
                        f"本批槽位蓝图：{json.dumps(batch_blueprints, ensure_ascii=False)}\n"
                        + (
                            f"已生成槽位摘要（避免重复）：{json.dumps(prior_detail_summary, ensure_ascii=False)}\n"
                            if prior_detail_summary else ""
                        )
                        + f"完整商品资料：{json.dumps({'product_name': product_input['product_name'], 'product': raw_product, 'platform': platform, 'category': payload.get('category'), 'copy_language': copy_language, 'brief': payload.get('brief'), 'conversion_driver': planning_driver, 'reference_states': reference_states, 'reference_count': len(references)}, ensure_ascii=False)}\n"
                        + f"本批选中模板的完整配置（来自 get_template 等价的内部加载）：{json.dumps(batch_template_bundle, ensure_ascii=False)}"
                    ),
                },
            ]
            batch_detail: dict = {}
            missing_keys = list(batch_keys)
            for attempt in range(2):
                attempt_messages = detail_messages
                if attempt:
                    attempt_messages = [
                        *detail_messages,
                        {
                            "role": "user",
                            "content": (
                                f"上一次返回缺少槽位：{json.dumps(missing_keys, ensure_ascii=False)}。"
                                "请重新完整返回本批全部槽位，保持合法 JSON 和规定结构。"
                            ),
                        },
                    ]
                batch_detail = _assistant_json_object(
                    channel_payload,
                    settings,
                    attempt_messages,
                    max_tokens=ECOM_AI_PLAN_MAX_TOKENS,
                )
                returned_slots = batch_detail.get("slots")
                returned_slots = returned_slots if isinstance(returned_slots, list) else []
                batch_detail["slots"] = [
                    item
                    for item in returned_slots
                    if isinstance(item, dict)
                    and _text(item.get("slot_key"), 80) in batch_key_set
                ]
                returned_keys = {
                    _text(item.get("slot_key"), 80)
                    for item in batch_detail["slots"]
                }
                missing_keys = [key for key in batch_keys if key not in returned_keys]
                if not missing_keys:
                    break
            if missing_keys:
                raise image_studio.ImageStudioError(
                    "策划模型返回的槽位不完整，请重试。",
                    "IMAGE_ECOM_AI_INVALID_RESPONSE",
                )
            combined_detail["slots"].extend(batch_detail["slots"])
            for key in (
                "package_key",
                "title",
                "product",
                "style_lock",
                "conversion_driver",
                "reference_states",
                "reason",
            ):
                value = batch_detail.get(key)
                if combined_detail.get(key) in (None, "", [], {}) and value not in (None, "", [], {}):
                    combined_detail[key] = value
            for item in batch_detail["slots"]:
                visual_plan = item.get("visual_plan") if isinstance(item.get("visual_plan"), dict) else {}
                prior_detail_summary.append({
                    "slot_key": item.get("slot_key"),
                    "title": item.get("title") or "",
                    "scene": visual_plan.get("scene") or "",
                    "composition": visual_plan.get("composition") or "",
                    "camera_angle": visual_plan.get("camera_angle") or "",
                    "framing": visual_plan.get("framing") or "",
                })
        raw = _merge_planning_stages(
            blueprint_raw,
            combined_detail,
            blueprint_plan["slots"],
        )
    if progress:
        progress("finalize", "整理套图方案", {
            "event": "plan_finalized",
            "slot_count": len(raw.get("slots") or []) if isinstance(raw, dict) else 0,
        })
    plan = _normalize_assistant_plan(
        payload,
        raw,
        settings,
        enabled_template_ids,
    )
    planned_product = plan.get("product") if isinstance(plan.get("product"), dict) else {}
    plan["missing_info"] = _missing_information(
        planned_product,
        payload.get("category") or "",
        plan.get("slots") or [],
    )
    return {"mode": "plan", **plan}


def _assist_task_dict(row: ImageEcomAssistTask) -> dict:
    result = _json(row.result_json, {}) if row.status == "succeeded" else None
    payload = _json(row.payload_json, {})
    progress = payload.get("_progress") if isinstance(payload, dict) else None
    progress = progress if isinstance(progress, dict) else None
    events = payload.get("_events") if isinstance(payload, dict) else None
    with _ASSIST_TASK_STREAM_LOCK:
        stream_text = _ASSIST_TASK_STREAM_TEXT.get(row.id) or ""
        event_seq = _ASSIST_TASK_EVENT_SEQ.get(row.id)
    if event_seq is None:
        try:
            event_seq = int(payload.get("_event_seq") or 0) if isinstance(payload, dict) else 0
        except (TypeError, ValueError):
            event_seq = 0
    if not stream_text and isinstance(payload, dict):
        stream_text = _text(payload.get("_stream_text"), 12000)
    return {
        "id": row.id,
        "action": row.action,
        "status": row.status,
        "progress": (
            {
                "stage": _text(progress.get("stage"), 40),
                "label": _text(progress.get("label"), 80),
                "detail": progress.get("detail")
                if isinstance(progress.get("detail"), dict)
                else {},
                "updated_at": _text(progress.get("updated_at"), 40),
            }
            if progress else None
        ),
        "events": [
            {
                "stage": _text(item.get("stage"), 40),
                "label": _text(item.get("label"), 80),
                "detail": item.get("detail") if isinstance(item.get("detail"), dict) else {},
                "seq": int(item.get("seq") or 0),
                "updated_at": _text(item.get("updated_at"), 40),
            }
            for item in (events if isinstance(events, list) else [])[-20:]
            if isinstance(item, dict)
        ],
        "result": result or None,
        "stream_text": stream_text,
        "event_seq": max(0, int(event_seq or 0)),
        "error_code": row.error_code or "",
        "error_message": row.error_message or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def _prune_assist_tasks(session) -> None:
    cutoff = image_studio.now() - ECOM_ASSIST_TASK_RETENTION
    expired_ids = list(session.scalars(select(ImageEcomAssistTask.id).where(
        ImageEcomAssistTask.status.in_(("succeeded", "failed", "cancelled")),
        ImageEcomAssistTask.created_at < cutoff,
    )).all())
    if expired_ids:
        with _ASSIST_TASK_STREAM_LOCK:
            for task_id in expired_ids:
                _ASSIST_TASK_STREAM_TEXT.pop(task_id, None)
                _ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
                _ASSIST_TASK_EVENT_SEQ.pop(task_id, None)
                _ASSIST_TASK_HEARTBEAT.pop(task_id, None)
                _ASSIST_TASK_EVENT_LOG.pop(task_id, None)
    session.execute(delete(ImageEcomAssistTask).where(
        ImageEcomAssistTask.status.in_(("succeeded", "failed", "cancelled")),
        ImageEcomAssistTask.created_at < cutoff,
    ))


def _next_assist_task_seq(task_id: str) -> int:
    with _ASSIST_TASK_STREAM_LOCK:
        sequence = max(0, int(_ASSIST_TASK_EVENT_SEQ.get(task_id) or 0)) + 1
        _ASSIST_TASK_EVENT_SEQ[task_id] = sequence
        _ASSIST_TASK_HEARTBEAT[task_id] = image_studio.now()
        return sequence


def _seed_assist_task_seq(task_id: str, value: object) -> None:
    try:
        stored = max(0, int(value or 0))
    except (TypeError, ValueError):
        stored = 0
    with _ASSIST_TASK_STREAM_LOCK:
        _ASSIST_TASK_EVENT_SEQ[task_id] = max(
            stored,
            int(_ASSIST_TASK_EVENT_SEQ.get(task_id) or 0),
        )


def _append_assist_task_event_locked(
    task_id: str,
    event_type: str,
    data: dict,
    sequence: int,
) -> None:
    entry = {
        "seq": sequence,
        "event": event_type,
        "data": data,
    }
    log = list(_ASSIST_TASK_EVENT_LOG.get(task_id) or [])
    log.append(entry)
    if len(log) > ECOM_ASSIST_TASK_EVENT_LOG_LIMIT:
        log = log[-ECOM_ASSIST_TASK_EVENT_LOG_LIMIT:]
    _ASSIST_TASK_EVENT_LOG[task_id] = log


def _publish_assist_task_event(
    task_id: str,
    event_type: str,
    data: dict,
    sequence: Optional[int] = None,
) -> int:
    moment = image_studio.now()
    with _ASSIST_TASK_STREAM_LOCK:
        current = max(0, int(_ASSIST_TASK_EVENT_SEQ.get(task_id) or 0))
        log = _ASSIST_TASK_EVENT_LOG.get(task_id) or []
        last_logged = max(0, int(log[-1].get("seq") or 0)) if log else 0
        requested = current + 1 if sequence is None else int(sequence)
        next_sequence = requested if requested > last_logged else max(current, last_logged) + 1
        _ASSIST_TASK_EVENT_SEQ[task_id] = next_sequence
        _ASSIST_TASK_HEARTBEAT[task_id] = moment
        if isinstance(data, dict):
            if event_type == "done":
                data["event_seq"] = next_sequence
            elif "seq" in data:
                data["seq"] = next_sequence
        _append_assist_task_event_locked(task_id, event_type, data, next_sequence)
    return next_sequence


def _publish_assist_text_delta(task_id: str, delta: str) -> int:
    moment = image_studio.now()
    with _ASSIST_TASK_STREAM_LOCK:
        sequence = max(0, int(_ASSIST_TASK_EVENT_SEQ.get(task_id) or 0)) + 1
        _ASSIST_TASK_EVENT_SEQ[task_id] = sequence
        _ASSIST_TASK_HEARTBEAT[task_id] = moment
        current = _ASSIST_TASK_STREAM_TEXT.get(task_id) or ""
        _ASSIST_TASK_STREAM_TEXT[task_id] = (current + delta)[-12000:]
        _append_assist_task_event_locked(
            task_id,
            "text_delta",
            {
                "delta": delta,
                "seq": sequence,
                "updated_at": moment.isoformat(),
            },
            sequence,
        )
    return sequence


def get_assist_task_events(
    task_id: str,
    after_seq: int = 0,
    limit: int = 500,
) -> dict:
    page_limit = max(1, min(ECOM_ASSIST_TASK_EVENT_LOG_LIMIT, int(limit)))
    cursor = max(0, int(after_seq or 0))
    with _ASSIST_TASK_STREAM_LOCK:
        log = list(_ASSIST_TASK_EVENT_LOG.get(task_id) or [])
    if not log:
        return {"events": [], "missing": False}
    earliest = max(0, int(log[0].get("seq") or 0))
    missing = earliest > cursor + 1
    events = [
        {
            "seq": int(item.get("seq") or 0),
            "event": _text(item.get("event"), 40),
            "data": dict(item.get("data") or {}),
        }
        for item in log
        if int(item.get("seq") or 0) > cursor
    ][:page_limit]
    return {"events": events, "missing": missing}


def _run_assist_task(task_id: str, owner_id: int, payload: dict) -> None:
    with _ASSIST_TASK_SEMAPHORE:
        with _ASSIST_TASK_STREAM_LOCK:
            _ASSIST_TASK_STREAM_TEXT.pop(task_id, None)
            cancel_event = _ASSIST_TASK_CANCEL_EVENTS.get(task_id)
            if cancel_event is None:
                cancel_event = threading.Event()
                _ASSIST_TASK_CANCEL_EVENTS[task_id] = cancel_event
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row is None or row.status != "queued":
                with _ASSIST_TASK_STREAM_LOCK:
                    _ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
                return
            stored_payload = _json(row.payload_json, {})
            stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
            _seed_assist_task_seq(task_id, stored_payload.get("_event_seq"))
            start_seq = _next_assist_task_seq(task_id)
            stored_payload["_event_seq"] = start_seq
            row.status = "running"
            row.updated_at = image_studio.now()
            row.payload_json = json.dumps(stored_payload, ensure_ascii=False)
        _publish_assist_task_event(
            task_id,
            "status",
            {
                "status": "running",
                "seq": start_seq,
                "updated_at": image_studio.now().isoformat(),
            },
            sequence=start_seq,
        )

        def report_progress(stage: str, label: str, detail: Optional[dict] = None) -> None:
            try:
                if (
                    stage == "tool"
                    and isinstance(detail, dict)
                    and _text(detail.get("tool"), 80) in _HIDDEN_AGENT_PROGRESS_TOOLS
                ):
                    return
                raw_delta = (detail or {}).get("delta")
                delta = raw_delta[:4000] if isinstance(raw_delta, str) else ""
                if delta:
                    _publish_assist_text_delta(task_id, delta)
                    return
                sequence = _next_assist_task_seq(task_id)
                persisted_event: Optional[dict] = None
                with SessionLocal.begin() as session:
                    row = session.get(ImageEcomAssistTask, task_id)
                    if row is None or row.status != "running":
                        return
                    stored_payload = _json(row.payload_json, {})
                    stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
                    event = {
                        "stage": _text(stage, 40),
                        "label": _text(label, 80),
                        "detail": detail if isinstance(detail, dict) else {},
                        "seq": sequence,
                        "updated_at": image_studio.now().isoformat(),
                    }
                    stored_payload["_progress"] = event
                    events = stored_payload.get("_events")
                    events = list(events) if isinstance(events, list) else []
                    events.append(event)
                    stored_payload["_events"] = events[-20:]
                    stored_payload["_event_seq"] = sequence
                    row.payload_json = json.dumps(stored_payload, ensure_ascii=False)
                    row.updated_at = image_studio.now()
                    persisted_event = event
                if persisted_event is not None:
                    _publish_assist_task_event(
                        task_id,
                        "file_output" if persisted_event["stage"] == "file_output" else "progress",
                        persisted_event,
                        sequence=sequence,
                    )
            except Exception as exc:  # noqa: BLE001 - 进度更新失败不能中断 AI 任务
                logger.warning("AI 任务进度更新失败：%s (%s)", task_id, type(exc).__name__)

        try:
            result = assist_project(
                owner_id,
                {**payload, "_assist_task_id": task_id},
                progress=report_progress,
                cancel_check=cancel_event.is_set,
            )
        except image_studio.ImageStudioError as exc:
            error_code, error_message = exc.code, str(exc)
        except Exception as exc:  # noqa: BLE001 - 后台任务必须落失败状态
            logger.warning("电商 AI 后台任务异常：%s (%s)", task_id, type(exc).__name__)
            error_code, error_message = "IMAGE_ECOM_AI_INTERNAL", "AI 处理失败，请稍后重试。"
        else:
            error_code, error_message = "", ""
        with _ASSIST_TASK_STREAM_LOCK:
            stream_text_snapshot = _ASSIST_TASK_STREAM_TEXT.get(task_id) or ""
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row is None:
                with _ASSIST_TASK_STREAM_LOCK:
                    _ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
                return
            if row.status == "cancelled":
                with _ASSIST_TASK_STREAM_LOCK:
                    _ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
                    _ASSIST_TASK_STREAM_TEXT.pop(task_id, None)
                    _ASSIST_TASK_HEARTBEAT.pop(task_id, None)
                return
            moment = image_studio.now()
            sequence = _next_assist_task_seq(task_id)
            row.updated_at = moment
            row.finished_at = moment
            stored_payload = _json(row.payload_json, {})
            stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
            stored_payload["_progress"] = {
                "stage": "failed" if error_code else "done",
                "label": "处理失败" if error_code else "完成",
                "detail": {},
                "seq": sequence,
                "updated_at": moment.isoformat(),
            }
            if stream_text_snapshot:
                stored_payload["_stream_text"] = stream_text_snapshot
            events = stored_payload.get("_events")
            events = list(events) if isinstance(events, list) else []
            events.append(stored_payload["_progress"])
            stored_payload["_events"] = events[-20:]
            stored_payload["_event_seq"] = sequence
            row.payload_json = json.dumps(stored_payload, ensure_ascii=False)
            if error_code:
                row.status = (
                    "cancelled"
                    if error_code == "IMAGE_ECOM_AI_CANCELLED"
                    else "failed"
                )
                row.error_code = error_code[:80]
                row.error_message = error_message[:500]
            else:
                row.status = "succeeded"
                row.result_json = json.dumps(result, ensure_ascii=False)
            final_snapshot = _assist_task_dict(row)
        _publish_assist_task_event(
            task_id,
            "done",
            final_snapshot,
            sequence=sequence,
        )
        with _ASSIST_TASK_STREAM_LOCK:
            _ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
            _ASSIST_TASK_STREAM_TEXT.pop(task_id, None)
            _ASSIST_TASK_HEARTBEAT.pop(task_id, None)


def create_assist_task(owner_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("AI 策划参数无效。", "IMAGE_ECOM_AI_INVALID")
    mode = _text(payload.get("mode"), 24) or "analyze"
    if mode not in {"analyze", "plan", "chat"}:
        raise image_studio.ImageStudioError("AI 策划操作无效。", "IMAGE_ECOM_AI_ACTION_INVALID")
    references = _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    if mode == "analyze" and not references:
        raise image_studio.ImageStudioError("请先上传至少一张商品参考图。", "IMAGE_ECOM_REFERENCE_REQUIRED")
    product_raw = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    if mode == "plan" and not _text(payload.get("product_name") or product_raw.get("name"), 160):
        raise image_studio.ImageStudioError("请先填写商品名称。", "IMAGE_ECOM_AI_PRODUCT_REQUIRED")
    if mode == "chat":
        if not _text(payload.get("message"), ECOM_CHAT_MESSAGE_MAX):
            raise image_studio.ImageStudioError("请输入要调整的内容。", "IMAGE_ECOM_AI_MESSAGE_REQUIRED")
    moment = image_studio.now()
    conversation_id = _normalize_agent_conversation_id(payload.get("conversation_id"))
    with SessionLocal.begin() as session:
        _prune_assist_tasks(session)
        active_since = moment - timedelta(minutes=5)
        active_rows = session.scalars(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.owner_id == int(owner_id),
            ImageEcomAssistTask.action == mode,
            ImageEcomAssistTask.status.in_(("queued", "running")),
            ImageEcomAssistTask.updated_at >= active_since,
        ).order_by(ImageEcomAssistTask.created_at.desc())).all()
        for active in active_rows:
            stored_payload = _json(active.payload_json, {})
            stored_conversation_id = _normalize_agent_conversation_id(
                stored_payload.get("conversation_id")
                if isinstance(stored_payload, dict)
                else ""
            )
            if conversation_id and stored_conversation_id == conversation_id:
                return _assist_task_dict(active)
            if not conversation_id and not stored_conversation_id:
                return _assist_task_dict(active)
        row = ImageEcomAssistTask(
            id=uuid.uuid4().hex,
            owner_id=int(owner_id),
            action=mode,
            status="queued",
            payload_json=json.dumps(payload, ensure_ascii=False),
            result_json="",
            error_code="",
            error_message="",
            created_at=moment,
            updated_at=moment,
        )
        session.add(row)
        session.flush()
        result = _assist_task_dict(row)
    _seed_assist_task_seq(result["id"], result.get("event_seq"))
    with _ASSIST_TASK_STREAM_LOCK:
        _ASSIST_TASK_CANCEL_EVENTS[result["id"]] = threading.Event()
    threading.Thread(
        target=_run_assist_task,
        args=(result["id"], int(owner_id), deepcopy(payload)),
        daemon=True,
        name=f"ecom-assist-{result['id'][:8]}",
    ).start()
    return result


def cancel_assist_task(owner_id: int, task_id: str) -> Optional[dict]:
    canceled: Optional[dict] = None
    changed = False
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.id == task_id,
            ImageEcomAssistTask.owner_id == int(owner_id),
        ))
        if row is None:
            return None
        if row.status in {"queued", "running"}:
            changed = True
            moment = image_studio.now()
            stored_payload = _json(row.payload_json, {})
            stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
            _seed_assist_task_seq(task_id, stored_payload.get("_event_seq"))
            sequence = _next_assist_task_seq(task_id)
            row.status = "cancelled"
            row.error_code = "IMAGE_ECOM_AI_CANCELLED"
            row.error_message = "已停止生成。"
            row.updated_at = moment
            row.finished_at = moment
            with _ASSIST_TASK_STREAM_LOCK:
                stream_text = _ASSIST_TASK_STREAM_TEXT.get(task_id) or ""
            event = {
                "stage": "cancelled",
                "label": "已停止",
                "detail": {},
                "seq": sequence,
                "updated_at": moment.isoformat(),
            }
            if stream_text:
                stored_payload["_stream_text"] = stream_text
            stored_payload["_progress"] = event
            events = stored_payload.get("_events")
            events = list(events) if isinstance(events, list) else []
            events.append(event)
            stored_payload["_events"] = events[-20:]
            stored_payload["_event_seq"] = sequence
            row.payload_json = json.dumps(stored_payload, ensure_ascii=False)
        canceled = _assist_task_dict(row)
    if canceled and canceled["status"] == "cancelled":
        with _ASSIST_TASK_STREAM_LOCK:
            cancel_event = _ASSIST_TASK_CANCEL_EVENTS.get(task_id)
            if cancel_event:
                cancel_event.set()
        if changed:
            _publish_assist_task_event(
                task_id,
                "done",
                canceled,
                sequence=int(canceled.get("event_seq") or 0),
            )
        _cancel_agent_generations_for_task(int(owner_id), task_id)
    return canceled


def retry_assist_task(owner_id: int, task_id: str) -> Optional[dict]:
    with SessionLocal() as session:
        row = session.scalar(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.id == task_id,
            ImageEcomAssistTask.owner_id == int(owner_id),
        ))
        if row is None:
            return None
        if row.status in {"queued", "running"}:
            return _assist_task_dict(row)
        if row.status == "succeeded":
            raise image_studio.ImageStudioError(
                "任务已经完成，无需重试。",
                "IMAGE_ECOM_AI_TASK_NOT_RETRYABLE",
            )
        stored_payload = _json(row.payload_json, {})
    payload = {
        key: value
        for key, value in (
            stored_payload.items()
            if isinstance(stored_payload, dict)
            else []
        )
        if not str(key).startswith("_")
    }
    if not payload:
        raise image_studio.ImageStudioError(
            "原任务参数已失效，请重新发送消息。",
            "IMAGE_ECOM_AI_TASK_NOT_RETRYABLE",
        )
    return create_assist_task(owner_id, payload)


def get_assist_task(owner_id: int, task_id: str) -> Optional[dict]:
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.id == task_id,
            ImageEcomAssistTask.owner_id == int(owner_id),
        ))
        if row is None:
            return None
        moment = image_studio.now()
        updated = image_studio._as_utc(row.updated_at) if row.updated_at else moment
        with _ASSIST_TASK_STREAM_LOCK:
            heartbeat = _ASSIST_TASK_HEARTBEAT.get(task_id)
        last_activity = max(updated, heartbeat) if isinstance(heartbeat, datetime) else updated
        if row.status in {"queued", "running"} and (moment - last_activity).total_seconds() > 600:
            stored_payload = _json(row.payload_json, {})
            stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
            _seed_assist_task_seq(task_id, stored_payload.get("_event_seq"))
            sequence = _next_assist_task_seq(task_id)
            row.status = "failed"
            row.error_code = "IMAGE_ECOM_AI_TIMEOUT"
            row.error_message = "AI 处理超时，请重新发起。"
            row.updated_at = moment
            row.finished_at = moment
            event = {
                "stage": "failed",
                "label": "处理超时",
                "detail": {},
                "seq": sequence,
                "updated_at": moment.isoformat(),
            }
            stored_payload["_progress"] = event
            events = stored_payload.get("_events")
            events = list(events) if isinstance(events, list) else []
            events.append(event)
            stored_payload["_events"] = events[-20:]
            stored_payload["_event_seq"] = sequence
            row.payload_json = json.dumps(stored_payload, ensure_ascii=False)
        return _assist_task_dict(row)


def recover_interrupted_assist_tasks() -> None:
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.status.in_(("queued", "running")),
        )).all()
        moment = image_studio.now()
        for row in rows:
            stored_payload = _json(row.payload_json, {})
            stored_payload = dict(stored_payload) if isinstance(stored_payload, dict) else {}
            _seed_assist_task_seq(row.id, stored_payload.get("_event_seq"))
            sequence = _next_assist_task_seq(row.id)
            row.status = "failed"
            row.error_code = "IMAGE_ECOM_AI_INTERRUPTED"
            row.error_message = "服务重启导致 AI 请求中断，请重新发起。"
            row.updated_at = moment
            row.finished_at = moment
            event = {
                "stage": "failed",
                "label": "服务已重启",
                "detail": {},
                "seq": sequence,
                "updated_at": moment.isoformat(),
            }
            stored_payload["_progress"] = event
            events = stored_payload.get("_events")
            events = list(events) if isinstance(events, list) else []
            events.append(event)
            stored_payload["_events"] = events[-20:]
            stored_payload["_event_seq"] = sequence
            row.payload_json = json.dumps(stored_payload, ensure_ascii=False)


def catalog() -> dict:
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, _ = _assistant_state(session, settings)
    disabled_ids = set(settings["disabled_template_ids"])
    learning = quality_learning_hints()
    enabled_template_ids = set(_templates()) - disabled_ids
    templates = []
    for template in _templates().values():
        if template["id"] in disabled_ids:
            continue
        variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
        templates.append({
            "id": template["id"],
            "name": template["name"],
            "groups": template["groups"],
            "keywords": template.get("keywords") or [],
            "trigger_phrases": template.get("trigger_phrases") or [],
            "variants": [
                {"key": key, "description": _text(value.get("description") if isinstance(value, dict) else "", 160)}
                for key, value in variants.items()
            ],
            "supports_image_reference": template.get("supports_image_reference", True) is not False,
            "structure_spec": deepcopy(
                template.get("structure_spec")
                if isinstance(template.get("structure_spec"), dict)
                else {}
            ),
            "version": template["version"],
        })
    templates.sort(key=lambda item: (item["groups"][0], item["name"]))
    packages = []
    package_map = _effective_packages(settings)
    for key, value in package_map.items():
        if key == "custom":
            continue
        slots = []
        for slot in _package_slots(key, enabled_template_ids, package_map):
            template = _template(slot["template_id"])
            slots.append({
                **slot,
                "template_name": SLOT_TEMPLATE_LABELS.get(slot["slot_key"]) or template["name"],
                "candidate_count": settings["default_candidate_count"],
                "structure_spec": deepcopy(
                    template.get("structure_spec")
                    if isinstance(template.get("structure_spec"), dict)
                    else {}
                ),
            })
        if slots:
            packages.append({
                "key": key,
                "name": value["name"],
                "description": (
                    value["description"]
                    if len(slots) == len(value["slots"])
                    else f"当前可用 {len(slots)} 个槽位"
                ),
                "slots": slots,
            })
    default_package_key = settings["default_package_key"]
    if not any(item["key"] == default_package_key for item in packages):
        default_package_key = packages[0]["key"] if packages else "hero"
    return {
        "templates": templates,
        "packages": packages,
        "default_package_key": default_package_key,
        "default_candidate_count": settings["default_candidate_count"],
        "default_style_lock": DEFAULT_STYLE_LOCK,
        "platforms": list(ECOM_PLATFORMS),
        "platform_rules": settings["platform_rules"],
        "copy_languages": list(COPY_LANGUAGE_OPTIONS),
        "conversion_drivers": list(CONVERSION_DRIVER_OPTIONS),
        "section_labels": MODULE_LABELS,
        "assistant": assistant,
        "quality_learning": learning,
    }


_FEEDBACK_TOPIC_RULES = (
    ("identity", ("IDENTITY", "商品不一致", "变形", "轮廓", "部件", "参考商品")),
    ("template", ("TEMPLATE", "STRUCTURE", "模板", "白底", "平铺", "包装", "尺寸", "对比", "微距", "用途")),
    ("text", ("TEXT", "COPY", "CTA", "FORBIDDEN", "文字", "文案", "乱码", "语言", "字体", "标题", "Shop Now")),
    ("camera", ("CAMERA", "ANGLE", "VIEW", "角度", "俯视", "仰视", "侧面", "镜头", "特写")),
    ("consistency", ("STYLE", "LOCK", "PALETTE", "LIGHTING", "BACKGROUND", "风格", "色板", "颜色", "背景", "光线", "一致")),
    ("evidence", ("INVENTED", "CLAIM", "CERT", "虚构", "认证", "数据", "功效", "夸大")),
    ("composition", ("COMPOSITION", "WHITESPACE", "SUBJECT", "SIMILAR", "构图", "留白", "占比", "相似", "重复", "裁切")),
)


def _feedback_topics(codes: object = (), text: object = "") -> set[str]:
    code_values = codes if isinstance(codes, (list, tuple, set)) else []
    haystack = " ".join([
        *(_text(item, 120).upper() for item in code_values),
        _text(text, 1000),
    ]).casefold()
    if not haystack.strip():
        return set()
    return {
        topic
        for topic, keywords in _FEEDBACK_TOPIC_RULES
        if any(keyword.casefold() in haystack for keyword in keywords)
    }


def _apply_quality_learning(entry: dict, kind: str) -> None:
    """用平滑后的质检、成功率、重做率和人工采用率计算推荐分。"""
    runs = int(entry.get("runs", 0))
    succeeded = int(entry.get("succeeded", 0))
    qa_checked = int(entry.get("qa_checked", 0))
    qa_value = entry.get("qa_avg_score")
    qa_avg = 80.0 if qa_value is None else float(qa_value)
    qa_component = (qa_avg * qa_checked + 80.0 * 3) / (qa_checked + 3) / 100.0
    success_component = (succeeded + 4.5) / (runs + 5)
    if kind == "template":
        retries = int(entry.get("retries", 0))
        generated_slots = max(1, int(entry.get("generated_slots", 0)))
        explicit_selections = int(entry.get("explicit_selections", 0))
        retry_component = 1.0 - (retries + 1) / (runs + 6)
        selection_component = (explicit_selections + 2) / (generated_slots + 5)
        score = 100.0 * (
            qa_component * 0.50
            + success_component * 0.20
            + max(0.0, retry_component) * 0.15
            + selection_component * 0.15
        )
    else:
        generated_slots = max(1, int(entry.get("generated_slots", 0)))
        selected_slots = int(entry.get("selected_slots", 0))
        selection_component = (selected_slots + 1) / (generated_slots + 4)
        score = 100.0 * (
            qa_component * 0.55
            + success_component * 0.25
            + selection_component * 0.20
        )
    entry["quality_score"] = round(score, 1) if runs >= QUALITY_LEARNING_MIN_RUNS else None
    if runs < QUALITY_LEARNING_MIN_RUNS:
        entry["learning_status"] = "insufficient"
        return
    qa_failed_rate = entry["qa_failed"] / qa_checked if qa_checked else 0.0
    retry_rate = float(entry.get("retry_rate") or 0.0)
    success_rate = float(entry.get("success_rate") or 0.0)
    if (
        qa_failed_rate >= 0.25
        or retry_rate >= 0.40
        or success_rate < 0.60
        or score < 70.0
    ):
        entry["learning_status"] = "watch"
    elif score >= 82.0 and qa_failed_rate < 0.15 and retry_rate < 0.25:
        entry["learning_status"] = "recommended"
    else:
        entry["learning_status"] = "stable"


def _dynamic_structure_key(structure_spec: dict) -> str:
    if not _structure_spec_has_content(structure_spec):
        return DYNAMIC_TEMPLATE_ID
    normalized = _normalize_structure_spec(structure_spec)
    core = {
        key: normalized.get(key)
        for key in (
            "required_elements",
            "information_elements",
            "layout",
            "composition",
            "presentation",
            "allowed_camera_angles",
            "quality_rubric",
            "identity_mode",
        )
    }
    digest = hashlib.sha256(
        json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:10]
    return f"{DYNAMIC_TEMPLATE_ID}:{digest}"


def statistics() -> dict:
    """汇总电商套图的模板、模型与人工重做表现，供管理端判断默认方案。"""
    templates = _templates()
    with SessionLocal() as session:
        projects = session.scalars(select(ImageEcomProject).where(
            ImageEcomProject.deleted_at.is_(None),
        )).all()
        project_ids = [project.id for project in projects]
        slots = session.scalars(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id.in_(project_ids),
        )).all() if project_ids else []
        jobs = session.scalars(select(ImageJob).where(
            ImageJob.deleted_at.is_(None),
            ImageJob.params_json.like('%"ecom_project_id"%'),
        )).all()
        job_ids = [job.id for job in jobs]
        asset_counts = {
            job_id: int(count)
            for job_id, count in session.execute(
                select(ImageAsset.job_id, func.count())
                .where(
                    ImageAsset.job_id.in_(job_ids),
                    ImageAsset.deleted_at.is_(None),
                )
                .group_by(ImageAsset.job_id)
            ).all()
        } if job_ids else {}
        asset_order_by_id = {
            asset_id: int(sort_order)
            for asset_id, sort_order in session.execute(
                select(ImageAsset.id, ImageAsset.sort_order)
                .where(
                    ImageAsset.job_id.in_(job_ids),
                    ImageAsset.deleted_at.is_(None),
                )
            ).all()
        } if job_ids else {}

    slot_by_id = {slot.id: slot for slot in slots}
    template_stats: dict[str, dict] = {}
    model_stats: dict[str, dict] = {}
    jobs_by_slot: dict[str, int] = {}
    candidate_usage: dict[int, dict] = {}
    job_model_ids: dict[str, str] = {}
    model_slot_ids: dict[str, set[str]] = {}

    def template_entry(template_id: str, template_name: str = "") -> dict:
        if template_id not in template_stats:
            template_stats[template_id] = {
                "template_id": template_id,
                "template_name": (
                    template_name
                    or _text((templates.get(template_id) or {}).get("name"), 160)
                    or (DYNAMIC_TEMPLATE_NAME if template_id == DYNAMIC_TEMPLATE_ID else "")
                    or template_id
                ),
                "runs": 0,
                "succeeded": 0,
                "images": 0,
                "generated_slots": 0,
                "explicit_selections": 0,
                "retries": 0,
                "qa_checked": 0,
                "qa_passed": 0,
                "qa_warning": 0,
                "qa_failed": 0,
                "qa_score_total": 0.0,
                "identity_checked": 0,
                "identity_failed": 0,
                "vision_checked": 0,
                "qa_issue_counts": {},
                "feedback_issue_counts": {},
                "feedback_topic_counts": {},
                "feedback_phrase_counts": {},
                "replan_attempts": 0,
                "replan_improved": 0,
                "replan_worsened": 0,
                "replan_issue_counts": {},
            }
        return template_stats[template_id]

    def slot_stat_identity(slot: ImageEcomSlot) -> tuple[str, str]:
        render_spec = _json(slot.render_json, {})
        structure_spec = (
            render_spec.get("structure_spec")
            if isinstance(render_spec, dict) and isinstance(render_spec.get("structure_spec"), dict)
            else {}
        )
        if slot.template_id == DYNAMIC_TEMPLATE_ID and _structure_spec_has_content(structure_spec):
            return (
                _dynamic_structure_key(structure_spec),
                _text(structure_spec.get("name"), 160) or slot.template_name or DYNAMIC_TEMPLATE_NAME,
            )
        return slot.template_id, slot.template_name

    slot_stat_identities = {
        slot.id: slot_stat_identity(slot)
        for slot in slots
    }

    def model_entry(model_id: str) -> dict:
        if model_id not in model_stats:
            model_stats[model_id] = {
                "model_id": model_id,
                "runs": 0,
                "succeeded": 0,
                "images": 0,
                "duration_total": 0.0,
                "duration_count": 0,
                "generated_slots": 0,
                "selected_slots": 0,
                "qa_checked": 0,
                "qa_passed": 0,
                "qa_warning": 0,
                "qa_failed": 0,
                "qa_score_total": 0.0,
                "identity_checked": 0,
                "identity_failed": 0,
                "vision_checked": 0,
                "qa_issue_counts": {},
            }
        return model_stats[model_id]

    def record_qa(entry: dict, qa: dict) -> None:
        status = _text(qa.get("status"), 24)
        if status not in {"passed", "warning", "failed"}:
            return
        entry["qa_checked"] += 1
        entry[f"qa_{status}"] += 1
        try:
            entry["qa_score_total"] += max(0.0, min(100.0, float(qa.get("score", 0))))
        except (TypeError, ValueError):
            pass
        if "vision" in _text(qa.get("mode"), 40):
            entry["vision_checked"] += 1
        identity_status = _text(qa.get("identity_status"), 24)
        if identity_status in {"passed", "failed", "uncertain"}:
            entry["identity_checked"] += 1
        if identity_status == "failed":
            entry["identity_failed"] += 1
        for issue in qa.get("issues") if isinstance(qa.get("issues"), list) else []:
            if not isinstance(issue, dict):
                continue
            code = _text(issue.get("code"), 80).upper()
            if code:
                entry["qa_issue_counts"][code] = entry["qa_issue_counts"].get(code, 0) + 1

    generated_jobs: dict[str, int] = {}
    for job in jobs:
        params = _json(job.params_json, {})
        slot_id = _text(params.get("ecom_slot_id"), 64)
        slot = slot_by_id.get(slot_id)
        if slot is not None:
            template_id, template_name = slot_stat_identities.get(slot.id, (slot.template_id, slot.template_name))
        else:
            template_id = _text(params.get("ecom_template_id"), 80)
            template_name = ""
        image_count = int(asset_counts.get(job.id, 0))
        if template_id:
            entry = template_entry(template_id, template_name)
            entry["runs"] += 1
            entry["images"] += image_count
            if job.status == "succeeded" and image_count:
                entry["succeeded"] += 1
            if slot_id:
                jobs_by_slot[slot_id] = jobs_by_slot.get(slot_id, 0) + 1
                generated_jobs[slot_id] = max(generated_jobs.get(slot_id, 0), image_count)
        model_id = _text(
            getattr(job, "logical_model_id", None)
            or params.get("requested_logical_model_id")
            or job.model,
            200,
        ) or "未记录"
        job_model_ids[job.id] = model_id
        model = model_entry(model_id)
        model["runs"] += 1
        model["images"] += image_count
        if job.status == "succeeded" and image_count:
            model["succeeded"] += 1
        started = image_studio._as_utc(job.started_at) if job.started_at else None
        finished = image_studio._as_utc(job.finished_at) if job.finished_at else None
        if started and finished and finished >= started:
            model["duration_total"] += (finished - started).total_seconds()
            model["duration_count"] += 1

    for slot in slots:
        stat_template_id, stat_template_name = slot_stat_identities.get(slot.id, (slot.template_id, slot.template_name))
        entry = template_entry(stat_template_id, stat_template_name)
        current_model_id = job_model_ids.get(slot.job_id) if slot.job_id else ""
        if current_model_id:
            model = model_entry(current_model_id)
            model_slots = model_slot_ids.setdefault(current_model_id, set())
            if slot.id not in model_slots:
                model_slots.add(slot.id)
                model["generated_slots"] += 1
                if slot.selected_asset_id:
                    model["selected_slots"] += 1
        render_spec = _json(slot.render_json, {})
        qa_report = render_spec.get("qa") if isinstance(render_spec, dict) else {}
        if isinstance(qa_report, dict):
            record_qa(entry, qa_report)
            if current_model_id:
                record_qa(model_entry(current_model_id), qa_report)
        if slot.selected_asset_id or generated_jobs.get(slot.id, 0):
            entry["generated_slots"] += 1
        if slot.selected_asset_id:
            entry["explicit_selections"] += 1
        entry["retries"] += max(0, jobs_by_slot.get(slot.id, 0) - 1)
        if not generated_jobs.get(slot.id, 0):
            continue
        explicit_position = (
            asset_order_by_id.get(slot.selected_asset_id)
            if slot.selected_asset_id else None
        )
        position = explicit_position if explicit_position is not None else 0
        usage = candidate_usage.setdefault(position, {
            "position": position + 1,
            "selected": 0,
            "explicit_selections": 0,
        })
        usage["selected"] += 1
        if slot.selected_asset_id and explicit_position is not None:
            usage["explicit_selections"] += 1

    for project in projects:
        project_params = _json(project.params_json, {})
        workflow = project_params.get("workflow") if isinstance(project_params, dict) else {}
        history = workflow.get("history") if isinstance(workflow, dict) else []
        if not isinstance(history, list):
            continue
        slot_templates = {
            slot.slot_key: slot_stat_identities.get(slot.id, (slot.template_id, slot.template_name))
            for slot in slots
            if slot.project_id == project.id
        }
        for event in history:
            if not isinstance(event, dict):
                continue
            template_identity = slot_templates.get(_text(event.get("slot_key"), 80))
            if not template_identity:
                continue
            codes = event.get("issue_codes") if isinstance(event.get("issue_codes"), list) else []
            entry = template_entry(*template_identity)
            for code in codes[:8]:
                normalized_code = _text(code, 80).upper()
                if normalized_code:
                    counts = entry["feedback_issue_counts"]
                    counts[normalized_code] = counts.get(normalized_code, 0) + 1
            if _text(event.get("event"), 40) not in {
                "auto_retry",
                "manual_retry_requested",
                "slot_confirmed",
                "slot_accepted",
            }:
                continue
            feedback_text = " ".join(
                value
                for key in ("summary", "instruction", "note")
                if (value := _text(event.get(key), 600))
            )
            normalized_phrase = _text(feedback_text, 180)
            if normalized_phrase:
                phrase_counts = entry["feedback_phrase_counts"]
                if normalized_phrase in phrase_counts or len(phrase_counts) < 80:
                    phrase_counts[normalized_phrase] = phrase_counts.get(normalized_phrase, 0) + 1
            for topic in _feedback_topics(codes, feedback_text):
                counts = entry["feedback_topic_counts"]
                counts[topic] = counts.get(topic, 0) + 1

    for slot in slots:
        render_spec = _json(slot.render_json, {})
        history = render_spec.get("replan_history") if isinstance(render_spec, dict) else []
        if not isinstance(history, list) or not history:
            continue
        identity = slot_stat_identities.get(slot.id)
        if not identity:
            continue
        entry = template_entry(*identity)
        for record in history[-8:]:
            if not isinstance(record, dict):
                continue
            entry["replan_attempts"] += 1
            for code in record.get("previous_issue_codes") or []:
                normalized_code = _text(code, 80).upper()
                if normalized_code:
                    counts = entry["replan_issue_counts"]
                    counts[normalized_code] = counts.get(normalized_code, 0) + 1
            previous_score = record.get("previous_quality_score")
            outcome_score = record.get("outcome_score")
            if not isinstance(previous_score, (int, float)) or not isinstance(outcome_score, (int, float)):
                continue
            if outcome_score >= previous_score + 2:
                entry["replan_improved"] += 1
            elif outcome_score <= previous_score - 2:
                entry["replan_worsened"] += 1

    for entry in template_stats.values():
        entry["success_rate"] = round(entry["succeeded"] / entry["runs"], 4) if entry["runs"] else 0.0
        entry["retry_rate"] = round(entry["retries"] / max(1, entry["runs"]), 4)
        entry["selection_rate"] = round(
            entry["explicit_selections"] / max(1, entry["generated_slots"]),
            4,
        )
        entry["qa_avg_score"] = (
            round(entry["qa_score_total"] / entry["qa_checked"], 1)
            if entry["qa_checked"] else None
        )
        entry["qa_pass_rate"] = round(entry["qa_passed"] / entry["qa_checked"], 4) if entry["qa_checked"] else 0.0
        entry["qa_failure_rate"] = round(entry["qa_failed"] / entry["qa_checked"], 4) if entry["qa_checked"] else 0.0
        entry["replan_success_rate"] = (
            round(entry["replan_improved"] / entry["replan_attempts"], 4)
            if entry["replan_attempts"] else 0.0
        )
        entry.pop("qa_score_total", None)
        _apply_quality_learning(entry, "template")
    for entry in model_stats.values():
        entry["success_rate"] = round(entry["succeeded"] / entry["runs"], 4) if entry["runs"] else 0.0
        entry["selection_rate"] = round(
            entry["selected_slots"] / max(1, entry["generated_slots"]),
            4,
        )
        entry["avg_duration_seconds"] = (
            round(entry["duration_total"] / entry["duration_count"], 1)
            if entry["duration_count"] else None
        )
        entry["qa_avg_score"] = (
            round(entry["qa_score_total"] / entry["qa_checked"], 1)
            if entry["qa_checked"] else None
        )
        entry["qa_pass_rate"] = round(entry["qa_passed"] / entry["qa_checked"], 4) if entry["qa_checked"] else 0.0
        entry["qa_failure_rate"] = round(entry["qa_failed"] / entry["qa_checked"], 4) if entry["qa_checked"] else 0.0
        entry.pop("qa_score_total", None)
        entry.pop("duration_total", None)
        entry.pop("duration_count", None)
        _apply_quality_learning(entry, "model")
    generated_slots_total = sum(1 for slot in slots if slot.selected_asset_id or generated_jobs.get(slot.id, 0))
    candidate_usage_items = sorted(candidate_usage.values(), key=lambda item: item["position"])
    for item in candidate_usage_items:
        item["share"] = round(item["selected"] / max(1, generated_slots_total), 4)
    qa_checked_total = sum(item["qa_checked"] for item in template_stats.values())
    qa_passed_total = sum(item["qa_passed"] for item in template_stats.values())
    qa_warning_total = sum(item["qa_warning"] for item in template_stats.values())
    qa_failed_total = sum(item["qa_failed"] for item in template_stats.values())
    qa_score_total = (
        sum((item.get("qa_avg_score") or 0) * item["qa_checked"] for item in template_stats.values())
        if qa_checked_total else 0.0
    )
    identity_checked_total = sum(item["identity_checked"] for item in template_stats.values())
    identity_failed_total = sum(item["identity_failed"] for item in template_stats.values())
    vision_checked_total = sum(item["vision_checked"] for item in template_stats.values())
    issue_distribution: dict[str, int] = {}
    for item in template_stats.values():
        for code, count in item.get("qa_issue_counts", {}).items():
            issue_distribution[code] = issue_distribution.get(code, 0) + int(count)
    architecture_templates = sorted(
        template_stats.values(),
        key=lambda item: (-item["runs"], item["template_name"].casefold()),
    )[:50]
    architecture_models = sorted(
        model_stats.values(),
        key=lambda item: (-item["runs"], item["model_id"].casefold()),
    )[:30]

    return {
        "summary": {
            "projects": len(projects),
            "slots": len(slots),
            "generated_slots": generated_slots_total,
            "explicit_selections": sum(1 for slot in slots if slot.selected_asset_id),
            "generated_images": sum(asset_counts.values()),
            "runs": len(jobs),
            "qa_checked": qa_checked_total,
            "qa_passed": qa_passed_total,
            "qa_warning": qa_warning_total,
            "qa_failed": qa_failed_total,
            "qa_avg_score": round(qa_score_total / qa_checked_total, 1) if qa_checked_total else None,
            "qa_pass_rate": round(qa_passed_total / qa_checked_total, 4) if qa_checked_total else 0.0,
            "identity_checked": identity_checked_total,
            "identity_failed": identity_failed_total,
            "vision_checked": vision_checked_total,
            "issue_distribution": [
                {"code": code, "count": count}
                for code, count in sorted(issue_distribution.items(), key=lambda item: (-item[1], item[0]))[:20]
            ],
        },
        "templates": architecture_templates,
        "models": architecture_models,
        "candidate_usage": candidate_usage_items,
        "quality_learning": {
            "min_runs": QUALITY_LEARNING_MIN_RUNS,
            "templates": {
                item["template_id"]: {
                    "template_name": item.get("template_name") or "",
                    "quality_score": item["quality_score"],
                    "learning_status": item["learning_status"],
                    "qa_checked": item["qa_checked"],
                    "qa_avg_score": item["qa_avg_score"],
                    "feedback_issue_counts": item.get("feedback_issue_counts", {}),
                    "feedback_topic_counts": item.get("feedback_topic_counts", {}),
                    "feedback_phrase_counts": item.get("feedback_phrase_counts", {}),
                    "replan_attempts": item.get("replan_attempts", 0),
                    "replan_improved": item.get("replan_improved", 0),
                    "replan_worsened": item.get("replan_worsened", 0),
                    "replan_success_rate": item.get("replan_success_rate", 0.0),
                    "replan_issue_counts": item.get("replan_issue_counts", {}),
                }
                for item in template_stats.values()
            },
            "models": {
                item["model_id"]: {
                    "quality_score": item["quality_score"],
                    "learning_status": item["learning_status"],
                    "qa_checked": item["qa_checked"],
                    "qa_avg_score": item["qa_avg_score"],
                }
                for item in model_stats.values()
            },
        },
    }


def quality_learning_hints() -> dict:
    stats = statistics()
    return stats.get("quality_learning") or {"templates": {}, "models": {}}


def _style_preset_dict(row: ImageEcomStylePreset) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "style_lock": _json(row.style_lock_json, {}),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _product_archive_dict(row: ImageEcomProductArchive) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "platform": row.platform or "",
        "category": row.category or "",
        "copy_language": row.copy_language or "auto",
        "product": _json(row.product_json, {}),
        "references": _json(row.references_json, []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_libraries(owner_id: int) -> dict:
    with SessionLocal() as session:
        styles = session.scalars(select(ImageEcomStylePreset).where(
            ImageEcomStylePreset.owner_id == int(owner_id),
            ImageEcomStylePreset.deleted_at.is_(None),
        ).order_by(ImageEcomStylePreset.updated_at.desc())).all()
        products = session.scalars(select(ImageEcomProductArchive).where(
            ImageEcomProductArchive.owner_id == int(owner_id),
            ImageEcomProductArchive.deleted_at.is_(None),
        ).order_by(ImageEcomProductArchive.updated_at.desc())).all()
        return {
            "styles": [_style_preset_dict(row) for row in styles],
            "products": [_product_archive_dict(row) for row in products],
        }


def save_style_preset(owner_id: int, payload: dict, preset_id: Optional[str] = None) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("品牌风格参数无效。", "IMAGE_ECOM_STYLE_PRESET_INVALID")
    name = _text(payload.get("name"), 100)
    if not name:
        raise image_studio.ImageStudioError("请输入品牌风格名称。", "IMAGE_ECOM_STYLE_PRESET_NAME_REQUIRED")
    style_lock = _normalize_style_lock(payload.get("style_lock"), [])
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        row = session.get(ImageEcomStylePreset, preset_id) if preset_id else None
        if preset_id and (row is None or row.owner_id != int(owner_id) or row.deleted_at):
            raise image_studio.ImageStudioError("品牌风格预设不存在。", "IMAGE_ECOM_STYLE_PRESET_NOT_FOUND")
        duplicate = session.scalar(select(ImageEcomStylePreset).where(
            ImageEcomStylePreset.owner_id == int(owner_id),
            ImageEcomStylePreset.deleted_at.is_(None),
            ImageEcomStylePreset.name == name,
            ImageEcomStylePreset.id != preset_id if preset_id else True,
        ))
        if duplicate is not None:
            raise image_studio.ImageStudioError("已有同名品牌风格预设。", "IMAGE_ECOM_STYLE_PRESET_NAME_EXISTS")
        encoded = json.dumps(style_lock, ensure_ascii=False)
        if row is None:
            row = ImageEcomStylePreset(
                id=uuid.uuid4().hex,
                owner_id=int(owner_id),
                name=name,
                style_lock_json=encoded,
                created_at=moment,
                updated_at=moment,
            )
            session.add(row)
        else:
            row.name, row.style_lock_json, row.updated_at = name, encoded, moment
        session.flush()
        return _style_preset_dict(row)


def delete_style_preset(owner_id: int, preset_id: str) -> bool:
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageEcomStylePreset).where(
            ImageEcomStylePreset.id == preset_id,
            ImageEcomStylePreset.owner_id == int(owner_id),
            ImageEcomStylePreset.deleted_at.is_(None),
        ))
        if row is None:
            return False
        row.deleted_at, row.updated_at = image_studio.now(), image_studio.now()
        return True


def save_product_archive(owner_id: int, payload: dict, archive_id: Optional[str] = None) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("商品档案参数无效。", "IMAGE_ECOM_PRODUCT_ARCHIVE_INVALID")
    raw_product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    name = _text(payload.get("name") or raw_product.get("name") or payload.get("product_name"), 160)
    if not name:
        raise image_studio.ImageStudioError("请输入商品档案名称。", "IMAGE_ECOM_PRODUCT_ARCHIVE_NAME_REQUIRED")
    platform = _text(payload.get("platform"), 40) or "通用电商"
    category = _text(payload.get("category"), 80)
    copy_language = _resolve_copy_language(
        payload.get("copy_language") or raw_product.get("copy_language"),
        platform,
    )
    text_render_mode = _text(payload.get("text_render_mode") or raw_product.get("text_render_mode"), 16) or "ai"
    product = _normalize_product(
        {
            **payload,
            "product_name": raw_product.get("name") or payload.get("product_name") or name,
            "product": raw_product,
        },
        DEFAULT_STYLE_LOCK,
        copy_language,
        text_render_mode,
    )
    product["conversion_driver"] = _normalize_conversion_driver(
        payload.get("conversion_driver")
        or raw_product.get("conversion_driver")
        or "auto"
    )
    references = list(dict.fromkeys(
        _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    ))
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        row = session.get(ImageEcomProductArchive, archive_id) if archive_id else None
        if archive_id and (row is None or row.owner_id != int(owner_id) or row.deleted_at):
            raise image_studio.ImageStudioError("商品档案不存在。", "IMAGE_ECOM_PRODUCT_ARCHIVE_NOT_FOUND")
        duplicate = session.scalar(select(ImageEcomProductArchive).where(
            ImageEcomProductArchive.owner_id == int(owner_id),
            ImageEcomProductArchive.deleted_at.is_(None),
            ImageEcomProductArchive.name == name,
            ImageEcomProductArchive.id != archive_id if archive_id else True,
        ))
        if duplicate is not None:
            raise image_studio.ImageStudioError("已有同名商品档案。", "IMAGE_ECOM_PRODUCT_ARCHIVE_NAME_EXISTS")
        values = {
            "name": name,
            "platform": platform,
            "category": category,
            "copy_language": copy_language,
            "product_json": json.dumps(product, ensure_ascii=False),
            "references_json": json.dumps(references, ensure_ascii=False),
        }
        if row is None:
            row = ImageEcomProductArchive(
                id=uuid.uuid4().hex,
                owner_id=int(owner_id),
                created_at=moment,
                updated_at=moment,
                **values,
            )
            session.add(row)
        else:
            for key, value in values.items():
                setattr(row, key, value)
            row.updated_at = moment
        session.flush()
        return _product_archive_dict(row)


def delete_product_archive(owner_id: int, archive_id: str) -> bool:
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageEcomProductArchive).where(
            ImageEcomProductArchive.id == archive_id,
            ImageEcomProductArchive.owner_id == int(owner_id),
            ImageEcomProductArchive.deleted_at.is_(None),
        ))
        if row is None:
            return False
        row.deleted_at, row.updated_at = image_studio.now(), image_studio.now()
        return True


def preview_project(payload: dict, owner_id: Optional[int] = None) -> dict:
    prepared = _prepare_payload(payload, owner_id=owner_id)
    return {
        "title": prepared["title"],
        "package_key": prepared["package_key"],
        "product": prepared["product"],
        "style_lock": prepared["style_lock"],
        "style_lock_hash": prepared["style_lock_hash"],
        "platform_rule": prepared["params"]["platform_rule"],
        "shot_sequence": prepared["params"]["shot_sequence"],
        "conversion_driver": prepared["conversion_driver"],
        "conversion_driver_source": prepared["conversion_driver_source"],
        "conversion_driver_reason": prepared["conversion_driver_reason"],
        "reference_views": prepared["reference_views"],
        "reference_states": prepared["reference_states"],
        "workflow_mode": prepared["params"].get("workflow_mode", "batch"),
        "slots": [
            {**slot, "order_index": index}
            for index, slot in enumerate(prepared["slots"])
        ],
    }


def _normalize_workflow_mode(value: object) -> str:
    mode = _text(value, 16)
    return mode if mode in ECOM_WORKFLOW_MODES else "batch"


def _initial_workflow(mode: str) -> dict:
    normalized = _normalize_workflow_mode(mode)
    if normalized == "batch":
        return {"mode": "batch", "state": "running"}
    return {
        "mode": normalized,
        "state": "ready",
        "current_order_index": None,
        "current_slot_key": "",
        "current_job_id": None,
        "last_job_id": None,
        "max_retries": ECOM_WORKFLOW_DEFAULT_MAX_RETRIES,
        "max_replans": ECOM_WORKFLOW_DEFAULT_MAX_REPLANS,
        "retry_counts": {},
        "replan_counts": {},
        "failed_attempts": {},
        "review": None,
        "pending_action": None,
        "pause_requested": False,
        "history": [],
        "updated_at": image_studio.now().isoformat(),
    }


def _normalize_workflow(value: object, mode_value: object = "") -> dict:
    raw = value if isinstance(value, dict) else {}
    mode = _normalize_workflow_mode(raw.get("mode") or mode_value)
    if mode == "batch":
        return {"mode": "batch", "state": "running"}
    result = {
        **_initial_workflow(mode),
        **raw,
        "mode": mode,
    }
    try:
        result["max_retries"] = max(0, min(5, int(result.get("max_retries", ECOM_WORKFLOW_DEFAULT_MAX_RETRIES))))
    except (TypeError, ValueError):
        result["max_retries"] = ECOM_WORKFLOW_DEFAULT_MAX_RETRIES
    try:
        result["max_replans"] = max(0, min(3, int(result.get("max_replans", ECOM_WORKFLOW_DEFAULT_MAX_REPLANS))))
    except (TypeError, ValueError):
        result["max_replans"] = ECOM_WORKFLOW_DEFAULT_MAX_REPLANS
    try:
        current_index = result.get("current_order_index")
        result["current_order_index"] = None if current_index is None else max(0, int(current_index))
    except (TypeError, ValueError):
        result["current_order_index"] = None
    retry_counts = result.get("retry_counts")
    result["retry_counts"] = {
        str(key): max(0, int(count))
        for key, count in (retry_counts.items() if isinstance(retry_counts, dict) else ())
        if isinstance(key, str) and isinstance(count, (int, float))
    }
    replan_counts = result.get("replan_counts")
    result["replan_counts"] = {
        str(key): max(0, int(count))
        for key, count in (replan_counts.items() if isinstance(replan_counts, dict) else ())
        if isinstance(key, str) and isinstance(count, (int, float))
    }
    failed_attempts = result.get("failed_attempts")
    result["failed_attempts"] = {
        str(key): [
            item
            for item in (entries if isinstance(entries, list) else [])[-6:]
            if isinstance(item, dict)
        ]
        for key, entries in (failed_attempts.items() if isinstance(failed_attempts, dict) else ())
        if isinstance(key, str)
    }
    result["pause_requested"] = result.get("pause_requested") is True
    result["review"] = result.get("review") if isinstance(result.get("review"), dict) else None
    result["pending_action"] = result.get("pending_action") if isinstance(result.get("pending_action"), dict) else None
    history = result.get("history") if isinstance(result.get("history"), list) else []
    result["history"] = [item for item in history[-30:] if isinstance(item, dict)]
    return result


def _project_workflow(project: ImageEcomProject) -> tuple[dict, dict]:
    params = _json(project.params_json, {})
    params = params if isinstance(params, dict) else {}
    workflow = _normalize_workflow(params.get("workflow"), params.get("workflow_mode"))
    return params, workflow


def _persist_project_workflow(
    project: ImageEcomProject,
    params: dict,
    workflow: dict,
    *,
    status: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    workflow = _normalize_workflow(workflow, workflow.get("mode"))
    workflow["updated_at"] = image_studio.now().isoformat()
    updated = dict(params)
    updated["workflow_mode"] = workflow["mode"]
    updated["workflow"] = workflow
    project.params_json = json.dumps(updated, ensure_ascii=False)
    if status is not None:
        project.status = status
    if error is not None:
        project.last_error = error[:500] or None
    project.updated_at = image_studio.now()


def _append_workflow_history(workflow: dict, entry: dict) -> None:
    history = workflow.get("history") if isinstance(workflow.get("history"), list) else []
    history.append({"at": image_studio.now().isoformat(), **entry})
    workflow["history"] = history[-30:]
    workflow["updated_at"] = image_studio.now().isoformat()


def mark_workflow_generating(session, slot: ImageEcomSlot, job_id: str) -> None:
    project = session.scalar(select(ImageEcomProject).where(
        ImageEcomProject.id == slot.project_id,
        ImageEcomProject.owner_id == slot.owner_id,
        ImageEcomProject.deleted_at.is_(None),
    ).with_for_update())
    if project is None:
        return
    params, workflow = _project_workflow(project)
    if workflow["mode"] == "batch":
        return
    workflow.update({
        "state": "generating",
        "current_order_index": slot.order_index,
        "current_slot_key": slot.slot_key,
        "current_job_id": job_id,
        "last_job_id": job_id,
        "review": None,
        "pending_action": None,
    })
    _append_workflow_history(workflow, {
        "event": "generation_scheduled",
        "slot_key": slot.slot_key,
        "job_id": job_id,
        "order_index": slot.order_index,
    })
    _persist_project_workflow(project, params, workflow, status="running", error="")


def _project_summary(session, project: ImageEcomProject, include_slots: bool) -> dict:
    slots = session.scalars(
        select(ImageEcomSlot).where(ImageEcomSlot.project_id == project.id).order_by(ImageEcomSlot.order_index)
    ).all()
    batch = session.get(ImageJobBatch, project.batch_id) if project.batch_id else None
    slot_items = []
    completed_slots = 0
    failed_slots = 0
    has_running = False
    for slot in slots:
        job = session.get(ImageJob, slot.job_id) if slot.job_id else None
        job_data = image_studio._job_dict(session, job) if job and not job.deleted_at else None
        asset_items = job_data["assets"] if job_data else []
        preview_items = job_data.get("preview_images", []) if job_data else []
        selected_asset_id = slot.selected_asset_id if any(item["id"] == slot.selected_asset_id for item in asset_items) else None
        status = job_data["status"] if job_data else "pending"
        if status in {"queued", "running"}:
            has_running = True
        if job_data and job_data["status"] == "succeeded" and asset_items:
            completed_slots += 1
        elif job_data and job_data["status"] in {"failed", "timed_out", "cancelled", "needs_review"}:
            failed_slots += 1
        if include_slots:
            render_spec = _json(slot.render_json, {})
            slot_copy = render_spec.get("slot_copy") if isinstance(render_spec, dict) else {}
            visual_plan = render_spec.get("visual_plan") if isinstance(render_spec, dict) else {}
            structure_spec = render_spec.get("structure_spec") if isinstance(render_spec, dict) else {}
            template_basis = render_spec.get("template_basis") if isinstance(render_spec, dict) else []
            quality = render_spec.get("qa") if isinstance(render_spec, dict) and isinstance(render_spec.get("qa"), dict) else None
            if quality and quality.get("status") == "checking":
                try:
                    checked_at = datetime.fromisoformat(str(quality.get("checked_at") or "").replace("Z", "+00:00"))
                    if checked_at.tzinfo is None:
                        checked_at = checked_at.replace(tzinfo=timezone.utc)
                    if image_studio.now() - checked_at.astimezone(timezone.utc) > timedelta(minutes=10):
                        quality = {
                            **quality,
                            "status": "skipped",
                            "summary": "自动质检未完成，可手动检查结果。",
                        }
                except (TypeError, ValueError):
                    quality = {
                        **quality,
                        "status": "skipped",
                        "summary": "自动质检未完成，可手动检查结果。",
                    }
            slot_items.append({
                "id": slot.id,
                "slot_key": slot.slot_key,
                "section": slot.section,
                "order_index": slot.order_index,
                "title": slot.title,
                "template_id": slot.template_id,
                "template_name": slot.template_name,
                "template_version": slot.template_version,
                "template_basis": template_basis if isinstance(template_basis, list) else [],
                "structure_spec": structure_spec if isinstance(structure_spec, dict) else {},
                "variant": slot.variant,
                "size": slot.size,
                "candidate_count": slot.candidate_count,
                "use_reference": slot.use_reference,
                "visual_plan": visual_plan if isinstance(visual_plan, dict) else {},
                "compiled_prompt": slot.compiled_prompt,
                "negative_prompt": slot.negative_prompt,
                "render_spec": render_spec,
                "quality": quality,
                "copy": slot_copy if isinstance(slot_copy, dict) else {},
                "status": status,
                "job_id": slot.job_id,
                "selected_asset_id": selected_asset_id,
                "assets": asset_items,
                "preview_images": preview_items,
                "error_message": job_data.get("error_message") if job_data else None,
            })

    batch_status = batch.status if batch else None
    if slots and len(slots) == completed_slots:
        base_status = "completed"
    elif has_running or batch_status == "active":
        base_status = "running"
    elif batch_status in {"paused", "failed", "cancelled"}:
        base_status = batch_status
    elif failed_slots:
        base_status = "partial" if completed_slots else "failed"
    elif completed_slots:
        base_status = "partial"
    else:
        base_status = "creating"
    params = _json(project.params_json, {})
    params = params if isinstance(params, dict) else {}
    workflow_mode = _normalize_workflow_mode(
        params.get("workflow_mode")
        or (params.get("workflow") if isinstance(params.get("workflow"), dict) else {}).get("mode")
    )
    if workflow_mode == "batch":
        status = base_status
        workflow = {
            "mode": "batch",
            "state": {
                "creating": "running",
                "running": "running",
                "partial": "failed",
            }.get(base_status, base_status),
        }
    else:
        workflow = _normalize_workflow(params.get("workflow"), workflow_mode)
        workflow_state = str(workflow.get("state") or "ready")
        status = {
            "ready": "running",
            "generating": "running",
            "reviewing": "running",
            "awaiting_confirmation": "awaiting_confirmation",
            "paused": "paused",
            "failed": "failed",
            "completed": "completed",
            "cancelled": "cancelled",
        }.get(workflow_state, base_status)
        if workflow.get("pause_requested") and workflow_state in {"generating", "reviewing"}:
            status = "paused"
        if workflow_state in {"generating", "reviewing"} and status == "running" and workflow.get("current_job_id"):
            current_job = session.get(ImageJob, workflow.get("current_job_id"))
            if current_job and not current_job.deleted_at and current_job.status == "needs_review":
                status = "needs_review"
    public_params = dict(params)
    if not include_slots:
        public_params.pop("chat_history", None)
    return {
        "id": project.id,
        "owner_id": project.owner_id,
        "title": project.title,
        "platform": project.platform,
        "category": project.category,
        "product_name": project.product_name,
        "product": _json(project.product_json, {}),
        "style_lock": _json(project.style_lock_json, {}),
        "style_lock_hash": project.style_lock_hash,
        "package_key": project.package_key,
        "params": public_params,
        "workflow": workflow,
        "status": status,
        "batch_id": project.batch_id,
        "batch_status": batch_status,
        "last_error": project.last_error,
        "slot_total": len(slots),
        "slot_completed": completed_slots,
        "slot_failed": failed_slots,
        "slots": slot_items,
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
    }


def get_project(project_id: str, owner_id: int, include_prompts: bool = False) -> Optional[dict]:
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        if project is None:
            return None
        return _project_summary(session, project, True)


def save_project_conversation(project_id: str, owner_id: int, messages: object) -> dict:
    history = _normalize_chat_history(messages)
    with SessionLocal.begin() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).with_for_update())
        if project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        params = _json(project.params_json, {})
        params = dict(params) if isinstance(params, dict) else {}
        params["chat_history"] = history
        if not params.get("chat_summary"):
            summary_key = f"{ECOM_CHAT_SUMMARY_KEY}:{int(owner_id)}"
            summary_row = session.get(AppSetting, (SYSTEM_COMPANY_ID, summary_key))
            summary_state = _normalize_chat_summary_state(
                _json(summary_row.value, {}) if summary_row else {}
            )
            if summary_state["summary"]:
                params["chat_summary"] = summary_state
        project.params_json = json.dumps(params, ensure_ascii=False)
        project.updated_at = image_studio.now()
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def list_projects(owner_id: int, limit: int = 30) -> list[dict]:
    with SessionLocal() as session:
        projects = session.scalars(select(ImageEcomProject).where(
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).order_by(ImageEcomProject.created_at.desc()).limit(max(1, min(int(limit), 100)))).all()
        return [_project_summary(session, project, False) for project in projects]


def _persist_project_records(owner_id: int, prepared: dict, request_key: str = "") -> tuple[str, str]:
    project_id = uuid.uuid4().hex
    now = image_studio.now()
    existing_id = ""
    with SessionLocal.begin() as session:
        if request_key:
            existing = session.scalar(select(ImageEcomProject).where(
                ImageEcomProject.owner_id == int(owner_id),
                ImageEcomProject.request_key == request_key[:160],
                ImageEcomProject.deleted_at.is_(None),
            ))
            if existing:
                existing_id = existing.id
        if not existing_id:
            project = ImageEcomProject(
                id=project_id,
                owner_id=int(owner_id),
                request_key=request_key[:160],
                title=prepared["title"],
                platform=prepared["platform"],
                category=prepared["category"],
                product_name=prepared["product_name"],
                product_json=json.dumps(prepared["product"], ensure_ascii=False),
                style_lock_json=json.dumps(prepared["style_lock"], ensure_ascii=False),
                style_lock_hash=prepared["style_lock_hash"],
                package_key=prepared["package_key"],
                params_json=json.dumps(prepared["params"], ensure_ascii=False),
                status="creating",
                created_at=now,
                updated_at=now,
            )
            session.add(project)
            for index, slot in enumerate(prepared["slots"]):
                render_state = dict(slot.get("render_spec") or {})
                render_state["visual_plan"] = slot["visual_plan"]
                session.add(ImageEcomSlot(
                    id=uuid.uuid4().hex,
                    project_id=project_id,
                    owner_id=int(owner_id),
                    slot_key=slot["slot_key"],
                    section=slot["section"],
                    order_index=index,
                    title=slot["title"],
                    template_id=slot["template_id"],
                    template_name=slot["template_name"],
                    template_version=slot["template_version"],
                    variant=slot["variant"],
                    size=slot["size"],
                    candidate_count=slot["candidate_count"],
                    use_reference=slot["use_reference"],
                    compiled_prompt=slot["compiled_prompt"],
                    negative_prompt=slot["negative_prompt"],
                    render_json=json.dumps(render_state, ensure_ascii=False),
                    created_at=now,
                    updated_at=now,
                ))
    return project_id, existing_id


def create_project(owner_id: int, payload: dict, request_key: str = "") -> dict:
    prepared = _prepare_payload(payload, owner_id=owner_id)
    chat_history = _normalize_chat_history(payload.get("chat_history"))
    if chat_history:
        prepared["params"]["chat_history"] = chat_history
    project_id, existing_id = _persist_project_records(owner_id, prepared, request_key)
    if existing_id:
        existing_project = get_project(existing_id, owner_id)
        if existing_project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        return existing_project

    batch_payload = {
        **prepared["params"],
        "ecom_project_id": project_id,
        "ecom_workflow_mode": prepared["params"].get("workflow_mode", "batch"),
        "prompts": [slot["compiled_prompt"] for slot in prepared["slots"]],
        "prompt_counts": [slot["candidate_count"] for slot in prepared["slots"]],
        "size": prepared["slots"][0]["size"],
        "negative_prompt": prepared["slots"][0]["negative_prompt"],
    }
    try:
        batch = image_studio.create_batch(owner_id, batch_payload, f"ecom:{project_id}")
    except Exception as exc:  # noqa: BLE001 - 保存失败项目，便于用户查看
        with SessionLocal.begin() as session:
            project = session.get(ImageEcomProject, project_id)
            if project:
                project_params, workflow = _project_workflow(project)
                if workflow["mode"] != "batch" and workflow.get("state") in {"ready", "generating"}:
                    workflow["state"] = "failed"
                    workflow["review"] = {
                        "decision": "retry",
                        "summary": str(exc)[:500],
                        "issues": [str(exc)[:500]],
                        "retry_instruction": "",
                        "next_instruction": "",
                        "source": "system",
                        "reviewed_at": image_studio.now().isoformat(),
                    }
                    _persist_project_workflow(project, project_params, workflow, status="failed", error=str(exc))
                else:
                    project.status, project.last_error, project.updated_at = "failed", str(exc)[:500], image_studio.now()
        raise
    with SessionLocal.begin() as session:
        project = session.get(ImageEcomProject, project_id)
        if project:
            project.batch_id, project.status, project.updated_at = batch["id"], batch["status"], image_studio.now()
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def _sync_project_plan(project_id: str, owner_id: int, prepared: dict) -> None:
    with SessionLocal.begin() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).with_for_update())
        if project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        existing_slots = session.scalars(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        )).all()
        if project.batch_id:
            batch = session.get(ImageJobBatch, project.batch_id)
            if batch and batch.status == "active":
                raise image_studio.ImageStudioError(
                    "当前套图批次仍在生成，请等待完成或暂停后再从对话生成。",
                    "IMAGE_ECOM_SLOT_RUNNING",
                )
        for existing in existing_slots:
            if existing.job_id:
                job = session.get(ImageJob, existing.job_id)
                if job and job.status in {"queued", "running"}:
                    raise image_studio.ImageStudioError(
                        "当前套图仍有图片在生成，请等待完成。",
                        "IMAGE_ECOM_SLOT_RUNNING",
                    )
        project.title = prepared["title"]
        project.platform = prepared["platform"]
        project.category = prepared["category"]
        project.product_name = prepared["product_name"]
        project.product_json = json.dumps(prepared["product"], ensure_ascii=False)
        project.style_lock_json = json.dumps(prepared["style_lock"], ensure_ascii=False)
        project.style_lock_hash = prepared["style_lock_hash"]
        project.package_key = prepared["package_key"]
        old_params, old_workflow = _project_workflow(project)
        next_params = dict(prepared["params"])
        chat_history = _normalize_chat_history(
            prepared["params"].get("chat_history")
            if isinstance(prepared["params"].get("chat_history"), list)
            else old_params.get("chat_history")
        )
        if chat_history:
            next_params["chat_history"] = chat_history
        if old_workflow["mode"] != "batch":
            next_params["workflow_mode"] = old_workflow["mode"]
            next_params["workflow"] = old_workflow
        project.params_json = json.dumps(next_params, ensure_ascii=False)
        project.updated_at = image_studio.now()
        existing_by_key = {slot.slot_key: slot for slot in existing_slots}
        retained: set[str] = set()
        for index, slot_data in enumerate(prepared["slots"]):
            slot_key = slot_data["slot_key"]
            retained.add(slot_key)
            render_state = dict(slot_data.get("render_spec") or {})
            render_state["visual_plan"] = slot_data["visual_plan"]
            existing = existing_by_key.get(slot_key)
            if existing is None:
                session.add(ImageEcomSlot(
                    id=uuid.uuid4().hex,
                    project_id=project_id,
                    owner_id=int(owner_id),
                    slot_key=slot_key,
                    section=slot_data["section"],
                    order_index=index,
                    title=slot_data["title"],
                    template_id=slot_data["template_id"],
                    template_name=slot_data["template_name"],
                    template_version=slot_data["template_version"],
                    variant=slot_data["variant"],
                    size=slot_data["size"],
                    candidate_count=slot_data["candidate_count"],
                    use_reference=slot_data["use_reference"],
                    compiled_prompt=slot_data["compiled_prompt"],
                    negative_prompt=slot_data["negative_prompt"],
                    render_json=json.dumps(render_state, ensure_ascii=False),
                    created_at=image_studio.now(),
                    updated_at=image_studio.now(),
                ))
                continue
            unchanged = (
                existing.compiled_prompt == slot_data["compiled_prompt"]
                and existing.negative_prompt == slot_data["negative_prompt"]
                and existing.template_id == slot_data["template_id"]
                and existing.template_version == slot_data["template_version"]
                and existing.size == slot_data["size"]
                and existing.candidate_count == slot_data["candidate_count"]
                and existing.use_reference == slot_data["use_reference"]
            )
            previous_render = _json(existing.render_json, {})
            if unchanged and isinstance(previous_render, dict):
                for key in ("replan", "replan_history"):
                    if previous_render.get(key):
                        render_state[key] = previous_render[key]
            existing.section = slot_data["section"]
            existing.order_index = index
            existing.title = slot_data["title"]
            existing.template_id = slot_data["template_id"]
            existing.template_name = slot_data["template_name"]
            existing.template_version = slot_data["template_version"]
            existing.variant = slot_data["variant"]
            existing.size = slot_data["size"]
            existing.candidate_count = slot_data["candidate_count"]
            existing.use_reference = slot_data["use_reference"]
            existing.compiled_prompt = slot_data["compiled_prompt"]
            existing.negative_prompt = slot_data["negative_prompt"]
            existing.render_json = json.dumps(render_state, ensure_ascii=False)
            existing.updated_at = image_studio.now()
            if not unchanged:
                existing.job_id = None
                existing.selected_asset_id = None
        for existing in existing_slots:
            if existing.slot_key not in retained:
                session.delete(existing)


def generate_chat_slot(
    owner_id: int,
    payload: dict,
    slot_key: str,
    *,
    project_id: str = "",
    instruction: str = "",
) -> dict:
    slot_key = _text(slot_key, 120)
    if not slot_key:
        raise image_studio.ImageStudioError("请先指定要生成的槽位。", "IMAGE_ECOM_CHAT_SLOT_REQUIRED")
    prepared = _prepare_payload(payload, owner_id=owner_id)
    chat_history = _normalize_chat_history(payload.get("chat_history"))
    if chat_history:
        prepared["params"]["chat_history"] = chat_history
    prepared_slot = next(
        (item for item in prepared["slots"] if item.get("slot_key") == slot_key),
        None,
    )
    if prepared_slot is None:
        raise image_studio.ImageStudioError("指定的槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
    if project_id:
        _sync_project_plan(project_id, owner_id, prepared)
    else:
        project_id, existing_id = _persist_project_records(
            owner_id,
            prepared,
            f"ecom-chat:{uuid.uuid4().hex}",
        )
        if existing_id:
            project_id = existing_id
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
            ImageEcomSlot.slot_key == slot_key,
        ))
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        if slot.job_id:
            job = session.get(ImageJob, slot.job_id)
            if job and job.status in {"queued", "running"}:
                raise image_studio.ImageStudioError(
                    "该槽位仍在生成，请等待完成。",
                    "IMAGE_ECOM_SLOT_RUNNING",
                )
        common = _json(project.params_json, {})
        _, workflow = _project_workflow(project)
        if workflow["mode"] != "batch":
            current_job = session.get(ImageJob, workflow.get("current_job_id")) if workflow.get("current_job_id") else None
            if current_job and current_job.status in {"queued", "running"}:
                raise image_studio.ImageStudioError(
                    "当前流程仍在生成，请等待完成。",
                    "IMAGE_ECOM_SLOT_RUNNING",
                )
        compiled = _compile_existing_slot(project, slot)
        job_payload = {
            "prompt": compiled["compiled_prompt"],
            "negative_prompt": compiled["negative_prompt"],
            "model": common.get("model", ""),
            "size": compiled["size"],
            "quality": common.get("quality", "auto"),
            "output_format": common.get("output_format", "png"),
            "count": compiled["candidate_count"],
            "references": compiled.get("reference_ids", []) if compiled["use_reference"] else [],
        }
        metadata = {
            "ecom_project_id": project.id,
            "ecom_slot_id": slot.id,
            "ecom_slot_key": compiled["slot_key"],
            "ecom_template_id": compiled["template_id"],
            "ecom_template_version": compiled["template_version"],
            "ecom_workflow_mode": workflow["mode"],
            "ecom_overlay": compiled.get("render_spec") or {},
        }
    created = image_studio.create_job(
        owner_id,
        job_payload,
        request_key=f"ecom-chat:{project_id}:{slot.id}:{uuid.uuid4().hex}",
        metadata=metadata,
    )
    with SessionLocal.begin() as session:
        project = session.get(ImageEcomProject, project_id)
        slot = session.get(ImageEcomSlot, slot.id)
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        slot.job_id = created["id"]
        slot.selected_asset_id = None
        _persist_compiled_slot(slot, compiled)
        render_state = _json(slot.render_json, {})
        render_state = render_state if isinstance(render_state, dict) else {}
        render_state["chat_generation"] = {
            "instruction": _text(instruction, 500),
            "job_id": created["id"],
            "at": image_studio.now().isoformat(),
        }
        render_state["chat_agent_auto"] = True
        render_state["chat_agent_max_iterations"] = ECOM_CHAT_AGENT_MAX_ITERATIONS
        slot.render_json = json.dumps(render_state, ensure_ascii=False)
        slot.updated_at = image_studio.now()
        params, workflow = _project_workflow(project)
        if workflow["mode"] == "batch":
            project.status = "running"
            project.updated_at = image_studio.now()
        else:
            workflow.update({
                "state": "generating",
                "current_order_index": slot.order_index,
                "current_slot_key": slot.slot_key,
                "current_job_id": created["id"],
                "last_job_id": created["id"],
                "review": None,
                "pending_action": None,
                "pause_requested": False,
            })
            _append_workflow_history(workflow, {
                "event": "chat_generation_scheduled",
                "slot_key": slot.slot_key,
                "job_id": created["id"],
                "instruction": _text(instruction, 500),
            })
            _persist_project_workflow(project, params, workflow, status="running", error="")
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def auto_replan_chat_slot(
    project_id: str,
    slot_key: str,
    owner_id: int,
    *,
    note: str = "",
) -> dict:
    slot_key = _text(slot_key, 120)
    if not slot_key:
        raise image_studio.ImageStudioError("请先指定要重做的槽位。", "IMAGE_ECOM_CHAT_SLOT_REQUIRED")
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
            ImageEcomSlot.slot_key == slot_key,
        ))
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        _, workflow = _project_workflow(project)
        if workflow.get("mode") != "batch":
            raise image_studio.ImageStudioError(
                "当前工作流已有自动审片，无需重复触发对话重规划。",
                "IMAGE_ECOM_WORKFLOW_STATE",
            )
        job = session.get(ImageJob, slot.job_id) if slot.job_id else None
        if not job or job.status not in {"succeeded", "failed", "timed_out"}:
            raise image_studio.ImageStudioError(
                "当前槽位还没有可检查的生成结果。",
                "IMAGE_ECOM_SLOT_PENDING",
            )
        if job.status in {"failed", "timed_out"} and not _text(note, 500):
            note = (
                _text(job.error_message, 500)
                or "上一轮图片生成失败，请调整方案后重新生成。"
            )
        render_spec = _json(slot.render_json, {})
        render_spec = render_spec if isinstance(render_spec, dict) else {}
        max_iterations = int(
            render_spec.get("chat_agent_max_iterations")
            or ECOM_CHAT_AGENT_MAX_ITERATIONS
        )
        if int(render_spec.get("chat_agent_iterations") or 0) >= max_iterations:
            raise image_studio.ImageStudioError(
                "该对话槽位已达到自动重规划次数上限。",
                "IMAGE_ECOM_CHAT_AGENT_LIMIT",
            )
        settings = _read_ecom_settings(session)
        assistant, channel = _assistant_state(session, settings)
        if not assistant.get("configured"):
            raise image_studio.ImageStudioError(
                assistant.get("reason") or "请先配置电商策划模型。",
                "IMAGE_ECOM_AI_NOT_CONFIGURED",
            )
        channel_payload = _adaptive_channel_payload(channel) if channel else None
        if channel_payload is None:
            raise image_studio.ImageStudioError(
                "当前渠道不支持 AI 槽位重规划。",
                "IMAGE_ECOM_REPLAN_UNAVAILABLE",
            )
        snapshot = _build_slot_replan_snapshot(
            project,
            slot,
            {"mode": "chat_agent", "current_job_id": job.id, "review": {}},
            settings,
            note,
            "chat_agent",
        )
    response = _request_slot_replan(snapshot, channel_payload, settings)
    candidate = _normalize_replanned_slot(snapshot, response["slot"])
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, project_id, int(owner_id))
        if project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
            ImageEcomSlot.slot_key == slot_key,
        ).with_for_update())
        if slot is None or slot.job_id != snapshot.get("job_id"):
            raise image_studio.ImageStudioError("槽位结果已变化，请刷新后重试。", "IMAGE_ECOM_SLOT_CHANGED")
        render_spec = _json(slot.render_json, {})
        render_spec = render_spec if isinstance(render_spec, dict) else {}
        attempt = int(render_spec.get("chat_agent_iterations") or 0) + 1
        max_iterations = int(
            render_spec.get("chat_agent_max_iterations")
            or ECOM_CHAT_AGENT_MAX_ITERATIONS
        )
        if attempt > max_iterations:
            raise image_studio.ImageStudioError(
                "该对话槽位已达到自动重规划次数上限。",
                "IMAGE_ECOM_CHAT_AGENT_LIMIT",
            )
        params = _json(project.params_json, {})
        params = dict(params) if isinstance(params, dict) else {}
        _apply_replanned_slot(
            project,
            slot,
            candidate,
            params,
            note=note,
            reason=response.get("reason") or "",
            source="chat_agent",
            attempt=attempt,
        )
        project.params_json = json.dumps(params, ensure_ascii=False)
        render_spec = _json(slot.render_json, {})
        render_spec = render_spec if isinstance(render_spec, dict) else {}
        history = list(render_spec.get("chat_agent_history") or [])[-5:]
        history.append({
            "iteration": attempt,
            "reason": _text(response.get("reason"), 500),
            "note": _text(note, 500),
            "previous_job_id": slot.job_id,
            "created_at": image_studio.now().isoformat(),
        })
        render_spec["chat_agent_iterations"] = attempt
        render_spec["chat_agent_max_iterations"] = max_iterations
        render_spec["chat_agent_history"] = history
        render_spec["chat_agent_last"] = {
            "iteration": attempt,
            "reason": _text(response.get("reason"), 500),
            "note": _text(note, 500),
            "status": "replanned",
            "updated_at": image_studio.now().isoformat(),
        }
        slot.render_json = json.dumps(render_spec, ensure_ascii=False)
        compiled = _compile_existing_slot(project, slot)
        common = _json(project.params_json, {})
        job_payload = {
            "prompt": compiled["compiled_prompt"],
            "negative_prompt": compiled["negative_prompt"],
            "model": common.get("model", ""),
            "size": compiled["size"],
            "quality": common.get("quality", "auto"),
            "output_format": common.get("output_format", "png"),
            "count": compiled["candidate_count"],
            "references": compiled.get("reference_ids", []) if compiled["use_reference"] else [],
        }
        metadata = {
            "ecom_project_id": project.id,
            "ecom_slot_id": slot.id,
            "ecom_slot_key": compiled["slot_key"],
            "ecom_template_id": compiled["template_id"],
            "ecom_template_version": compiled["template_version"],
            "ecom_workflow_mode": "batch",
            "ecom_overlay": compiled.get("render_spec") or {},
        }
    created = image_studio.create_job(
        owner_id,
        job_payload,
        request_key=f"ecom-chat-agent:{project_id}:{slot.id}:{uuid.uuid4().hex}",
        metadata=metadata,
    )
    with SessionLocal.begin() as session:
        project = session.get(ImageEcomProject, project_id)
        slot = session.get(ImageEcomSlot, slot.id)
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        slot.job_id = created["id"]
        slot.selected_asset_id = None
        _persist_compiled_slot(slot, compiled)
        render_spec = _json(slot.render_json, {})
        render_spec = render_spec if isinstance(render_spec, dict) else {}
        render_spec["chat_generation"] = {
            "instruction": _text(note, 500),
            "job_id": created["id"],
            "at": image_studio.now().isoformat(),
            "source": "chat_agent",
        }
        last = dict(render_spec.get("chat_agent_last") or {})
        last["job_id"] = created["id"]
        render_spec["chat_agent_last"] = last
        slot.render_json = json.dumps(render_spec, ensure_ascii=False)
        slot.updated_at = image_studio.now()
        project.status = "running"
        project.updated_at = image_studio.now()
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def _compile_existing_slot(project: ImageEcomProject, slot: ImageEcomSlot) -> dict:
    common = _json(project.params_json, {})
    render_spec = _json(slot.render_json, {})
    stored_copy = render_spec.get("slot_copy") if isinstance(render_spec, dict) else {}
    stored_plan = render_spec.get("visual_plan") if isinstance(render_spec, dict) else {}
    stored_plan = stored_plan if isinstance(stored_plan, dict) else {}
    stored_structure = (
        render_spec.get("structure_spec")
        if isinstance(render_spec, dict) and isinstance(render_spec.get("structure_spec"), dict)
        else {}
    )
    stored_basis = (
        render_spec.get("template_basis")
        if isinstance(render_spec, dict) and isinstance(render_spec.get("template_basis"), list)
        else []
    )
    shot_sequence = common.get("shot_sequence") if isinstance(common.get("shot_sequence"), dict) else {}
    categories = shot_sequence.get("categories") if isinstance(shot_sequence.get("categories"), list) else []
    framings = shot_sequence.get("framing") if isinstance(shot_sequence.get("framing"), list) else []
    category = (
        str(categories[slot.order_index])
        if 0 <= slot.order_index < len(categories)
        else _shot_category(slot.template_id)
    )
    framing = (
        str(framings[slot.order_index])
        if 0 <= slot.order_index < len(framings)
        else _slot_initial_framing({
            "slot_key": slot.slot_key,
            "template_id": slot.template_id,
            "structure_spec": stored_structure,
        })
    )
    category = _visual_key(stored_plan.get("camera_angle")) or category
    framing = _visual_key(stored_plan.get("framing")) or framing
    profile = _active_slot_profile(slot.slot_key, slot.template_id)
    original_category = str(profile["category"]) if profile else _shot_category(slot.template_id)
    if profile and category == original_category:
        angle = str(profile["shot"])
    elif category == _shot_category(slot.template_id):
        angle = _shot_direction(slot.template_id, slot.variant)
    else:
        angle = _angle_direction(category)
    shot_direction = f"{angle}; {_FRAMING_DIRECTIONS.get(framing, '')}".strip("; ")
    return _normalize_slot(
        {
            "slot_key": slot.slot_key,
            "section": slot.section,
            "title": slot.title,
            "template_id": slot.template_id,
            "variant": slot.variant,
            "size": slot.size,
            "candidate_count": slot.candidate_count,
            "use_reference": slot.use_reference,
            "copy": stored_copy if isinstance(stored_copy, dict) else {},
            "visual_plan": stored_plan,
            "structure_spec": stored_structure,
            "template_basis": stored_basis,
        },
        _json(project.product_json, {}),
        _normalize_style_lock(_json(project.style_lock_json, {}), []),
        project.platform,
        project.category,
        common.get("references", []),
        set(_templates()),
        common.get("platform_rule") or _platform_profile(_current_ecom_settings(), project.platform),
        shot_direction,
        {
            "category": category,
            "framing": framing,
            "conversion_driver": common.get("conversion_driver", "visual"),
        },
        conversion_driver=common.get("conversion_driver", "visual"),
        brand_assets=common.get("brand_assets"),
        reference_states=common.get("reference_states") or [],
    )


def _persist_compiled_slot(slot: ImageEcomSlot, prepared_slot: dict) -> None:
    previous_render = _json(slot.render_json, {})
    previous_render = previous_render if isinstance(previous_render, dict) else {}
    slot.template_name = prepared_slot["template_name"]
    slot.template_version = prepared_slot["template_version"]
    slot.compiled_prompt = prepared_slot["compiled_prompt"]
    slot.negative_prompt = prepared_slot["negative_prompt"]
    render_state = dict(prepared_slot.get("render_spec") or {})
    render_state["visual_plan"] = prepared_slot["visual_plan"]
    for metadata_key in (
        "replan",
        "replan_history",
        "chat_agent_iterations",
        "chat_agent_history",
        "chat_agent_last",
        "chat_agent_auto",
        "chat_agent_max_iterations",
    ):
        previous_value = previous_render.get(metadata_key)
        if previous_value:
            render_state[metadata_key] = previous_value
    slot.render_json = json.dumps(render_state, ensure_ascii=False)
    slot.updated_at = image_studio.now()


def retry_slot(project_id: str, slot_id: str, owner_id: int, *, workflow_retry: bool = False) -> dict:
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.id == slot_id,
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        ))
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        if not slot.job_id:
            raise image_studio.ImageStudioError("该槽位尚未进入执行队列，请先恢复整个批次。", "IMAGE_ECOM_SLOT_PENDING")
        job = session.get(ImageJob, slot.job_id)
        if job and job.status in {"queued", "running"}:
            raise image_studio.ImageStudioError("该槽位仍在生成，请等待完成。", "IMAGE_ECOM_SLOT_RUNNING")
        common = _json(project.params_json, {})
        _, workflow = _project_workflow(project)
        if workflow["mode"] != "batch" and workflow.get("state") == "cancelled":
            raise image_studio.ImageStudioError("项目已取消，不能重做槽位。", "IMAGE_ECOM_WORKFLOW_STATE")
        if workflow["mode"] != "batch" and not workflow_retry:
            if (
                workflow.get("current_slot_key") != slot.slot_key
                or workflow.get("state") not in {"awaiting_confirmation", "failed"}
            ):
                raise image_studio.ImageStudioError("请通过当前流程继续、重做或重试该槽位。", "IMAGE_ECOM_WORKFLOW_STATE")
        # 重做时按当前规则重新编译，避免旧项目复用历史 CTA 或旧版提示词。
        prepared_slot = _compile_existing_slot(project, slot)
        payload = {
            "prompt": prepared_slot["compiled_prompt"],
            "negative_prompt": prepared_slot["negative_prompt"],
            "model": common.get("model", ""),
            "size": prepared_slot["size"],
            "quality": common.get("quality", "auto"),
            "output_format": common.get("output_format", "png"),
            "count": prepared_slot["candidate_count"],
            "references": prepared_slot.get("reference_ids", []) if prepared_slot["use_reference"] else [],
        }
        metadata = {
            "ecom_project_id": project.id,
            "ecom_slot_id": slot.id,
            "ecom_slot_key": prepared_slot["slot_key"],
            "ecom_template_id": prepared_slot["template_id"],
            "ecom_template_version": prepared_slot["template_version"],
            "ecom_workflow_mode": workflow["mode"],
            "ecom_overlay": prepared_slot.get("render_spec") or {},
        }
    created = image_studio.create_job(owner_id, payload, metadata=metadata)
    with SessionLocal.begin() as session:
        current = session.get(ImageEcomSlot, slot_id)
        if current:
            current.job_id = created["id"]
            current.selected_asset_id = None
            _persist_compiled_slot(current, prepared_slot)
        current_project = session.get(ImageEcomProject, project_id)
        if current_project:
            project_params, workflow = _project_workflow(current_project)
            if workflow["mode"] != "batch":
                retry_counts = dict(workflow.get("retry_counts") or {})
                retry_counts[slot.slot_key] = int(retry_counts.get(slot.slot_key, 0)) + 1
                workflow.update({
                    "state": "generating",
                    "current_order_index": slot.order_index,
                    "current_slot_key": slot.slot_key,
                    "current_job_id": created["id"],
                    "last_job_id": created["id"],
                    "retry_counts": retry_counts,
                    "review": None,
                    "pending_action": None,
                    "pause_requested": False,
                })
                _append_workflow_history(workflow, {
                    "event": "retry_scheduled",
                    "slot_key": slot.slot_key,
                    "job_id": created["id"],
                    "attempt": retry_counts[slot.slot_key],
                })
                _persist_project_workflow(current_project, project_params, workflow, status="running", error="")
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def select_asset(project_id: str, slot_id: str, asset_id: str, owner_id: int) -> dict:
    with SessionLocal.begin() as session:
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.id == slot_id,
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        ).with_for_update())
        asset = session.scalar(select(ImageAsset).where(
            ImageAsset.id == asset_id,
            ImageAsset.owner_id == int(owner_id),
            ImageAsset.deleted_at.is_(None),
        ))
        if not slot or not asset or asset.job_id != slot.job_id:
            raise image_studio.ImageStudioError("候选图片不属于当前槽位。", "IMAGE_ECOM_ASSET_INVALID")
        slot.selected_asset_id, slot.updated_at = asset.id, image_studio.now()
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def _adaptive_channel_payload(channel) -> Optional[dict]:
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


def _slot_review_snapshot(slot: ImageEcomSlot) -> dict:
    render_spec = _json(slot.render_json, {})
    render_spec = render_spec if isinstance(render_spec, dict) else {}
    return {
        "slot_key": slot.slot_key,
        "title": slot.title,
        "template_id": slot.template_id,
        "template_name": slot.template_name,
        "variant": slot.variant,
        "size": slot.size,
        "compiled_prompt": slot.compiled_prompt,
        "structure_spec": (
            render_spec.get("structure_spec")
            if isinstance(render_spec.get("structure_spec"), dict)
            else {}
        ),
        "template_basis": (
            render_spec.get("template_basis")
            if isinstance(render_spec.get("template_basis"), list)
            else []
        ),
        "visual_plan": render_spec.get("visual_plan") if isinstance(render_spec.get("visual_plan"), dict) else {},
        "copy": render_spec.get("slot_copy") if isinstance(render_spec.get("slot_copy"), dict) else {},
        "replan": render_spec.get("replan") if isinstance(render_spec.get("replan"), dict) else {},
    }


def _build_adaptive_review_snapshot(
    session,
    project: ImageEcomProject,
    slot: ImageEcomSlot,
    job: ImageJob,
    workflow: dict,
) -> tuple[dict, Optional[dict], dict]:
    settings = _read_ecom_settings(session)
    assistant, channel = _assistant_state(session, settings)
    channel_payload = _adaptive_channel_payload(channel) if assistant["configured"] else None
    disabled_ids = set(settings.get("disabled_template_ids") or [])
    available_templates = [
        {
            "id": template["id"],
            "name": template["name"],
            "groups": list(template.get("groups") or []),
        }
        for template in _templates().values()
        if template["id"] not in disabled_ids
    ]
    job_params = _json(job.params_json, {})
    job_params = job_params if isinstance(job_params, dict) else {}
    generated_assets = session.scalars(select(ImageAsset).where(
        ImageAsset.job_id == job.id,
        ImageAsset.owner_id == job.owner_id,
        ImageAsset.deleted_at.is_(None),
    ).order_by(ImageAsset.sort_order)).all()
    generated_images = []
    for asset in generated_assets[:4]:
        try:
            item = image_studio.get_asset(asset.id, job.owner_id)
            if item:
                generated_images.append(image_studio.read_asset_bytes(item))
        except image_studio.ImageStudioError:
            continue
    reference_images = []
    for upload_id in list(job_params.get("references") or [])[:2]:
        try:
            item = image_studio._load_image_upload(job.owner_id, str(upload_id))
            reference_images.append(item["bytes"])
        except image_studio.ImageStudioError:
            continue
    future_slots = session.scalars(select(ImageEcomSlot).where(
        ImageEcomSlot.project_id == project.id,
        ImageEcomSlot.job_id.is_(None),
        ImageEcomSlot.order_index > slot.order_index,
    ).order_by(ImageEcomSlot.order_index)).all()
    next_slot = future_slots[0] if future_slots else None
    render_spec = _json(slot.render_json, {})
    render_spec = render_spec if isinstance(render_spec, dict) else {}
    qa = render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {}
    snapshot = {
        "mode": workflow.get("mode", ""),
        "owner_id": job.owner_id,
        "project_id": project.id,
        "slot_id": slot.id,
        "job_id": job.id,
        "platform": project.platform,
        "category": project.category,
        "product": _json(project.product_json, {}),
        "style_lock": _json(project.style_lock_json, {}),
        "copy_language": job_params.get("copy_language"),
        "text_render_mode": job_params.get("text_render_mode"),
        "current_slot": _slot_review_snapshot(slot),
        "qa": {
            "status": qa.get("status"),
            "score": qa.get("score"),
            "summary": qa.get("summary"),
            "issues": [
                {
                    "code": _text(item.get("code"), 80) if isinstance(item, dict) else "",
                    "severity": _text(item.get("severity"), 24) if isinstance(item, dict) else "",
                    "message": _text(item.get("message"), 240) if isinstance(item, dict) else "",
                }
                for item in (qa.get("issues") if isinstance(qa.get("issues"), list) else [])[:8]
                if isinstance(item, dict)
            ],
            "identity_status": qa.get("identity_status"),
            "metrics": qa.get("metrics") if isinstance(qa.get("metrics"), list) else [],
        },
        "next_slot": _slot_review_snapshot(next_slot) if next_slot else None,
        "future_slots": [_slot_review_snapshot(item) for item in future_slots[:8]],
        "retry_count": int((workflow.get("retry_counts") or {}).get(slot.slot_key, 0)),
        "max_retries": int(workflow.get("max_retries") or ECOM_WORKFLOW_DEFAULT_MAX_RETRIES),
        "replan_count": int((workflow.get("replan_counts") or {}).get(slot.slot_key, 0)),
        "max_replans": int(workflow.get("max_replans") or ECOM_WORKFLOW_DEFAULT_MAX_REPLANS),
        "available_templates": available_templates,
        "generated_images": generated_images,
        "reference_images": reference_images,
    }
    return snapshot, channel_payload, settings


def _snapshot_issue_codes(snapshot: dict) -> list[str]:
    qa = snapshot.get("qa") if isinstance(snapshot.get("qa"), dict) else {}
    codes = []
    for item in (qa.get("issues") if isinstance(qa.get("issues"), list) else []):
        if not isinstance(item, dict):
            continue
        code = _text(item.get("code"), 80).upper()
        if code and code not in codes:
            codes.append(code)
    return codes[:8]


def _local_adaptive_review(snapshot: dict) -> dict:
    qa = snapshot.get("qa") if isinstance(snapshot.get("qa"), dict) else {}
    raw_issues = [
        item
        for item in (qa.get("issues") if isinstance(qa.get("issues"), list) else [])
        if isinstance(item, dict)
    ]
    issues = [_text(item.get("message"), 240) for item in raw_issues if _text(item.get("message"), 240)][:6]
    codes = {_text(item.get("code"), 80).upper() for item in raw_issues}
    status = _text(qa.get("status"), 24)
    summary = _text(qa.get("summary"), 500)
    if not summary:
        summary = "当前成图已完成，按原计划继续下一张。"
    elif status == "failed":
        summary = f"质检未通过：{summary}"
    retry_count = int(snapshot.get("retry_count") or 0)
    max_retries = int(snapshot.get("max_retries") or ECOM_WORKFLOW_DEFAULT_MAX_RETRIES)
    should_retry = (
        retry_count < max_retries
        and (status == "failed" or bool(codes & _ADAPTIVE_RETRY_CODES))
    )
    retry_instruction = ""
    if should_retry:
        if codes & {"PRODUCT_IDENTITY_MISMATCH", "PRODUCT_IDENTITY_UNCERTAIN"}:
            retry_instruction = (
                "Regenerate the exact product from the reference images, preserving its silhouette, "
                "components, proportions, colors and materials."
            )
        elif codes & {
            "TEMPLATE_STRUCTURE_MISMATCH",
            "CAMERA_ANGLE_MISMATCH",
            "FORBIDDEN_CTA",
            "TEXT_COPY_MISMATCH",
            "TEXT_UNREADABLE",
            "INVENTED_CLAIM",
            "RESERVED_ZONE_OCCUPIED",
            "STYLE_LOCK_DRIFT",
        }:
            retry_instruction = (
                "Correct the template structure, camera, visible copy, reserved zones and brand constraints "
                "reported by QA while preserving the exact product identity."
            )
        elif codes & {
            "COMPOSITION_SUBJECT_RATIO",
            "COMPOSITION_WHITESPACE_LOW",
            "SET_COMPOSITION_SIMILAR",
            "SUBJECT_CLIPPED",
        }:
            retry_instruction = (
                "Rebalance the composition to match the target product ratio and required whitespace, "
                "using a distinct angle or framing without changing the product identity."
            )
        else:
            retry_instruction = (
                "Correct the visible QA failures for this slot while preserving product identity, "
                "template purpose and the Campaign Style Lock."
            )
    return {
        "decision": "retry" if should_retry else "accept",
        "summary": summary,
        "issues": issues,
        "retry_instruction": retry_instruction,
        "next_instruction": "",
        "retry_plan": {},
        "next_plan": {},
        "style_lock_update": {},
        "next_slot_key": _text((snapshot.get("next_slot") or {}).get("slot_key"), 80),
        "source": "rules",
        "reviewed_at": image_studio.now().isoformat(),
    }


def _adaptive_qa_requires_retry(snapshot: dict) -> bool:
    qa = snapshot.get("qa") if isinstance(snapshot.get("qa"), dict) else {}
    qa_issues = qa.get("issues") if isinstance(qa.get("issues"), list) else []
    return (
        _text(qa.get("status"), 24) == "failed"
        or _text(qa.get("identity_status"), 24) in {"failed", "uncertain"}
        or any(
            isinstance(issue, dict) and _text(issue.get("severity"), 16) == "error"
            for issue in qa_issues
        )
    )


def _request_adaptive_review(
    snapshot: dict,
    channel_payload: Optional[dict],
    settings: dict,
) -> dict:
    fallback = _local_adaptive_review(snapshot)
    if channel_payload is None:
        return fallback
    try:
        generated_urls = _vision_content_urls([
            {"bytes": content}
            for content in snapshot.get("generated_images", [])
            if content
        ])
        reference_urls = _vision_content_urls([
            {"bytes": content}
            for content in snapshot.get("reference_images", [])
            if content
        ])
    except image_studio.ImageStudioError:
        return fallback
    if not generated_urls:
        return fallback
    schema = (
        '{"decision":"accept|retry|replan","summary":"","issues":[""],'
        '"retry_instruction":"","next_instruction":"","retry_plan":{},"next_plan":{},"style_lock_update":{}}'
    )
    review_payload = {
        key: snapshot.get(key)
        for key in (
            "platform",
            "category",
            "product",
            "style_lock",
            "copy_language",
            "text_render_mode",
            "current_slot",
            "qa",
            "next_slot",
            "future_slots",
            "retry_count",
            "max_retries",
            "replan_count",
            "max_replans",
            "available_templates",
        )
    }
    user_text = (
        "审查当前槽位成图，决定接受、重做当前或继续下一张。只输出一个 JSON 对象。"
        f"返回结构：{schema}。\n"
        f"审片上下文：{json.dumps(review_payload, ensure_ascii=False)}\n"
        "规则：重点检查商品身份、结构、姿态、镜头、构图、信息图结构和文字。"
        "若 current_slot.structure_spec 存在，其 required_elements、information_elements 和 quality_rubric 是本张图的结构验收标准。"
        "只有存在明确、可通过修改提示词改善的问题时才选择 retry；"
        "如果当前模板、槽位结构或镜头角色本身不适合商品，继续局部修图无法解决，"
        "且 replan_count 小于 max_replans 时选择 replan；"
        "replan 可以根据商品和质检问题更换模板、槽位结构、镜头、构图和文案，但必须保留槽位 key、分组、商品身份、Campaign Style Lock、目标语言和禁止项。"
        "不要为了单纯换风格而重做。retry_instruction 用简洁英文指令说明当前图必须修正什么；"
        "next_instruction 用简洁英文指令说明下一张图需要主动规避或调整什么，没有下一张时留空。"
        "两条指令都不得超过 50 个英文词。不得修改商品身份、目标语言或禁止项，"
        "不得要求生成 CTA、Shop Now、虚构认证、价格或数据。"
        "只有整套视觉规范确实导致当前或后续图片不一致时，才填写 style_lock_update 调整整套规范；"
        "可更新 visual_direction、palette、color_temperature、lighting、background、typography、"
        "layout_system、icon_system、product_presentation 或 camera。未提及的字段必须留空，保持原值。"
        "style_lock_update 会应用到后续所有槽位，不能用来放宽身份、语言、真实性和禁止 CTA 规则。"
        "retry_plan 和 next_plan 是可选的局部 visual_plan 更新，只填确实需要修改的字段。"
        "如果 retry_plan 或 next_plan 修改了任何视觉字段，必须同时返回与修改一致的新 final_prompt，不能沿用旧画面提示。"
        "允许字段：scene、pose、camera_angle、framing、composition、background、background_hex、"
        "lighting、props、focus、copy_space、creative_direction、category_direction、creative_prompt、final_prompt、"
        "subject_ratio_pct、whitespace_pct、headline_pt、label_pt。"
        "subject_ratio_pct 取 20–65，whitespace_pct 取 20–60，headline_pt 取 24–48，label_pt 取 10–18。"
        "retry_plan 修改当前槽位，next_plan 只修改下一个待生成槽位，不得修改模板、文案、商品形态或参考图序号。"
        "summary 和 issues 使用简体中文，summary 不超过 80 字。"
        "当前槽位成图如下："
    )
    content: list[dict] = [{"type": "text", "text": user_text}]
    content.extend(
        {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
        for url in generated_urls
    )
    if reference_urls:
        content.append({"type": "text", "text": "商品参考图如下："})
        content.extend(
            {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
            for url in reference_urls
        )
    messages = [
        {
            "role": "system",
            "content": (
                "你是电商套图逐张审片导演。只依据可见图片和质检证据判断，"
                "保持商品身份与整套 Campaign Style Lock 一致。"
            ),
        },
        {"role": "user", "content": content},
    ]
    try:
        raw = _extract_json_object(_assistant_chat(
            channel_payload,
            settings,
            messages,
            max_tokens=ECOM_WORKFLOW_REVIEW_MAX_TOKENS,
        ))
    except image_studio.ImageStudioError as exc:
        logger.warning("ecom adaptive review fallback: %s", exc.code)
        return fallback
    decision = _text(raw.get("decision"), 16).lower()
    if decision not in {"accept", "retry", "replan"}:
        decision = "accept"
    if _adaptive_qa_requires_retry(snapshot) and decision == "accept":
        decision = "retry"
    summary = _text(raw.get("summary"), 500) or fallback["summary"]
    issues = _text_list(raw.get("issues"), 6, 240)
    retry_instruction = _text(raw.get("retry_instruction"), 360)
    next_instruction = _text(raw.get("next_instruction"), 360)
    if decision in {"retry", "replan"} and not retry_instruction:
        retry_instruction = _text(fallback.get("retry_instruction"), 360) or _text(summary, 360)
    replan_count = int(snapshot.get("replan_count") or 0)
    max_replans = int(snapshot.get("max_replans") or ECOM_WORKFLOW_DEFAULT_MAX_REPLANS)
    if decision == "replan" and replan_count >= max_replans:
        decision = "retry"
    next_slot = snapshot.get("next_slot") if isinstance(snapshot.get("next_slot"), dict) else None
    if next_slot is None:
        next_instruction = ""
    retry_plan = _normalize_director_plan_update(raw.get("retry_plan"))
    next_plan = _normalize_director_plan_update(raw.get("next_plan")) if next_slot else {}
    style_lock_update = _normalize_director_style_update(raw.get("style_lock_update"))
    return {
        "decision": decision,
        "summary": summary,
        "issues": issues,
        "retry_instruction": retry_instruction,
        "next_instruction": next_instruction,
        "retry_plan": retry_plan,
        "next_plan": next_plan,
        "style_lock_update": style_lock_update,
        "next_slot_key": _text((next_slot or {}).get("slot_key"), 80),
        "source": "ai",
        "reviewed_at": image_studio.now().isoformat(),
    }


def _build_slot_replan_snapshot(
    project: ImageEcomProject,
    slot: ImageEcomSlot,
    workflow: dict,
    settings: dict,
    note: str,
    source: str,
) -> dict:
    params = _json(project.params_json, {})
    params = params if isinstance(params, dict) else {}
    render_spec = _json(slot.render_json, {})
    render_spec = render_spec if isinstance(render_spec, dict) else {}
    product = _json(project.product_json, {})
    style_lock = _json(project.style_lock_json, {})
    disabled_ids = set(settings.get("disabled_template_ids") or [])
    available_templates = [
        {
            "id": template["id"],
            "name": template["name"],
            "groups": list(template.get("groups") or []),
            "keywords": list(template.get("keywords") or [])[:6],
        }
        for template in _templates().values()
        if template["id"] not in disabled_ids
    ]
    current_slot = _slot_review_snapshot(slot)
    return {
        "owner_id": project.owner_id,
        "project_id": project.id,
        "slot_id": slot.id,
        "job_id": workflow.get("current_job_id") or slot.job_id,
        "source": source,
        "note": _text(note, 500),
        "workflow_mode": workflow.get("mode", ""),
        "project": {
            "id": project.id,
            "title": project.title,
            "package_key": project.package_key,
            "platform": project.platform,
            "category": project.category,
            "product": product if isinstance(product, dict) else {},
            "style_lock": style_lock if isinstance(style_lock, dict) else {},
            "copy_language": params.get("copy_language") or (product.get("copy_language") if isinstance(product, dict) else ""),
            "text_render_mode": params.get("text_render_mode") or (product.get("text_render_mode") if isinstance(product, dict) else ""),
            "references": list(params.get("references") or []),
            "reference_states": list(params.get("reference_states") or []),
            "allow_text_only": params.get("allow_text_only", not list(params.get("references") or [])),
            "conversion_driver": params.get("conversion_driver") or "visual",
        },
        "current_slot": current_slot,
        "qa": render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {},
        "review": workflow.get("review") if isinstance(workflow.get("review"), dict) else {},
        "available_templates": available_templates,
    }


def _request_slot_replan(
    snapshot: dict,
    channel_payload: dict,
    settings: dict,
) -> dict:
    schema = (
        '{"slot":{"slot_key":"","template_id":"","title":"","variant":"","purpose":"",'
        '"template_basis":[],"structure_spec":{},"copy":{},"visual_plan":{}},"reason":""}'
    )
    context = {
        "project": snapshot.get("project"),
        "current_slot": snapshot.get("current_slot"),
        "qa": snapshot.get("qa"),
        "review": snapshot.get("review"),
        "user_note": snapshot.get("note"),
        "available_templates": snapshot.get("available_templates"),
    }
    user_text = (
        "重新策划当前电商图片槽位。只输出一个 JSON 对象。"
        f"返回结构：{schema}。\n"
        f"上下文：{json.dumps(context, ensure_ascii=False)}\n"
        "允许更换 template_id、标题、风格变体、文案、visual_plan，以及在模板无法准确表达时使用 template_id=ai-dynamic 并填写完整 structure_spec。"
        "必须保留当前槽位的 slot_key、section、size、candidate_count、use_reference 和用途方向；"
        "画面必须解决 QA 和审片指出的问题，不能只换标题或重复上一版构图。"
        "现有模板目录中的模板是经验库；结构匹配时优先使用现有模板，动态结构必须填写 required_elements、"
        "information_elements、layout、composition、allowed_camera_angles、default_framing、presentation、"
        "quality_rubric 和 identity_mode。"
        "visual_plan 必须写具体 scene、pose、composition、focus、camera_angle、framing、lighting、copy_space、"
        "creative_direction、creative_prompt 和 final_prompt；creative_prompt 用 60–120 个英文词写完整画面方案，"
        "prompt_mode 使用 direct；final_prompt 用 220–350 个英文词写成自包含完整执行提示，必须包含新的 Campaign Style Lock、"
        "商品身份与参考图约束、模板结构、场景、镜头、构图、光线、精确文案、平台安全边距和否定约束。"
        "copy 保持移动端可读：中文主标题不超过 15 字，英文主标题 2–6 个词，核心卖点或标签通常 2–3 条。"
        "不得改变 Campaign Style Lock、商品身份和目标语言，不得编造规格、认证、价格或功效。"
        "所有槽位禁止 CTA、Shop Now、立即购买和购买按钮。"
        "若当前商品有参考图，保持 product identity；若没有参考图，不要凭空添加不存在的商品组件。"
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是电商套图重新策划导演。你只依据已给商品资料、模板配置、质检问题和用户意见修改当前槽位，"
                "返回严格 JSON，不输出 Markdown。"
            ),
        },
        {"role": "user", "content": user_text},
    ]
    raw = _extract_json_object(_assistant_chat(
        channel_payload,
        settings,
        messages,
        max_tokens=ECOM_WORKFLOW_REPLAN_MAX_TOKENS,
    ))
    candidate = raw.get("slot") if isinstance(raw.get("slot"), dict) else raw
    if not isinstance(candidate, dict) or not candidate:
        raise image_studio.ImageStudioError(
            "AI 没有返回可用的槽位重规划结果。",
            "IMAGE_ECOM_REPLAN_INVALID",
        )
    return {
        "slot": candidate,
        "reason": _text(raw.get("reason"), 500),
    }


def _normalize_replanned_slot(snapshot: dict, raw_slot: dict) -> dict:
    project_data = snapshot.get("project") if isinstance(snapshot.get("project"), dict) else {}
    current = snapshot.get("current_slot") if isinstance(snapshot.get("current_slot"), dict) else {}
    raw = dict(raw_slot)
    raw.update({
        "slot_key": current.get("slot_key") or raw.get("slot_key"),
        "section": current.get("section") or raw.get("section"),
        "size": current.get("size") or raw.get("size"),
        "candidate_count": current.get("candidate_count") or raw.get("candidate_count") or 1,
        "use_reference": current.get("use_reference", raw.get("use_reference", True)),
    })
    if not raw.get("title"):
        raw["title"] = current.get("title") or "重规划槽位"
    if not isinstance(raw.get("visual_plan"), dict) or not raw.get("visual_plan"):
        raw["visual_plan"] = current.get("visual_plan") if isinstance(current.get("visual_plan"), dict) else {}
    if not isinstance(raw.get("copy"), dict):
        raw["copy"] = current.get("copy") if isinstance(current.get("copy"), dict) else {}
    product = project_data.get("product") if isinstance(project_data.get("product"), dict) else {}
    style_lock = project_data.get("style_lock") if isinstance(project_data.get("style_lock"), dict) else {}
    params = {
        "product_name": product.get("name") or "",
        "product": product,
        "style_lock": style_lock,
        "platform": project_data.get("platform") or "通用电商",
        "category": project_data.get("category") or "",
        "title": project_data.get("title") or "",
        "package_key": project_data.get("package_key") or "",
        "copy_language": project_data.get("copy_language") or "auto",
        "text_render_mode": project_data.get("text_render_mode") or "ai",
        "references": list(project_data.get("references") or []),
        "reference_states": list(project_data.get("reference_states") or []),
        "allow_text_only": bool(project_data.get("allow_text_only", True)),
        "conversion_driver": project_data.get("conversion_driver") or "visual",
    }
    raw_plan = {
        "package_key": params["package_key"],
        "product": product,
        "style_lock": style_lock,
        "slots": [raw],
    }
    settings = _current_ecom_settings()
    enabled_ids = set(_templates()) - set(settings.get("disabled_template_ids") or [])
    planned = _normalize_assistant_plan(params, raw_plan, settings, enabled_ids)
    candidate = next(
        (
            item
            for item in planned.get("slots") or []
            if item.get("slot_key") == current.get("slot_key")
        ),
        None,
    )
    if candidate is None:
        raise image_studio.ImageStudioError(
            "AI 返回的槽位重规划无法通过校验。",
            "IMAGE_ECOM_REPLAN_INVALID",
        )
    candidate["section"] = current.get("section") or candidate.get("section")
    candidate["size"] = current.get("size") or candidate.get("size")
    candidate["candidate_count"] = current.get("candidate_count") or candidate.get("candidate_count") or 1
    candidate["use_reference"] = bool(current.get("use_reference", candidate.get("use_reference", True)))
    return candidate


def _apply_replanned_slot(
    project: ImageEcomProject,
    slot: ImageEcomSlot,
    candidate: dict,
    params: dict,
    *,
    note: str,
    reason: str,
    source: str,
    attempt: int,
) -> dict:
    previous_template_id = slot.template_id
    previous_title = slot.title
    render_spec = _json(slot.render_json, {})
    render_spec = render_spec if isinstance(render_spec, dict) else {}
    previous_qa = render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {}
    previous_score = previous_qa.get("score")
    if not isinstance(previous_score, (int, float)):
        previous_score = None
    previous_issue_codes = list(dict.fromkeys(
        _text(item.get("code"), 80).upper()
        for item in (previous_qa.get("issues") or [])
        if isinstance(item, dict) and _text(item.get("code"), 80)
    ))[:12]
    replan_record = {
        "revision": int(attempt),
        "source": source,
        "reason": _text(reason, 500),
        "note": _text(note, 500),
        "previous_template_id": previous_template_id,
        "previous_title": previous_title,
        "new_template_id": candidate.get("template_id") or "",
        "new_title": candidate.get("title") or "",
        "previous_quality_score": previous_score,
        "previous_issue_codes": previous_issue_codes,
        "replanned_at": image_studio.now().isoformat(),
    }
    replan_history = list(render_spec.get("replan_history") or [])[-9:]
    replan_history.append(replan_record)
    render_spec.update({
        "slot_copy": candidate.get("copy") if isinstance(candidate.get("copy"), dict) else {},
        "visual_plan": candidate.get("visual_plan") if isinstance(candidate.get("visual_plan"), dict) else {},
        "structure_spec": candidate.get("structure_spec") if isinstance(candidate.get("structure_spec"), dict) else {},
        "template_basis": candidate.get("template_basis") if isinstance(candidate.get("template_basis"), list) else [],
        "replan": replan_record,
        "replan_history": replan_history,
    })
    slot.template_id = _text(candidate.get("template_id"), 80) or DYNAMIC_TEMPLATE_ID
    slot.variant = _text(candidate.get("variant"), 80)
    slot.size = _text(candidate.get("size"), 32) or slot.size
    slot.title = _text(candidate.get("title"), 160) or slot.title
    slot.render_json = json.dumps(render_spec, ensure_ascii=False)
    prepared = _compile_existing_slot(project, slot)
    _persist_compiled_slot(slot, prepared)
    shot_sequence = params.get("shot_sequence")
    if isinstance(shot_sequence, dict):
        sequence = shot_sequence
        for key in ("categories", "framing"):
            values = sequence.get(key)
            if isinstance(values, list):
                while len(values) <= slot.order_index:
                    values.append("")
                values[slot.order_index] = (
                    prepared.get("visual_plan", {}).get("camera_angle")
                    if key == "categories"
                    else prepared.get("visual_plan", {}).get("framing")
                ) or values[slot.order_index]
        sequence["distinct"] = len({
            item for item in (sequence.get("categories") or [])
            if isinstance(item, str) and item
        })
    return {
        "slot_key": slot.slot_key,
        "previous_template_id": previous_template_id,
        "template_id": slot.template_id,
        "previous_title": previous_title,
        "title": slot.title,
        "reason": _text(reason, 500),
        "note": _text(note, 500),
        "previous_quality_score": previous_score,
        "previous_issue_codes": previous_issue_codes,
    }


def replan_slot(
    project_id: str,
    slot_id: str,
    owner_id: int,
    *,
    note: object = "",
    source: str = "manual",
) -> dict:
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.id == slot_id,
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        ))
        if not project or not slot:
            raise image_studio.ImageStudioError("电商套图槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
        _, workflow = _project_workflow(project)
        if workflow.get("mode") not in {"step", "auto"}:
            raise image_studio.ImageStudioError("整组批量项目不支持槽位重规划。", "IMAGE_ECOM_WORKFLOW_STATE")
        if workflow.get("current_slot_key") != slot.slot_key:
            raise image_studio.ImageStudioError("只能重规划当前流程槽位。", "IMAGE_ECOM_WORKFLOW_STATE")
        if workflow.get("state") not in {"awaiting_confirmation", "failed", "reviewing"}:
            raise image_studio.ImageStudioError("当前状态不能重规划槽位。", "IMAGE_ECOM_WORKFLOW_STATE")
        current_job = session.get(ImageJob, slot.job_id) if slot.job_id else None
        if current_job and current_job.status in {"queued", "running"}:
            raise image_studio.ImageStudioError("当前槽位仍在生成，请等待完成。", "IMAGE_ECOM_SLOT_RUNNING")
        settings = _read_ecom_settings(session)
        assistant, channel = _assistant_state(session, settings)
        if not assistant.get("configured"):
            raise image_studio.ImageStudioError(
                assistant.get("reason") or "请先配置电商策划模型。",
                "IMAGE_ECOM_AI_NOT_CONFIGURED",
            )
        channel_payload = _adaptive_channel_payload(channel) if channel else None
        if channel_payload is None:
            raise image_studio.ImageStudioError(
                "当前渠道不支持 AI 槽位重规划。",
                "IMAGE_ECOM_REPLAN_UNAVAILABLE",
            )
        snapshot = _build_slot_replan_snapshot(
            project,
            slot,
            workflow,
            settings,
            _text(note, 500),
            source,
        )
    response = _request_slot_replan(snapshot, channel_payload, settings)
    candidate = _normalize_replanned_slot(snapshot, response["slot"])
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, project_id, owner_id)
        if project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        params, workflow = _project_workflow(project)
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.id == slot_id,
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        ).with_for_update())
        if (
            slot is None
            or workflow.get("current_slot_key") != slot.slot_key
            or workflow.get("state") not in {"awaiting_confirmation", "failed", "reviewing"}
        ):
            raise image_studio.ImageStudioError("槽位状态已变化，请刷新后重试。", "IMAGE_ECOM_WORKFLOW_STATE")
        replan_counts = dict(workflow.get("replan_counts") or {})
        replan_counts[slot.slot_key] = int(replan_counts.get(slot.slot_key, 0)) + 1
        workflow["replan_counts"] = replan_counts
        applied = _apply_replanned_slot(
            project,
            slot,
            candidate,
            params,
            note=_text(note, 500),
            reason=response.get("reason") or "",
            source=source,
            attempt=replan_counts[slot.slot_key],
        )
        workflow["review"] = None
        workflow["pending_action"] = None
        _append_workflow_history(workflow, {
            "event": "slot_replanned",
            "slot_key": slot.slot_key,
            "job_id": workflow.get("current_job_id"),
            "source": source,
            "summary": applied.get("reason") or applied.get("note"),
            "previous_template_id": applied.get("previous_template_id"),
            "template_id": applied.get("template_id"),
            "previous_quality_score": applied.get("previous_quality_score"),
            "replan_issue_codes": applied.get("previous_issue_codes") or [],
            "attempt": replan_counts[slot.slot_key],
        })
        _persist_project_workflow(project, params, workflow)
    retry_slot(project_id, slot_id, owner_id, workflow_retry=True)
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


_STYLE_LOCK_FEEDBACK_FIELDS = (
    "visual_direction",
    "palette",
    "color_temperature",
    "lighting",
    "background",
    "typography",
    "layout_system",
    "icon_system",
    "product_presentation",
    "camera",
)


def _normalize_director_style_update(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    candidate: dict = {}
    for field in _STYLE_LOCK_FEEDBACK_FIELDS:
        raw_value = value.get(field)
        if raw_value in (None, "", []):
            continue
        if field == "palette":
            raw_items = raw_value if isinstance(raw_value, list) else re.split(r"[\s,，]+", str(raw_value))
            colors = [
                color
                for item in raw_items[:8]
                if (color := _normalize_hex(str(item)))
            ]
            if colors:
                candidate[field] = list(dict.fromkeys(colors))
            continue
        text_value = _text(raw_value, 500)
        if text_value:
            candidate[field] = text_value
    if not candidate:
        return {}
    normalized = _normalize_style_lock(candidate, candidate.get("palette") or [])
    return {
        field: normalized[field]
        for field in _STYLE_LOCK_FEEDBACK_FIELDS
        if field in candidate
    }


def _apply_style_lock_feedback(project: ImageEcomProject, value: object) -> bool:
    update = _normalize_director_style_update(value)
    if not update:
        return False
    current = _normalize_style_lock(_json(project.style_lock_json, {}), [])
    merged = {**current, **update}
    normalized = _normalize_style_lock(merged, merged.get("palette") or [])
    project.style_lock_json = json.dumps(normalized, ensure_ascii=False)
    project.updated_at = image_studio.now()
    return True


def _commit_style_lock_feedback(
    project_id: str,
    owner_id: int,
    value: object,
) -> bool:
    if not _normalize_director_style_update(value):
        return False
    with SessionLocal.begin() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).with_for_update())
        if project is None:
            return False
        return _apply_style_lock_feedback(project, value)


def _normalize_director_plan_update(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    result: dict = {}
    prompt_mode = _text(value.get("prompt_mode"), 16).lower()
    if prompt_mode in _VISUAL_PLAN_PROMPT_MODES:
        result["prompt_mode"] = prompt_mode
    for field, limit in _DIRECTOR_VISUAL_TEXT_FIELDS.items():
        if field == "creative_prompt":
            text_value = _sanitize_creative_prompt(value.get(field))
        elif field == "final_prompt":
            text_value = (
                _sanitize_creative_prompt(
                    value.get(field),
                    max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
                )
                if prompt_mode == "direct"
                else _sanitize_final_prompt(value.get(field))
            )
        else:
            text_value = _text(value.get(field), limit)
        if text_value:
            result[field] = text_value
    for field, (low, high) in _VISUAL_PLAN_NUMERIC_LIMITS.items():
        raw_value = value.get(field)
        if raw_value in (None, ""):
            continue
        try:
            number = int(round(float(raw_value)))
        except (TypeError, ValueError):
            continue
        result[field] = max(low, min(high, number))
    category = _visual_key(value.get("camera_angle"))
    if category in _VISUAL_CATEGORIES:
        result["camera_angle"] = category
    framing = _visual_key(value.get("framing"))
    if framing in _VISUAL_FRAMINGS:
        result["framing"] = framing
    background_hex = _normalize_hex(str(value.get("background_hex") or ""))
    if background_hex:
        result["background_hex"] = background_hex
    return result


def _composition_anchor(value: object) -> str:
    text = _visual_key(value)
    if not text:
        return "unspecified"
    for anchor, tokens in (
        ("split", ("split", "side-by-side", "comparison")),
        ("grid", ("grid", "matrix")),
        ("two_column", ("two-column", "two column")),
        ("foreground", ("foreground", "depth")),
        ("diagonal", ("diagonal",)),
        ("centered", ("centered", "central")),
        ("left", ("left",)),
        ("right", ("right",)),
        ("vertical", ("vertical", "stack")),
    ):
        if any(token in text for token in tokens):
            return anchor
    return text[:48]


def _visual_plan_signature(plan: object) -> dict[str, str]:
    if not isinstance(plan, dict):
        return {}
    return {
        "camera_angle": _visual_key(plan.get("camera_angle")) or "unspecified",
        "framing": _visual_key(plan.get("framing")) or "unspecified",
        "composition": _composition_anchor(plan.get("composition")),
        "background_hex": _normalize_hex(str(plan.get("background_hex") or "")) or "none",
    }


def _signature_distance(first: dict, second: dict) -> int:
    fields = ("camera_angle", "framing", "composition", "background_hex")
    return sum(1 for field in fields if first.get(field) != second.get(field))


def _build_retry_variation(
    slot_key: str,
    template_id: str,
    current_plan: object,
    failed_signatures: list[dict],
    structure_spec: Optional[dict] = None,
) -> dict:
    """为重复失败的构图选择尚未使用的镜头、取景和视觉重心。"""
    plan = current_plan if isinstance(current_plan, dict) else {}
    item = {
        "slot_key": slot_key,
        "template_id": template_id,
        "structure_spec": structure_spec if isinstance(structure_spec, dict) else {},
    }
    update: dict = {}
    failed = [item for item in failed_signatures if isinstance(item, dict)]
    current_camera = _visual_key(plan.get("camera_angle"))
    allowed_angles = list(dict.fromkeys(_slot_allowed_categories(item)))
    failed_cameras = {
        _visual_key(signature.get("camera_angle"))
        for signature in failed
        if _visual_key(signature.get("camera_angle"))
    }
    angle_candidates = [
        angle for angle in allowed_angles
        if angle != current_camera and angle not in failed_cameras
    ] or [angle for angle in allowed_angles if angle != current_camera]
    if angle_candidates:
        camera = angle_candidates[len(failed) % len(angle_candidates)]
        update["camera_angle"] = camera
    else:
        camera = current_camera

    current_framing = _visual_key(plan.get("framing"))
    if camera == "macro":
        if current_framing != "macro":
            update["framing"] = "macro"
    elif _slot_is_framing_flexible(item) and current_framing != "macro":
        framing_candidates = [
            framing for framing in ("mid", "close", "full")
            if framing != current_framing
        ]
        framing_candidates.sort(key=lambda framing: (
            framing == "full",
            sum(
                1 for signature in failed
                if _visual_key(signature.get("framing")) == framing
            ),
        ))
        if framing_candidates:
            update["framing"] = framing_candidates[0]

    alternatives = (
        (
            "diagonal",
            "preserve required template structure; off-center diagonal composition with the product "
            "on the left third and open breathing space on the right",
            "Build a clear diagonal visual flow with the product dominant and generous negative space.",
        ),
        (
            "right",
            "preserve required template structure; right-third asymmetric composition with the product "
            "slightly lower in frame and open upper space",
            "Use an asymmetric hierarchy with the product placed right and a calm open counterweight.",
        ),
        (
            "foreground",
            "preserve required template structure; layered foreground composition with depth-separated "
            "product placement and an open background",
            "Create visible depth separation while keeping one unmistakable focal product.",
        ),
        (
            "centered",
            "preserve required template structure; centered radial composition with one strong focal "
            "point and balanced peripheral space",
            "Use a restrained radial composition around one unmistakable product feature.",
        ),
    )
    used_anchors = {
        _composition_anchor(signature.get("composition"))
        for signature in failed
    }
    chosen = next(
        (entry for entry in alternatives if entry[0] not in used_anchors),
        alternatives[len(failed) % len(alternatives)],
    )
    update["composition"] = chosen[1]
    update["creative_direction"] = chosen[2]
    return update


def _prepare_retry_plan(slot: ImageEcomSlot, workflow: dict, plan_update: object) -> dict:
    render_spec = _json(slot.render_json, {})
    current_plan = (
        render_spec.get("visual_plan")
        if isinstance(render_spec, dict) and isinstance(render_spec.get("visual_plan"), dict)
        else {}
    )
    structure_spec = (
        render_spec.get("structure_spec")
        if isinstance(render_spec, dict) and isinstance(render_spec.get("structure_spec"), dict)
        else {}
    )
    normalized_update = _normalize_director_plan_update(plan_update)
    failed_by_slot = workflow.get("failed_attempts")
    failed_by_slot = dict(failed_by_slot) if isinstance(failed_by_slot, dict) else {}
    attempts = [
        dict(item)
        for item in (failed_by_slot.get(slot.slot_key) or [])
        if isinstance(item, dict)
    ][-6:]
    current_signature = _visual_plan_signature(current_plan)
    if current_signature and current_signature not in attempts:
        attempts.append(current_signature)
    candidate = {**current_plan, **normalized_update}
    candidate_signature = _visual_plan_signature(candidate)
    needs_variation = (
        bool(attempts)
        and any(_signature_distance(candidate_signature, item) == 0 for item in attempts)
    )
    result = dict(normalized_update)
    if needs_variation:
        result.update(_build_retry_variation(
            slot.slot_key,
            slot.template_id,
            candidate,
            attempts,
            structure_spec=structure_spec,
        ))
    failed_by_slot[slot.slot_key] = attempts[-6:]
    workflow["failed_attempts"] = failed_by_slot
    return result


def _clear_failed_attempts(workflow: dict, slot_key: str) -> None:
    failed_by_slot = workflow.get("failed_attempts")
    if isinstance(failed_by_slot, dict):
        failed_by_slot = dict(failed_by_slot)
        failed_by_slot.pop(slot_key, None)
        workflow["failed_attempts"] = failed_by_slot


_DIRECTOR_BASELINE_FIELDS = ("lighting", "background_hex", "headline_pt", "label_pt")


def _merge_director_baseline(workflow: dict, plan_update: object) -> None:
    if not isinstance(plan_update, dict):
        return
    normalized = _normalize_director_plan_update({
        field: plan_update.get(field)
        for field in _DIRECTOR_BASELINE_FIELDS
        if field in plan_update
    })
    if not normalized:
        return
    baseline = workflow.get("director_baseline")
    baseline = dict(baseline) if isinstance(baseline, dict) else {}
    baseline.update(normalized)
    workflow["director_baseline"] = baseline


def _director_baseline_note(workflow: dict) -> str:
    baseline = workflow.get("director_baseline")
    if not isinstance(baseline, dict):
        return ""
    parts = []
    lighting = _text(baseline.get("lighting"), 180)
    if lighting:
        parts.append(f"lighting {lighting}")
    background_hex = _normalize_hex(str(baseline.get("background_hex") or ""))
    if background_hex:
        parts.append(f"background {background_hex}")
    try:
        headline_pt = int(baseline.get("headline_pt"))
    except (TypeError, ValueError):
        headline_pt = 0
    if headline_pt:
        parts.append(f"headlines around {headline_pt}pt")
    try:
        label_pt = int(baseline.get("label_pt"))
    except (TypeError, ValueError):
        label_pt = 0
    if label_pt:
        parts.append(f"labels around {label_pt}pt")
    if not parts:
        return ""
    return "Apply this suite-wide feedback baseline consistently: " + "; ".join(parts) + "."


def _apply_director_direction(
    project: ImageEcomProject,
    slot: ImageEcomSlot,
    direction: object,
    plan_update: Optional[dict] = None,
) -> bool:
    render_spec = _json(slot.render_json, {})
    render_spec = dict(render_spec) if isinstance(render_spec, dict) else {}
    visual_plan = _apply_visual_plan_direction(
        render_spec.get("visual_plan"),
        direction,
        plan_update,
    )
    if visual_plan is None:
        return False
    render_spec["visual_plan"] = visual_plan
    slot.render_json = json.dumps(render_spec, ensure_ascii=False)
    prepared = _compile_existing_slot(project, slot)
    _persist_compiled_slot(slot, prepared)
    return True


def _apply_visual_plan_direction(
    value: object,
    direction: object,
    plan_update: Optional[dict] = None,
) -> Optional[dict]:
    note = _text(direction, 520)
    update = _normalize_director_plan_update(plan_update)
    if not note and not update:
        return None
    visual_plan = dict(value) if isinstance(value, dict) else {}
    if (
        update
        and visual_plan.get("prompt_mode") == "direct"
        and isinstance(plan_update, dict)
        and plan_update.get("final_prompt")
    ):
        direct_prompt = _sanitize_creative_prompt(
            plan_update.get("final_prompt"),
            max_length=ECOM_FINAL_PROMPT_TEXT_MAX,
        )
        if direct_prompt:
            update["final_prompt"] = direct_prompt
    if update:
        if "final_prompt" not in update:
            visual_plan.pop("final_prompt", None)
            if "prompt_mode" not in update:
                visual_plan.pop("prompt_mode", None)
        visual_plan.update(update)
        visual_plan["origin"] = "ai"
    if note:
        visual_plan["director_note"] = note
        if "final_prompt" not in update:
            visual_plan.pop("final_prompt", None)
            visual_plan.pop("prompt_mode", None)
    return visual_plan


def _lock_adaptive_project(session, project_id: str, owner_id: int) -> Optional[ImageEcomProject]:
    image_studio._lock_owner(session, int(owner_id))
    return session.scalar(select(ImageEcomProject).where(
        ImageEcomProject.id == project_id,
        ImageEcomProject.owner_id == int(owner_id),
        ImageEcomProject.deleted_at.is_(None),
    ).with_for_update())


def _maybe_auto_replan_chat_job(job_id: str, reason: str = "") -> bool:
    """对话生成完成后在服务端继续质检、规划和重做，不依赖浏览器在线。"""
    owner_id = 0
    slot_key = ""
    note = ""
    with SessionLocal() as session:
        job = session.get(ImageJob, job_id)
        if job is None or job.deleted_at:
            return False
        params = _json(job.params_json, {})
        if not isinstance(params, dict):
            return False
        if params.get("ecom_workflow_mode") in {"step", "auto"}:
            return False
        project_id = _text(params.get("ecom_project_id"), 64)
        slot_id = _text(params.get("ecom_slot_id"), 64)
        if not project_id or not slot_id:
            return False
        project = session.get(ImageEcomProject, project_id)
        slot = session.get(ImageEcomSlot, slot_id)
        if (
            project is None
            or project.deleted_at
            or slot is None
            or slot.project_id != project_id
            or slot.job_id != job_id
        ):
            return False
        _, workflow = _project_workflow(project)
        if workflow.get("mode") != "batch":
            return False
        render_spec = _json(slot.render_json, {})
        if not isinstance(render_spec, dict) or render_spec.get("chat_agent_auto") is not True:
            return False
        max_iterations = int(
            render_spec.get("chat_agent_max_iterations")
            or ECOM_CHAT_AGENT_MAX_ITERATIONS
        )
        if int(render_spec.get("chat_agent_iterations") or 0) >= max_iterations:
            return False
        if job.status in {"failed", "timed_out"}:
            note = (
                _text(reason, 500) or _text(job.error_message, 500)
                or "上一轮图片生成失败，请调整方案后重新生成。"
            )
        elif job.status == "succeeded":
            qa = render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {}
            if _text(qa.get("status"), 24) not in {"passed", "warning", "failed", "skipped"}:
                return False
            if not _adaptive_qa_requires_retry({"qa": qa}):
                return False
            issues = [
                _text(item.get("message"), 240)
                for item in (qa.get("issues") if isinstance(qa.get("issues"), list) else [])
                if isinstance(item, dict) and _text(item.get("message"), 240)
            ][:4]
            note = "；".join(part for part in [
                _text(qa.get("summary"), 500),
                *issues,
            ] if part)
        else:
            return False
        owner_id = int(job.owner_id)
        slot_key = slot.slot_key
    try:
        auto_replan_chat_slot(
            project_id,
            slot_key,
            owner_id,
            note=note,
        )
        return True
    except image_studio.ImageStudioError as exc:
        if exc.code in {"IMAGE_ECOM_SLOT_CHANGED", "IMAGE_ECOM_CHAT_AGENT_LIMIT"}:
            return False
        logger.warning("对话生成服务端自动重规划失败：%s (%s)", job_id, exc.code)
        with SessionLocal.begin() as session:
            job = session.get(ImageJob, job_id)
            params = _json(job.params_json, {}) if job else {}
            slot = session.get(ImageEcomSlot, params.get("ecom_slot_id")) if isinstance(params, dict) else None
            if slot is not None and slot.job_id == job_id:
                render_spec = _json(slot.render_json, {})
                render_spec = render_spec if isinstance(render_spec, dict) else {}
                render_spec["chat_agent_auto_error"] = {
                    "code": exc.code,
                    "message": _text(str(exc), 500),
                    "at": image_studio.now().isoformat(),
                }
                slot.render_json = json.dumps(render_spec, ensure_ascii=False)
                slot.updated_at = image_studio.now()
        return False


def get_slot_generation_snapshot(
    project_id: str,
    slot_id: str,
    owner_id: int,
) -> Optional[dict]:
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.id == slot_id,
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.owner_id == int(owner_id),
        ))
        if project is None or slot is None:
            return None
        job = session.get(ImageJob, slot.job_id) if slot.job_id else None
        render_spec = _json(slot.render_json, {})
        render_spec = render_spec if isinstance(render_spec, dict) else {}
        qa = render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {}
        qa_status = _text(qa.get("status"), 24)
        qa_done = qa_status in {"passed", "warning", "failed", "skipped"}
        iterations = int(render_spec.get("chat_agent_iterations") or 0)
        max_iterations = int(
            render_spec.get("chat_agent_max_iterations")
            or ECOM_CHAT_AGENT_MAX_ITERATIONS
        )
        auto_error = render_spec.get("chat_agent_auto_error")
        auto_error = auto_error if isinstance(auto_error, dict) else None
        auto_enabled = render_spec.get("chat_agent_auto") is True and auto_error is None
        needs_replan = qa_done and _adaptive_qa_requires_retry({"qa": qa})
        job_status = _text(job.status, 24) if job else ""
        auto_pending = False
        if job is None:
            terminal = True
        elif job_status in {"queued", "running"}:
            terminal = False
        elif job_status in {"failed", "timed_out"}:
            auto_pending = auto_enabled and iterations < max_iterations
            terminal = not auto_pending
        elif job_status == "cancelled":
            terminal = True
        elif job_status == "succeeded":
            if not qa_done:
                terminal = False
            else:
                auto_pending = auto_enabled and iterations < max_iterations and needs_replan
                terminal = not auto_pending
        else:
            terminal = False
        job_data = image_studio._job_dict(session, job) if job else {}
        history = render_spec.get("chat_agent_history")
        history = history if isinstance(history, list) else []
        return {
            "project_id": project_id,
            "slot_id": slot.id,
            "slot_key": slot.slot_key,
            "title": slot.title,
            "job_id": job.id if job else "",
            "status": job_status,
            "progress": int(job.progress or 0) if job else 0,
            "assets": job_data.get("assets") or [],
            "previews": job_data.get("previews") or [],
            "error_message": _text(job.error_message, 500) if job else "",
            "quality": {
                "status": qa_status,
                "score": qa.get("score"),
                "summary": _text(qa.get("summary"), 500),
                "identity_status": _text(qa.get("identity_status"), 24),
                "issues": qa.get("issues") if isinstance(qa.get("issues"), list) else [],
            } if qa else None,
            "iteration": iterations,
            "max_iterations": max_iterations,
            "history_length": len(history),
            "needs_replan": needs_replan,
            "auto_pending": auto_pending,
            "auto_error": auto_error,
            "terminal": terminal,
        }


def handle_adaptive_job_review(job_id: str) -> None:
    """质检完成后推进逐张确认或自动迭代，不占用质检线程之外的调度线程。"""
    chat_agent_job = False
    with SessionLocal() as session:
        probe = session.get(ImageJob, job_id)
        if probe is None:
            return
        owner_id = probe.owner_id
        probe_params = _json(probe.params_json, {})
        if not isinstance(probe_params, dict):
            return
        if probe_params.get("ecom_workflow_mode") not in {"step", "auto"}:
            chat_agent_job = True
            project_id = ""
        else:
            project_id = _text(probe_params.get("ecom_project_id"), 64)
    if chat_agent_job:
        _maybe_auto_replan_chat_job(job_id)
        return
    if owner_id is None or not project_id:
        return
    snapshot = None
    channel_payload = None
    settings: dict = {}
    with SessionLocal.begin() as session:
        image_studio._lock_owner(session, int(owner_id))
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).with_for_update())
        if project is None:
            return
        job = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update())
        params = _json(job.params_json, {}) if job else {}
        slot = session.get(ImageEcomSlot, params.get("ecom_slot_id")) if isinstance(params, dict) else None
        project_params, workflow = _project_workflow(project)
        if (
            not job
            or not slot
            or slot.job_id != job_id
            or workflow["mode"] not in {"step", "auto"}
            or workflow.get("state") != "generating"
            or workflow.get("current_job_id") != job_id
        ):
            return
        snapshot, channel_payload, settings = _build_adaptive_review_snapshot(session, project, slot, job, workflow)
        workflow["state"] = "reviewing"
        _persist_project_workflow(
            project,
            project_params,
            workflow,
            status="paused" if workflow.get("pause_requested") else "running",
        )
    if snapshot is None:
        return
    review = _request_adaptive_review(snapshot, channel_payload, settings)
    project_id = _text(snapshot.get("project_id"), 64)
    slot_id = _text(snapshot.get("slot_id"), 64)
    slot_key = _text((snapshot.get("current_slot") or {}).get("slot_key"), 80)
    if not project_id or not slot_id or not slot_key:
        return
    if snapshot.get("mode") == "step":
        with SessionLocal.begin() as session:
            project = _lock_adaptive_project(session, project_id, owner_id)
            if project is None:
                return
            project_params, workflow = _project_workflow(project)
            if workflow.get("state") != "reviewing" or workflow.get("current_job_id") != job_id:
                return
            workflow.update({
                "state": "awaiting_confirmation",
                "review": review,
                "pause_requested": False,
                "pending_action": None,
            })
            _append_workflow_history(workflow, {
                "event": "review_ready",
                "slot_key": slot_key,
                "job_id": job_id,
                "decision": review["decision"],
                "summary": review["summary"],
                "source": review["source"],
                "issue_codes": _snapshot_issue_codes(snapshot),
            })
            _persist_project_workflow(project, project_params, workflow, status="awaiting_confirmation", error="")
        return
    replan_allowed = (
        review["decision"] == "replan"
        and int(snapshot.get("replan_count") or 0) < int(snapshot.get("max_replans") or ECOM_WORKFLOW_DEFAULT_MAX_REPLANS)
    )
    if replan_allowed:
        replan_note = review.get("retry_instruction") or review.get("summary") or ""
        try:
            _commit_style_lock_feedback(
                project_id,
                int(owner_id),
                review.get("style_lock_update"),
            )
            replan_slot(
                project_id,
                slot_id,
                int(owner_id),
                note=replan_note,
                source="auto",
            )
            return
        except image_studio.ImageStudioError as exc:
            with SessionLocal.begin() as session:
                project = _lock_adaptive_project(session, project_id, owner_id)
                if project is None:
                    return
                project_params, workflow = _project_workflow(project)
                if workflow.get("state") != "reviewing" or workflow.get("current_job_id") != job_id:
                    return
                _append_workflow_history(workflow, {
                    "event": "replan_failed",
                    "slot_key": slot_key,
                    "job_id": job_id,
                    "summary": str(exc)[:500],
                    "error_code": getattr(exc, "code", ""),
                    "issue_codes": _snapshot_issue_codes(snapshot),
                })
                _persist_project_workflow(project, project_params, workflow, status="running", error="")
            review = {
                **review,
                "decision": "retry",
                "retry_instruction": replan_note,
            }
    retry_allowed = (
        review["decision"] == "retry"
        and bool(review.get("retry_instruction"))
        and int(snapshot.get("retry_count") or 0) < int(snapshot.get("max_retries") or ECOM_WORKFLOW_DEFAULT_MAX_RETRIES)
    )
    should_schedule = False
    if retry_allowed:
        retry_deferred = False
        with SessionLocal.begin() as session:
            project = _lock_adaptive_project(session, project_id, owner_id)
            if project is None:
                return
            project_params, workflow = _project_workflow(project)
            if workflow.get("state") != "reviewing" or workflow.get("current_job_id") != job_id:
                return
            slot = session.scalar(select(ImageEcomSlot).where(
                ImageEcomSlot.id == slot_id,
                ImageEcomSlot.project_id == project_id,
                ImageEcomSlot.owner_id == int(owner_id),
            ).with_for_update())
            if slot is None:
                return
            retry_plan = _prepare_retry_plan(slot, workflow, review.get("retry_plan"))
            _apply_style_lock_feedback(project, review.get("style_lock_update"))
            _apply_director_direction(
                project,
                slot,
                review["retry_instruction"],
                retry_plan,
            )
            batch = session.get(ImageJobBatch, project.batch_id) if project.batch_id else None
            if workflow.get("pause_requested") or (batch and batch.status == "paused"):
                workflow.update({
                    "state": "paused",
                    "review": review,
                    "pending_action": {
                        "type": "retry_current",
                        "slot_id": slot.id,
                        "slot_key": slot.slot_key,
                    },
                })
                _append_workflow_history(workflow, {
                    "event": "retry_deferred",
                    "slot_key": slot.slot_key,
                    "job_id": job_id,
                    "summary": review["summary"],
                })
                _persist_project_workflow(project, project_params, workflow, status="paused")
                retry_deferred = True
            else:
                workflow["review"] = None
                _append_workflow_history(workflow, {
                    "event": "auto_retry",
                    "slot_key": slot.slot_key,
                    "job_id": job_id,
                    "decision": "retry",
                    "summary": review["summary"],
                    "instruction": review["retry_instruction"],
                    "issue_codes": _snapshot_issue_codes(snapshot),
                })
                _persist_project_workflow(project, project_params, workflow, status="running", error="")
        if not retry_deferred:
            try:
                retry_slot(project_id, slot_id, owner_id, workflow_retry=True)
            except image_studio.ImageStudioError as exc:
                with SessionLocal.begin() as session:
                    project = _lock_adaptive_project(session, project_id, owner_id)
                    if project is None:
                        return
                    project_params, workflow = _project_workflow(project)
                    if workflow.get("state") != "reviewing" or workflow.get("current_job_id") != job_id:
                        return
                    workflow.update({
                        "state": "paused",
                        "review": review,
                        "pending_action": {
                            "type": "retry_current",
                            "slot_id": slot_id,
                            "slot_key": slot_key,
                        },
                    })
                    _append_workflow_history(workflow, {
                        "event": "auto_retry_deferred",
                        "slot_key": slot_key,
                        "job_id": job_id,
                        "summary": str(exc)[:500],
                        "error_code": getattr(exc, "code", ""),
                        "issue_codes": _snapshot_issue_codes(snapshot),
                    })
                    _persist_project_workflow(project, project_params, workflow, status="paused", error=str(exc))
                return
        return
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, project_id, owner_id)
        if project is None:
            return
        project_params, workflow = _project_workflow(project)
        if workflow.get("state") != "reviewing" or workflow.get("current_job_id") != job_id:
            return
        current_slot = session.get(ImageEcomSlot, slot_id)
        if current_slot is None:
            return
        next_slot = session.scalar(select(ImageEcomSlot).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.job_id.is_(None),
            ImageEcomSlot.order_index > current_slot.order_index,
        ).order_by(ImageEcomSlot.order_index).limit(1))
        next_instruction = review.get("next_instruction") if next_slot else ""
        next_plan = review.get("next_plan") if next_slot and isinstance(review.get("next_plan"), dict) else {}
        _apply_style_lock_feedback(project, review.get("style_lock_update"))
        baseline_note = _director_baseline_note(workflow) if next_slot else ""
        combined_instruction = " ".join(
            part for part in (baseline_note, _text(next_instruction, 360)) if part
        )
        applied_next = (
            _apply_director_direction(project, next_slot, combined_instruction, next_plan)
            if next_slot and (combined_instruction or next_plan)
            else False
        )
        if next_slot:
            _merge_director_baseline(workflow, next_plan)
        _clear_failed_attempts(workflow, slot_key)
        review_record = {**review, "auto_action": "accept", "applied_next": applied_next}
        workflow.update({
            "review": None,
            "last_review": review_record,
        })
        batch = session.get(ImageJobBatch, project.batch_id) if project.batch_id else None
        if next_slot is None:
            workflow.update({
                "state": "completed",
                "pending_action": None,
                "pause_requested": False,
            })
            if batch and batch.status not in {"cancelled", "completed"}:
                batch.status, batch.finished_at, batch.updated_at = "completed", image_studio.now(), image_studio.now()
            _append_workflow_history(workflow, {
                "event": "slot_accepted",
                "slot_key": slot_key,
                "job_id": job_id,
                "decision": review["decision"],
                "summary": review["summary"],
                "issue_codes": _snapshot_issue_codes(snapshot),
            })
            _persist_project_workflow(project, project_params, workflow, status="completed", error="")
        elif workflow.get("pause_requested") or (batch and batch.status == "paused"):
            workflow.update({
                "state": "paused",
                "pending_action": {"type": "next", "slot_key": next_slot.slot_key},
            })
            _append_workflow_history(workflow, {
                "event": "slot_accepted",
                "slot_key": slot_key,
                "job_id": job_id,
                "decision": review["decision"],
                "summary": review["summary"],
                "issue_codes": _snapshot_issue_codes(snapshot),
            })
            _persist_project_workflow(project, project_params, workflow, status="paused", error="")
        else:
            workflow.update({
                "state": "ready",
                "pending_action": None,
            })
            _append_workflow_history(workflow, {
                "event": "slot_accepted",
                "slot_key": slot_key,
                "job_id": job_id,
                "decision": review["decision"],
                "summary": review["summary"],
                "next_instruction": combined_instruction,
                "applied_next": applied_next,
                "issue_codes": _snapshot_issue_codes(snapshot),
            })
            _persist_project_workflow(project, project_params, workflow, status="running", error="")
            should_schedule = True
    if should_schedule:
        image_studio.schedule_pending_for_owner(owner_id)


def handle_adaptive_job_failed(job_id: str, reason: str = "") -> None:
    chat_agent_job = False
    with SessionLocal() as session:
        owner_id = session.scalar(select(ImageJob.owner_id).where(ImageJob.id == job_id))
        job = session.get(ImageJob, job_id)
        params = _json(job.params_json, {}) if job else {}
        if not isinstance(params, dict):
            return
        if params.get("ecom_workflow_mode") not in {"step", "auto"}:
            chat_agent_job = True
            project_id = None
        else:
            project_id = params.get("ecom_project_id")
    if chat_agent_job:
        _maybe_auto_replan_chat_job(job_id, reason)
        return
    if owner_id is None or not project_id:
        return
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, str(project_id), owner_id)
        if project is None:
            return
        project_params, workflow = _project_workflow(project)
        if (
            workflow["mode"] not in {"step", "auto"}
            or workflow.get("state") not in {"generating", "reviewing"}
            or workflow.get("current_job_id") != job_id
        ):
            return
        message = _text(reason, 500) or _text(job.error_message if job else "", 500) or "当前图片生成失败。"
        review = {
            "decision": "retry",
            "summary": message,
            "issues": [message],
            "retry_instruction": "",
            "next_instruction": "",
            "next_slot_key": "",
            "source": "system",
            "reviewed_at": image_studio.now().isoformat(),
        }
        workflow.update({
            "state": "failed",
            "review": review,
            "pending_action": None,
            "pause_requested": False,
        })
        _append_workflow_history(workflow, {
            "event": "generation_failed",
            "slot_key": workflow.get("current_slot_key", ""),
            "job_id": job_id,
            "summary": message,
        })
        _persist_project_workflow(project, project_params, workflow, status="failed", error=message)


def recover_adaptive_workflows() -> None:
    """服务重启后接续被中断的逐张审核与调度。"""
    review_job_ids: list[str] = []
    failed_job_ids: list[str] = []
    enqueue_jobs: list[tuple[str, dict]] = []
    ready_owner_ids: set[int] = set()
    with SessionLocal.begin() as session:
        projects = session.scalars(select(ImageEcomProject).where(
            ImageEcomProject.deleted_at.is_(None),
            ImageEcomProject.params_json.like('%"workflow"%'),
        ).order_by(ImageEcomProject.updated_at.desc())).all()
        for project in projects:
            _, workflow = _project_workflow(project)
            if workflow["mode"] not in {"step", "auto"}:
                continue
            state = workflow.get("state")
            if state == "ready":
                ready_owner_ids.add(project.owner_id)
                continue
            if state == "reviewing":
                workflow["state"] = "generating"
                _persist_project_workflow(project, _json(project.params_json, {}), workflow)
                state = "generating"
            if state != "generating":
                continue
            job_id = _text(workflow.get("current_job_id"), 64)
            job = session.get(ImageJob, job_id) if job_id else None
            if job is None or job.deleted_at:
                continue
            params = _json(job.params_json, {})
            params = params if isinstance(params, dict) else {}
            slot = session.get(ImageEcomSlot, params.get("ecom_slot_id"))
            if job.status == "succeeded":
                render_spec = _json(slot.render_json, {}) if slot else {}
                qa = render_spec.get("qa") if isinstance(render_spec, dict) else {}
                qa_status = qa.get("status") if isinstance(qa, dict) else ""
                if qa_status in {"passed", "warning", "failed", "skipped"}:
                    review_job_ids.append(job.id)
                elif not qa_status:
                    enqueue_jobs.append((job.id, params))
            elif job.status in {"failed", "timed_out"}:
                failed_job_ids.append(job.id)
        chat_slots = session.scalars(select(ImageEcomSlot).where(
            ImageEcomSlot.job_id.is_not(None),
            ImageEcomSlot.render_json.like('%"chat_agent_auto"%'),
        )).all()
        for slot in chat_slots:
            project = session.get(ImageEcomProject, slot.project_id)
            render_spec = _json(slot.render_json, {})
            if (
                project is None
                or project.deleted_at
                or not isinstance(render_spec, dict)
                or render_spec.get("chat_agent_auto") is not True
            ):
                continue
            job = session.get(ImageJob, slot.job_id)
            if job is None or job.deleted_at:
                continue
            iterations = int(render_spec.get("chat_agent_iterations") or 0)
            max_iterations = int(
                render_spec.get("chat_agent_max_iterations")
                or ECOM_CHAT_AGENT_MAX_ITERATIONS
            )
            if job.status in {"failed", "timed_out"} and iterations < max_iterations:
                failed_job_ids.append(job.id)
                continue
            if job.status != "succeeded":
                continue
            qa = render_spec.get("qa") if isinstance(render_spec.get("qa"), dict) else {}
            qa_status = _text(qa.get("status"), 24)
            if qa_status not in {"passed", "warning", "failed", "skipped"}:
                enqueue_jobs.append((job.id, _json(job.params_json, {})))
            elif (
                iterations < max_iterations
                and _adaptive_qa_requires_retry({"qa": qa})
            ):
                review_job_ids.append(job.id)
    review_job_ids = list(dict.fromkeys(review_job_ids))
    failed_job_ids = list(dict.fromkeys(failed_job_ids))
    unique_enqueue_jobs: list[tuple[str, dict]] = []
    seen_enqueue_ids: set[str] = set()
    for job_id, params in enqueue_jobs:
        if job_id in seen_enqueue_ids:
            continue
        seen_enqueue_ids.add(job_id)
        unique_enqueue_jobs.append((job_id, params))
    enqueue_jobs = unique_enqueue_jobs
    for job_id in review_job_ids:
        threading.Thread(
            target=_run_recovered_adaptive_review,
            args=(job_id,),
            daemon=True,
            name=f"ecom-review-recover-{job_id[:8]}",
        ).start()
    for job_id in failed_job_ids:
        handle_adaptive_job_failed(job_id)
    for job_id, params in enqueue_jobs:
        image_studio._enqueue_ecom_quality_check(job_id, params)
    for owner_id in ready_owner_ids:
        image_studio.schedule_pending_for_owner(owner_id)


def _run_recovered_adaptive_review(job_id: str) -> None:
    with _ADAPTIVE_RECOVERY_LOCK:
        if job_id in _ADAPTIVE_RECOVERY_RUNNING:
            return
        _ADAPTIVE_RECOVERY_RUNNING.add(job_id)
    try:
        handle_adaptive_job_review(job_id)
    except Exception as exc:  # noqa: BLE001 - 后台恢复失败保留项目状态，交人工重试
        logger.warning("电商逐张审片恢复失败：%s (%s)", job_id, type(exc).__name__)
    finally:
        with _ADAPTIVE_RECOVERY_LOCK:
            _ADAPTIVE_RECOVERY_RUNNING.discard(job_id)


def workflow_decision(
    project_id: str,
    owner_id: int,
    action: str,
    *,
    note: object = "",
    use_suggestion: bool = True,
) -> dict:
    if action not in {"continue", "retry", "replan"}:
        raise image_studio.ImageStudioError("流程操作无效。", "IMAGE_ECOM_WORKFLOW_ACTION_INVALID")
    note_text = _text(note, 360)
    if action == "replan":
        with SessionLocal() as session:
            project = session.scalar(select(ImageEcomProject).where(
                ImageEcomProject.id == project_id,
                ImageEcomProject.owner_id == int(owner_id),
                ImageEcomProject.deleted_at.is_(None),
            ))
            if project is None:
                raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
            _, workflow = _project_workflow(project)
            slot_key = _text(workflow.get("current_slot_key"), 80)
            slot = session.scalar(select(ImageEcomSlot).where(
                ImageEcomSlot.project_id == project_id,
                ImageEcomSlot.owner_id == int(owner_id),
                ImageEcomSlot.slot_key == slot_key,
            ))
            if slot is None:
                raise image_studio.ImageStudioError("当前槽位不存在。", "IMAGE_ECOM_SLOT_NOT_FOUND")
            slot_id = slot.id
        return replan_slot(
            project_id,
            slot_id,
            int(owner_id),
            note=note_text,
            source="manual",
        )
    schedule_next = False
    retry_target_id = ""
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, project_id, owner_id)
        if project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        project_params, workflow = _project_workflow(project)
        if workflow["mode"] not in {"step", "auto"}:
            raise image_studio.ImageStudioError("整组批量项目不支持逐张流程操作。", "IMAGE_ECOM_WORKFLOW_STATE")
        if action == "continue":
            if workflow["mode"] != "step" or workflow.get("state") != "awaiting_confirmation":
                raise image_studio.ImageStudioError("当前不在等待逐张确认状态。", "IMAGE_ECOM_WORKFLOW_STATE")
            current_slot_key = _text(workflow.get("current_slot_key"), 80)
            review = workflow.get("review") if isinstance(workflow.get("review"), dict) else {}
            batch = session.get(ImageJobBatch, project.batch_id) if project.batch_id else None
            current_slot = session.scalar(select(ImageEcomSlot).where(
                ImageEcomSlot.project_id == project_id,
                ImageEcomSlot.slot_key == current_slot_key,
            ))
            next_slot = session.scalar(select(ImageEcomSlot).where(
                ImageEcomSlot.project_id == project_id,
                ImageEcomSlot.job_id.is_(None),
                ImageEcomSlot.order_index > (current_slot.order_index if current_slot else -1),
            ).order_by(ImageEcomSlot.order_index).limit(1))
            direction = note_text
            next_plan: dict = {}
            if not note_text:
                _apply_style_lock_feedback(project, review.get("style_lock_update"))
            baseline_note = _director_baseline_note(workflow)
            plan_to_remember: dict = {}
            if not direction:
                if use_suggestion:
                    direction = " ".join(part for part in (
                        baseline_note,
                        _text(review.get("next_instruction"), 360),
                    ) if part)
                    next_plan = review.get("next_plan") if isinstance(review.get("next_plan"), dict) else {}
                    plan_to_remember = next_plan
                else:
                    direction = baseline_note
            applied_next = (
                _apply_director_direction(project, next_slot, direction, next_plan)
                if next_slot and (direction or next_plan)
                else False
            )
            if next_slot and plan_to_remember:
                _merge_director_baseline(workflow, plan_to_remember)
            _clear_failed_attempts(workflow, current_slot_key)
            workflow.update({
                "last_review": {**review, "applied_next": applied_next},
                "review": None,
                "pause_requested": False,
                "pending_action": None,
            })
            _append_workflow_history(workflow, {
                "event": "slot_confirmed",
                "slot_key": current_slot_key,
                "job_id": workflow.get("current_job_id"),
                "note": note_text,
                "applied_next": applied_next,
            })
            if next_slot is None:
                workflow["state"] = "completed"
                if batch and batch.status not in {"cancelled", "completed"}:
                    batch.status, batch.finished_at, batch.updated_at = "completed", image_studio.now(), image_studio.now()
                _persist_project_workflow(project, project_params, workflow, status="completed", error="")
            else:
                workflow["state"] = "ready"
                if batch and batch.status == "paused":
                    batch.status, batch.last_error, batch.updated_at = "active", None, image_studio.now()
                _persist_project_workflow(project, project_params, workflow, status="running", error="")
                schedule_next = True
        else:
            if workflow.get("state") not in {"awaiting_confirmation", "failed"}:
                raise image_studio.ImageStudioError("当前状态不能重做槽位。", "IMAGE_ECOM_WORKFLOW_STATE")
            slot_key = _text(workflow.get("current_slot_key"), 80)
            slot = session.scalar(select(ImageEcomSlot).where(
                ImageEcomSlot.project_id == project_id,
                ImageEcomSlot.owner_id == int(owner_id),
                ImageEcomSlot.slot_key == slot_key,
            ))
            if slot is None or not slot.job_id:
                raise image_studio.ImageStudioError("当前槽位没有可重做的任务。", "IMAGE_ECOM_SLOT_PENDING")
            batch = session.get(ImageJobBatch, project.batch_id) if project.batch_id else None
            if batch and batch.status == "paused":
                batch.status, batch.last_error, batch.updated_at = "active", None, image_studio.now()
            review = workflow.get("review") if isinstance(workflow.get("review"), dict) else {}
            if note_text:
                direction = note_text
                retry_plan: dict = {}
            else:
                _apply_style_lock_feedback(project, review.get("style_lock_update"))
                direction = _text(review.get("retry_instruction"), 360)
                retry_plan = review.get("retry_plan") if isinstance(review.get("retry_plan"), dict) else {}
                retry_plan = _prepare_retry_plan(slot, workflow, retry_plan)
            if direction or retry_plan:
                _apply_director_direction(project, slot, direction, retry_plan)
            _append_workflow_history(workflow, {
                "event": "manual_retry_requested",
                "slot_key": slot.slot_key,
                "job_id": slot.job_id,
                "note": note_text,
                "instruction": direction,
            })
            workflow.update({
                "pause_requested": False,
                "pending_action": None,
            })
            _persist_project_workflow(project, project_params, workflow)
            retry_target_id = slot.id
    if schedule_next:
        image_studio.schedule_pending_for_owner(owner_id)
    elif retry_target_id:
        retry_slot(project_id, retry_target_id, owner_id, workflow_retry=True)
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def control_project(project_id: str, owner_id: int, action: str) -> dict:
    if action not in {"pause", "resume", "cancel"}:
        raise image_studio.ImageStudioError("电商套图操作无效。", "IMAGE_ECOM_ACTION_INVALID")
    pending_retry_slot_id = ""
    workflow_mode = "batch"
    with SessionLocal.begin() as session:
        project = _lock_adaptive_project(session, project_id, owner_id)
        if not project or not project.batch_id:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        batch_id = project.batch_id
        project_params, workflow = _project_workflow(project)
        workflow_mode = workflow["mode"]
        if workflow_mode != "batch":
            state = str(workflow.get("state") or "ready")
            if action == "pause":
                if state not in {"generating", "reviewing", "ready"}:
                    raise image_studio.ImageStudioError("当前状态无法暂停。", "IMAGE_ECOM_WORKFLOW_STATE")
                workflow["pause_requested"] = True
                if state == "ready":
                    workflow["state"] = "paused"
                _persist_project_workflow(project, project_params, workflow, status="paused")
            elif action == "resume":
                if state == "paused":
                    pending = workflow.get("pending_action") if isinstance(workflow.get("pending_action"), dict) else {}
                    if pending.get("type") == "retry_current":
                        pending_retry_slot_id = _text(pending.get("slot_id"), 64)
                        workflow["pause_requested"] = False
                        _persist_project_workflow(project, project_params, workflow, status="paused")
                    else:
                        workflow["state"] = "ready"
                        workflow["pause_requested"] = False
                        workflow["pending_action"] = None
                        _persist_project_workflow(project, project_params, workflow, status="running", error="")
                elif state in {"generating", "reviewing"} and workflow.get("pause_requested"):
                    workflow["pause_requested"] = False
                    _persist_project_workflow(project, project_params, workflow, status="running", error="")
                elif state == "ready":
                    workflow["pause_requested"] = False
                    _persist_project_workflow(project, project_params, workflow, status="running", error="")
                else:
                    raise image_studio.ImageStudioError(
                        "当前状态不能直接恢复，请重试当前图片或继续逐张确认。",
                        "IMAGE_ECOM_WORKFLOW_STATE",
                    )
            elif action == "cancel":
                workflow.update({
                    "state": "cancelled",
                    "pause_requested": False,
                    "pending_action": None,
                })
                _persist_project_workflow(project, project_params, workflow, status="cancelled")
        slot_job_ids = list(session.scalars(select(ImageEcomSlot.job_id).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.job_id.is_not(None),
        )).all())
    image_studio.control_batch(batch_id, owner_id, action)
    if workflow_mode != "batch" and action == "resume" and pending_retry_slot_id:
        retry_slot(project_id, pending_retry_slot_id, owner_id, workflow_retry=True)
        return get_project(project_id, owner_id) or {}
    if action == "cancel":
        for job_id in slot_job_ids:
            if not job_id:
                continue
            try:
                current = image_studio.get_job(job_id, owner_id)
                if current and current["status"] in {"queued", "running", "needs_review"}:
                    image_studio.cancel_job(job_id, owner_id)
            except image_studio.ImageStudioError:
                continue
    if workflow_mode == "batch":
        with SessionLocal.begin() as session:
            project = session.get(ImageEcomProject, project_id)
            if project:
                project.status = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[action]
                project.updated_at = image_studio.now()
    result = get_project(project_id, owner_id)
    if result is None:
        raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
    return result


def delete_project(project_id: str, owner_id: int) -> bool:
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        if not project:
            return False
    try:
        control_project(project_id, owner_id, "cancel")
    except image_studio.ImageStudioError:
        pass
    with SessionLocal.begin() as session:
        project = session.get(ImageEcomProject, project_id)
        if project:
            project.deleted_at, project.status, project.updated_at = image_studio.now(), "deleted", image_studio.now()
    return True
