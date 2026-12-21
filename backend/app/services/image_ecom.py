"""电商套图规划、提示词编译与项目编排。"""
from __future__ import annotations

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
from typing import Optional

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
from app.services import image_brand_assets, image_studio

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "ecom_templates"
ECOM_SETTINGS_KEY = "image_ecom_settings"
ECOM_SETTINGS_DEFAULTS = {
    "default_package_key": "full",
    "default_candidate_count": 1,
    "analysis_channel_id": "",
    "analysis_model": "",
    "analysis_path": "chat/completions",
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
        "通用电商": {"hero_size": "1:1", "detail_size": "3:4", "safe_margin_pct": 4, "whitespace_pct": 20, "reserved_canvas": [1000, 1000], "reserved_zones": []},
    },
}
ECOM_AI_TIMEOUT_SECONDS = 90
ECOM_AI_TOTAL_TIMEOUT_SECONDS = 120
ECOM_AI_RESPONSE_MAX_BYTES = 2 * 1024 * 1024
ECOM_AI_IMAGE_MAX_SIDE = 1024
ECOM_AI_IMAGE_QUALITY = 80
ECOM_AI_IMAGE_MAX_COUNT = image_studio.IMAGE_REFERENCE_MAX
ECOM_AI_DEFAULT_MAX_TOKENS = 1600
ECOM_AI_ANALYZE_MAX_TOKENS = 2400
ECOM_AI_PLAN_MAX_TOKENS = 3000
ECOM_ASSIST_TASK_RETENTION = timedelta(hours=1)
ECOM_ASSIST_TASK_CONCURRENCY = 4
_ASSIST_TASK_SEMAPHORE = threading.BoundedSemaphore(ECOM_ASSIST_TASK_CONCURRENCY)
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
    "hero-04": {
        "category": "front",
        "shot": "matched vertical split comparison at identical camera scale",
        "background_mode": "light",
        "layout": "comparison",
        "labels_en": ["Ordinary Option", "Our Product"],
        "labels_zh": ["普通方案", "本产品"],
        "directive": (
            "Clean vertical split-screen comparison on {bg}. Left half: one ordinary competing model of the exact same product type as {product}, with a simpler conventional construction and a clearly different silhouette or component layout. It must remain immediately recognizable as the same type of product and never become an unrelated object. Use muted neutral tones and never make a recolored copy of the reference product. "
            "Right half: the exact product from the reference image, slightly larger, sharper and more refined. Keep the same camera scale and lighting on both sides, with a thin vertical divider. "
            "Never duplicate the exact reference product on the left. Products occupy about 40% of the total frame with generous whitespace."
        ),
        "directive_ai": (
            "Clean vertical split-screen comparison infographic on {bg}. Left half: one ordinary competing model of the exact same product type as {product}, with a simpler conventional construction and a visibly different silhouette or component layout. It must remain the same type of product and never an unrelated object. Use muted neutral gray tones. "
            "Right half: the exact product from the reference image, sharper and more refined. Thin vertical divider, aligned camera scale and lighting, products occupy 40% total. "
            "Add the two provided labels as clean rounded comparison labels above their sides. Airy editorial commercial photography, no extra text."
        ),
        "negative": "different product type on left, unrelated object on left, mismatched product category between comparison sides, same product on both sides, duplicated reference product, identical silhouette on both sides, recolored reference product, identical component layout, mismatched perspective",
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
    "detail-02": {
        "category": "side",
        "shot": "clean 90-degree side-profile product view beside abstract pain-point cues",
        "background_mode": "light",
        "layout": "pain-points",
        "content_fields": ("feature_list",),
        "labels_en": ["Pain Points", "Our Product"],
        "labels_zh": ["使用烦恼", "解决方案"],
        "directive": (
            "E-commerce infographic pain-point comparison base on {bg}. Reserve the top 20% for a fixed headline. "
            "Left 44%: keep a calm, uniform empty column for three fixed pain-point rows; do not draw icons, tiles or text there. "
            "Right 56%: the exact product from the reference image in a clean 90-degree side profile, occupying about 32% of the frame. "
            "Keep the bottom edge clean and open; no benefit strip and no CTA button."
        ),
        "directive_no_copy": (
            "E-commerce pain-point comparison base on {bg}. Reserve the top 20% for fixed headline and labels. "
            "Left half: three restrained muted monochrome problem-symbol outlines in simple rounded tiles, evenly stacked and connected by thin arrows toward the right. "
            "Right half: the exact product from the reference image in a clean 90-degree side profile, occupying about 30% of the frame. "
            "Keep the bottom edge clean and open; do not draw a bottom benefit strip, benefit badges or icons beyond those three problem-symbol outlines."
        ),
        "directive_ai": (
            "E-commerce pain-point infographic on a clean light {bg} background. Top: the provided headline in dark typography. "
            "Left column: three stacked thin-line problem icons inside soft rounded tiles, each paired with the provided short pain-point label, with thin arrows pointing right. "
            "Right column: the exact product from the reference image in a clean 90-degree side profile, occupying 30% of the frame, with the provided product label. "
            "Restrained neutral palette with one accent color, generous whitespace, and no bottom benefit strip or extra text."
        ),
        "negative": "reference product duplicated in the pain-point column",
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
    }


def _template_version(template: dict) -> str:
    core = {
        key: template.get(key)
        for key in (
            "id", "name", "groups", "keywords", "trigger_phrases", "prompt_template",
            "defaults", "variants", "category_tips", "examples", "anti_ai_tips",
            "supports_image_reference",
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
        effective[template_id] = current
    for raw_template in custom_templates:
        current = deepcopy(raw_template)
        current["version"] = _template_version(current)
        current["_custom"] = True
        current["_overridden"] = False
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
    settings = {
        "default_package_key": _text(stored.get("default_package_key"), 64),
        "default_candidate_count": max(1, min(image_studio.IMAGE_COUNT_MAX, default_candidate_count)),
        "analysis_channel_id": _text(stored.get("analysis_channel_id"), 64),
        "analysis_model": _text(stored.get("analysis_model"), 200),
        "analysis_path": analysis_path,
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
    return (
        {"configured": not reason, "reason": reason, "model": model},
        channel,
    )


def get_admin_settings() -> dict:
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, _ = _assistant_state(session, settings)
        channels = session.scalars(
            select(ImageChannel).order_by(ImageChannel.priority, ImageChannel.created_at)
        ).all()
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
    return {
        **settings,
        "assistant": assistant,
        "templates": templates,
        "packages": packages,
        "channels": [
            {
                "id": channel.id,
                "name": channel.name,
                "provider": channel.provider,
                "protocol": channel.protocol or "openai",
                "enabled": bool(channel.enabled),
                "models": image_studio._channel_models(channel),
                "has_api_key": bool(channel.api_key_ciphertext),
            }
            for channel in channels
            if channel.provider in {"fake", "openai-compatible"}
            and (channel.protocol or "openai") != "stable-diffusion"
        ],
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
    try:
        analysis_path = image_studio._safe_channel_path(payload.get("analysis_path")) or ECOM_SETTINGS_DEFAULTS["analysis_path"]
    except image_studio.ImageStudioError as exc:
        raise image_studio.ImageStudioError("策划模型接口路径无效。", "IMAGE_ECOM_AI_PATH_INVALID") from exc
    with SessionLocal.begin() as session:
        existing = _read_ecom_settings(session)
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
            "analysis_path": analysis_path,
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


def _conversion_driver_rule(driver: str) -> str:
    rules = {
        "visual": (
            "Conversion driver: visual-first. Lead with immediate silhouette recognition, authentic material and "
            "construction quality, one restrained usage context and concise visible benefits. Make every slot "
            "visually useful before adding more copy."
        ),
        "pain": (
            "Conversion driver: pain-point-led. Move from a recognizable everyday problem or friction to the "
            "visible solution mechanism, then concrete benefit evidence and trust proof. Keep the sequence "
            "specific and believable without invented claims, and finish on a clear product hero without a CTA button."
        ),
        "emotion": (
            "Conversion driver: emotional-value-led. Start with a clear mood hook, show identity or lifestyle "
            "aspiration, present the exact product as the enabler and reinforce the emotional payoff with a "
            "believable social or gifting context. Do not add a CTA button."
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
    before_label = localized("Ordinary Option", "普通方案")
    after_label = localized("Our Product", "本产品")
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
            "packaging and accessories that match the exact product without inventing extra items",
            "与商品匹配的包装、配件和说明卡",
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
        "detail-macro": "tight macro close-up of a genuine material or construction detail of this same product",
        "poster-banner": "clean commercial hero composition with strong visual separation between product and copy",
        "social-media": "casual handheld smartphone perspective, slightly off-center",
        "ugc-style": "authentic user-generated phone-camera perspective",
        "model-showcase": "natural model-use or held-product view with the product unobstructed",
        "before-after": "matched split composition at identical camera scale and product placement",
        "packaging": "packaging and product arranged together with the complete product clearly visible",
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
    "hero-03": ("scene", "model"),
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
    slot_key = _text(item.get("slot_key"), 80)
    if slot_key in _SLOT_ALLOWED_CATEGORIES:
        return _SLOT_ALLOWED_CATEGORIES[slot_key]
    template_id = _text(item.get("template_id"), 80)
    return _TEMPLATE_ALLOWED_CATEGORIES.get(template_id, ("front", "side"))


def _slot_initial_framing(item: dict) -> str:
    slot_key = _text(item.get("slot_key"), 80)
    if slot_key in _SLOT_FRAMING:
        return _SLOT_FRAMING[slot_key]
    template_id = _text(item.get("template_id"), 80)
    return _TEMPLATE_FRAMING.get(template_id, "full")


def _slot_is_framing_flexible(item: dict) -> bool:
    slot_key = _text(item.get("slot_key"), 80)
    template_id = _text(item.get("template_id"), 80)
    return slot_key in _FRAMING_FLEXIBLE_SLOTS or template_id in _FRAMING_FLEXIBLE_TEMPLATES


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
        profile = SLOT_PROFILES.get(_text(item.get("slot_key"), 80))
        initial = str(profile["category"]) if profile else _shot_category(_text(item.get("template_id"), 80))
        options = _slot_allowed_categories(item)
        if initial not in options:
            options = (initial, *options)
        original_categories.append(initial)
        categories.append(initial)
        framing.append(_slot_initial_framing(item))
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
        profile = SLOT_PROFILES.get(slot_key)
        if category != original_categories[index]:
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
        "full_ratio": round(sum(1 for item in framing if item == "full") / len(slots), 3),
        "macro_count": sum(1 for item in framing if item == "macro"),
        "warnings": warnings,
        "reference_views": known_reference_views,
    }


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
) -> str:
    description = product["description"] or "use the exact structure shown in the references"
    material = product["material"] or "match the exact material shown in the references"
    features = "; ".join(product["selling_points"]) or "preserve every visible product detail"
    dimensions = product["dimensions"] or "preserve the reference proportions exactly"
    reference_rule = (
        "All attached reference images depict the same exact SKU from different angles. Treat them as the sole visual authority. "
        "Preserve the exact silhouette, component count, proportions, colors, material, hardware, pattern and surface details. "
        "Do not redesign, substitute, simplify, add, remove or merge product parts. Ignore reference backgrounds, crop, lighting and camera composition."
        if use_reference
        else "No product reference image was supplied: treat this identity description as a strict product contract and do not invent variants, parts or accessories."
    )
    is_comparison_competitor = slot_key == "hero-04" or comparison_competitor
    scope = {
        "hero-04": "the right-hand product must be the same single SKU",
        "detail-02": "the product on the right side must be the same single SKU",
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
    elif slot_key == "detail-02":
        exception = (
            " Pain-point exception: the left column contains only abstract problem cues or simple shape icons, not a product. "
            "Keep the reference product exclusively on the right side."
        )
    elif slot_key == "detail-06":
        exception = (
            " Scene-card exception: three intentional instances of the product are required, one per card; "
            "keep all three identical in identity, proportions and visible details."
        )
    return (
        f"Product Identity Lock — {scope}:\n"
        "Identity wording below is for visual guidance only and must never be printed outside the explicit typography instruction.\n"
        f"- Product name (identification only; never render this name as text): {product['name']}\n"
        f"- Structure and components: {description}\n"
        f"- Material and finish: {material}\n"
        f"- Confirmed visible features: {features}\n"
        f"- Proportions and size: {dimensions}\n"
        f"{reference_rule} "
        "Full-product views must keep the entire product composition intact; close-ups must show a genuine detail of this same product rather than a different object."
        f"{exception}"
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
    light_bg = _profile_background("light", style_lock)
    dark_bg = _profile_background("dark", style_lock)
    text_color, accent_color = _style_roles(style_lock)
    return (
        "Campaign Style Lock (identical across the full image set: visual direction, palette, color temperature, "
        "typography, background, lighting, layout, icon system, product presentation and camera language remain consistent; "
        "each slot follows only its assigned subject, composition and background mode): "
        f"visual direction {style_lock['visual_direction']}; "
        f"palette {', '.join(style_lock['palette'])}; "
        f"color temperature {style_lock['color_temperature']}; "
        f"background system: pure white #FFFFFF for white packshots, {light_bg} for light studio and infographic slots, "
        f"{dark_bg} for dark campaign slots, and a natural lifestyle environment only when the slot explicitly calls for a scene; "
        f"lighting {style_lock['lighting']} with natural window light only in lifestyle scenes; "
        f"typography {typography}; layout system {style_lock['layout_system']}; "
        f"icon system {style_lock['icon_system']}, omitting icons when the slot does not need them; "
        f"product presentation {style_lock['product_presentation']}; "
        f"text color {text_color}; accent color {accent_color}; "
        f"camera {style_lock['camera']}; anti-drift {style_lock['negative']}; "
        "no color-palette drift, mixed fonts, random backgrounds, inconsistent lighting, inconsistent product scale or mismatched icon styles."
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
    if slot_key == "hero-04" or comparison_competitor:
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
    for key, aliases in _CATEGORY_TIP_ALIASES.items():
        if any(alias in normalized for alias in aliases):
            matched_key = next(
                (item for item in tips if str(item).casefold() == key),
                "",
            )
            if matched_key:
                return _text(tips.get(matched_key), 500)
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
) -> tuple[str, str, dict]:
    profile = SLOT_PROFILES.get(slot_key)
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
    if profile:
        background_mode = _text(profile.get("background_mode"), 24) or "scene"
        background_hex = _profile_background(background_mode, style_lock)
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
        directive = _resolve_placeholders(profile[directive_key], directive_context)
        if slot_key == "hero-03":
            directive = f"{directive} Environment direction: {style_lock['background']}."
        rendered_text_values = visible_text_values if render_mode == "ai" else []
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
            comparison_competitor=slot_key == "hero-04",
        )
        prompt = "\n".join(part for part in (
            "Commercial e-commerce product image.",
            _campaign_style_rule(style_lock, language),
            _conversion_driver_rule(conversion_driver),
            identity_rule,
            directive,
            f"Shot direction: {shot_direction}.",
            *template_guidance,
            text_rule,
            brand_asset_rule,
            platform_rule_text,
        ) if part)
        if len(prompt) > image_studio.IMAGE_PROMPT_MAX:
            raise image_studio.ImageStudioError(f"模板「{template['name']}」编译后的提示词过长。", "IMAGE_ECOM_PROMPT_TOO_LONG")
        negative = _compile_negative(
            style_lock,
            profile,
            slot_key,
            rendered_text_values,
            language,
            comparison_competitor=slot_key == "hero-04",
        )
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
        resolved = _resolve_placeholders(raw_value, context)
        if not resolved:
            continue
        label = str(key).replace("_", " ").strip()
        prompt_parts.append(resolved if label == "type" else f"{label}: {resolved}")
    rendered_text_values = text_values if uses_image_text and render_mode == "ai" else []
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
    comparison_competitor = template["id"] == "before-after" and slot_key != "detail-02"
    identity_rule = _identity_lock(
        product,
        use_reference,
        slot_key,
        category,
        comparison_competitor=comparison_competitor,
    )
    shot_direction = shot_direction or _shot_direction(template["id"], variant_key)
    text_color, accent_color = _style_roles(style_lock)
    resolved_background = _resolve_placeholders(
        fields.get("background") or fields.get("background_material") or fields.get("setting") or "",
        context,
    )
    resolved_lighting = _resolve_placeholders(
        fields.get("lighting") or fields.get("lighting_style") or "",
        context,
    )
    typography = style_lock["typography"]
    if language == "en" and _has_cjk(typography):
        typography = "modern geometric sans-serif typography with a clear, restrained hierarchy"
    style_parts = [
        f"visual direction {style_lock['visual_direction']}",
        f"palette {', '.join(style_lock['palette'])}",
        f"color temperature {style_lock['color_temperature']}",
        f"background {resolved_background or style_lock['background']}",
        f"lighting {resolved_lighting or style_lock['lighting']}",
        f"typography {typography}",
        f"layout system {style_lock['layout_system']}",
        f"icon system {style_lock['icon_system']}",
        f"product presentation {style_lock['product_presentation']}",
        f"camera {style_lock['camera']}",
        f"text color {text_color}",
        f"accent color {accent_color}",
        f"anti-drift {style_lock['negative']}",
    ]
    style_rule = (
        "Campaign Style Lock (identical across the full image set: visual direction, palette, color temperature, "
        "typography, background, lighting, layout, icon system, product presentation and camera language remain consistent): "
        + "; ".join(style_parts) + "."
    )
    prompt = "\n".join(part for part in (
        "Commercial e-commerce product image.",
        style_rule,
        _conversion_driver_rule(conversion_driver),
        identity_rule,
        " ".join(prompt_parts),
        f"Shot direction: {shot_direction}.",
        *template_guidance,
        text_rule,
        brand_asset_rule,
        platform_rule_text,
    ) if part)
    if len(prompt) > image_studio.IMAGE_PROMPT_MAX:
        raise image_studio.ImageStudioError(f"模板「{template['name']}」编译后的提示词过长。", "IMAGE_ECOM_PROMPT_TOO_LONG")
    negative = _compile_negative(
        style_lock,
        profile=None,
        slot_key=slot_key,
        rendered_text_values=rendered_text_values,
        language=language,
        comparison_competitor=comparison_competitor,
    )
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
        "detail-02": ("Everyday Problems", "常见烦恼"),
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
) -> dict:
    slot_key = _text(item.get("slot_key"), 80) or uuid.uuid4().hex[:12]
    template_id = _text(item.get("template_id"), 80)
    if template_id not in enabled_template_ids:
        raise image_studio.ImageStudioError(
            f"电商模板已停用：{template_id or '未填写'}",
            "IMAGE_ECOM_TEMPLATE_DISABLED",
        )
    template = _template(template_id)
    variant = _text(item.get("variant"), 80)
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
    if slot_key.startswith("detail-"):
        if "headline" not in explicit_copy:
            slot_product["headline"] = ""
        if "subtitle" not in explicit_copy:
            slot_product["subtitle"] = ""
    if slot_key == "detail-02" and "selling_points" not in explicit_copy:
        slot_product["selling_points"] = []
    effective_copy = {
        **_default_slot_copy(slot_key, slot_product, category),
        **explicit_copy,
    }
    if effective_copy:
        slot_product.update(effective_copy)
        slot_product = _localize_product_copy(slot_product)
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
    )
    if effective_copy:
        render_spec = {**render_spec, "slot_copy": effective_copy}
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
        "template_name": SLOT_TEMPLATE_LABELS.get(slot_key) or template["name"],
        "template_version": template["version"],
        "variant": variant,
        "size": size,
        "candidate_count": candidate_count,
        "use_reference": use_reference,
        "compiled_prompt": prompt,
        "negative_prompt": negative,
        "render_spec": render_spec,
        "planning": dict(shot_metadata or {}),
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
                '"dimensions":"","headline":"","subtitle":"","price":"","usage_steps":""}}。\n'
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
        )
        for index, item in enumerate(selected_slots)
    ]
    seen_keys: set[str] = set()
    for slot in slots:
        if slot["slot_key"] in seen_keys:
            slot["slot_key"] = f"{slot['slot_key']}-{uuid.uuid4().hex[:6]}"
        seen_keys.add(slot["slot_key"])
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
        "params": {
            "model": model,
            "quality": quality,
            "output_format": output_format,
            "references": references,
            "copy_language": copy_language,
            "allow_text_only": allow_text_only,
            "text_render_mode": text_render_mode,
            "platform_rule": platform_rule,
            "conversion_driver": conversion_driver,
            "conversion_driver_source": driver_info["source"],
            "conversion_driver_reason": driver_info["reason"],
            "shot_sequence": shot_plan,
            "brand_assets": brand_assets,
        },
        "slots": slots,
    }


def _assistant_template_directory(
    enabled_template_ids: set[str],
    category: str = "",
    quality_hints: Optional[dict] = None,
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
        category_tip = _matched_category_tip(template, category)
        examples = template.get("examples")
        example = _text(examples[0], 220) if isinstance(examples, list) and examples else ""
        pieces = [
            f"- {template['id']} | {template['name']} | 变体：{variant_text}",
            f"关键词：{keywords}",
            f"触发短语：{triggers}",
        ]
        if category_tip:
            pieces.append(f"类目方向：{category_tip}")
        if example:
            pieces.append(f"参考示例摘要：{example}")
        hint = quality_hints.get(template["id"]) if isinstance(quality_hints, dict) else None
        if isinstance(hint, dict):
            status = _text(hint.get("learning_status"), 24)
            if status in {"recommended", "stable", "watch"}:
                score = hint.get("quality_score")
                pieces.append(
                    f"历史质量：{status}，评分 {score if score is not None else '—'}，"
                    f"质检样本 {int(hint.get('qa_checked') or 0)}"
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


def _extract_json_object(text: str) -> dict:
    raw = _text(text, 200_000)
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end < start:
        raise image_studio.ImageStudioError(
            "策划模型没有返回有效 JSON。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    try:
        parsed = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise image_studio.ImageStudioError(
            "策划模型返回的 JSON 无法解析，请重试。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        ) from exc
    if not isinstance(parsed, dict):
        raise image_studio.ImageStudioError(
            "策划模型返回的数据结构无效。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return parsed


def _assistant_content_from_response(payload: dict) -> str:
    choices = payload.get("choices") if isinstance(payload.get("choices"), list) else []
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    text_value = item.get("text")
                    if isinstance(text_value, dict):
                        text_value = text_value.get("value")
                    if isinstance(text_value, str):
                        parts.append(text_value)
            if any(part.strip() for part in parts):
                return "\n".join(parts).strip()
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


def _read_limited_response(response, max_bytes: int, deadline: float) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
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
        if time.monotonic() > deadline:
            raise socket.timeout("AI upstream total deadline exceeded")


def _assistant_chat(
    channel_payload: dict,
    settings: dict,
    messages: list[dict],
    *,
    max_tokens: int = ECOM_AI_DEFAULT_MAX_TOKENS,
) -> str:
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
    body = json.dumps({
        "model": settings["analysis_model"],
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    deadline = time.monotonic() + ECOM_AI_TOTAL_TIMEOUT_SECONDS
    try:
        opener = urllib.request.build_opener(image_studio._NoRedirectHandler())
        with opener.open(request, timeout=ECOM_AI_TIMEOUT_SECONDS) as response:
            content = _read_limited_response(response, ECOM_AI_RESPONSE_MAX_BYTES, deadline)
        payload = json.loads(content.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = _assistant_http_error(exc, api_key)
        raise image_studio.ImageStudioError(
            f"策划模型请求失败：{detail}",
            "IMAGE_ECOM_AI_UPSTREAM_FAILED",
        ) from exc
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
        raise image_studio.ImageStudioError(
            "无法连接电商策划模型，请检查渠道 Base URL。",
            "IMAGE_ECOM_AI_UPSTREAM_FAILED",
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise image_studio.ImageStudioError(
            "策划模型返回了无法解析的响应。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        ) from exc
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError(
            "策划模型响应格式无效。",
            "IMAGE_ECOM_AI_INVALID_RESPONSE",
        )
    return _assistant_content_from_response(payload)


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
    for item in raw_slots:
        if not isinstance(item, dict):
            continue
        slot_key = _text(item.get("slot_key"), 80)
        if slot_key not in base_slots or slot_key in seen:
            continue
        base = base_slots[slot_key]
        template = _template(base["template_id"])
        variants = template.get("variants") if isinstance(template.get("variants"), dict) else {}
        variant = _text(item.get("variant"), 80)
        if variant not in variants:
            variant = ""
        try:
            candidate_count = int(item.get("candidate_count", settings["default_candidate_count"]))
        except (TypeError, ValueError):
            candidate_count = settings["default_candidate_count"]
        slot_copy = _localize_slot_copy(_raw_assistant_slot_copy(item), copy_language)
        slot_payload = {
            **base,
            "template_name": SLOT_TEMPLATE_LABELS.get(slot_key) or template["name"],
            "variant": variant,
            "candidate_count": max(1, min(image_studio.IMAGE_COUNT_MAX, candidate_count)),
            "enabled": bool(item.get("enabled", True)),
            "use_reference": bool(item.get("use_reference", bool(payload.get("references")))),
        }
        if slot_copy:
            slot_payload["copy"] = slot_copy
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
    title = (
        _text(payload.get("title"), 160)
        or _chinese_project_title(raw.get("title"), product["name"])
    )
    reason = _text(raw.get("reason"), 500) or "已按商品特点推荐套图结构与统一视觉风格。"
    if requested_driver != "auto":
        driver = requested_driver
    elif suggested_driver != "auto":
        driver = suggested_driver
    else:
        driver = _resolve_conversion_driver(payload, product)["key"]
    return {
        "package_key": package_key,
        "title": title,
        "product": product,
        "style_lock": style_lock,
        "conversion_driver": driver,
        "slots": selected_slots,
        "reason": reason,
    }


def assist_project(owner_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("AI 策划参数无效。", "IMAGE_ECOM_AI_INVALID")
    mode = _text(payload.get("mode"), 24) or "analyze"
    if mode not in {"analyze", "plan"}:
        raise image_studio.ImageStudioError("AI 策划操作无效。", "IMAGE_ECOM_AI_ACTION_INVALID")
    with SessionLocal() as session:
        settings = _read_ecom_settings(session)
        assistant, channel = _assistant_state(session, settings)
        if not assistant["configured"] or channel is None:
            raise image_studio.ImageStudioError(assistant["reason"], "IMAGE_ECOM_AI_UNAVAILABLE")
        try:
            api_key = (
                image_studio.credential_cipher.decrypt(channel.api_key_ciphertext)
                if channel.api_key_ciphertext
                else ""
            )
        except image_studio.credential_cipher.CredentialError as exc:
            raise image_studio.ImageStudioError(
                "电商策划渠道密钥无法解密，请管理员重新保存渠道密钥。",
                "IMAGE_ECOM_AI_CHANNEL_INVALID",
            ) from exc
        channel_payload = {
            "provider": channel.provider,
            "base_url": channel.base_url or "",
            "auth_mode": channel.auth_mode or "bearer",
            "auth_header": channel.auth_header or "",
            "auth_prefix": channel.auth_prefix or "",
            "api_key": api_key,
        }
    references = list(dict.fromkeys(
        _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    ))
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
                            '"price":"","usage_steps":""},"style_lock":{"palette":["#FFFFFF"],"lighting":"","background":"",'
                            '"visual_direction":"","color_temperature":"","typography":"","layout_system":"","icon_system":"",'
                            '"product_presentation":"","camera":"","negative":""},"conversion_driver":"visual|pain|emotion",'
                            '"reference_views":["front"],"reason":""}。'
                            "title 是中文项目名称，使用「商品名称 · 电商套图」的简洁格式。"
                            "返回结果中的 product 是给用户检查和修改的商品资料，name、description、material、selling_points、dimensions、"
                            "headline、subtitle、price、usage_steps 必须全部使用简体中文，不要按平台翻译成英文；reason 也使用简体中文。"
                            "卖点返回 3–5 条，措辞简短；usage_steps 返回 3–4 条具体操作步骤，每行一步，不要用安全免责声明代替步骤；"
                            "brand_colors 返回 3–4 个 #RRGGBB，至少包含一个深色文字色和一个与商品协调的强调色，不要只返回灰阶配色；"
                            "不要输出 CTA 或 Shop Now 按钮文案；文案简洁、具体、可直接用于电商图片；不要加书名号或引号。"
                            "conversion_driver 只能是 visual、pain、emotion：视觉驱动用于外观/质感/场景决策，"
                            "痛点驱动用于效率/防护/问题解决，情感价值用于礼赠/氛围/身份或情绪回报。"
                            "reference_views 只填写参考图中真实可见的 front、side、top、rear、low、macro、scene、model，不要猜测未展示的视角。"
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
        if channel_payload["provider"] == "fake":
            raw = _fake_assistant_result(mode, payload, settings)
        else:
            raw = _extract_json_object(_assistant_chat(
                channel_payload,
                settings,
                messages,
                max_tokens=ECOM_AI_ANALYZE_MAX_TOKENS,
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
        return {
            "mode": "analyze",
            "title": _chinese_project_title(raw.get("title"), product["name"]),
            "product": product,
            "style_lock": final_style,
            "conversion_driver": driver_info["key"],
            "conversion_driver_source": driver_info["source"],
            "conversion_driver_reason": driver_info.get("reason", ""),
            "reference_views": reference_views,
            "reason": _text(raw.get("reason"), 500) or "已根据商品参考图整理资料与视觉风格。",
        }

    product_input = {
        **payload,
        "product_name": payload.get("product_name") or raw_product.get("name"),
    }
    planning_product = _normalize_product(product_input, style_lock, "zh")
    planning_driver = requested_driver if requested_driver != "auto" else _resolve_conversion_driver(payload, planning_product)["key"]
    packages = _effective_packages(settings)
    template_quality_hints = quality_learning_hints().get("templates") or {}
    messages = [
        {
            "role": "system",
            "content": (
                "你是资深电商套图策划。只输出一个可解析的 JSON 对象，不要输出 Markdown 或解释文字。"
                "只能使用给出的套餐、槽位和变体，不得创造不存在的 ID。"
                "不得编造商品规格、认证、价格或性能数据。文案简洁、可信、可直接用于商业图片。"
                "输出保持精炼，避免重复已有文案和空泛解释。"
            ),
        },
        {
            "role": "user",
            "content": (
                "根据商品资料推荐一套电商套图和统一视觉风格。返回结构："
                '{"package_key":"hero|detail|full","title":"","product":{"name":"","description":"",'
                '"material":"","selling_points":[""],"brand_colors":["#FFFFFF"],"dimensions":"",'
                '"headline":"","subtitle":"","price":"","usage_steps":""},"style_lock":{"palette":["#FFFFFF"],'
                '"visual_direction":"","color_temperature":"","lighting":"","background":"","typography":"",'
                '"layout_system":"","icon_system":"","product_presentation":"","camera":"","negative":""},'
                '"conversion_driver":"visual|pain|emotion",'
                '"slots":[{"slot_key":"","variant":"","candidate_count":1,"enabled":true,"copy":{"headline":"","subtitle":"",'
                '"selling_points":[""],"usage_steps":"","labels":[""]}}],"reason":""}。'
                "slots 只保留适合该商品的槽位，并复用所选方案中的 slot_key；变体留空表示默认。"
                "每个槽位必须生成独立 copy，不能所有详情页共用同一主标题或同一组文案。"
                "detail-01 首屏用独立开场标题和 3–4 条核心卖点；"
                "detail-02 痛点对比用独立痛点标题和 3 条痛点标签（放在 copy.selling_points）；"
                "detail-03 核心机制用独立机制标题和 2–4 条可见结构或功能标注；"
                "detail-04 核心利益用独立利益标题和 3–4 条利益点；"
                "detail-05 使用步骤用独立标题和 3–4 条具体操作步骤（usage_steps 每行一步，不要写免责声明代替步骤）；"
                "detail-06 场景覆盖用独立标题和 2–3 个与商品用途匹配的场景 labels，不要机械套用 Work；"
                "detail-07 工艺与信任用独立标题和 3–4 条有依据的材质、做工或保障标签；"
                "detail-08 收尾展示用独立标题和 3 条短标签；"
                "hero-05 用促销标题和副标题；hero-01、hero-02、hero-03、hero-04 的 copy 可留空。"
                "conversion_driver 决定槽位顺序和文案重心，整个套图只保留一个主驱动力："
                "visual 先展示外观、材质、工艺和场景；pain 按问题/摩擦→解决机制→利益证据→信任→收尾展示推进；"
                "emotion 按情绪钩子→身份/生活向往→商品作为实现方式→社交或礼赠回报推进。"
                "在 slots 数组中按这个推进顺序排列槽位；手动指定的 conversion_driver 不得改写。"
                "所有槽位不要生成任何 CTA 或 Shop Now 按钮文案，cta 保持空字符串。"
                "title 和 reason 必须使用简体中文，title 使用「商品名称 · 电商套图」格式。"
                "返回结果中的 title、reason、style_lock 和 product 是给用户检查修改的资料，其中 product 的 name、description、material、selling_points、dimensions、"
                "headline、subtitle、price、usage_steps 必须使用简体中文，不要按平台翻译。"
                "slots[].copy 才使用目标图片语言。"
                "英文槽位文案要短且适合移动端：headline 2–6 个英文词，卖点和标签每条尽量不超过 5 个英文词；"
                "brand_colors 返回 3–4 个 #RRGGBB，至少包含一个深色文字色和一个与商品协调的强调色，不要只返回灰阶配色；"
                f"{language_instruction}\n"
                "标题和正文不要加书名号或引号。\n"
                f"商品资料：{json.dumps({'product_name': product_input['product_name'], 'product': raw_product, 'platform': platform, 'category': payload.get('category'), 'copy_language': copy_language, 'brief': payload.get('brief'), 'conversion_driver': planning_driver}, ensure_ascii=False)}\n"
                f"可选方案与槽位：\n{_assistant_package_directory(enabled_template_ids, packages)}\n"
                "同等适配度下，优先选择历史质量为 recommended 或 stable 的模板；watch 模板只有在主题高度匹配时使用。\n"
                f"模板目录：\n{_assistant_template_directory(enabled_template_ids, payload.get('category') or '', template_quality_hints)}"
            ),
        },
    ]
    if channel_payload["provider"] == "fake":
        raw = _fake_assistant_result(mode, payload, settings)
    else:
        raw = _extract_json_object(_assistant_chat(
            channel_payload,
            settings,
            messages,
            max_tokens=ECOM_AI_PLAN_MAX_TOKENS,
        ))
    plan = _normalize_assistant_plan(
        payload,
        raw,
        settings,
        enabled_template_ids,
    )
    return {"mode": "plan", **plan}


def _assist_task_dict(row: ImageEcomAssistTask) -> dict:
    result = _json(row.result_json, {}) if row.status == "succeeded" else None
    return {
        "id": row.id,
        "action": row.action,
        "status": row.status,
        "result": result or None,
        "error_code": row.error_code or "",
        "error_message": row.error_message or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def _prune_assist_tasks(session) -> None:
    cutoff = image_studio.now() - ECOM_ASSIST_TASK_RETENTION
    session.execute(delete(ImageEcomAssistTask).where(
        ImageEcomAssistTask.status.in_(("succeeded", "failed")),
        ImageEcomAssistTask.created_at < cutoff,
    ))


def _run_assist_task(task_id: str, owner_id: int, payload: dict) -> None:
    with _ASSIST_TASK_SEMAPHORE:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row is None or row.status != "queued":
                return
            row.status = "running"
            row.updated_at = image_studio.now()
        try:
            result = assist_project(owner_id, payload)
        except image_studio.ImageStudioError as exc:
            error_code, error_message = exc.code, str(exc)
        except Exception as exc:  # noqa: BLE001 - 后台任务必须落失败状态
            logger.warning("电商 AI 后台任务异常：%s (%s)", task_id, type(exc).__name__)
            error_code, error_message = "IMAGE_ECOM_AI_INTERNAL", "AI 处理失败，请稍后重试。"
        else:
            error_code, error_message = "", ""
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row is None:
                return
            moment = image_studio.now()
            row.updated_at = moment
            row.finished_at = moment
            if error_code:
                row.status = "failed"
                row.error_code = error_code[:80]
                row.error_message = error_message[:500]
            else:
                row.status = "succeeded"
                row.result_json = json.dumps(result, ensure_ascii=False)


def create_assist_task(owner_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise image_studio.ImageStudioError("AI 策划参数无效。", "IMAGE_ECOM_AI_INVALID")
    mode = _text(payload.get("mode"), 24) or "analyze"
    if mode not in {"analyze", "plan"}:
        raise image_studio.ImageStudioError("AI 策划操作无效。", "IMAGE_ECOM_AI_ACTION_INVALID")
    references = _text_list(payload.get("references"), image_studio.IMAGE_REFERENCE_MAX, 120)
    if mode == "analyze" and not references:
        raise image_studio.ImageStudioError("请先上传至少一张商品参考图。", "IMAGE_ECOM_REFERENCE_REQUIRED")
    product_raw = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    if mode == "plan" and not _text(payload.get("product_name") or product_raw.get("name"), 160):
        raise image_studio.ImageStudioError("请先填写商品名称。", "IMAGE_ECOM_AI_PRODUCT_REQUIRED")
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        _prune_assist_tasks(session)
        active_since = moment - timedelta(minutes=5)
        active = session.scalar(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.owner_id == int(owner_id),
            ImageEcomAssistTask.action == mode,
            ImageEcomAssistTask.status.in_(("queued", "running")),
            ImageEcomAssistTask.updated_at >= active_since,
        ).order_by(ImageEcomAssistTask.created_at.desc()))
        if active is not None:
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
    threading.Thread(
        target=_run_assist_task,
        args=(result["id"], int(owner_id), deepcopy(payload)),
        daemon=True,
        name=f"ecom-assist-{result['id'][:8]}",
    ).start()
    return result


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
        if row.status in {"queued", "running"} and (moment - updated).total_seconds() > 600:
            row.status = "failed"
            row.error_code = "IMAGE_ECOM_AI_TIMEOUT"
            row.error_message = "AI 处理超时，请重新发起。"
            row.updated_at = moment
            row.finished_at = moment
        return _assist_task_dict(row)


def recover_interrupted_assist_tasks() -> None:
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageEcomAssistTask).where(
            ImageEcomAssistTask.status.in_(("queued", "running")),
        )).all()
        moment = image_studio.now()
        for row in rows:
            row.status = "failed"
            row.error_code = "IMAGE_ECOM_AI_INTERRUPTED"
            row.error_message = "服务重启导致 AI 请求中断，请重新发起。"
            row.updated_at = moment
            row.finished_at = moment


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
            "version": template["version"],
        })
    templates.sort(key=lambda item: (item["groups"][0], item["name"]))
    packages = []
    package_map = _effective_packages(settings)
    for key, value in package_map.items():
        if key == "custom":
            continue
        slots = [
            {
                **slot,
                "template_name": SLOT_TEMPLATE_LABELS.get(slot["slot_key"]) or _template(slot["template_id"])["name"],
                "candidate_count": settings["default_candidate_count"],
            }
            for slot in _package_slots(key, enabled_template_ids, package_map)
        ]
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

    def template_entry(template_id: str) -> dict:
        if template_id not in template_stats:
            template_stats[template_id] = {
                "template_id": template_id,
                "template_name": _text((templates.get(template_id) or {}).get("name"), 160) or template_id,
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
            }
        return template_stats[template_id]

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
        template_id = _text(params.get("ecom_template_id"), 80) or (slot.template_id if slot else "")
        image_count = int(asset_counts.get(job.id, 0))
        if template_id:
            entry = template_entry(template_id)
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
        entry = template_entry(slot.template_id)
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
                    "quality_score": item["quality_score"],
                    "learning_status": item["learning_status"],
                    "qa_checked": item["qa_checked"],
                    "qa_avg_score": item["qa_avg_score"],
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
        "slots": [
            {**slot, "order_index": index}
            for index, slot in enumerate(prepared["slots"])
        ],
    }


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
                "variant": slot.variant,
                "size": slot.size,
                "candidate_count": slot.candidate_count,
                "use_reference": slot.use_reference,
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
        status = "completed"
    elif has_running or batch_status == "active":
        status = "running"
    elif batch_status in {"paused", "failed", "cancelled"}:
        status = batch_status
    elif failed_slots:
        status = "partial" if completed_slots else "failed"
    else:
        status = "creating"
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
        "params": _json(project.params_json, {}),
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


def list_projects(owner_id: int, limit: int = 30) -> list[dict]:
    with SessionLocal() as session:
        projects = session.scalars(select(ImageEcomProject).where(
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ).order_by(ImageEcomProject.created_at.desc()).limit(max(1, min(int(limit), 100)))).all()
        return [_project_summary(session, project, False) for project in projects]


def create_project(owner_id: int, payload: dict, request_key: str = "") -> dict:
    prepared = _prepare_payload(payload, owner_id=owner_id)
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
                    render_json=json.dumps(slot.get("render_spec") or {}, ensure_ascii=False),
                    created_at=now,
                    updated_at=now,
                ))
    if existing_id:
        existing_project = get_project(existing_id, owner_id)
        if existing_project is None:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        return existing_project

    batch_payload = {
        **prepared["params"],
        "ecom_project_id": project_id,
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


def retry_slot(project_id: str, slot_id: str, owner_id: int) -> dict:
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
        render_spec = _json(slot.render_json, {})
        stored_copy = render_spec.get("slot_copy") if isinstance(render_spec, dict) else {}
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
            })
        )
        profile = SLOT_PROFILES.get(slot.slot_key)
        original_category = str(profile["category"]) if profile else _shot_category(slot.template_id)
        if profile and category == original_category:
            angle = str(profile["shot"])
        elif category == _shot_category(slot.template_id):
            angle = _shot_direction(slot.template_id, slot.variant)
        else:
            angle = _angle_direction(category)
        shot_direction = f"{angle}; {_FRAMING_DIRECTIONS.get(framing, '')}".strip("; ")
        # 重做时按当前规则重新编译，避免旧项目复用历史 CTA 或旧版提示词。
        prepared_slot = _normalize_slot(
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
        )
        payload = {
            "prompt": prepared_slot["compiled_prompt"],
            "negative_prompt": prepared_slot["negative_prompt"],
            "model": common.get("model", ""),
            "size": prepared_slot["size"],
            "quality": common.get("quality", "auto"),
            "output_format": common.get("output_format", "png"),
            "count": prepared_slot["candidate_count"],
            "references": common.get("references", []) if prepared_slot["use_reference"] else [],
        }
        metadata = {
            "ecom_project_id": project.id,
            "ecom_slot_id": slot.id,
            "ecom_slot_key": prepared_slot["slot_key"],
            "ecom_template_id": prepared_slot["template_id"],
            "ecom_template_version": prepared_slot["template_version"],
            "ecom_overlay": prepared_slot.get("render_spec") or {},
        }
    created = image_studio.create_job(owner_id, payload, metadata=metadata)
    with SessionLocal.begin() as session:
        current = session.get(ImageEcomSlot, slot_id)
        if current:
            current.job_id = created["id"]
            current.selected_asset_id = None
            current.template_name = prepared_slot["template_name"]
            current.template_version = prepared_slot["template_version"]
            current.compiled_prompt = prepared_slot["compiled_prompt"]
            current.negative_prompt = prepared_slot["negative_prompt"]
            current.render_json = json.dumps(prepared_slot.get("render_spec") or {}, ensure_ascii=False)
            current.updated_at = image_studio.now()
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


def control_project(project_id: str, owner_id: int, action: str) -> dict:
    if action not in {"pause", "resume", "cancel"}:
        raise image_studio.ImageStudioError("电商套图操作无效。", "IMAGE_ECOM_ACTION_INVALID")
    with SessionLocal() as session:
        project = session.scalar(select(ImageEcomProject).where(
            ImageEcomProject.id == project_id,
            ImageEcomProject.owner_id == int(owner_id),
            ImageEcomProject.deleted_at.is_(None),
        ))
        if not project or not project.batch_id:
            raise image_studio.ImageStudioError("电商套图项目不存在。", "IMAGE_ECOM_PROJECT_NOT_FOUND")
        batch_id = project.batch_id
        slot_job_ids = list(session.scalars(select(ImageEcomSlot.job_id).where(
            ImageEcomSlot.project_id == project_id,
            ImageEcomSlot.job_id.is_not(None),
        )).all())
    image_studio.control_batch(batch_id, owner_id, action)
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
