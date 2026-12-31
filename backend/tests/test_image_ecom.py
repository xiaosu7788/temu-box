import io
import json
import socket
import threading
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.main import app
from app.database import AppSetting, ImageAsset, ImageEcomAssistTask, ImageEcomProject, ImageEcomSlot, ImageJob, ImageJobBatch, SessionLocal, SYSTEM_COMPANY_ID, create_user
from app.services import ecom_skill, image_ecom, image_ecom_overlay, image_ecom_quality, image_studio, pi_agent
from app.services.auth import hash_password


def _payload(package_key: str = "hero"):
    return {
        "title": "黑色推车套图",
        "platform": "Temu",
        "category": "母婴出行",
        "product_name": "黑色婴儿推车",
        "product": {
            "description": "可折叠轻便婴儿推车，适合城市出行",
            "material": "磨砂铝合金车架与黑色织物",
            "selling_points": ["一键折叠", "可平躺座椅", "避震车轮"],
            "brand_colors": ["#111111", "#FFFFFF"],
            "dimensions": "展开 100×58×105cm",
            "headline": "「轻松出发」",
            "subtitle": "城市亲子出行",
            "cta": "立即选购",
        },
        "style_lock": {
            "palette": ["#FFFFFF", "#111111", "#7A8B84"],
            "lighting": "自然日光与柔和棚拍补光",
            "background": "干净现代的城市生活场景",
            "typography": "现代简洁中文无衬线",
            "camera": "商业产品摄影，主体完整清晰",
            "negative": "水印、假 Logo、杂乱背景",
        },
        "package_key": package_key,
        "copy_language": "zh",
        "allow_text_only": True,
        "text_render_mode": "ai",
        "model": "ecom-model",
        "quality": "auto",
        "output_format": "png",
        "references": [],
    }


def test_ecom_catalog_and_prompt_compile():
    catalog = image_ecom.catalog()
    assert len(catalog["templates"]) == 25
    assert {
        "flat-lay",
        "poster-banner",
        "social-media",
        "ugc-style",
        "model-showcase",
        "packaging",
        "creative-concept",
        "size-spec",
        "exploded-view",
        "multi-angle-grid",
        "magazine-editorial",
        "seasonal-campaign",
    } <= {item["id"] for item in catalog["templates"]}
    assert {item["key"] for item in catalog["packages"]} == {"hero", "detail", "full"}
    plan = image_ecom.preview_project(_payload("full"))
    assert len(plan["slots"]) == 13
    assert all(slot["compiled_prompt"] for slot in plan["slots"])
    assert "Campaign Style Lock" in plan["slots"][0]["compiled_prompt"]
    assert all("Product Identity Lock" in slot["compiled_prompt"] for slot in plan["slots"])
    assert all("redesigned" in slot["negative_prompt"] for slot in plan["slots"])
    assert "#111111" in plan["slots"][0]["compiled_prompt"]
    assert "seamless pure white #FFFFFF" in plan["slots"][0]["compiled_prompt"]
    assert "干净现代的城市生活场景" not in plan["slots"][0]["compiled_prompt"]
    assert "干净现代的城市生活场景" in plan["slots"][2]["compiled_prompt"]
    assert "Strictly no visible text" in plan["slots"][0]["compiled_prompt"]
    assert "「轻松出发」" in plan["slots"][4]["compiled_prompt"]
    assert "「「" not in plan["slots"][4]["compiled_prompt"]


def test_ecom_defaults_to_model_drawn_text_and_chinese_project_titles():
    payload = _payload("hero")
    payload.pop("text_render_mode", None)
    plan = image_ecom.preview_project(payload)
    assert plan["product"]["text_render_mode"] == "ai"
    assert plan["slots"][4]["render_spec"].get("mode") != "fixed_overlay"

    assert image_ecom._chinese_project_title("Black Stroller Pack", "黑色婴儿推车") == "黑色婴儿推车 · 电商套图"
    assert image_ecom._chinese_project_title("黑色婴儿推车 · 城市出行", "黑色婴儿推车") == "黑色婴儿推车 · 城市出行"


def test_complete_campaign_style_lock_and_template_metadata_compile_into_prompt():
    payload = _payload("custom")
    payload["category"] = "美妆"
    payload["style_lock"].update({
        "visual_direction": "premium botanical beauty campaign",
        "color_temperature": "warm neutral 5200K",
        "layout_system": "rounded panels with consistent numeric markers",
        "icon_system": "uniform one-pixel leaf line icons",
        "product_presentation": "stable scale with exact bottle silhouette",
    })
    payload["slots"] = [{
        "slot_key": "social-demo",
        "section": "marketing",
        "title": "社媒种草图",
        "template_id": "social-media",
        "variant": "",
        "size": "1:1",
        "candidate_count": 1,
    }]
    plan = image_ecom.preview_project(payload)
    prompt = plan["slots"][0]["compiled_prompt"]
    assert "visual direction premium botanical beauty campaign" in prompt
    assert "color temperature warm neutral 5200K" in prompt
    assert "layout system rounded panels with consistent numeric markers" in prompt
    assert "icon system uniform one-pixel leaf line icons" in prompt
    assert "product presentation stable scale with exact bottle silhouette" in prompt
    assert "Category-specific direction: show product in use on skin" in prompt
    assert "Realism constraints: Specify phone model" in prompt

    directory = image_ecom._assistant_template_directory(
        set(image_ecom._templates()),
        "美妆",
    )
    assert "触发短语：社交媒体图、小红书图" in directory
    assert "类目方向：show product in use on skin" in directory
    assert "参考示例摘要：" in directory
    compact_directory = image_ecom._assistant_template_directory(
        set(image_ecom._templates()),
        "美妆",
        compact=True,
    )
    assert "social-media | 社交媒体素材" in compact_directory
    assert "参考示例摘要" not in compact_directory
    assert "触发短语" not in compact_directory
    assert len(compact_directory) < len(directory)


def test_ai_planned_prompt_enforces_template_structure_and_numeric_composition():
    payload = _payload("custom")
    payload["product"]["usage_steps"] = "Open the lid\nAdd the filter\nPour water"
    payload["product"]["dimensions"] = "高 18cm，直径 9cm"
    payload["slots"] = [{
        "slot_key": "size-guide",
        "section": "detail",
        "title": "尺寸与使用步骤",
        "template_id": "size-spec",
        "variant": "technical",
        "size": "3:4",
        "candidate_count": 1,
        "visual_plan": {
            "origin": "ai",
            "scene": "clean light technical studio",
            "pose": "exact product in a clean side view",
            "composition": "product centered with dimension lines and a compact step row",
            "background": "clean light neutral studio",
            "background_hex": "#F7F4EF",
            "lighting": "even soft studio light",
            "props": "none",
            "focus": "confirmed dimensions and supplied usage steps",
            "subject_ratio_pct": 99,
            "whitespace_pct": 5,
            "headline_pt": 72,
            "label_pt": 4,
            "reference_indexes": [],
        },
    }]
    plan = image_ecom.preview_project(payload)
    slot = plan["slots"][0]
    visual_plan = slot["visual_plan"]
    assert visual_plan["subject_ratio_pct"] == 65
    assert visual_plan["whitespace_pct"] == 20
    assert visual_plan["headline_pt"] == 48
    assert visual_plan["label_pt"] == 10
    prompt = slot["compiled_prompt"]
    assert "Required template structure: dimension infographic" in prompt
    assert "include supplied usage steps" in prompt
    assert "Quantitative composition requirements:" in prompt
    assert "product occupies about 65% of the frame" in prompt
    assert "keep at least 20% clean uncluttered whitespace" in prompt
    assert "headline around 48pt" in prompt
    assert "labels around 10pt" in prompt
    assert "Open the lid" in prompt
    assert "Add the filter" in prompt
    assert "Pour water" in prompt


def test_size_spec_template_supports_usage_steps_and_ritual_guide_variant():
    payload = _payload("custom")
    payload["product"]["usage_steps"] = "Open the lid\nAdd the filter\nPour water"
    payload["product"]["dimensions"] = "高 18cm，直径 9cm"
    payload["slots"] = [{
        "slot_key": "size-ritual",
        "section": "detail",
        "title": "尺寸与使用指南",
        "template_id": "size-spec",
        "variant": "ritual-guide",
        "size": "3:4",
        "candidate_count": 1,
    }]
    plan = image_ecom.preview_project(payload)
    slot = plan["slots"][0]
    assert "Open the lid" in slot["compiled_prompt"]
    assert "Add the filter" in slot["compiled_prompt"]
    assert "Pour water" in slot["compiled_prompt"]
    assert "restrained numbered usage guide" in slot["compiled_prompt"]
    assert "Quantitative composition requirements:" in slot["compiled_prompt"]
    assert "product occupies about 38% of the frame" in slot["compiled_prompt"]


def test_reference_template_structures_and_transformation_variant_compile():
    templates = image_ecom._templates()
    assert {"dimensions", "steps", "extras", "style"} <= set(
        templates["size-spec"]["prompt_template"]
    )
    assert {"display", "surface", "decorative"} <= set(
        templates["packaging"]["prompt_template"]
    )
    assert {"before_state", "after_state", "divider", "metrics"} <= set(
        templates["before-after"]["prompt_template"]
    )
    assert "transformation" not in templates["before-after"]["variants"]

    payload = _payload("custom")
    payload["slots"] = [{
        "slot_key": "before-after-reference",
        "section": "detail",
        "title": "使用前后对比",
        "template_id": "before-after",
        "variant": "simple",
        "size": "3:4",
        "candidate_count": 1,
    }]
    slot = image_ecom.preview_project(payload)["slots"][0]
    assert "before/after comparison visualization" in slot["compiled_prompt"]
    assert "before state:" in slot["compiled_prompt"]
    assert "after state:" in slot["compiled_prompt"]
    assert "Shop Now" not in slot["compiled_prompt"]

    ai_payload = json.loads(json.dumps(payload))
    ai_payload["slots"][0]["visual_plan"] = {
        "origin": "ai",
        "scene": "clean studio comparison",
        "pose": "same product state on both sides",
        "composition": "two aligned panels",
        "background": "clean white studio",
        "lighting": "even soft light",
        "props": "none",
        "focus": "before and after usage",
    }
    ai_slot = image_ecom.preview_project(ai_payload)["slots"][0]
    assert "Required template structure:" in ai_slot["compiled_prompt"]
    assert "before/after comparison visualization" in ai_slot["compiled_prompt"]


def test_creative_prompt_sanitizer_removes_cta_and_unverified_claims():
    cleaned = image_ecom._sanitize_creative_prompt(
        "Warm editorial studio still life. Shop Now button. Certified dermatologist logo. "
        "Avoid CTA and fake badges."
    )
    assert "Shop Now" not in cleaned
    assert "Certified dermatologist" not in cleaned
    assert "Warm editorial studio still life" in cleaned
    assert "Avoid CTA and fake badges" in cleaned


def test_director_plan_update_whitelists_fields_and_clamps_numeric_ranges():
    update = image_ecom._normalize_director_plan_update({
        "scene": "  clean studio  ",
        "creative_direction": " editorial travel story ",
        "category_direction": " show folded footprint ",
        "creative_prompt": " Warm editorial studio still life. Shop Now button. ",
        "camera_angle": "top",
        "framing": "close",
        "background_hex": "#ABCDEF",
        "subject_ratio_pct": 99,
        "whitespace_pct": 1,
        "headline_pt": 0,
        "label_pt": 99,
        "subject_state": "folded",
        "reference_indexes": [2],
        "template_id": "poster-banner",
        "cta": "Shop Now",
    })
    assert update == {
        "scene": "clean studio",
        "creative_direction": "editorial travel story",
        "category_direction": "show folded footprint",
        "creative_prompt": "Warm editorial studio still life.",
        "camera_angle": "top",
        "framing": "close",
        "background_hex": "#ABCDEF",
        "subject_ratio_pct": 65,
        "whitespace_pct": 20,
        "headline_pt": 24,
        "label_pt": 18,
    }


def test_category_tip_matching_prefers_specific_subcategory_aliases():
    templates = image_ecom._templates()
    skincare_tip = image_ecom._matched_category_tip(templates["magazine-editorial"], "护肤品")
    assert "skin" in skincare_tip.lower() or "texture" in skincare_tip.lower() or "serum" in skincare_tip.lower()
    running_tip = image_ecom._matched_category_tip(templates["sports-campaign"], "跑鞋")
    assert "speed lines" in running_tip.lower() or "track" in running_tip.lower()
    boutique_tip = image_ecom._matched_category_tip(templates["storefront"], "服装店")
    assert "racks" in boutique_tip.lower() or "curated" in boutique_tip.lower()
    makeup_tip = image_ecom._matched_category_tip(templates["hero-image"], "彩妆")
    assert makeup_tip
    assert "formula" in makeup_tip.lower() or "texture" in makeup_tip.lower()


def test_missing_information_reports_critical_planning_gaps():
    gaps = image_ecom._missing_information(
        {
            "material": "",
            "selling_points": [],
            "dimensions": "",
            "usage_steps": "",
        },
        "",
        [{"template_id": "size-spec"}],
    )
    assert [item["field"] for item in gaps] == [
        "category",
        "material",
        "selling_points",
        "dimensions",
        "usage_steps",
    ]
    assert image_ecom._missing_information(
        {
            "material": "磨砂铝合金",
            "selling_points": ["一键折叠"],
            "dimensions": "",
            "usage_steps": "",
        },
        "母婴出行",
        [{"template_id": "hero-image"}],
    ) == []


def test_composition_targets_follow_reference_density_for_hero_slots():
    profile = image_ecom._active_slot_profile("hero-02", "detail-macro")
    targets = image_ecom._composition_targets("detail-macro", profile, "hero-02")
    assert targets["subject_ratio_pct"] == 30
    assert targets["whitespace_pct"] == 45
    scene_profile = image_ecom._active_slot_profile("hero-03", "lifestyle-scene")
    scene_targets = image_ecom._composition_targets("lifestyle-scene", scene_profile, "hero-03")
    assert scene_targets["subject_ratio_pct"] == 24
    assert scene_targets["whitespace_pct"] == 50


def test_default_domestic_platform_reserves_price_and_logo_zones():
    payload = _payload("custom")
    payload["platform"] = "国内电商"
    payload["slots"] = [{
        "slot_key": "hero-01",
        "section": "hero",
        "title": "白底主图",
        "template_id": "hero-image",
        "size": "1:1",
        "candidate_count": 1,
    }]
    prompt = image_ecom.preview_project(payload)["slots"][0]["compiled_prompt"]
    assert "Fixed reserved zones" in prompt
    assert "平台价格叠加区" in prompt
    assert "Logo 区" in prompt
    assert "pixels x=400, y=0, w=200, h=100" in prompt


def test_ai_image_recognition_reads_all_supported_reference_images(monkeypatch):
    seen = []

    def load_image(_owner_id, upload_id):
        seen.append(upload_id)
        return {
            "bytes": image_studio._fake_png(48, 48, upload_id, 0),
            "mime": "image/png",
            "filename": f"{upload_id}.png",
        }

    monkeypatch.setattr(image_studio, "_load_image_upload", load_image)
    references = [f"reference-{index}" for index in range(8)]
    urls = image_ecom._vision_image_urls(1, references)
    assert seen == references
    assert len(urls) == 8


def test_cross_border_platform_uses_english_copy_and_locks_product_identity():
    payload = _payload("full")
    payload["copy_language"] = "auto"
    payload["product"].update({
        "selling_points": ["One-hand Fold", "Reclining Seat", "Shock-Absorbing Wheels"],
        "headline": "Ready for Every Trip",
        "subtitle": "Smooth city travel",
        "cta": "Explore Now",
        "usage_steps": "Unfold frame\nSecure seat\nPush and go",
    })
    plan = image_ecom.preview_project(payload)
    assert plan["product"]["copy_language"] == "en"
    assert all("Product Identity Lock" in slot["compiled_prompt"] for slot in plan["slots"])
    assert all("same single SKU" in slot["compiled_prompt"] for slot in plan["slots"])
    assert all("Shot direction:" in slot["compiled_prompt"] for slot in plan["slots"])

    hero = plan["slots"][0]["compiled_prompt"]
    poster = plan["slots"][4]["compiled_prompt"]
    assert "No product reference image was supplied" in hero
    assert "Required on-image language: English" in poster
    assert "一杯好咖啡 从好滤杯开始" not in poster
    assert "立即选购" not in poster
    assert "Ready for Every Trip" in poster
    assert "Explore Now" not in poster
    assert "do not render Chinese characters" in poster
    assert "Chinese characters" in plan["slots"][4]["negative_prompt"]
    assert "Thoughtful Design" not in poster
    assert "Shop Now" not in poster

    referenced = dict(payload, references=["upload-reference-one"])
    referenced_plan = image_ecom.preview_project(referenced)
    assert all(slot["use_reference"] for slot in referenced_plan["slots"])
    assert all("Attached references are identity evidence for the same exact SKU" in slot["compiled_prompt"] for slot in referenced_plan["slots"])

    no_text = dict(payload, copy_language="none")
    no_text_plan = image_ecom.preview_project(no_text)
    assert "Strictly no visible text" in no_text_plan["slots"][4]["compiled_prompt"]
    assert "Thoughtful Design" not in no_text_plan["slots"][4]["compiled_prompt"]

    chinese_only = _payload("hero")
    chinese_only["copy_language"] = "auto"
    chinese_plan = image_ecom.preview_project(chinese_only)
    assert chinese_plan["product"]["headline"] == ""
    assert chinese_plan["product"]["cta"] == ""
    assert chinese_plan["slots"][4]["render_spec"] == {}
    assert "Thoughtful Design" not in chinese_plan["slots"][4]["compiled_prompt"]
    assert "Shop Now" not in chinese_plan["slots"][4]["compiled_prompt"]


def test_ecom_requires_reference_or_explicit_text_only_generation():
    payload = _payload("hero")
    payload["references"] = []
    payload.pop("allow_text_only")
    try:
        image_ecom.preview_project(payload)
        assert False, "未上传参考图时必须显式确认纯文字生成"
    except image_studio.ImageStudioError as exc:
        assert exc.code == "IMAGE_ECOM_REFERENCE_REQUIRED"


def test_fixed_overlay_compiles_text_free_prompt_and_renders_copy():
    payload = _payload("hero")
    payload["copy_language"] = "auto"
    payload["text_render_mode"] = "overlay"
    payload["product"].update({
        "headline": "Ready for Every Trip",
        "subtitle": "Smooth city travel",
        "cta": "Explore Now",
    })
    plan = image_ecom.preview_project(payload)
    poster = plan["slots"][4]
    assert poster["render_spec"]["mode"] == "fixed_overlay"
    assert poster["render_spec"]["layout"] == "poster"
    assert poster["render_spec"]["surface"] == "dark"
    assert poster["render_spec"]["headline"] == "Ready for Every Trip"
    assert poster["render_spec"]["cta"] == ""
    assert "Strictly no visible text" in poster["compiled_prompt"]
    assert "Ready for Every Trip" not in poster["compiled_prompt"]
    assert "Explore Now" not in poster["compiled_prompt"]
    assert "reserve the bottom 30%" in poster["compiled_prompt"].lower()
    assert plan["slots"][0]["render_spec"] == {}

    raw = image_studio._fake_png(512, 512, "overlay-base", 0)
    rendered = image_ecom_overlay.apply_overlay_bytes(raw, "image/png", poster["render_spec"])
    assert rendered != raw
    legacy_spec = {**poster["render_spec"], "cta": "Shop Now"}
    assert image_ecom_overlay.apply_overlay_bytes(raw, "image/png", legacy_spec) == rendered
    with Image.open(io.BytesIO(rendered)) as image:
        assert image.size == (512, 512)
        assert image.format == "PNG"
        pixel = image.convert("RGB").getpixel((image.width // 2, int(image.height * 0.85)))
        assert sum(pixel) < 360
    processed = image_studio._postprocess_image_output({"ecom_overlay": poster["render_spec"]}, ("image/png", raw))
    assert processed and processed[1] != raw


def test_ecom_shot_sequence_avoids_repeated_front_angles():
    payload = _payload("custom")
    payload["text_render_mode"] = "overlay"
    payload["slots"] = [
        {
            "slot_key": f"hero-{index}",
            "section": "hero",
            "title": f"主图 {index}",
            "template_id": "hero-image",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        }
        for index in range(1, 5)
    ]
    plan = image_ecom.preview_project(payload)
    categories = plan["shot_sequence"]["categories"]
    assert len(set(categories)) >= 3
    assert not any(categories[index] == categories[index - 1] == categories[index - 2] for index in range(2, len(categories)))
    directions = [
        line for slot in plan["slots"]
        for line in slot["compiled_prompt"].splitlines()
        if line.startswith("Shot direction:")
    ]
    assert len(set(directions)) >= 3


def test_ecom_visual_plan_controls_reference_state_and_reference_subset():
    payload = _payload("custom")
    payload["product"]["description"] = "Black stroller shown in unfolded and folded states."
    payload["references"] = ["ref-unfolded", "ref-folded"]
    payload["allow_text_only"] = False
    payload["reference_states"] = [
        {"key": "unfolded", "label": "展开形态", "reference_indexes": [1]},
        {"key": "folded", "label": "折叠形态", "reference_indexes": [2]},
    ]
    payload["slots"] = [
        {
            "slot_key": "hero-01",
            "section": "hero",
            "title": "白底主图",
            "template_id": "hero-image",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
            "use_reference": True,
            "visual_plan": {
                "subject_state": "unfolded",
                "instances": 1,
                "scene": "minimal white studio",
                "pose": "one unfolded stroller at a slight three-quarter angle",
                "camera_angle": "front",
                "framing": "full",
                "composition": "single centered unfolded stroller",
                "focus": "complete unfolded frame and canopy",
                "reference_indexes": [1],
            },
        },
        {
            "slot_key": "hero-02",
            "section": "hero",
            "title": "折叠细节",
            "template_id": "detail-macro",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
            "use_reference": True,
            "visual_plan": {
                "subject_state": "folded",
                "instances": 1,
                "scene": "clean macro studio",
                "pose": "compact folded stroller side profile",
                "camera_angle": "macro",
                "framing": "macro",
                "composition": "tight crop of the folded hinge and compact silhouette",
                "focus": "real folding joint and frame finish",
                "reference_indexes": [2],
            },
        },
    ]
    plan = image_ecom.preview_project(payload)
    first, second = plan["slots"]
    assert [state["key"] for state in plan["reference_states"]] == ["unfolded", "folded"]
    assert first["visual_plan"]["subject_state"] == "unfolded"
    assert second["visual_plan"]["subject_state"] == "folded"
    assert first["reference_ids"] == ["ref-unfolded"]
    assert second["reference_ids"] == ["ref-folded"]
    assert "Slot visual plan" in first["compiled_prompt"]
    assert "State control: depict only the 展开形态 version" in first["compiled_prompt"]
    assert "State control: depict only the 折叠形态 version" in second["compiled_prompt"]
    assert "omit every other state" in first["compiled_prompt"]
    assert "All attached reference images depict the same exact SKU" not in first["compiled_prompt"]
    assert first["compiled_prompt"] != second["compiled_prompt"]


def test_ecom_variant_direction_applies_to_builtin_profile_slots():
    def compile_for(variant: str) -> str:
        payload = _payload("custom")
        payload["references"] = []
        payload["allow_text_only"] = True
        payload["slots"] = [{
            "slot_key": "hero-05",
            "section": "hero",
            "title": "促销转化",
            "template_id": "poster-banner",
            "variant": variant,
            "size": "1:1",
            "candidate_count": 1,
        }]
        return image_ecom.preview_project(payload)["slots"][0]["compiled_prompt"]

    festive = compile_for("festive")
    minimal = compile_for("minimal")
    assert "Variant direction (节日主题风格)" in festive
    assert "festive themed gradient" in festive
    assert "Variant direction (极简现代风格)" in minimal
    assert "minimalist modern typography" in minimal
    assert festive != minimal


def test_ecom_full_prompt_is_compact_and_inlines_required_exclusions():
    payload = _payload("full")
    payload["references"] = ["ref-product"]
    plan = image_ecom.preview_project(payload)
    categories = plan["shot_sequence"]["categories"]
    assert "top" in categories
    assert "low" in categories
    lengths = [len(slot["compiled_prompt"]) for slot in plan["slots"]]
    assert sum(lengths) / len(lengths) < 3800
    assert all("Required exclusions inside the image:" in slot["compiled_prompt"] for slot in plan["slots"])
    assert all("Shop Now" not in slot["compiled_prompt"] for slot in plan["slots"])
    assert all("redesigned" in slot["negative_prompt"] for slot in plan["slots"])


def test_prompt_starts_with_shared_style_lock_and_keeps_template_fidelity_cues():
    plan = image_ecom.preview_project(_minimal_full_payload())
    first_lines = [slot["compiled_prompt"].splitlines()[0] for slot in plan["slots"]]
    assert all(line.startswith("Campaign Style Lock:") for line in first_lines)
    assert len(set(first_lines)) == 1
    assert max(len(slot["compiled_prompt"]) for slot in plan["slots"]) <= image_ecom.ECOM_PROMPT_TARGET_MAX

    fields = {
        "type": "E-commerce infographic",
        "background": "clean studio",
        "lighting": "soft light",
        "layout": "two-column information hierarchy",
        "left_side": "product on the left",
        "right_side": "three benefit rows on the right",
        "headline": "Ignored copy placeholder",
    }
    rule = image_ecom._template_fidelity_rule(
        fields,
        {"headline": "实际标题"},
        coverage_text="three benefit rows on the right",
    )
    assert "E-commerce infographic" in rule
    assert "layout: two-column information hierarchy" in rule
    assert "left side: product on the left" in rule
    assert "background:" not in rule
    assert "lighting:" not in rule
    assert "right side:" not in rule
    assert "Ignored copy placeholder" not in rule


def test_final_prompt_sanitizer_removes_style_duplication_and_forbidden_content():
    cleaned = image_ecom._sanitize_final_prompt(
        "Campaign Style Lock: fixed white studio system. "
        "Extreme macro of the folding hinge on a clean light background. "
        "Add a Shop Now button. Keep the seam sharp and evenly lit."
    )
    assert "Campaign Style Lock" not in cleaned
    assert "Shop Now" not in cleaned
    assert "folding hinge" in cleaned
    assert "seam sharp" in cleaned


def test_ai_final_prompt_compiles_compactly_with_all_mandatory_rules():
    payload = _payload("custom")
    payload["slots"] = [{
        "slot_key": "detail-07",
        "section": "detail",
        "title": "工艺与信任",
        "template_id": "detail-macro",
        "variant": "craftsmanship",
        "size": "3:4",
        "candidate_count": 1,
    }]
    visual_plan = {
        "origin": "ai",
        "camera_angle": "macro",
        "framing": "macro",
        "subject_ratio_pct": 42,
        "whitespace_pct": 44,
        "scene": "clean light studio",
        "composition": "tight macro on the folding joint",
        "lighting": "soft raking light from the upper left",
        "creative_prompt": (
            "A long exploratory paragraph about studio styling, props, shadows and atmosphere "
            "that should not be repeated when a final execution prompt is available."
        ),
        "final_prompt": (
            "Extreme close-up of the stroller folding hinge and adjacent fabric seam. "
            "Show crisp anodized hinge edges, subtle brushed-metal grain and tight woven cloth, "
            "centered diagonally with shallow depth of field. Soft raking light from the upper left "
            "reveals construction quality without glare. Keep the background calm and lightly neutral."
        ),
    }
    payload["slots"][0]["visual_plan"] = visual_plan
    compact = image_ecom.preview_project(payload)["slots"][0]

    legacy_payload = json.loads(json.dumps(payload))
    legacy_payload["slots"][0]["visual_plan"].pop("final_prompt")
    legacy = image_ecom.preview_project(legacy_payload)["slots"][0]

    prompt = compact["compiled_prompt"]
    assert prompt.startswith("Campaign Style Lock:")
    assert prompt.splitlines()[1].startswith("E-commerce infographic detail-page structure:")
    assert "Final execution prompt authored for this slot" in prompt
    assert "crisp anodized hinge edges" in prompt
    assert "Product Identity Lock" in prompt
    assert "Platform framing:" in prompt
    assert "Required exclusions inside the image:" in prompt
    assert "AI-authored creative prompt for this slot" not in prompt
    assert "Shop Now" not in prompt
    assert len(prompt) < len(legacy["compiled_prompt"])
    assert len(prompt) <= image_ecom.ECOM_FINAL_PROMPT_TARGET_MAX
    assert compact["visual_plan"]["final_prompt"].startswith("Extreme close-up")
    assert compact["visual_plan"]["origin"] == "ai"


def test_visual_plan_direction_invalidates_stale_final_prompt():
    original = {
        "origin": "ai",
        "scene": "white studio",
        "lighting": "soft daylight",
        "final_prompt": "Old final execution prompt.",
    }
    updated = image_ecom._apply_visual_plan_direction(
        original,
        "make the lighting warmer",
        {"lighting": "warm sunset key light"},
    )
    assert updated["lighting"] == "warm sunset key light"
    assert updated["director_note"] == "make the lighting warmer"
    assert "final_prompt" not in updated

    replaced = image_ecom._apply_visual_plan_direction(
        original,
        "rewrite the frame",
        {
            "lighting": "warm sunset key light",
            "final_prompt": "New final execution prompt with warm sunset key light.",
        },
    )
    assert replaced["final_prompt"].startswith("New final execution prompt")


def test_default_hero_package_satisfies_top_and_low_angle_constraints():
    plan = image_ecom.preview_project(_payload("hero"))
    sequence = plan["shot_sequence"]
    assert "top" in sequence["categories"]
    assert "low" in sequence["categories"]
    assert sequence["full_ratio"] <= 0.4
    assert not any("没有可用的俯视视角" in item for item in sequence["warnings"])
    assert not any("没有可用的低角度视角" in item for item in sequence["warnings"])


def test_custom_package_auto_adds_dynamic_angle_slots_to_meet_shot_constraints():
    payload = _payload("custom")
    payload["slots"] = [
        {
            "slot_key": f"social-{index}",
            "section": "marketing",
            "title": f"社媒图 {index}",
            "template_id": "social-media",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        }
        for index in range(1, 6)
    ]
    plan = image_ecom.preview_project(payload)
    dynamic_slots = [slot for slot in plan["slots"] if slot["template_id"] == "ai-dynamic"]
    categories = plan["shot_sequence"]["categories"]
    assert len(plan["slots"]) == 8
    assert len(dynamic_slots) == 3
    assert {"top", "low", "macro"}.issubset(set(categories))
    assert plan["shot_sequence"]["full_ratio"] <= 0.4
    assert not plan["shot_sequence"]["warnings"]
    assert {slot["structure_spec"]["allowed_camera_angles"][0] for slot in dynamic_slots} == {
        "top",
        "low",
        "macro",
    }
    assert all("Shop Now" not in slot["compiled_prompt"] for slot in dynamic_slots)


def test_shot_constraints_reject_generation_when_slot_limit_prevents_coverage():
    payload = _payload("custom")
    payload["slots"] = [
        {
            "slot_key": f"social-{index}",
            "section": "marketing",
            "title": f"社媒图 {index}",
            "template_id": "social-media",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        }
        for index in range(1, image_studio.IMAGE_ECOM_SLOT_MAX + 1)
    ]
    with pytest.raises(image_studio.ImageStudioError) as raised:
        image_ecom.preview_project(payload)
    assert raised.value.code == "IMAGE_ECOM_SHOT_CONSTRAINT_UNMET"


def test_detail_prompts_force_ecommerce_infographic_structure():
    plan = image_ecom.preview_project(_payload("full"))
    detail_slots = [slot for slot in plan["slots"] if slot["section"] == "detail"]
    assert detail_slots
    for slot in detail_slots:
        lines = slot["compiled_prompt"].splitlines()
        assert lines[0].startswith("Campaign Style Lock:")
        assert lines[1].startswith("E-commerce infographic detail-page structure:")
        assert "never reduce this screen to a plain product photo" in lines[1]
    hero_slot = next(slot for slot in plan["slots"] if slot["section"] == "hero")
    assert "E-commerce infographic detail-page structure" not in hero_slot["compiled_prompt"]


def test_detail_overlay_prompts_keep_infographic_zones_text_free():
    payload = _payload("detail")
    payload["text_render_mode"] = "overlay"
    plan = image_ecom.preview_project(payload)
    for slot in plan["slots"]:
        prompt = slot["compiled_prompt"]
        assert "E-commerce infographic detail-page structure" in prompt
        if slot["render_spec"]:
            assert "keep the base image completely free of text" in prompt
        else:
            assert "do not add unsupplied text" in prompt
        assert "Strictly no visible text" in prompt


def test_ecom_assistant_plan_keeps_visual_plan_and_reference_states():
    payload = _payload("hero")
    payload["references"] = ["ref-product-one", "ref-product-two"]
    payload["reference_states"] = [
        {"key": "unfolded", "label": "展开形态", "reference_indexes": [1]},
        {"key": "folded", "label": "折叠形态", "reference_indexes": [2]},
    ]
    with SessionLocal() as session:
        settings = image_ecom._read_ecom_settings(session)
    raw = {
        "package_key": "hero",
        "product": payload["product"],
        "style_lock": payload["style_lock"],
        "slots": [{
            "slot_key": "hero-01",
            "variant": "",
            "candidate_count": 1,
            "enabled": True,
            "use_reference": True,
            "visual_plan": {
                "subject_state": "folded",
                "instances": 1,
                "scene": "compact folded product studio",
                "camera_angle": "side",
                "framing": "full",
                "composition": "single folded product centered",
                "reference_indexes": [2],
            },
        }],
    }
    planned = image_ecom._normalize_assistant_plan(
        payload,
        raw,
        settings,
        set(image_ecom._templates()),
    )
    assert [state["key"] for state in planned["reference_states"]] == ["unfolded", "folded"]
    visual_plan = planned["slots"][0]["visual_plan"]
    assert visual_plan["subject_state"] == "folded"
    assert visual_plan["reference_indexes"] == [2]
    assert visual_plan["origin"] == "ai"


def test_ecom_assistant_plan_can_replace_templates_and_add_planned_slots():
    payload = _payload("hero")
    payload["references"] = ["ref-product"]
    payload["allow_text_only"] = False
    payload["reference_states"] = [
        {"key": "unfolded", "label": "展开形态", "reference_indexes": [1]},
        {"key": "folded", "label": "折叠形态", "reference_indexes": [1]},
    ]
    with SessionLocal() as session:
        settings = image_ecom._read_ecom_settings(session)
    raw = {
        "package_key": "hero",
        "title": "黑色婴儿推车 · 电商套图",
        "product": payload["product"],
        "style_lock": payload["style_lock"],
        "slots": [
            {
                "slot_key": "hero-01",
                "template_id": "flat-lay",
                "title": "平铺主图",
                "section": "hero",
                "size": "1:1",
                "variant": "minimal",
                "candidate_count": 1,
                "enabled": True,
                "use_reference": True,
                "copy": {"headline": "城市出行装备"},
                "visual_plan": {
                    "subject_state": "unfolded",
                    "instances": 1,
                    "scene": "minimal editorial flat lay on warm stone",
                    "pose": "unfolded stroller viewed directly from above",
                    "camera_angle": "top",
                    "framing": "full",
                    "composition": "diagonal product placement with restrained travel accessories",
                    "background": "warm stone surface",
                    "background_hex": "#F3F1EF",
                    "lighting": "soft overhead daylight",
                    "props": "one folded blanket and a small travel bag",
                    "focus": "compact unfolded frame and storage basket",
                    "copy_space": "clean upper-left corner",
                    "creative_direction": "editorial travel story with a calm crescent light pattern",
                    "category_direction": "show folded stroller footprint beside the open frame",
                    "creative_prompt": "A calm editorial overhead travel still life with a compact stroller arranged on warm stone and soft directional daylight.",
                    "reference_indexes": [1],
                },
            },
            {
                "slot_key": "detail-fold-size",
                "template_id": "size-spec",
                "title": "折叠尺寸",
                "section": "detail",
                "size": "3:4",
                "variant": "",
                "candidate_count": 1,
                "enabled": True,
                "use_reference": True,
                "copy": {
                    "headline": "折叠后更省空间",
                    "selling_points": ["Compact Fold"],
                },
                "visual_plan": {
                    "subject_state": "folded",
                    "instances": 1,
                    "scene": "clean dimension infographic studio",
                    "pose": "folded stroller side profile with measurement guides",
                    "camera_angle": "side",
                    "framing": "full",
                    "composition": "folded product centered with dimension callouts and calm upper copy zone",
                    "background": "clean light neutral studio",
                    "background_hex": "#F7F4EF",
                    "lighting": "even soft studio light",
                    "props": "none",
                    "focus": "folded footprint and height measurements",
                    "copy_space": "top 18 percent",
                    "reference_indexes": [1],
                },
            },
        ],
    }
    planned = image_ecom._normalize_assistant_plan(
        payload,
        raw,
        settings,
        set(image_ecom._templates()),
    )
    assert [slot["template_id"] for slot in planned["slots"]] == ["flat-lay", "size-spec"]
    assert planned["slots"][0]["title"] == "平铺主图"
    assert planned["slots"][1]["slot_key"] == "detail-fold-size"
    assert planned["slots"][1]["size"] == "3:4"
    assert planned["slots"][0]["visual_plan"]["copy_space"] == "clean upper-left corner"

    preview = image_ecom.preview_project({
        **payload,
        "package_key": planned["package_key"],
        "product": planned["product"],
        "style_lock": planned["style_lock"],
        "slots": planned["slots"],
    })
    assert [slot["template_id"] for slot in preview["slots"]] == ["flat-lay", "size-spec"]
    flat_lay = preview["slots"][0]
    folded_size = preview["slots"][1]
    assert flat_lay["slot_key"] == "hero-01"
    assert flat_lay["template_name"] == "平铺图"
    assert "Slot visual plan" in flat_lay["compiled_prompt"]
    assert "editorial flat lay on warm stone" in flat_lay["compiled_prompt"]
    assert "Premium e-commerce hero packshot" not in flat_lay["compiled_prompt"]
    assert "seamless pure white #FFFFFF studio sweep" not in flat_lay["compiled_prompt"]
    assert "State control: depict only the 展开形态 version" in flat_lay["compiled_prompt"]
    assert "copy space clean upper-left corner" in flat_lay["compiled_prompt"]
    assert "creative direction editorial travel story" in flat_lay["compiled_prompt"]
    assert "category direction show folded stroller footprint" in flat_lay["compiled_prompt"]
    assert "AI-authored creative prompt for this slot" in flat_lay["compiled_prompt"]
    assert "editorial overhead travel still life" in flat_lay["compiled_prompt"]
    assert folded_size["slot_key"] == "detail-fold-size"
    assert folded_size["template_name"] == "尺寸规格图"
    assert "folded stroller side profile" in folded_size["compiled_prompt"]
    assert "dimension lines" in folded_size["compiled_prompt"].lower()


def test_ecom_two_stage_plan_loads_selected_template_before_writing_prompt(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_two_stage_owner", hash_password("TwoStageOwner12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "两阶段套图策划测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://planner.example.test/v1",
        "auth_mode": "none",
        "model": "planner-model",
        "priority": 2,
    })
    calls = []

    def fake_chat(_channel, _settings, messages, **_kwargs):
        calls.append(messages)
        if len(calls) == 1:
            return json.dumps({
                "package_key": "hero",
                "slots": [
                    {
                        "slot_key": "hero-01",
                        "template_id": "flat-lay",
                        "title": "平铺主图",
                        "section": "hero",
                        "size": "1:1",
                        "variant": "minimal",
                        "candidate_count": 1,
                        "enabled": True,
                        "use_reference": False,
                        "purpose": "俯拍展示整套出行装备",
                    },
                    {
                        "slot_key": "detail-fold-size",
                        "template_id": "size-spec",
                        "title": "折叠尺寸",
                        "section": "detail",
                        "size": "3:4",
                        "variant": "",
                        "candidate_count": 1,
                        "enabled": True,
                        "use_reference": False,
                        "purpose": "标明折叠后的体积",
                    },
                ],
                "reason": "根据商品特点选择平铺主图和折叠尺寸图",
            }, ensure_ascii=False)
        return json.dumps({
            "title": "黑色婴儿推车 · 电商套图",
            "reason": "用平铺和尺寸图说明便携性",
            "slots": [
                {
                    "slot_key": "hero-01",
                    "copy": {"headline": "折叠随行"},
                    "visual_plan": {
                        "subject_state": "unfolded",
                        "instances": 1,
                        "scene": "minimal editorial flat lay on warm stone",
                        "pose": "unfolded stroller viewed directly from above",
                        "camera_angle": "top",
                        "framing": "full",
                        "composition": "diagonal placement with restrained travel accessories",
                        "background": "warm stone surface",
                        "background_hex": "#F3F1EF",
                        "lighting": "soft overhead daylight",
                        "props": "one folded blanket",
                        "focus": "compact unfolded frame and storage basket",
                        "copy_space": "clean upper-left corner",
                        "creative_direction": "editorial travel story with a calm crescent light pattern",
                        "category_direction": "show folded stroller footprint beside the open frame",
                        "creative_prompt": "A calm editorial overhead travel still life with a compact stroller arranged on warm stone and soft directional daylight.",
                        "final_prompt": "Overhead editorial flat lay of the exact stroller open on warm stone, diagonal placement, soft daylight and calm negative space.",
                        "reference_indexes": [],
                    },
                },
                {
                    "slot_key": "detail-fold-size",
                    "copy": {"headline": "折叠后更省空间"},
                    "visual_plan": {
                        "subject_state": "folded",
                        "instances": 1,
                        "scene": "clean dimension infographic studio",
                        "pose": "folded stroller side profile with measurement guides",
                        "camera_angle": "side",
                        "framing": "full",
                        "composition": "folded product centered with dimension callouts",
                        "background": "clean light neutral studio",
                        "background_hex": "#F7F4EF",
                        "lighting": "even soft studio light",
                        "props": "none",
                        "focus": "folded footprint and height measurements",
                        "copy_space": "top 18 percent",
                        "reference_indexes": [],
                    },
                },
            ],
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "planner-model",
        })
        suggestion = image_ecom.assist_project(user["id"], {
            "mode": "plan",
            "platform": "Temu",
            "product_name": "黑色婴儿推车",
            "product": {
                "description": "可折叠轻便婴儿推车",
                "selling_points": ["一键折叠", "避震车轮"],
                "brand_colors": ["#171717", "#F3F1EF"],
            },
            "copy_language": "zh",
            "text_render_mode": "ai",
            "references": [],
            "allow_text_only": True,
            "package_key": "hero",
        })
        assert len(calls) == 2
        first_call = json.dumps(calls[0], ensure_ascii=False)
        assert "preferred_package" in first_call
        assert "用户当前选择的起始方案" in first_call
        second_call = json.dumps(calls[1], ensure_ascii=False)
        assert "prompt_template" in second_call
        assert "measurement_layout" in second_call
        assert "anti_ai_tips" in second_call
        assert "detail-fold-size" in second_call
        assert "allowed_camera_angles" in second_call
        assert "default_framing" in second_call
        assert "required_structure" in second_call
        assert "composition_targets" in second_call
        assert "subject_ratio_pct" in second_call
        assert "creative_direction" in second_call
        assert "category_direction" in second_call
        assert "creative_prompt" in second_call
        assert [slot["template_id"] for slot in suggestion["slots"]] == ["flat-lay", "size-spec"]
        assert suggestion["slots"][0]["visual_plan"]["origin"] == "ai"
        assert suggestion["slots"][0]["visual_plan"]["scene"] == "minimal editorial flat lay on warm stone"
        assert suggestion["slots"][0]["visual_plan"]["creative_direction"].startswith("editorial travel story")
        assert suggestion["slots"][0]["visual_plan"]["category_direction"].startswith("show folded stroller footprint")
        assert suggestion["slots"][0]["visual_plan"]["creative_prompt"].startswith("A calm editorial")
        assert suggestion["slots"][0]["visual_plan"]["final_prompt"].startswith("Overhead editorial flat lay")
        assert suggestion["slots"][1]["copy"]["headline"] == "折叠后更省空间"
        assert suggestion["slots"][0]["purpose"] == "俯拍展示整套出行装备"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_project_conversation_persists_with_project(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_chat_history_owner", hash_password("{{SECRET_6p3k9v7m}}"), status="approved")
    other = create_user("ecom_chat_history_other", hash_password("{{SECRET_2f8q5w1n}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "电商对话持久化测试",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project_id = ""
    try:
        payload = {
            **_payload("hero"),
            "chat_history": [
                {"role": "user", "content": "先生成第二张"},
                {
                    "role": "assistant",
                    "content": "自动检查通过。",
                    "reviewKey": "project:hero-02:job-one",
                },
            ],
        }
        project = image_ecom.create_project(user["id"], payload, "ecom-chat-history")
        project_id = project["id"]
        history = project["params"]["chat_history"]
        assert history[0]["content"] == "先生成第二张"
        assert history[1]["reviewKey"] == "project:hero-02:job-one"
        listed = next(item for item in image_ecom.list_projects(user["id"]) if item["id"] == project_id)
        assert "chat_history" not in listed["params"]

        updated = image_ecom.save_project_conversation(
            project_id,
            user["id"],
            [
                *history,
                {"role": "user", "content": "把第二张改成暖色"},
                {"role": "assistant", "content": "已更新第二张。"},
            ],
        )
        assert len(updated["params"]["chat_history"]) == 4
        assert updated["params"]["chat_history"][-1]["content"] == "已更新第二张。"
        with pytest.raises(image_studio.ImageStudioError):
            image_ecom.save_project_conversation(project_id, other["id"], history)
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_ecom_assist_task_reports_progress_updates(monkeypatch):
    user = create_user("ecom_progress_owner", hash_password("{{SECRET_4n7x2c9k}}"), status="approved")
    task_id = uuid.uuid4().hex
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=user["id"],
            action="chat",
            status="queued",
            payload_json="{}",
            result_json="",
        ))
    observed_labels: list[str] = []

    def fake_assist(_owner_id, _payload, *, progress=None, cancel_check=None):
        assert progress is not None
        progress("chat", "更新套图方案", {"tool": "assistant_chat", "slot_count": 2})
        with SessionLocal() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            stored = json.loads(row.payload_json)
            observed_labels.append(stored["_progress"]["label"])
            assert stored["_progress"]["detail"]["tool"] == "assistant_chat"
            assert stored["_events"][-1]["detail"]["slot_count"] == 2
        progress("reply", "正在回复", {"delta": "已经 "})
        progress("reply", "正在回复", {"delta": "完成"})
        return {"mode": "chat", "reply": "已完成", "slots": [], "product": {}, "style_lock": {}}

    monkeypatch.setattr(image_ecom, "assist_project", fake_assist)
    image_ecom._run_assist_task(task_id, user["id"], {})
    task = image_ecom.get_assist_task(user["id"], task_id)
    assert observed_labels == ["更新套图方案"]
    assert task["status"] == "succeeded"
    assert task["progress"]["stage"] == "done"
    assert task["progress"]["label"] == "完成"
    assert task["stream_text"] == "已经 完成"
    assert task["event_seq"] == 5
    assert [event["seq"] for event in task["events"] if event.get("seq")] == [2, 5]
    replay = image_ecom.get_assist_task_events(task_id, 0)
    assert [item["event"] for item in replay["events"]] == [
        "status",
        "progress",
        "text_delta",
        "text_delta",
        "done",
    ]
    assert "".join(
        item["data"]["delta"]
        for item in replay["events"]
        if item["event"] == "text_delta"
    ) == "已经 完成"
    assert any(
        event["label"] == "更新套图方案"
        and event["detail"].get("tool") == "assistant_chat"
        for event in task["events"]
    )
    assert task["result"]["reply"] == "已完成"


def test_ecom_chat_revises_current_plan_with_conversation_context(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_chat_owner", hash_password("{{SECRET_8kq2m4zn}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "套图对话测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://chat.example.test/v1",
        "auth_mode": "none",
        "model": "chat-model",
        "priority": 2,
    })
    current = image_ecom.preview_project(_payload("hero"))
    payload = {
        **_payload("hero"),
        "title": current["title"],
        "product": current["product"],
        "style_lock": current["style_lock"],
        "conversion_driver": current["conversion_driver"],
        "slots": current["slots"],
        "mode": "chat",
        "message": "把第一张主图改成暖色日光，标题改成暖阳出发",
        "result_context": {
            "slot_key": current["slots"][1]["slot_key"],
            "title": current["slots"][1]["title"],
            "status": "succeeded",
            "asset_ids": ["asset-result-one"],
            "quality": {"status": "warning", "score": 78, "summary": "背景略暗", "issues": []},
        },
        "conversation": [
            {"role": "user", "content": "最早上下文标记"},
            {"role": "user", "content": "先保持主图套图"},
            {"role": "assistant", "content": "已保留主图套图。"},
            *[
                {"role": "user" if index % 2 == 0 else "assistant", "content": f"历史消息 {index}"}
                for index in range(20)
            ],
        ],
    }
    slots = json.loads(json.dumps(current["slots"], ensure_ascii=False))
    slots[0]["title"] = "暖色白底主图"
    slots[0]["copy"] = {"headline": "暖阳出发"}
    slots[0]["visual_plan"] = {
        **slots[0].get("visual_plan", {}),
        "lighting": "warm golden window light",
        "final_prompt": "Warm golden window light on the exact product with soft neutral shadows.",
    }
    pi_calls: list[dict] = []
    vision_calls: list[list[dict]] = []

    def fake_vision_chat(_channel, _settings, messages, **_kwargs):
        vision_calls.append(messages)
        return "参考图视觉分析：黑色推车，背景略暗。"

    def fake_pi(_owner_id, pi_payload, _settings, _channel, **kwargs):
        pi_calls.append({"payload": pi_payload, **kwargs})
        return {
            "reply": "已把第一张主图改成暖色日光，并更新标题。",
            "plan": {
                "title": "黑色婴儿推车 · 暖阳版",
                "package_key": "hero",
                "product": {"headline": "暖阳出发"},
                "style_lock": {"color_temperature": "warm golden daylight"},
                "conversion_driver": "emotion",
                "reference_states": current.get("reference_states") or [],
                "slots": slots,
                "reason": "根据用户对话调整第一张主图",
            },
            "artifacts": [],
            "trace": [{
                "id": "submit-1",
                "name": "submit_result",
                "status": "done",
                "detail": "套图方案已更新",
            }],
            "usage": {"total_tokens": 88},
        }

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_vision_chat)
    monkeypatch.setattr(image_ecom.pi_agent, "available", lambda: True)
    monkeypatch.setattr(image_ecom.pi_agent, "run_agent", fake_pi)
    monkeypatch.setattr(
        image_ecom,
        "_vision_generated_asset_urls",
        lambda _owner_id, asset_ids: ["data:image/jpeg;base64,AAAA"] if asset_ids == ["asset-result-one"] else [],
    )
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "chat-model",
        })
        result = image_ecom.assist_project(user["id"], payload)
        assert result["mode"] == "chat"
        assert result["title"] == "黑色婴儿推车 · 暖阳版"
        assert result["reply"].startswith("已把第一张主图")
        assert result["conversion_driver"] == "emotion"
        assert result["product"]["headline"] == "暖阳出发"
        assert result["style_lock"]["color_temperature"] == "warm golden daylight"
        assert result["slots"][0]["title"] == "暖色白底主图"
        assert result["slots"][0]["copy"]["headline"] == "暖阳出发"
        assert result["slots"][0]["visual_plan"]["lighting"] == "warm golden window light"
        assert result["slots"][0]["visual_plan"]["final_prompt"].startswith("Warm golden window light")
        assert result["slots"][1]["slot_key"] == current["slots"][1]["slot_key"]
        assert result["generate_slot_key"] == ""
        assert result["product"]["cta"] == ""
        assert "Shop Now" not in json.dumps(result["slots"], ensure_ascii=False)
        presentation = result["presentation"]
        assert presentation["visual_brief"]["product_name"] == current["product"]["name"]
        assert presentation["conversion_driver"] == "emotion"
        assert len(presentation["plan"]) == len(current["slots"])
        assert presentation["plan"][0]["template_name"]
        assert presentation["plan"][0]["prompt"].startswith("Warm golden window light")
        pi_payload = pi_calls[0]["payload"]
        assert pi_payload["message"] == "把第一张主图改成暖色日光，标题改成暖阳出发"
        assert "先保持主图套图" in json.dumps(pi_payload["conversation"], ensure_ascii=False)
        assert "最早上下文标记" in json.dumps(pi_payload["conversation"], ensure_ascii=False)
        runtime_context = pi_calls[0]["runtime_context"]
        assert "可用模板目录" in runtime_context
        assert "最近一次生成结果" in runtime_context
        assert "参考图视觉分析：黑色推车，背景略暗" in runtime_context
        assert "data:image/jpeg;base64,AAAA" in json.dumps(vision_calls, ensure_ascii=False)
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_assist_chat_allows_greeting_without_product_or_slots(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_chat_greeting_owner", hash_password("{{SECRET_7n3p9r5w}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "自由对话测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://chat.example.test/v1",
        "auth_mode": "none",
        "model": "chat-model",
        "priority": 2,
    })

    monkeypatch.setattr(image_ecom.pi_agent, "available", lambda: True)
    monkeypatch.setattr(
        image_ecom.pi_agent,
        "run_agent",
        lambda *_args, **_kwargs: {
            "reply": "你好，可以告诉我商品和想生成的画面。",
            "plan": {},
            "artifacts": [],
            "trace": [],
            "usage": {},
        },
    )
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "chat-model",
        })
        result = image_ecom.assist_project(user["id"], {
            "mode": "chat",
            "message": "你好",
            "slots": [],
            "product": {},
            "conversation": [],
        })
        assert result["agent_mode"] == "creative"
        assert "提示词" in result["reply"]
        assert result.get("slots") is None
        assert result["trace"] == []
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_agent_chat_routes_creative_prompt_to_normal_image_generation(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        f"agent_creative_route_{uuid.uuid4().hex[:8]}",
        hash_password("AgentCreativeRoute12345"),
        status="approved",
    )
    channel = image_studio.save_channel({
        "name": "Agent 普通生图测试",
        "provider": "fake",
        "model": "creative-fake",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda job_id: image_studio._run_job(job_id))
    progress_events: list[tuple[str, str, dict]] = []
    job_id = ""
    try:
        result = image_ecom.assist_project(
            user["id"],
            {
                "mode": "chat",
                "message": "画一只坐在窗台上的橘猫，温暖阳光，3:4 画幅",
                "references": [],
                "product_context_id": "creative-context",
            },
            progress=lambda stage, label, detail: progress_events.append((stage, label, detail)),
        )
        assert result["agent_mode"] == "creative"
        assert result["product"] == {}
        assert result["style_lock"] == {}
        assert "slots" not in result
        generated = result["generated_results"]
        assert len(generated) == 1
        artifact = generated[0]
        job_id = artifact["job_id"]
        assert artifact["kind"] == "standalone"
        assert artifact["assets"]
        assert artifact["model"] == "creative-fake"
        assert artifact["size"] == "3:4"
        assert artifact["prompt"].startswith("画一只坐在窗台上的橘猫")
        presented = result["presentation"]["results"][0]
        assert presented["job_id"] == job_id
        assert presented["model"] == "creative-fake"
        assert presented["quality"] == "auto"
        assert any(stage == "file_output" for stage, _label, _detail in progress_events)
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_agent_chat_routes_ecommerce_keywords_to_ecommerce_agent(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        f"agent_ecom_route_{uuid.uuid4().hex[:8]}",
        hash_password("AgentEcomRoute12345"),
        status="approved",
    )
    monkeypatch.setattr(
        image_ecom,
        "_assist_creative_chat",
        lambda *_args, **_kwargs: pytest.fail("电商关键词不应进入普通生图"),
    )
    assert image_ecom._is_ecommerce_agent_message("生成电商白底主图")
    assert image_ecom._is_ecommerce_agent_message("做一套小红书种草图")
    assert image_ecom._is_ecommerce_agent_message("不要文字，生成电商白底主图")
    assert not image_ecom._is_ecommerce_agent_message("画一只坐在窗台上的橘猫")
    assert not image_ecom._is_ecommerce_agent_message("不要电商白底主图，画一只橘猫艺术照")
    assert image_ecom._is_ecommerce_agent_message("继续讨论构图", {"slots": [{"slot_key": "hero-01"}]})
    with pytest.raises(image_studio.ImageStudioError) as error:
        image_ecom.assist_project(
            user["id"],
            {"mode": "chat", "message": "生成电商白底主图"},
        )
    assert error.value.code == "IMAGE_ECOM_AI_UNAVAILABLE"


def test_agent_chat_explicit_mode_overrides_keyword_routing(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        f"agent_explicit_route_{uuid.uuid4().hex[:8]}",
        hash_password("AgentExplicitRoute12345"),
        status="approved",
    )
    monkeypatch.setattr(
        image_ecom,
        "_assist_creative_chat",
        lambda *_args, **_kwargs: {"agent_mode": "creative", "reply": "普通生图"},
    )
    result = image_ecom.assist_project(
        user["id"],
        {
            "mode": "chat",
            "chat_mode": "image",
            "message": "生成电商白底主图",
        },
    )
    assert result["agent_mode"] == "creative"

    monkeypatch.setattr(
        image_ecom,
        "_assist_creative_chat",
        lambda *_args, **_kwargs: pytest.fail("明确选择电商生图时不应进入普通生图"),
    )
    with pytest.raises(image_studio.ImageStudioError) as error:
        image_ecom.assist_project(
            user["id"],
            {
                "mode": "chat",
                "chat_mode": "ecommerce",
                "message": "画一只坐在窗台上的橘猫",
            },
        )
    assert error.value.code == "IMAGE_ECOM_AI_UNAVAILABLE"


def test_agent_creative_chat_uses_selected_model_and_generation_params(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        f"agent_creative_params_{uuid.uuid4().hex[:8]}",
        hash_password("AgentCreativeParams12345"),
        status="approved",
    )
    channel = image_studio.save_channel({
        "name": "Agent 参数测试",
        "provider": "fake",
        "model": "creative-fake",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda job_id: image_studio._run_job(job_id))
    job_id = ""
    try:
        result = image_ecom.assist_project(
            user["id"],
            {
                "mode": "chat",
                "chat_mode": "image",
                "message": "画一只坐在窗台上的橘猫",
                "model": "creative-fake",
                "size": "16:9",
                "quality": "high",
                "output_format": "webp",
                "count": 2,
            },
        )
        artifact = result["generated_results"][0]
        job_id = artifact["job_id"]
        assert artifact["size"] == "16:9"
        assert artifact["quality"] == "high"
        assert artifact["output_format"] == "webp"
        assert len(artifact["assets"]) == 2
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_agent_prompt_optimize_preserves_mode_and_removes_cta():
    _clear_ecom_settings()
    user = create_user(
        f"agent_prompt_optimize_{uuid.uuid4().hex[:8]}",
        hash_password("AgentPromptOptimize12345"),
        status="approved",
    )
    channel = image_studio.save_channel({
        "name": "Agent 提示词优化测试",
        "provider": "fake",
        "model": "optimize-fake",
        "priority": 1,
    })
    try:
        image_ecom.save_admin_settings({
            "analysis_channel_id": channel["id"],
            "analysis_model": "optimize-fake",
        })
        result = image_ecom.optimize_agent_prompt(
            user["id"],
            {
                "mode": "ecommerce",
                "prompt": "黑色婴儿推车白底主图，底部 Shop Now",
            },
        )
        assert "黑色婴儿推车" in result["prompt"]
        assert "Shop Now" not in result["prompt"]
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_chat_history_keeps_tool_trace_messages():
    history = image_ecom._normalize_chat_history([
        {
            "role": "tool",
            "content": "",
            "toolName": "generate_image",
            "toolStatus": "done",
            "toolDetail": "图片任务 job-1 · succeeded",
            "toolCallId": "call-1",
            "durationMs": 1250,
        },
        {"role": "system", "content": "网络暂时不可用"},
        {"role": "assistant", "content": "已处理。"},
    ])

    assert history[0]["role"] == "tool"
    assert history[0]["toolName"] == "generate_image"
    assert history[0]["toolDetail"].endswith("succeeded")
    assert history[0]["durationMs"] == 1250
    assert history[1] == {"role": "system", "content": "网络暂时不可用"}
    assert history[2]["content"] == "已处理。"


def test_ecom_chat_history_preserves_time_and_result_presentation_metadata():
    history = image_ecom._normalize_chat_history([
        {
            "role": "user",
            "content": "生成一张竖版图片",
            "createdAt": 1767000000000,
        },
        {
            "role": "assistant",
            "content": "图片已生成。",
            "durationMs": 2300,
            "createdAt": 1767000002300,
            "presentation": {
                "visual_brief": {"product_name": "测试商品"},
                "conversion_driver": "visual",
                "plan": [],
                "results": [{
                    "kind": "standalone",
                    "title": "自由生图",
                    "size": "3:4",
                    "quality": "high",
                    "output_format": "webp",
                    "model": "gpt-image-test",
                    "status": "succeeded",
                    "prompt": "白色背景的商品主图",
                    "assets": [{
                        "id": "asset-1",
                        "url": "/api/image/assets/asset-1",
                        "thumbnail_url": "/api/image/assets/asset-1-thumb",
                        "mime": "image/webp",
                        "filename": "main.webp",
                        "width": 1024,
                        "height": 1365,
                    }],
                }],
            },
        },
    ])

    assert history[0]["createdAt"] == 1767000000000
    assert history[1]["createdAt"] == 1767000002300
    presented = history[1]["presentation"]["results"][0]
    assert presented["model"] == "gpt-image-test"
    assert presented["quality"] == "high"
    assert presented["output_format"] == "webp"
    assert presented["assets"][0]["thumbnail_url"].endswith("-thumb")
    assert presented["assets"][0]["width"] == 1024


def test_ecom_chat_state_and_history_preserve_generation_settings_and_retry():
    state = image_ecom._normalize_chat_state({
        "generation_settings": {
            "mode": "ecommerce",
            "model": "gpt-image-2.6",
            "size": "3:4",
            "quality": "high",
            "output_format": "webp",
            "count": 9,
        },
    })
    assert state["generation_settings"] == {
        "mode": "ecommerce",
        "model": "gpt-image-2.6",
        "size": "3:4",
        "quality": "high",
        "output_format": "webp",
        "count": 4,
    }
    history = image_ecom._normalize_chat_history([{
        "role": "system",
        "content": "错误：生成失败",
        "retryTaskId": "task-retry-1",
        "createdAt": 1767000003000,
    }])
    assert history[0]["retryTaskId"] == "task-retry-1"
    assert history[0]["createdAt"] == 1767000003000


def test_reference_aliases_are_resolved_to_reference_images():
    references = ["reference-a", "reference-b"]
    aliases = image_ecom._normalized_reference_aliases(
        {
            "reference_aliases": [
                {"token": "@图片2", "reference_id": "reference-b"},
                {"token": "invalid", "reference_id": "reference-a"},
                {"token": "@图片1", "reference_id": "missing"},
            ],
        },
        references,
    )
    assert aliases == [{
        "token": "@图片2",
        "reference_id": "reference-b",
        "image": 2,
    }]
    assert image_ecom._resolve_reference_alias_text(
        "保持商品不变，把 @图片2 改成夜景",
        aliases,
    ) == "保持商品不变，把 参考图2 改成夜景"


def test_retry_assist_task_reuses_payload_without_internal_runtime_fields(monkeypatch):
    owner = create_user(
        f"retry_task_owner_{uuid.uuid4().hex[:8]}",
        hash_password("{{SECRET_retryTaskOwner2026}}"),
        status="approved",
    )
    task_id = uuid.uuid4().hex
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=owner["id"],
            action="chat",
            status="failed",
            payload_json=json.dumps({
                "mode": "chat",
                "conversation_id": "conversation-retry",
                "message": "重新生成这张图片",
                "_events": [{"stage": "error"}],
                "_progress": {"stage": "error"},
                "_event_seq": 5,
            }, ensure_ascii=False),
            result_json="",
            error_code="TEST_ERROR",
            error_message="测试失败",
            created_at=moment,
            updated_at=moment,
            finished_at=moment,
        ))
    captured: dict = {}

    def fake_create(owner_id: int, payload: dict) -> dict:
        captured["owner_id"] = owner_id
        captured["payload"] = payload
        return {"id": "retry-task-new", "status": "queued"}

    monkeypatch.setattr(image_ecom, "create_assist_task", fake_create)
    result = image_ecom.retry_assist_task(owner["id"], task_id)
    assert result["id"] == "retry-task-new"
    assert captured["owner_id"] == owner["id"]
    assert captured["payload"] == {
        "mode": "chat",
        "conversation_id": "conversation-retry",
        "message": "重新生成这张图片",
    }


def test_conversation_list_exposes_running_task():
    owner = create_user(
        f"running_summary_{uuid.uuid4().hex[:8]}",
        hash_password("{{SECRET_runningSummary2026}}"),
        status="approved",
    )
    conversation = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]
    task_id = uuid.uuid4().hex
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=owner["id"],
            action="chat",
            status="running",
            payload_json=json.dumps({
                "mode": "chat",
                "conversation_id": conversation["id"],
            }, ensure_ascii=False),
            result_json="",
            error_code="",
            error_message="",
            created_at=moment,
            updated_at=moment,
            finished_at=None,
        ))
    listed = image_ecom.list_agent_conversations(owner["id"])
    assert listed["items"][0]["running_task_id"] == task_id
    assert listed["items"][0]["latest_task_id"] == task_id
    assert listed["items"][0]["latest_task_status"] == "running"


def test_ecom_chat_rolls_old_messages_into_persisted_summary(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_chat_summary_owner", hash_password("{{SECRET_6v2m8q4x}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "对话摘要测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://chat.example.test/v1",
        "auth_mode": "none",
        "model": "chat-model",
        "priority": 2,
    })
    current = image_ecom.preview_project(_payload("hero"))
    conversation = [
        {"role": "user", "content": f"较早要求 {index}"}
        if index % 2 == 0
        else {"role": "assistant", "content": f"较早答复 {index}"}
        for index in range(60)
    ]
    conversation[0]["content"] = "较早要求 必须保持纯白背景"
    payload = {
        **_payload("hero"),
        "title": current["title"],
        "product": current["product"],
        "style_lock": current["style_lock"],
        "conversion_driver": current["conversion_driver"],
        "slots": current["slots"],
        "mode": "chat",
        "message": "现在继续讨论构图",
        "conversation": conversation,
    }
    calls: list[list[dict]] = []
    pi_calls: list[dict] = []

    def fake_chat(_channel, _settings, messages, **_kwargs):
        calls.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        if str(messages[0].get("content") or "").startswith("你负责压缩"):
            return "用户要求保持纯白背景，已讨论主图构图。"
        raise AssertionError("Pi Agent 接管后不应再调用结构化 Python 对话")

    def fake_pi(_owner_id, _payload, _settings, _channel, **kwargs):
        pi_calls.append(kwargs)
        return {
            "reply": "可以继续优化主体位置。",
            "plan": {},
            "artifacts": [],
            "trace": [],
            "usage": {},
        }

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    monkeypatch.setattr(image_ecom.pi_agent, "available", lambda: True)
    monkeypatch.setattr(image_ecom.pi_agent, "run_agent", fake_pi)
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "chat-model",
        })
        result = image_ecom.assist_project(user["id"], payload)
        assert result["reply"] == "可以继续优化主体位置。"
        summary_state = image_ecom._load_chat_summary_state(user["id"], "")
        assert "纯白背景" in summary_state["summary"]
        assert summary_state["count"] == 20
        summary_call = calls[0]
        assert "必须保持纯白背景" in json.dumps(summary_call, ensure_ascii=False)
        runtime_context = pi_calls[0]["runtime_context"]
        assert "较早对话摘要：用户要求保持纯白背景" in runtime_context
        assert len(pi_calls[0]["conversation"]) == image_ecom.ECOM_CHAT_ACTIVE_WINDOW
        assert "较早要求 必须保持纯白背景" not in json.dumps(
            pi_calls[0]["conversation"],
            ensure_ascii=False,
        )
        image_ecom.save_chat_draft(user["id"], [])
        assert image_ecom._load_chat_summary_state(user["id"], "")["summary"] == ""
    finally:
        image_ecom.save_chat_draft(user["id"], [])
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_assistant_stream_parses_text_and_partial_tool_calls():
    class FakeResponse:
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n'
            yield b'data: {"choices":[{"delta":{"content":"world"}}]}\n'
            yield (
                b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
                b'"type":"function","function":{"name":"get_","arguments":"{\\"template_"}}]}}]}\n'
            )
            yield (
                b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
                b'"function":{"name":"template","arguments":"id\\":\\"hero-image\\"}"}}]}}]}\n'
            )
            yield b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":3,"total_tokens":15}}\n'
            yield b"data: [DONE]\n"

    deltas: list[str] = []
    usage: dict = {}
    message = image_ecom._read_assistant_stream(
        FakeResponse(),
        64 * 1024,
        time.monotonic() + 5,
        deltas.append,
        None,
        usage,
    )
    assert "".join(deltas) == "Hello world"
    assert message["content"] == "Hello world"
    assert message["tool_calls"][0]["id"] == "call_1"
    assert message["tool_calls"][0]["function"]["name"] == "get_template"
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {
        "template_id": "hero-image",
    }
    assert usage["total_tokens"] == 15


def test_ecom_chat_agent_generate_image_returns_real_job_result(monkeypatch):
    created_payloads: list[dict] = []
    progress_events: list[tuple[str, str, dict]] = []
    qa_calls: list[dict] = []

    def fake_create_job(_owner_id, payload, **_kwargs):
        created_payloads.append(payload)
        return {"id": "agent-image-job", "status": "queued", "assets": []}

    monkeypatch.setattr(image_studio, "create_job", fake_create_job)
    monkeypatch.setattr(
        image_ecom,
        "_wait_for_agent_image_job",
        lambda _owner_id, job_id, **_kwargs: {
            "id": job_id,
            "status": "succeeded",
            "assets": [{"id": "asset-one", "url": "/api/image/assets/asset-one/file"}],
        },
    )
    monkeypatch.setattr(
        image_ecom_quality,
        "evaluate_standalone_job",
        lambda job_id, **kwargs: qa_calls.append({"job_id": job_id, **kwargs}) or {
            "status": "failed",
            "score": 45,
            "summary": "模板结构不符",
            "issues": [{
                "code": "TEMPLATE_STRUCTURE_MISMATCH",
                "severity": "error",
                "message": "缺少模板要求的信息结构",
            }],
        },
    )
    context = {
        "payload": {
            "model": "gpt-image-2",
            "references": ["reference-one"],
        },
        "artifacts": [],
    }
    result = image_ecom._execute_ecom_agent_tool(
        7,
        "generate_image",
        json.dumps({
            "prompt": "A precise commercial product photograph on a pure white background.",
            "size": "1:1",
            "quality": "high",
            "format": "webp",
            "count": 1,
        }),
        context,
        progress=lambda stage, label, detail: progress_events.append((stage, label, detail)),
    )

    assert result["ok"] is True
    assert result["job_id"] == "agent-image-job"
    assert result["assets"][0]["id"] == "asset-one"
    assert created_payloads[0]["count"] == 1
    assert created_payloads[0]["references"] == ["reference-one"]
    assert created_payloads[0]["output_format"] == "webp"
    assert context["artifacts"][0]["kind"] == "standalone"
    assert context["artifacts"][0]["job_id"] == "agent-image-job"
    compiled_prompt = context["artifacts"][0]["prompt"]
    assert compiled_prompt.startswith("Campaign Style Lock: ")
    assert "A precise commercial product photograph on a pure white background." in compiled_prompt
    assert "no CTA" not in compiled_prompt.lower()
    assert "CTA button" in (context["artifacts"][0]["negative_prompt"] or "")
    assert result["needs_retry"] is True
    assert result["qa"]["status"] == "failed"
    assert qa_calls[0]["job_id"] == "agent-image-job"
    assert context["artifacts"][0]["size"] == "1:1"
    file_output = [item for item in progress_events if item[0] == "file_output"]
    assert file_output
    assert file_output[0][2]["artifact"]["job_id"] == "agent-image-job"


def test_ecom_chat_agent_generate_image_async_submit_and_status(monkeypatch):
    created_payloads: list[dict] = []
    canceled_jobs: list[str] = []

    def fake_create_job(_owner_id, payload, **_kwargs):
        created_payloads.append(payload)
        return {"id": "agent-async-job", "status": "queued", "assets": []}

    monkeypatch.setattr(image_studio, "create_job", fake_create_job)
    monkeypatch.setattr(
        image_studio,
        "get_job",
        lambda _job_id, _owner_id: {
            "id": "agent-async-job",
            "status": "succeeded",
            "assets": [{"id": "async-asset", "url": "/api/image/assets/async-asset/file"}],
        },
    )
    monkeypatch.setattr(
        image_ecom_quality,
        "evaluate_standalone_job",
        lambda _job_id, **_kwargs: {
            "status": "passed",
            "score": 91,
            "summary": "通过",
            "issues": [],
        },
    )
    monkeypatch.setattr(
        image_studio,
        "cancel_job",
        lambda job_id, _owner_id: canceled_jobs.append(job_id),
    )
    context = {
        "payload": {
            "model": "gpt-image-2",
            "references": [],
            "product_name": "黑色婴儿推车",
            "_assist_task_id": "agent-task-async",
        },
        "enabled_template_ids": ["hero-image"],
        "artifacts": [],
    }
    submitted = image_ecom._execute_ecom_agent_tool(
        8,
        "generate_image",
        json.dumps({
            "prompt": "Clean commercial packshot on a white studio sweep.",
            "template_id": "hero-image",
            "size": "1:1",
            "format": "webp",
            "async": True,
        }),
        context,
    )
    assert submitted["ok"] is True
    assert submitted["pending"] is True
    assert submitted["job_id"] == "agent-async-job"
    assert created_payloads[0]["count"] == 1
    image_ecom._cancel_agent_generations_for_task(8, "agent-task-async")
    assert canceled_jobs == ["agent-async-job"]

    result = image_ecom.execute_pi_tool({
        "owner_id": 8,
        "tool_name": "generation_status",
        "arguments": {
            "kind": "standalone",
            "job_id": "agent-async-job",
        },
        "context": context,
    })
    assert result["ok"] is True
    assert result["pending"] is False
    assert result["artifact"]["job_id"] == "agent-async-job"
    assert result["artifact"]["assets"][0]["id"] == "async-asset"
    assert result["qa"]["status"] == "passed"


def test_ecom_chat_agent_generate_slot_async_submit_and_status(monkeypatch):
    submitted_project = {
        "id": "project-slot-async",
        "slots": [{
            "slot_key": "main-01",
            "job_id": "slot-async-job",
            "status": "running",
            "assets": [],
        }],
    }
    completed_project = {
        "id": "project-slot-async",
        "slots": [{
            "slot_key": "main-01",
            "job_id": "slot-async-job",
            "status": "completed",
            "assets": [{"id": "slot-async-asset", "url": "/api/image/assets/slot-async-asset/file"}],
            "title": "白底主图",
            "template_id": "hero-image",
            "template_name": "白底主图",
            "compiled_prompt": "Clean white packshot.",
        }],
    }
    monkeypatch.setattr(image_ecom, "generate_chat_slot", lambda *_args, **_kwargs: submitted_project)
    monkeypatch.setattr(image_ecom, "get_project", lambda *_args, **_kwargs: completed_project)
    context = {
        "payload": {"platform": "Temu", "references": []},
        "current_slots": [{"slot_key": "main-01", "template_id": "hero-image"}],
        "project_id": "",
        "message": "生成第一张",
        "artifacts": [],
    }
    submitted = image_ecom._execute_ecom_agent_tool(
        8,
        "generate_slot",
        json.dumps({
            "slot_key": "main-01",
            "async": True,
        }),
        context,
    )
    assert submitted["ok"] is True
    assert submitted["pending"] is True
    assert submitted["job_id"] == "slot-async-job"

    result = image_ecom.execute_pi_tool({
        "owner_id": 8,
        "tool_name": "generation_status",
        "arguments": {
            "kind": "slot",
            "project_id": "project-slot-async",
            "slot_key": "main-01",
            "job_id": "slot-async-job",
        },
        "context": context,
    })
    assert result["ok"] is True
    assert result["pending"] is False
    assert result["artifact"]["job_id"] == "slot-async-job"
    assert result["artifact"]["assets"][0]["id"] == "slot-async-asset"


def test_ecom_chat_vision_rejection_falls_back_to_text(monkeypatch):
    _clear_ecom_settings()
    user = create_user("pi_vision_fallback", hash_password("{{SECRET_2m8q4x6v}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "Pi 视觉降级测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://pi-chat.example.test/v1",
        "auth_mode": "none",
        "model": "chat-model",
        "priority": 2,
    })
    pi_calls: list[dict] = []
    progress_events: list[tuple[str, str, dict]] = []

    def fake_chat(_channel, _settings, messages, **_kwargs):
        assert isinstance(messages[-1]["content"], list)
        raise image_studio.ImageStudioError(
            "vision unsupported",
            "IMAGE_ECOM_AI_VISION_UNSUPPORTED",
        )

    def fake_pi(_owner_id, _payload, _settings, _channel, **kwargs):
        pi_calls.append(kwargs)
        return {
            "reply": "按文字继续",
            "plan": {},
            "artifacts": [],
            "trace": [],
            "usage": {},
        }

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    monkeypatch.setattr(image_ecom, "_vision_image_urls", lambda *_args: ["data:image/png;base64,AA=="])
    monkeypatch.setattr(image_ecom.pi_agent, "available", lambda: True)
    monkeypatch.setattr(image_ecom.pi_agent, "run_agent", fake_pi)
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "chat-model",
        })
        result = image_ecom.assist_project(
            user["id"],
            {
                "mode": "chat",
                "message": "分析这张商品图",
                "references": ["ref-one"],
                "slots": [],
                "product": {},
            },
            progress=lambda stage, label, detail: progress_events.append((stage, label, detail)),
        )
        assert result["reply"] == "按文字继续"
        assert result["trace"][0]["name"] == "vision_analyze"
        assert result["trace"][0]["status"] == "error"
        assert "参考图与生成结果视觉分析：当前没有可用的图片视觉分析" in pi_calls[0]["runtime_context"]
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_chat_vision_analysis_uses_vision_model_and_records_usage(monkeypatch):
    captured: list[dict] = []
    usage: dict = {}

    def fake_chat(_channel, _settings, messages, **kwargs):
        captured.append({"messages": messages, **kwargs})
        return "黑色推车，哑光金属车架，白色背景，正面棚拍。"

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    monkeypatch.setattr(
        image_ecom,
        "_vision_image_urls",
        lambda _owner_id, _references: ["data:image/jpeg;base64,AAAA"],
    )
    analysis, trace = image_ecom._vision_analyze_chat_inputs(
        1,
        ["ref-one"],
        [],
        {"provider": "openai-compatible"},
        {"analysis_model": "chat-model", "vision_model": "vision-model"},
        usage_sink=usage,
    )
    assert "黑色推车" in analysis
    assert trace["name"] == "vision_analyze"
    assert trace["status"] == "done"
    assert captured[0]["model_override"] == "vision-model"
    assert captured[0]["messages"][-1]["content"][1]["type"] == "image_url"


def test_ecom_chat_agent_selects_reference_image_key(monkeypatch):
    created: list[dict] = []
    monkeypatch.setattr(
        image_studio,
        "create_job",
        lambda _owner_id, payload, **_kwargs: (
            created.append(payload) or {"id": "job-key", "status": "queued", "assets": []}
        ),
    )
    monkeypatch.setattr(
        image_ecom,
        "_wait_for_agent_image_job",
        lambda _owner_id, job_id, **_kwargs: {
            "id": job_id,
            "status": "succeeded",
            "assets": [{"id": "asset-key"}],
        },
    )
    context = {
        "payload": {"references": ["ref-one", "ref-two"]},
        "artifacts": [],
    }
    result = image_ecom._execute_ecom_agent_tool(
        1,
        "generate_image",
        json.dumps({
            "prompt": "A precise commercial product photograph on a pure white background.",
            "image_key": "ref-two",
        }),
        context,
    )
    assert result["ok"] is True
    assert created[0]["references"] == ["ref-two"]


def test_ecom_chat_wait_progress_reports_running_image_job(monkeypatch):
    states = iter([
        {"id": "job-wait", "status": "running", "assets": []},
        {"id": "job-wait", "status": "succeeded", "assets": [{"id": "asset-wait"}]},
    ])
    monkeypatch.setattr(image_studio, "get_job", lambda *_args: next(states))
    monkeypatch.setattr(image_ecom.time, "sleep", lambda _seconds: None)
    events: list[tuple[str, str, dict]] = []
    result = image_ecom._wait_for_agent_image_job(
        1,
        "job-wait",
        progress=lambda stage, label, detail: events.append((stage, label, detail)),
    )
    assert result is not None and result["status"] == "succeeded"
    assert any(
        stage == "tool" and detail.get("tool") == "generate_image"
        for stage, _label, detail in events
    )


def test_ecom_assistant_usage_accumulates_across_turns():
    usage: dict = {}
    image_ecom._merge_assistant_usage(usage, {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
    })
    image_ecom._merge_assistant_usage(usage, {
        "prompt_tokens": 80,
        "completion_tokens": 20,
        "total_tokens": 100,
        "cost_usd": 0.0012,
    })
    assert usage == {
        "prompt_tokens": 200,
        "completion_tokens": 50,
        "total_tokens": 250,
        "cost_usd": 0.0012,
    }


def test_ecom_assist_task_cancel_stops_worker_and_preserves_cancelled_state(monkeypatch):
    user = create_user(
        "ecom_assist_cancel",
        hash_password("{{SECRET_2k8m4x6v}}"),
        status="approved",
    )
    started = threading.Event()

    def fake_assist(_owner_id, _payload, *, progress=None, cancel_check=None):
        assert progress is not None
        progress("reply", "正在回复", {"delta": "部分内容"})
        started.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if cancel_check and cancel_check():
                raise image_studio.ImageStudioError(
                    "已停止生成。",
                    "IMAGE_ECOM_AI_CANCELLED",
                )
            time.sleep(0.01)
        raise AssertionError("cancel event was not delivered")

    monkeypatch.setattr(image_ecom, "assist_project", fake_assist)
    task = image_ecom.create_assist_task(
        user["id"],
        {"mode": "chat", "message": "生成一张图"},
    )
    assert started.wait(2)
    cancelled = image_ecom.cancel_assist_task(user["id"], task["id"])
    assert cancelled is not None
    assert cancelled["status"] == "cancelled"
    assert cancelled["error_code"] == "IMAGE_ECOM_AI_CANCELLED"
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with image_ecom._ASSIST_TASK_STREAM_LOCK:
            if task["id"] not in image_ecom._ASSIST_TASK_CANCEL_EVENTS:
                break
        time.sleep(0.01)
    current = image_ecom.get_assist_task(user["id"], task["id"])
    assert current is not None
    assert current["status"] == "cancelled"
    assert current["error_message"] == "已停止生成。"
    assert current["stream_text"] == "部分内容"
    assert current["event_seq"] >= 3


def test_ecom_assist_task_deduplicates_only_within_the_same_conversation(monkeypatch):
    user = create_user(
        f"assist_conversation_{uuid.uuid4().hex[:8]}",
        hash_password("{{SECRET_2k8m4x6v}}"),
        status="approved",
    )

    def fake_assist(_owner_id, _payload, *, progress=None, cancel_check=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancel_check and cancel_check():
                raise image_studio.ImageStudioError(
                    "已停止生成。",
                    "IMAGE_ECOM_AI_CANCELLED",
                )
            time.sleep(0.01)
        raise AssertionError("test task was not cancelled")

    monkeypatch.setattr(image_ecom, "assist_project", fake_assist)
    task_ids: list[str] = []
    try:
        first = image_ecom.create_assist_task(user["id"], {
            "mode": "chat",
            "message": "会话 A",
            "conversation_id": "conversation-a",
        })
        task_ids.append(first["id"])
        second = image_ecom.create_assist_task(user["id"], {
            "mode": "chat",
            "message": "会话 B",
            "conversation_id": "conversation-b",
        })
        task_ids.append(second["id"])
        duplicate = image_ecom.create_assist_task(user["id"], {
            "mode": "chat",
            "message": "会话 A 重试",
            "conversation_id": "conversation-a",
        })
        assert first["id"] != second["id"]
        assert duplicate["id"] == first["id"]
    finally:
        for task_id in dict.fromkeys(task_ids):
            image_ecom.cancel_assist_task(user["id"], task_id)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with image_ecom._ASSIST_TASK_STREAM_LOCK:
                pending = [
                    task_id for task_id in task_ids
                    if task_id in image_ecom._ASSIST_TASK_CANCEL_EVENTS
                ]
            if not pending:
                break
            time.sleep(0.01)
        with SessionLocal.begin() as session:
            for task_id in dict.fromkeys(task_ids):
                row = session.get(ImageEcomAssistTask, task_id)
                if row is not None:
                    session.delete(row)


def test_ecom_chat_agent_generate_slot_applies_direct_prompt(monkeypatch):
    captured: dict = {}

    def fake_generate(_owner_id, payload, slot_key, **kwargs):
        captured.update({"payload": payload, "slot_key": slot_key, **kwargs})
        return {"id": "project-agent", "slots": []}

    monkeypatch.setattr(image_ecom, "generate_chat_slot", fake_generate)
    monkeypatch.setattr(
        image_ecom,
        "_wait_for_agent_project_slot",
        lambda _owner_id, project_id, slot_key, **_kwargs: (
            {"id": project_id},
            {
                "slot_key": slot_key,
                "job_id": "slot-job-one",
                "status": "completed",
                "assets": [{"id": "slot-asset"}],
                "title": "主图",
                "template_id": "hero-image",
                "template_name": "白底主图",
                "variant": "clean-studio",
                "size": "1:1",
                "compiled_prompt": "Compiled warm product photograph.",
                "negative_prompt": "blurry, text",
            },
        ),
    )
    context = {
        "payload": {"platform": "Temu", "references": []},
        "current_slots": [{
            "slot_key": "main-01",
            "title": "主图",
            "visual_plan": {"prompt_mode": "compiled"},
        }],
        "project_id": "",
        "message": "把主图改成暖光后重新生成",
        "artifacts": [],
    }
    result = image_ecom._execute_ecom_agent_tool(
        9,
        "generate_slot",
        json.dumps({
            "slot_key": "main-01",
            "prompt": "Warm commercial studio photograph of the exact supplied product.",
        }),
        context,
    )

    assert result["ok"] is True
    assert result["project_id"] == "project-agent"
    assert result["assets"] == [{"id": "slot-asset"}]
    assert captured["project_id"] == ""
    assert captured["instruction"] == "把主图改成暖光后重新生成"
    updated_slot = captured["payload"]["slots"][0]
    assert updated_slot["visual_plan"]["prompt_mode"] == "direct"
    assert updated_slot["visual_plan"]["final_prompt"].startswith("Warm commercial")
    assert context["artifacts"][0]["kind"] == "slot"
    assert context["artifacts"][0]["job_id"] == "slot-job-one"
    assert context["artifacts"][0]["prompt"] == "Compiled warm product photograph."
    assert context["artifacts"][0]["negative_prompt"] == "blurry, text"


def test_ecom_chat_generation_creates_project_and_reuses_updated_plan(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_chat_generate_owner", hash_password("{{SECRET_9m4p7x2q}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "套图对话生成测试",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project_id = ""
    try:
        base_payload = _payload("hero")
        planned = image_ecom.preview_project(base_payload)
        target_key = planned["slots"][1]["slot_key"]
        assert image_ecom._chat_generate_slot_key("生成第二张", planned["slots"]) == target_key
        assert image_ecom._chat_generate_slot_key(
            "生成下一张",
            planned["slots"],
            {"slots": [{"slot_key": planned["slots"][0]["slot_key"], "has_assets": True}]},
        ) == target_key
        project = image_ecom.generate_chat_slot(
            user["id"],
            base_payload,
            target_key,
            instruction="生成第二张",
        )
        project_id = project["id"]
        assert project["batch_id"] is None
        assert project["slot_total"] == len(planned["slots"])
        assert project["status"] == "running"
        generated_slots = [slot for slot in project["slots"] if slot["job_id"]]
        assert [slot["slot_key"] for slot in generated_slots] == [target_key]
        target = generated_slots[0]
        assert target["status"] == "queued"

        image_studio._run_job(target["job_id"])
        detail = image_ecom.get_project(project_id, user["id"])
        assert detail["status"] == "partial"
        assert detail["slot_completed"] == 1
        assert next(slot for slot in detail["slots"] if slot["slot_key"] == target_key)["assets"]

        updated_plan = image_ecom.preview_project(base_payload)
        updated_target = next(slot for slot in updated_plan["slots"] if slot["slot_key"] == target_key)
        updated_target["title"] = "暖色日光第二张"
        updated_target["visual_plan"] = {
            **updated_target.get("visual_plan", {}),
            "origin": "ai",
            "lighting": "warm window light",
            "final_prompt": "Warm window light on the exact stroller with a clean background.",
        }
        regenerated = image_ecom.generate_chat_slot(
            user["id"],
            {**base_payload, "slots": updated_plan["slots"]},
            target_key,
            project_id=project_id,
            instruction="把第二张改成暖色日光后重新生成",
        )
        new_target = next(slot for slot in regenerated["slots"] if slot["slot_key"] == target_key)
        assert new_target["title"] == "暖色日光第二张"
        assert new_target["job_id"] != target["job_id"]
        assert new_target["selected_asset_id"] is None
        assert "Warm window light" in new_target["compiled_prompt"]
        assert new_target["render_spec"]["chat_generation"]["instruction"] == "把第二张改成暖色日光后重新生成"
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_ecom_chat_agent_auto_replans_failed_slot_with_iteration_limit(monkeypatch):
    user = create_user("ecom_chat_agent_alignment", hash_password("{{SECRET_7q4m9x2v}}"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    monkeypatch.setattr(
        image_ecom,
        "_assistant_chat",
        lambda *_args, **_kwargs: json.dumps(_dynamic_replan_response(), ensure_ascii=False),
    )
    project_id = ""
    original_job_id = ""
    replaced_job_ids: list[str] = []
    try:
        paid_plan = image_ecom.preview_project(_payload("hero"))
        target_key = paid_plan["slots"][1]["slot_key"]
        project = image_ecom.generate_chat_slot(
            user["id"],
            _payload("hero"),
            target_key,
            instruction="生成第二张",
        )
        project_id = project["id"]
        original = next(slot for slot in project["slots"] if slot["slot_key"] == target_key)
        original_job_id = original["job_id"]
        assert original["render_spec"]["chat_agent_auto"] is True
        image_studio._run_job(original["job_id"])
        with SessionLocal.begin() as session:
            slot_row = session.get(ImageEcomSlot, original["id"])
            render_spec = json.loads(slot_row.render_json)
            render_spec["qa"] = {
                "status": "failed",
                "score": 35,
                "summary": "商品主体太小，结构表达不清。",
                "issues": [
                    {"code": "COMPOSITION_SUBJECT_RATIO", "severity": "error", "message": "主体占比过低"},
                ],
                "checked_at": image_studio.now().isoformat(),
            }
            slot_row.render_json = json.dumps(render_spec, ensure_ascii=False)

        updated = image_ecom.auto_replan_chat_slot(
            project_id,
            target_key,
            user["id"],
            note="主体太小，结构表达不清",
        )
        replanned = next(slot for slot in updated["slots"] if slot["slot_key"] == target_key)
        assert replanned["job_id"] != original["job_id"]
        assert replanned["template_id"] == "ai-dynamic"
        assert replanned["render_spec"]["chat_agent_iterations"] == 1
        assert replanned["render_spec"]["chat_agent_max_iterations"] == 3
        assert replanned["render_spec"]["chat_agent_auto"] is True
        assert replanned["render_spec"]["chat_agent_last"]["status"] == "replanned"
        assert "three" in replanned["compiled_prompt"].lower()
        replaced_job_ids.append(replanned["job_id"])
        image_studio._run_job(replanned["job_id"])
        second = image_ecom.auto_replan_chat_slot(
            project_id,
            target_key,
            user["id"],
            note="第二次自动修正",
        )
        second_slot = next(slot for slot in second["slots"] if slot["slot_key"] == target_key)
        assert second_slot["render_spec"]["chat_agent_iterations"] == 2
        assert second_slot["render_spec"]["chat_agent_max_iterations"] == 3
        replaced_job_ids.append(second_slot["job_id"])
        image_studio._run_job(second_slot["job_id"])
        third = image_ecom.auto_replan_chat_slot(
            project_id,
            target_key,
            user["id"],
            note="第三次自动修正",
        )
        third_slot = next(slot for slot in third["slots"] if slot["slot_key"] == target_key)
        assert third_slot["render_spec"]["chat_agent_iterations"] == 3
        assert third_slot["render_spec"]["chat_agent_max_iterations"] == 3
        replaced_job_ids.append(third_slot["job_id"])
        image_studio._run_job(third_slot["job_id"])
        with pytest.raises(image_studio.ImageStudioError) as exhausted:
            image_ecom.auto_replan_chat_slot(project_id, target_key, user["id"], note="再次重做")
        assert exhausted.value.code == "IMAGE_ECOM_CHAT_AGENT_LIMIT"
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        if original_job_id:
            image_studio.delete_job(original_job_id, user["id"])
        for job_id in replaced_job_ids:
            image_studio.delete_job(job_id, user["id"])
        _clear_ecom_settings()
        image_studio.delete_channel(generation["id"])
        image_studio.delete_channel(planner["id"])


def test_ecom_chat_agent_continues_replan_on_server_after_failed_quality(monkeypatch):
    user = create_user("ecom_chat_server_loop", hash_password("{{SECRET_5t8w3n6q}}"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    monkeypatch.setattr(
        image_ecom,
        "_assistant_chat",
        lambda *_args, **_kwargs: json.dumps(_dynamic_replan_response(), ensure_ascii=False),
    )
    project_id = ""
    original_job_id = ""
    replanned_job_id = ""
    try:
        target_key = image_ecom.preview_project(_payload("hero"))["slots"][1]["slot_key"]
        project = image_ecom.generate_chat_slot(
            user["id"],
            _payload("hero"),
            target_key,
            instruction="生成第二张",
        )
        project_id = project["id"]
        slot = next(item for item in project["slots"] if item["slot_key"] == target_key)
        original_job_id = slot["job_id"]
        image_studio._run_job(original_job_id)
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomSlot, slot["id"])
            render_spec = json.loads(row.render_json)
            render_spec["qa"] = {
                "status": "failed",
                "score": 32,
                "summary": "主体过小，画面结构不清楚。",
                "issues": [
                    {"code": "COMPOSITION_SUBJECT_RATIO", "severity": "error", "message": "主体占比过低"},
                ],
                "checked_at": image_studio.now().isoformat(),
            }
            row.render_json = json.dumps(render_spec, ensure_ascii=False)

        image_ecom.handle_adaptive_job_review(original_job_id)
        updated = image_ecom.get_project(project_id, user["id"])
        replanned = next(item for item in updated["slots"] if item["slot_key"] == target_key)
        replanned_job_id = replanned["job_id"]
        assert replanned_job_id != original_job_id
        assert replanned["render_spec"]["chat_agent_iterations"] == 1
        assert replanned["render_spec"]["chat_agent_history"][-1]["previous_job_id"] == original_job_id
    finally:
        for job_id in (original_job_id, replanned_job_id):
            if job_id:
                image_studio.delete_job(job_id, user["id"])
        if project_id:
            image_ecom.delete_project(project_id, user["id"])
        _clear_ecom_settings()
        image_studio.delete_channel(generation["id"])
        image_studio.delete_channel(planner["id"])


def test_direct_prompt_mode_replaces_ai_style_lock_with_shared_campaign_style():
    payload = _payload("hero")
    prompt = (
        "Campaign Style Lock: clean #FFFFFF studio, charcoal typography and one muted sage accent. "
        "Product Identity Lock: preserve the exact stroller silhouette, frame, wheels and fabric from the reference image. "
        "Exact visible text: Folding Stroller. Platform framing: keep 4% safe margin and 20% clean whitespace. "
        "Soft diffused upper-left studio light, centered three-quarter view, generous breathing room. "
        "No CTA button, no Shop Now button and no invented claims."
    )
    payload["slots"] = [{
        "slot_key": "hero-01",
        "section": "hero",
        "title": "白底主图",
        "template_id": "hero-image",
        "size": "1:1",
        "candidate_count": 1,
    }]
    payload["slots"][0]["visual_plan"] = {
        "origin": "ai",
        "prompt_mode": "direct",
        "final_prompt": prompt,
    }
    preview = image_ecom.preview_project(payload)["slots"][0]
    assert preview["visual_plan"]["prompt_mode"] == "direct"
    assert preview["compiled_prompt"].startswith("Campaign Style Lock: ")
    assert "Campaign Style Lock: clean #FFFFFF studio" not in preview["compiled_prompt"]
    assert "Product Identity Lock: preserve the exact stroller silhouette" in preview["compiled_prompt"]
    assert "Required template structure:" not in preview["compiled_prompt"]
    assert "Platform framing: keep at least" not in preview["compiled_prompt"]


def test_standalone_plan_normalizes_model_tool_payload():
    plan = image_ecom._normalize_standalone_plan({
        "prompt": "Editorial product still life on warm stone with soft side light.",
        "negative_prompt": "watermark, malformed product",
        "size": "4:3",
        "quality": "high",
        "format": "webp",
        "count": 12,
    })
    assert plan == {
        "prompt": "Editorial product still life on warm stone with soft side light.",
        "negative_prompt": "watermark, malformed product",
        "size": "4:3",
        "quality": "high",
        "output_format": "webp",
        "count": 4,
    }
    assert image_ecom._normalize_standalone_plan({"prompt": ""}) is None


def test_agent_standalone_compiler_applies_template_identity_and_text_guards():
    payload = _payload("hero")
    payload["references"] = ["reference-one"]
    plan = {
        "prompt": (
            "Campaign Style Lock: an unrelated dark neon system. "
            "Balanced product hero with clean studio lighting."
        ),
        "negative_prompt": "watermark",
        "size": "1:1",
        "quality": "high",
        "output_format": "png",
        "count": 1,
    }
    compiled, metadata = image_ecom._compile_agent_standalone_generation(
        plan,
        {
            "template_id": "hero-image",
            "visible_text": ["Fold in One Step"],
            "subject_ratio_pct": 38,
            "whitespace_pct": 46,
        },
        {
            "payload": payload,
            "enabled_template_ids": ["hero-image"],
        },
    )
    style_lock = image_ecom._normalize_style_lock(payload["style_lock"], [])
    canonical_style = image_ecom._campaign_style_rule(
        style_lock,
        metadata["copy_language"],
    )
    assert compiled["prompt"].startswith(canonical_style)
    assert "unrelated dark neon system" not in compiled["prompt"]
    assert "Product Identity Lock" in compiled["prompt"]
    assert "Template structure requirement:" in compiled["prompt"]
    assert "Fold in One Step" in compiled["prompt"]
    assert "CTA button" in compiled["negative_prompt"]
    assert metadata["template_id"] == "hero-image"
    assert metadata["template_basis"] == ["hero-image"]
    assert metadata["visible_text_known"] is True
    assert metadata["visual_plan"]["subject_ratio_pct"] == 38
    assert metadata["visual_plan"]["whitespace_pct"] == 46


def test_style_lock_feedback_updates_shared_project_style():
    project = ImageEcomProject(
        style_lock_json=json.dumps(_payload("hero")["style_lock"], ensure_ascii=False),
    )
    update = image_ecom._normalize_director_style_update({
        "palette": ["#F5F1E8", "#2D2D2D", "#B08350"],
        "color_temperature": "warm neutral daylight",
        "typography": "modern geometric sans-serif",
        "icon_system": "consistent rounded line icons",
        "unknown": "ignored",
    })
    assert "unknown" not in update
    assert image_ecom._apply_style_lock_feedback(project, update) is True
    stored = json.loads(project.style_lock_json)
    assert stored["palette"] == ["#F5F1E8", "#2D2D2D", "#B08350"]
    assert stored["color_temperature"] == "warm neutral daylight"
    assert stored["typography"] == "modern geometric sans-serif"
    assert stored["icon_system"] == "consistent rounded line icons"
    assert stored["lighting"] == image_ecom._normalize_style_lock(
        _payload("hero")["style_lock"],
        [],
    )["lighting"]


def test_account_chat_draft_is_persisted_per_owner():
    first = create_user("ecom_draft_first", hash_password("{{SECRET_6m4q8v2x}}"), status="approved")
    second = create_user("ecom_draft_second", hash_password("{{SECRET_9r3n7k5c}}"), status="approved")
    messages = [
        {
            "role": "user",
            "content": "先生成一张平铺图",
            "productContextId": "context-product-a",
            "attachment": {
                "id": "upload-demo",
                "url": "/api/image/uploads/upload-demo",
                "filename": "reference.png",
            },
        },
        {
            "role": "assistant",
            "content": "已准备独立单图方案",
            "productContextId": "context-product-a",
            "standaloneJobId": "job-demo",
            "presentation": {
                "visual_brief": {"product_name": "测试商品"},
                "conversion_driver": "visual",
                "conversion_driver_reason": "外观驱动",
                "assumptions": ["目标平台：Temu"],
                "plan": [],
                "results": [],
            },
        },
    ]
    state = {
        "plan": {
            "title": "测试套图",
            "package_key": "hero",
            "product": {"name": "测试商品"},
            "style_lock": {},
            "conversion_driver": "visual",
            "reference_states": [],
            "slots": [],
        },
        "active_project": {"id": "project-demo", "title": "测试套图", "status": "completed", "slots": []},
        "result_context": {"slot_key": "hero-01", "status": "completed"},
        "active_assist_task_id": "task-demo",
        "session_id": "session-demo-123456",
        "product_context_id": "context-product-a",
    }
    saved = image_ecom.save_chat_draft(first["id"], messages, state)
    assert saved["messages"][0] == messages[0]
    assert saved["messages"][1]["presentation"]["visual_brief"]["product_name"] == "测试商品"
    assert saved["messages"][1]["presentation"]["conversion_driver"] == "visual"
    restored = image_ecom.get_chat_draft(first["id"])
    assert restored["messages"] == saved["messages"]
    assert restored["state"] == state
    multi = image_ecom.save_chat_draft(first["id"], [{
        "role": "user",
        "content": "用这两张参考图生成",
        "attachments": [
            {"id": "upload-one", "url": "/api/image/uploads/upload-one", "filename": "front.png"},
            {"id": "upload-two", "url": "/api/image/uploads/upload-two", "filename": "detail.png"},
        ],
    }], state)
    assert [item["id"] for item in multi["messages"][0]["attachments"]] == [
        "upload-one",
        "upload-two",
    ]
    assert image_ecom.get_chat_draft(second["id"])["messages"] == []
    image_ecom.save_chat_draft(first["id"], [])


def test_chat_context_break_and_summary_are_isolated_by_product():
    user = create_user(
        "ecom_context_summary_owner",
        hash_password("{{SECRET_contextSummary2026}}"),
        status="approved",
    )
    cleaned = image_ecom.save_chat_draft(user["id"], [
        {
            "role": "user",
            "content": "生成产品 A",
            "productContextId": "context-a",
        },
        {
            "role": "system",
            "content": "新商品",
            "contextBreak": True,
            "productContextId": "context-b",
        },
        {
            "role": "user",
            "content": "生成产品 B",
            "productContextId": "context-b",
        },
    ], {
        "product_context_id": "context-b",
        "session_id": "session-context-b",
    })
    assert cleaned["messages"][0]["productContextId"] == "context-a"
    assert cleaned["messages"][1]["contextBreak"] is True
    assert cleaned["messages"][1]["productContextId"] == "context-b"
    assert cleaned["state"]["product_context_id"] == "context-b"

    image_ecom._save_chat_summary_state(
        user["id"],
        "",
        "产品 A 的摘要",
        8,
        "user|产品 A",
        "context-a",
    )
    image_ecom._save_chat_summary_state(
        user["id"],
        "",
        "产品 B 的摘要",
        3,
        "user|产品 B",
        "context-b",
    )
    assert image_ecom._load_chat_summary_state(user["id"], "", "context-a")["summary"] == "产品 A 的摘要"
    assert image_ecom._load_chat_summary_state(user["id"], "", "context-b")["summary"] == "产品 B 的摘要"
    assert image_ecom._load_chat_summary_state(user["id"], "", "context-c")["summary"] == ""


def test_agent_chat_only_passes_current_product_context_history(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        "ecom_context_history_owner",
        hash_password("{{SECRET_contextHistory2026}}"),
        status="approved",
    )
    channel = image_studio.save_channel({
        "name": "Agent 商品上下文隔离测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://planner.example.test/v1",
        "auth_mode": "none",
        "model": "planner-model",
        "priority": 2,
    })
    captured: dict = {}

    def fake_pi(_owner_id, _payload, _settings, _channel, **kwargs):
        captured["conversation"] = kwargs.get("conversation")
        captured["runtime_context"] = kwargs.get("runtime_context")
        return {
            "reply": "已处理当前商品。",
            "plan": {},
            "artifacts": [],
            "trace": [],
            "usage": {},
        }

    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "planner-model",
        })
        monkeypatch.setattr(image_ecom.pi_agent, "available", lambda: True)
        monkeypatch.setattr(image_ecom.pi_agent, "run_agent", fake_pi)
        payload = _payload("hero")
        payload.update({
            "mode": "chat",
            "message": "生成新商品图片",
            "session_id": "session-context-history",
            "product_context_id": "context-new",
            "conversation": [
                {
                    "role": "user",
                    "content": "上一个商品",
                    "productContextId": "context-old",
                },
                {
                    "role": "assistant",
                    "content": "旧结果",
                    "productContextId": "context-old",
                },
                {
                    "role": "user",
                    "content": "当前商品",
                    "productContextId": "context-new",
                },
                {
                    "role": "assistant",
                    "content": "当前结果",
                    "productContextId": "context-new",
                },
            ],
        })
        suggestion = image_ecom.assist_project(user["id"], payload)
        assert suggestion["reply"] == "已处理当前商品。"
        assert captured["conversation"] == [
            {"role": "user", "content": "当前商品"},
            {"role": "assistant", "content": "当前结果"},
        ]
        assert "当前商品上下文：context-new" in captured["runtime_context"]
        assert "较早商品上下文中的身份、参考图和生成结果不得复用" in captured["runtime_context"]
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_agent_conversations_create_list_rename_and_delete():
    owner = create_user(
        "ecom_agent_conversation_owner",
        hash_password("{{SECRET_conversationOwner2026}}"),
        status="approved",
    )
    other = create_user(
        "ecom_agent_conversation_other",
        hash_password("{{SECRET_conversationOther2026}}"),
        status="approved",
    )
    first = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]
    second = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]
    saved = image_ecom.save_chat_draft(
        owner["id"],
        [{
            "role": "user",
            "content": "生成一张夏季折叠推车主图",
            "productContextId": "context-conversation-a",
        }],
        {
            "conversation_id": first["id"],
            "session_id": "session-conversation-a",
            "product_context_id": "context-conversation-a",
        },
    )
    assert saved["conversation"]["id"] == first["id"]
    assert saved["conversation"]["title"] == "生成一张夏季折叠推车主图"

    listed = image_ecom.list_agent_conversations(owner["id"])
    assert listed["active_id"] == first["id"]
    assert {item["id"] for item in listed["items"]} == {first["id"], second["id"]}
    assert listed["items"][0]["id"] == first["id"]
    first_page = image_ecom.list_agent_conversations(owner["id"], limit=1, offset=0)
    second_page = image_ecom.list_agent_conversations(owner["id"], limit=1, offset=1)
    assert len(first_page["items"]) == 1
    assert first_page["has_more"] is True
    assert first_page["total"] == 2
    assert len(second_page["items"]) == 1
    assert second_page["has_more"] is False

    background = image_ecom.save_agent_conversation(
        owner["id"],
        second["id"],
        {
            "messages": [{
                "role": "assistant",
                "content": "后台会话回复",
                "productContextId": "context-conversation-b",
            }],
            "state": {
                "conversation_id": second["id"],
                "session_id": "session-conversation-b",
                "product_context_id": "context-conversation-b",
            },
        },
    )
    assert background["conversation"]["id"] == second["id"]
    assert image_ecom.get_chat_draft(owner["id"])["state"]["conversation_id"] == first["id"]
    second_detail = image_ecom.get_agent_conversation(
        owner["id"],
        second["id"],
    )["conversation"]
    assert second_detail["messages"][0]["content"] == "后台会话回复"

    renamed = image_ecom.rename_agent_conversation(owner["id"], second["id"], "产品 B 方案")["conversation"]
    assert renamed["title"] == "产品 B 方案"
    detail = image_ecom.get_agent_conversation(owner["id"], second["id"])["conversation"]
    assert detail["title"] == "产品 B 方案"
    assert detail["title_custom"] is True

    assert image_ecom.list_agent_conversations(other["id"])["items"] == []
    assert image_ecom.delete_agent_conversations(owner["id"], [second["id"]])["deleted"] == 1
    remaining = image_ecom.list_agent_conversations(owner["id"])
    assert [item["id"] for item in remaining["items"]] == [first["id"]]

    assert image_ecom.delete_agent_conversations(owner["id"], [first["id"]])["deleted"] == 1
    cleared = image_ecom.get_chat_draft(owner["id"])
    assert cleared["messages"] == []
    assert cleared["state"] == {}
    assert image_ecom.list_agent_conversations(owner["id"])["items"] == []


def test_agent_conversation_delete_routes_avoid_delete_request_body():
    username = f"delete_route_{uuid.uuid4().hex[:8]}"
    password = "DeleteRoute2026!"
    owner = create_user(username, hash_password(password), role="admin", status="approved")
    first = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]
    second = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200
        single = client.delete(f"/api/image/ecom/agent/conversations/{first['id']}")
        assert single.status_code == 200, single.text
        assert single.json()["deleted"] == 1
        bulk = client.post(
            "/api/image/ecom/agent/conversations/bulk-delete",
            json={"ids": [second["id"]]},
        )
        assert bulk.status_code == 200, bulk.text
        assert bulk.json()["deleted"] == 1

    assert image_ecom.list_agent_conversations(owner["id"])["items"] == []


def test_agent_conversation_revision_conflict_and_draft_only_save():
    owner = create_user(
        f"ecom_agent_revision_{uuid.uuid4().hex[:8]}",
        hash_password("{{SECRET_revisionOwner2026}}"),
        status="approved",
    )
    conversation = image_ecom.create_agent_conversation(owner["id"], {})["conversation"]
    conversation_id = conversation["id"]
    assert conversation["revision"] == 1
    state = {
        "conversation_id": conversation_id,
        "session_id": "session-revision",
        "product_context_id": "context-revision",
    }
    first_messages = [{
        "role": "user",
        "content": "第一版消息",
        "productContextId": "context-revision",
    }]
    saved = image_ecom.save_chat_draft(
        owner["id"],
        first_messages,
        state,
        expected_revision=1,
    )
    assert saved["conversation"]["revision"] == 2
    with pytest.raises(image_studio.ImageStudioError) as conflict:
        image_ecom.save_chat_draft(
            owner["id"],
            [{
                "role": "user",
                "content": "过期页面写入",
                "productContextId": "context-revision",
            }],
            state,
            expected_revision=1,
        )
    assert conflict.value.code == "IMAGE_ECOM_CONVERSATION_CONFLICT"
    detail = image_ecom.get_agent_conversation(owner["id"], conversation_id)["conversation"]
    assert detail["revision"] == 2
    assert detail["messages"][0]["content"] == "第一版消息"

    draft_only = image_ecom.save_chat_draft(
        owner["id"],
        [{
            "role": "user",
            "content": "仅切换草稿，不写入对话",
            "productContextId": "context-revision",
        }],
        state,
        expected_revision=2,
        persist_conversation=False,
    )
    assert "conversation" not in draft_only
    unchanged = image_ecom.get_agent_conversation(owner["id"], conversation_id)["conversation"]
    assert unchanged["revision"] == 2
    assert unchanged["messages"][0]["content"] == "第一版消息"
    draft = image_ecom.get_chat_draft(owner["id"])
    assert draft["conversation"]["revision"] == 2
    assert draft["messages"][0]["content"] == "仅切换草稿，不写入对话"

    saved_full = image_ecom.save_agent_conversation(
        owner["id"],
        conversation_id,
        {
            "messages": first_messages + [{
                "role": "assistant",
                "content": "第二版回复",
                "productContextId": "context-revision",
            }],
            "state": state,
            "expected_revision": 2,
        },
    )
    assert saved_full["conversation"]["revision"] == 3
    with pytest.raises(image_studio.ImageStudioError) as full_conflict:
        image_ecom.save_agent_conversation(
            owner["id"],
            conversation_id,
            {
                "messages": first_messages,
                "state": state,
                "expected_revision": 2,
            },
        )
    assert full_conflict.value.code == "IMAGE_ECOM_CONVERSATION_CONFLICT"


def test_legacy_agent_chat_draft_migrates_to_conversation_history():
    owner = create_user(
        "ecom_legacy_conversation_owner",
        hash_password("{{SECRET_legacyConversation2026}}"),
        status="approved",
    )
    image_ecom.save_chat_draft(
        owner["id"],
        [{
            "role": "user",
            "content": "旧对话里的折叠推车",
            "productContextId": "legacy",
        }],
        {
            "session_id": "legacy-session-conversation",
            "product_context_id": "legacy",
        },
    )

    migrated = image_ecom.list_agent_conversations(owner["id"])
    assert len(migrated["items"]) == 1
    conversation_id = migrated["items"][0]["id"]
    assert migrated["active_id"] == conversation_id
    assert migrated["items"][0]["title"] == "旧对话里的折叠推车"
    draft = image_ecom.get_chat_draft(owner["id"])
    assert draft["state"]["conversation_id"] == conversation_id
    detail = image_ecom.get_agent_conversation(owner["id"], conversation_id)["conversation"]
    assert detail["messages"][0]["content"] == "旧对话里的折叠推车"


def test_missing_information_covers_scenarios_brand_limits_and_before_after_states():
    gaps = image_ecom._missing_information(
        {"material": "织物", "selling_points": ["可折叠"]},
        "母婴出行",
        [
            {"slot_key": "hero-04", "template_id": "before-after"},
            {"slot_key": "detail-04", "template_id": "social-media"},
            {"slot_key": "detail-07", "template_id": "poster-banner"},
        ],
    )
    fields = {item["field"] for item in gaps}
    assert {"target_audience", "usage_scenario", "brand_restrictions", "before_state", "after_state"} <= fields


def _minimal_full_payload():
    payload = _payload("full")
    payload["product_name"] = "保温杯"
    payload["product"] = {"name": "保温杯"}
    payload["copy_language"] = "en"
    payload["text_render_mode"] = "overlay"
    payload["references"] = ["upload-reference-one"]
    payload["allow_text_only"] = True
    payload["style_lock"] = {
        "palette": ["#FFFFFF", "#2D2D2D", "#E5E7EB"],
        "lighting": "soft diffused commercial lighting, natural shadows",
        "background": "sunny kitchen countertop",
        "typography": "clean modern sans-serif",
        "camera": "professional commercial product photography",
        "negative": "watermark, fake logo, distorted product, duplicate product, extra text",
    }
    return payload


def test_builtin_slot_profiles_keep_distinct_backgrounds_and_never_invent_copy():
    plan = image_ecom.preview_project(_minimal_full_payload())
    slots = {slot["slot_key"]: slot for slot in plan["slots"]}

    hero_01 = slots["hero-01"]
    assert "seamless pure white #FFFFFF studio sweep" in hero_01["compiled_prompt"]
    assert "sunny kitchen countertop" not in hero_01["compiled_prompt"]
    assert "environment direction: sunny kitchen countertop" not in hero_01["compiled_prompt"].lower()
    assert hero_01["render_spec"] == {}

    assert "Photorealistic lifestyle scene" in slots["hero-03"]["compiled_prompt"]
    assert "sunny kitchen countertop" in slots["hero-03"]["compiled_prompt"]
    assert "seamless pure white" not in slots["hero-03"]["compiled_prompt"]
    assert "#F7F4EF" in slots["detail-01"]["compiled_prompt"]
    assert "#2D2D2D" in slots["hero-05"]["compiled_prompt"]

    hero_comparison = slots["hero-04"]
    assert "before/after comparison visualization" in hero_comparison["compiled_prompt"]
    assert "ordinary competing model" not in hero_comparison["compiled_prompt"]
    assert slots["hero-04"]["render_spec"]["labels"] == [
        "dull, dry, uneven appearance",
        "radiant, smooth, healthy appearance",
    ]
    assert "different product type on left" not in slots["hero-04"]["negative_prompt"]

    assert "before/after comparison visualization" in slots["detail-02"]["compiled_prompt"]
    assert slots["detail-02"]["render_spec"]["labels"] == [
        "dull, dry, uneven appearance",
        "radiant, smooth, healthy appearance",
    ]
    assert "ordinary competing model" not in slots["detail-02"]["compiled_prompt"]
    assert "pain-point comparison" not in slots["detail-02"]["compiled_prompt"]

    assert "high 45-degree angle looking down" in slots["detail-03"]["compiled_prompt"]
    assert "two circular magnified detail insets" in slots["detail-03"]["compiled_prompt"]
    assert "true 55–60 degree elevated overhead angle" in slots["detail-04"]["compiled_prompt"]
    assert "Do not use an eye-level front view" in slots["detail-04"]["compiled_prompt"]
    assert "right 38%" not in slots["detail-04"]["compiled_prompt"]
    assert "no plants, no window" in slots["detail-05"]["compiled_prompt"]
    assert "Center an extreme macro" in slots["detail-07"]["compiled_prompt"]
    assert "do not repeat the lid latch close-up" in slots["detail-07"]["compiled_prompt"]
    assert "right 38%" not in slots["detail-07"]["compiled_prompt"]

    assert "three equal vertical rounded scene cards" in slots["detail-06"]["compiled_prompt"]
    assert slots["detail-06"]["render_spec"]["layout"] == "coverage"
    assert slots["detail-06"]["render_spec"]["headline"] == "Made for Every Scene"
    assert slots["detail-06"]["render_spec"]["labels"] == ["Home", "Office", "Outdoors"]
    assert "duplicate product" not in slots["detail-06"]["negative_prompt"].lower()

    assert "occupying 42%" in slots["hero-05"]["compiled_prompt"]
    assert "bottom 30%" not in slots["hero-05"]["compiled_prompt"]
    assert "slightly left of center" in slots["detail-08"]["compiled_prompt"]
    assert "bottom 28%" not in slots["detail-08"]["compiled_prompt"]

    for slot_key in (
        "hero-01", "hero-02", "hero-03", "hero-05",
        "detail-03", "detail-04", "detail-05", "detail-07", "detail-08",
    ):
        assert slots[slot_key]["render_spec"] == {}
    assert slots["detail-01"]["render_spec"]["headline"] == "Product Overview"
    assert slots["detail-02"]["render_spec"]["headline"] == ""

    combined = " ".join(
        [slot["compiled_prompt"] for slot in plan["slots"]]
        + [json.dumps(slot["render_spec"], ensure_ascii=False) for slot in plan["slots"]]
    )
    for invented in (
        "Thoughtful Design",
        "Quality Details",
        "Designed for everyday use",
        "Easy to Use",
        "Shop Now",
        "Product Highlights",
    ):
        assert invented not in combined

    shot_lines = [
        next(line for line in slot["compiled_prompt"].splitlines() if line.startswith("Shot direction:"))
        for slot in plan["slots"]
    ]
    assert len(set(shot_lines)) >= 12
    assert len(set(slot["compiled_prompt"] for slot in plan["slots"])) == 13
    assert {
        image_ecom.SLOT_PROFILES[key]["background_mode"]
        for key in slots
        if key in image_ecom.SLOT_PROFILES
    } == {
        "white", "light", "dark", "scene",
    }

    ai_payload = _minimal_full_payload()
    ai_payload["text_render_mode"] = "ai"
    ai_slots = {slot["slot_key"]: slot for slot in image_ecom.preview_project(ai_payload)["slots"]}
    assert "before/after comparison visualization" in ai_slots["detail-02"]["compiled_prompt"]
    assert "before state:" in ai_slots["detail-02"]["compiled_prompt"]
    assert "Pain Points" not in ai_slots["detail-02"]["compiled_prompt"]
    assert "E-commerce scene-coverage infographic" in ai_slots["detail-06"]["compiled_prompt"]


def test_comparison_template_uses_reference_before_after_mode():
    payload = _payload("custom")
    payload["category"] = "母婴出行"
    payload["product_name"] = "Compact Folding Stroller"
    payload["product"] = {
        "name": "Compact Folding Stroller",
        "description": "Black stroller with a compact folded profile, canopy, seat, wheels and storage basket.",
        "selling_points": ["Compact Fold", "Adjustable Canopy", "Under-Seat Storage"],
        "brand_colors": ["#171719", "#F4F2F0"],
    }
    payload["copy_language"] = "en"
    payload["references"] = ["ref-stroller"]
    payload["allow_text_only"] = False

    for mode in ("overlay", "ai"):
        hero_payload = {**payload, "package_key": "hero", "slots": [], "text_render_mode": mode}
        hero_slot = next(
            slot for slot in image_ecom.preview_project(hero_payload)["slots"]
            if slot["slot_key"] == "hero-04"
        )
        hero_prompt = hero_slot["compiled_prompt"].lower()
        assert "before/after comparison visualization" in hero_prompt
        assert "compact folding stroller" in hero_prompt
        assert "ordinary competing model" not in hero_prompt
        assert "different product type on left" not in hero_slot["negative_prompt"].lower()
        if mode == "ai":
            assert "before state:" in hero_prompt
            assert "after state:" in hero_prompt
        else:
            assert hero_slot["render_spec"]["labels"] == [
                "dull, dry, uneven appearance",
                "radiant, smooth, healthy appearance",
            ]

    payload["slots"] = [{
        "slot_key": "custom-compare",
        "section": "hero",
        "title": "差异化对比",
        "template_id": "before-after",
        "variant": "simple",
        "size": "1:1",
        "candidate_count": 1,
        "use_reference": True,
    }]

    for mode in ("overlay", "ai"):
        payload["text_render_mode"] = mode
        slot = image_ecom.preview_project(payload)["slots"][0]
        prompt = slot["compiled_prompt"].lower()
        negative = slot["negative_prompt"].lower()
        assert "before/after comparison visualization" in prompt
        assert "compact folding stroller" in prompt
        assert "ordinary competing model" not in prompt
        assert "different product type on left" not in negative
        assert "unrelated object on left" not in negative
        if mode == "ai":
            assert "before state:" in prompt
            assert "after state:" in prompt
        else:
            assert slot["render_spec"]["labels"] == [
                "dull, dry, uneven appearance",
                "radiant, smooth, healthy appearance",
            ]


def test_builtin_slot_profiles_drive_overlay_layouts_with_real_copy():
    payload = _minimal_full_payload()
    payload["product"] = {
        "name": "保温杯",
        "selling_points": ["12h Insulation", "Leak-Proof Lid", "Stainless Steel", "Easy Carry", "Compact Size"],
        "headline": "Built for Every Day",
        "subtitle": "Reliable temperature, everywhere",
        "cta": "Explore Now",
        "price": "$29.99",
        "usage_steps": "Open the lid\nPour hot water\nClose tightly\nCarry anywhere",
    }
    payload["slots"] = []
    for package_slot in image_ecom._package_slots("full"):
        slot = dict(package_slot)
        slot["size"] = "1:1" if slot["section"] == "hero" else "3:4"
        slot["candidate_count"] = 1
        if slot["slot_key"] == "detail-02":
            slot["copy"] = {
                "headline": "Three Everyday Hassles",
                "selling_points": ["Heavy Bottles", "Leaky Lids", "Warm Drinks"],
            }
        elif slot["slot_key"] == "detail-03":
            slot["copy"] = {
                "headline": "Locking Lid Mechanism",
                "selling_points": ["One-touch Latch", "Sealed Lid", "Easy Open"],
            }
        elif slot["slot_key"] == "detail-07":
            slot["copy"] = {
                "headline": "Craft and Trust",
                "selling_points": ["Food-grade Steel", "Double-wall Build", "Secure Seal"],
            }
        elif slot["slot_key"] == "detail-06":
            slot["copy"] = {
                "headline": "Three Places, One Bottle",
                "labels": ["Home", "Park", "Travel"],
            }
        payload["slots"].append(slot)
    plan = image_ecom.preview_project(payload)
    slots = {slot["slot_key"]: slot for slot in plan["slots"]}

    assert slots["hero-04"]["render_spec"]["layout"] == "comparison"
    assert slots["hero-04"]["render_spec"]["features"] == []
    assert slots["hero-04"]["render_spec"]["cta"] == ""
    assert slots["detail-02"]["render_spec"]["layout"] == "comparison"
    assert slots["detail-02"]["render_spec"]["labels"] == [
        "dull, dry, uneven appearance",
        "radiant, smooth, healthy appearance",
    ]
    assert slots["detail-02"]["render_spec"]["headline"] == ""
    assert slots["detail-02"]["render_spec"]["features"] == []
    assert slots["detail-02"]["render_spec"]["cta"] == ""

    assert slots["detail-04"]["render_spec"]["layout"] == "benefits"
    assert slots["detail-04"]["render_spec"]["features"] == payload["product"]["selling_points"]
    assert slots["detail-07"]["render_spec"]["layout"] == "benefits"
    assert slots["detail-07"]["render_spec"]["presentation"] == "badges"
    assert slots["detail-07"]["render_spec"]["features"] == ["Food-grade Steel", "Double-wall Build", "Secure Seal"]
    assert slots["detail-07"]["render_spec"]["headline"] == "Craft and Trust"
    assert slots["detail-03"]["render_spec"]["presentation"] == "callouts"
    assert slots["detail-03"]["render_spec"]["features"] == ["One-touch Latch", "Sealed Lid", "Easy Open"]

    assert slots["detail-05"]["render_spec"]["layout"] == "steps"
    assert slots["detail-05"]["render_spec"]["steps"] == [
        "Open the lid", "Pour hot water", "Close tightly", "Carry anywhere",
    ]
    assert slots["detail-06"]["render_spec"]["layout"] == "coverage"
    assert slots["detail-06"]["render_spec"]["labels"] == ["Home", "Park", "Travel"]
    assert slots["detail-06"]["render_spec"]["headline"] == "Three Places, One Bottle"

    assert slots["hero-05"]["render_spec"]["layout"] == "poster"
    assert slots["hero-05"]["render_spec"]["surface"] == "dark"
    assert slots["hero-05"]["render_spec"]["cta"] == ""
    assert slots["hero-05"]["render_spec"]["features"] == []
    assert slots["detail-08"]["render_spec"]["surface"] == "dark"
    assert slots["detail-08"]["render_spec"]["presentation"] == "closing"
    assert slots["detail-08"]["render_spec"]["headline"] == "Ready to Explore"
    assert slots["detail-08"]["render_spec"]["cta"] == ""
    assert slots["detail-01"]["render_spec"]["features"] == payload["product"]["selling_points"]
    assert slots["hero-01"]["render_spec"] == {}
    assert slots["hero-02"]["render_spec"] == {}
    assert slots["hero-03"]["render_spec"] == {}
    for slot in slots.values():
        assert slot["render_spec"].get("cta", "") == ""

    base = image_studio._fake_png(512, 640, "overlay-layout-test", 0)
    outputs = []
    for slot in plan["slots"]:
        spec = slot["render_spec"]
        if not spec:
            continue
        rendered = image_ecom_overlay.apply_overlay_bytes(base, "image/png", spec)
        assert rendered != base
        with Image.open(io.BytesIO(rendered)) as image:
            assert image.size == (512, 640)
            if spec["surface"] == "dark":
                pixel = image.convert("RGB").getpixel((256, int(640 * 0.85)))
                assert sum(pixel) < 360
        outputs.append(rendered)
    # hero-04 和 detail-02 使用参考项目同一个 before/after 模板，默认标签相同时允许画面一致。
    assert len(set(outputs)) >= len(outputs) - 1


def test_default_slot_copy_keeps_sections_distinct_and_ai_directives_integrated():
    payload = _minimal_full_payload()
    payload["category"] = "母婴出行"
    payload["product_name"] = "Foldable Baby Stroller"
    payload["product"] = {
        "name": "Foldable Baby Stroller",
        "description": "A black folding stroller with an extendable canopy and storage basket.",
        "selling_points": [
            "Compact Fold",
            "Extendable Canopy",
            "Underseat Storage",
            "Adjustable Harness",
            "Smooth Wheels",
        ],
        "headline": "Outings Made Simple",
        "subtitle": "A folding stroller for everyday plans",
        "cta": "Shop Now",
        "usage_steps": (
            "Unfold the stroller frame.\n"
            "Check that the frame is locked open.\n"
            "Seat your child and fasten the harness.\n"
            "Push using the handle."
        ),
        "brand_colors": ["#111111", "#2B2B2B", "#B08350"],
    }
    payload["text_render_mode"] = "overlay"
    plan = image_ecom.preview_project(payload)
    slots = {slot["slot_key"]: slot for slot in plan["slots"]}
    detail_keys = [f"detail-0{index}" for index in range(1, 9)]
    headlines = [slots[key]["render_spec"].get("headline") for key in detail_keys]
    assert headlines == [
        "Product Overview",
        "",
        "How It Works",
        "Key Benefits",
        "How to Use",
        "Made for Every Scene",
        "Craft and Details",
        "Ready to Explore",
    ]
    assert len(set(headlines)) == 8
    assert slots["detail-02"]["render_spec"]["features"] == []
    assert slots["detail-03"]["render_spec"]["features"] == payload["product"]["selling_points"][:3]
    assert slots["detail-04"]["render_spec"]["features"] == payload["product"]["selling_points"]
    assert slots["detail-06"]["render_spec"]["labels"] == ["Home", "Park", "Travel"]
    assert slots["detail-07"]["render_spec"]["features"] == payload["product"]["selling_points"]
    assert slots["detail-08"]["render_spec"]["cta"] == ""
    for key in detail_keys:
        assert slots[key]["render_spec"].get("cta", "") == ""

    payload["text_render_mode"] = "ai"
    ai_plan = image_ecom.preview_project(payload)
    ai_slots = {slot["slot_key"]: slot for slot in ai_plan["slots"]}
    assert "Arrange four thin-line feature icons" in ai_slots["detail-01"]["compiled_prompt"]
    assert "before/after comparison visualization" in ai_slots["detail-02"]["compiled_prompt"]
    assert "Pain Points" not in ai_slots["detail-02"]["compiled_prompt"]
    assert "two circular magnified detail insets" in ai_slots["detail-03"]["compiled_prompt"]
    assert "stacked rounded white benefit cards" in ai_slots["detail-04"]["compiled_prompt"]
    assert "horizontal timeline of numbered accent circles" in ai_slots["detail-05"]["compiled_prompt"]
    assert "three equal vertical rounded photo cards" in ai_slots["detail-06"]["compiled_prompt"]
    assert "stacked rounded white trust badges" in ai_slots["detail-07"]["compiled_prompt"]
    assert "no CTA button" in ai_slots["detail-08"]["compiled_prompt"]
    assert "Shop Now" not in ai_slots["detail-08"]["compiled_prompt"]


def test_custom_template_background_is_not_overridden_by_style_lock():
    payload = _payload("custom")
    payload["style_lock"]["background"] = "red kitchen scene"
    payload["slots"] = [{
        "slot_key": "custom-hero",
        "section": "hero",
        "title": "自定义白底",
        "template_id": "hero-image",
        "variant": "",
        "size": "1:1",
        "candidate_count": 1,
    }]
    prompt = image_ecom.preview_project(payload)["slots"][0]["compiled_prompt"]
    assert "background: clean white background" in prompt
    assert "red kitchen scene" not in prompt

    payload["slots"][0]["variant"] = "tech"
    prompt = image_ecom.preview_project(payload)["slots"][0]["compiled_prompt"]
    assert "background: dark minimalist" in prompt
    assert "background: clean white background" not in prompt
    assert "red kitchen scene" not in prompt


def test_comparison_macro_packaging_and_size_templates_match_reference_intent():
    payload = _payload("custom")
    payload["copy_language"] = "zh"
    payload["text_render_mode"] = "overlay"
    payload["product"].update({
        "dimensions": "高 12cm，口径 8.5cm",
        "selling_points": ["重量 380g", "陶瓷材质"],
    })
    payload["slots"] = [
        {
            "slot_key": "custom-compare",
            "section": "hero",
            "title": "对比图",
            "template_id": "before-after",
            "variant": "simple",
            "size": "1:1",
            "candidate_count": 1,
        },
        {
            "slot_key": "custom-macro",
            "section": "hero",
            "title": "细节微距",
            "template_id": "detail-macro",
            "variant": "texture",
            "size": "1:1",
            "candidate_count": 1,
        },
        {
            "slot_key": "custom-packaging",
            "section": "hero",
            "title": "包装展示",
            "template_id": "packaging",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        },
        {
            "slot_key": "custom-size",
            "section": "detail",
            "title": "尺寸规格",
            "template_id": "size-spec",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        },
    ]
    plan = image_ecom.preview_project(payload)
    slots = {slot["slot_key"]: slot for slot in plan["slots"]}

    comparison = slots["custom-compare"]
    assert "before/after comparison visualization" in comparison["compiled_prompt"]
    assert "ordinary competing model" not in comparison["compiled_prompt"]
    assert comparison["render_spec"]["labels"] == [
        "暗沉、干燥、不均匀的外观",
        "明亮、光滑、健康的外观",
    ]
    assert comparison["render_spec"]["features"] == []
    assert comparison["render_spec"]["cta"] == ""

    macro = slots["custom-macro"]
    assert "macro product photography" in macro["compiled_prompt"]
    assert "extreme close-up on" in macro["compiled_prompt"]
    assert "55-65% of the frame" not in macro["compiled_prompt"]
    assert "never a full-product view" not in macro["compiled_prompt"]
    assert macro["render_spec"] == {}

    packaging = slots["custom-packaging"]
    assert "packaging design visualization" in packaging["compiled_prompt"]
    assert "premium marble surface" in packaging["compiled_prompt"].lower()
    assert "scattered luxury elements" in packaging["compiled_prompt"].lower()
    assert "display: 完整陈列：商品、外盒、包装纸、丝带和品牌卡" in packaging["compiled_prompt"]
    assert "custom-fit packaging box" not in packaging["compiled_prompt"]
    assert packaging["render_spec"] == {}

    size_spec = slots["custom-size"]
    assert "dimension lines with clear arrowheads" in size_spec["compiled_prompt"]
    assert size_spec["render_spec"]["layout"] == "dimensions"
    assert size_spec["render_spec"]["dimensions"] == ["高 12cm", "口径 8.5cm"]
    assert size_spec["render_spec"]["features"] == ["重量 380g", "陶瓷材质"]


def test_ai_mode_never_renders_cta_or_shop_now():
    payload = _payload("full")
    payload["copy_language"] = "en"
    payload["text_render_mode"] = "ai"
    payload["product"].update({
        "selling_points": ["One-hand Fold", "Reclining Seat", "Shock-Absorbing Wheels", "Easy Carry"],
        "headline": "Ready for Every Trip",
        "subtitle": "Smooth city travel",
        "cta": "Explore Now",
        "usage_steps": "Unfold frame\nSecure seat\nPush and go",
    })
    plan = image_ecom.preview_project(payload)
    for slot in plan["slots"]:
        assert "Explore Now" not in slot["compiled_prompt"]
        assert "Shop Now" not in slot["compiled_prompt"]
        assert "CTA button" in slot["negative_prompt"]


def test_overlay_fit_text_shrinks_before_ellipsis():
    canvas = Image.new("RGBA", (600, 400), (255, 255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    headline_font, headline_lines = image_ecom_overlay._fit_text(
        draw,
        "Ready for Every Little Journey",
        max_width=314,
        max_height=295,
        max_size=62,
        min_size=18,
        max_lines=3,
        bold=True,
        cjk=False,
    )
    assert headline_font is not None
    assert headline_lines
    assert "…" not in " ".join(headline_lines)
    assert " ".join(headline_lines) == "Ready for Every Little Journey"

    feature_font, feature_lines = image_ecom_overlay._fit_text(
        draw,
        "Padded Seat with Safety Harness",
        max_width=254,
        max_height=140,
        max_size=28,
        min_size=12,
        max_lines=2,
        bold=True,
        cjk=False,
    )
    assert feature_font is not None
    assert feature_lines
    assert "…" not in " ".join(feature_lines)
    assert " ".join(feature_lines) == "Padded Seat with Safety Harness"


def test_slot_copy_overrides_are_isolated_and_persisted(monkeypatch):
    payload = _minimal_full_payload()
    payload["package_key"] = "custom"
    payload["slots"] = [
        {
            "slot_key": "detail-03",
            "section": "detail",
            "title": "核心机制",
            "template_id": "detail-macro",
            "variant": "texture",
            "size": "3:4",
            "candidate_count": 1,
            "copy": {
                "headline": "Locking Lid Mechanism",
                "selling_points": ["One-touch Latch", "Sealed Lid"],
            },
        },
        {
            "slot_key": "detail-04",
            "section": "detail",
            "title": "核心利益",
            "template_id": "infographic",
            "variant": "feature-grid",
            "size": "3:4",
            "candidate_count": 1,
            "copy": {
                "headline": "Everyday Benefits",
                "selling_points": ["Keeps Cold", "Keeps Hot", "Leak-Proof"],
            },
        },
    ]
    plan = image_ecom.preview_project(payload)
    mechanism, benefits = plan["slots"]
    assert mechanism["render_spec"]["headline"] == "Locking Lid Mechanism"
    assert mechanism["render_spec"]["features"] == ["One-touch Latch", "Sealed Lid"]
    assert mechanism["render_spec"]["presentation"] == "callouts"
    assert "Reserve top 20% and bottom 26%" in mechanism["compiled_prompt"]
    assert "Everyday Benefits" not in mechanism["compiled_prompt"]
    assert benefits["render_spec"]["headline"] == "Everyday Benefits"
    assert benefits["render_spec"]["features"] == ["Keeps Cold", "Keeps Hot", "Leak-Proof"]
    assert "left 58%" in benefits["compiled_prompt"]
    assert "right 38%" in benefits["compiled_prompt"]
    assert "Locking Lid Mechanism" not in benefits["compiled_prompt"]

    user = create_user("ecom_slot_copy_owner", hash_password("EcomSlotCopy12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "槽位文案测试渠道",
        "provider": "fake",
        "model": "slot-copy-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project_id = None
    try:
        project = image_ecom.create_project(user["id"], payload, "slot-copy-project")
        project_id = project["id"]
        detail = image_ecom.get_project(project_id, user["id"])
        persisted = {slot["slot_key"]: slot for slot in detail["slots"]}
        assert persisted["detail-03"]["copy"] == {
            "headline": "Locking Lid Mechanism",
            "selling_points": ["One-touch Latch", "Sealed Lid"],
        }
        assert persisted["detail-04"]["copy"] == {
            "headline": "Everyday Benefits",
            "selling_points": ["Keeps Cold", "Keeps Hot", "Leak-Proof"],
        }
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_ecom_style_presets_and_product_archives_are_user_scoped():
    owner = create_user("ecom_library_owner", hash_password("{{SECRET_Q2m4n8v1}}"), status="approved")
    other = create_user("ecom_library_other", hash_password("{{SECRET_X7p3k9s5}}"), status="approved")
    style = image_ecom.save_style_preset(owner["id"], {
        "name": "暖木咖啡品牌",
        "style_lock": _payload()["style_lock"],
    })
    archive = image_ecom.save_product_archive(owner["id"], {
        "name": "陶瓷手冲滤杯档案",
        "platform": "Temu",
        "category": "咖啡器具",
        "copy_language": "en",
        "product": {
            "name": "陶瓷手冲滤杯套装",
            "description": "滤杯与分享壶组合",
            "selling_points": ["细密滤孔", "稳定萃取"],
        },
        "references": ["upload-one"],
    })
    owner_library = image_ecom.list_libraries(owner["id"])
    assert [item["id"] for item in owner_library["styles"]] == [style["id"]]
    assert [item["id"] for item in owner_library["products"]] == [archive["id"]]
    assert owner_library["products"][0]["references"] == ["upload-one"]
    assert image_ecom.list_libraries(other["id"]) == {"styles": [], "products": []}
    assert image_ecom.delete_style_preset(other["id"], style["id"]) is False
    assert image_ecom.delete_product_archive(other["id"], archive["id"]) is False
    assert image_ecom.delete_style_preset(owner["id"], style["id"]) is True
    assert image_ecom.delete_product_archive(owner["id"], archive["id"]) is True


def test_ecom_project_runs_through_existing_worker_and_selects_slot_asset(monkeypatch):
    user = create_user("ecom_project_owner", hash_password("EcomProject12345"), status="approved")
    other = create_user("ecom_project_other", hash_password("EcomProjectOther12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "电商套图测试渠道",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project_id = None
    try:
        project = image_ecom.create_project(user["id"], _payload("full"), "ecom-project-test")
        project_id = project["id"]
        assert project["slot_total"] == 13
        assert project["batch_id"]
        duplicate = image_ecom.create_project(user["id"], _payload("full"), "ecom-project-test")
        assert duplicate["id"] == project_id
        batch = image_studio.get_batch(project["batch_id"], user["id"])
        assert batch and len(batch["prompts"]) == 13
        assert batch["created_jobs"] == 2

        for _ in range(30):
            batch = image_studio.get_batch(project["batch_id"], user["id"])
            if batch["status"] == "completed":
                break
            active = next((job for job in batch["jobs"] if job["status"] in {"queued", "running"}), None)
            assert active is not None
            image_studio._run_job(active["id"])
        assert image_studio.get_batch(project["batch_id"], user["id"])["status"] == "completed"

        detail = image_ecom.get_project(project_id, user["id"])
        assert detail["status"] == "completed"
        assert detail["slot_completed"] == 13
        assert all(slot["assets"] for slot in detail["slots"])
        first_slot = detail["slots"][0]
        assert "deformed product" in first_slot["negative_prompt"]
        chosen = first_slot["assets"][0]
        selected = image_ecom.select_asset(project_id, first_slot["id"], chosen["id"], user["id"])
        assert selected["slots"][0]["selected_asset_id"] == chosen["id"]

        with SessionLocal.begin() as session:
            legacy_slot = session.get(ImageEcomSlot, first_slot["id"])
            legacy_slot.compiled_prompt = "Legacy prompt with Shop Now CTA button."
            legacy_slot.negative_prompt = "legacy"
            legacy_slot.render_json = json.dumps({
                "mode": "fixed_overlay",
                "layout": "poster",
                "cta": "Shop Now",
                "slot_copy": {"headline": "Keep This Copy", "cta": "Shop Now"},
            })
        retried = image_ecom.retry_slot(project_id, first_slot["id"], user["id"])
        retried_slot = next(slot for slot in retried["slots"] if slot["id"] == first_slot["id"])
        assert retried_slot["selected_asset_id"] is None
        assert retried_slot["job_id"] != first_slot["job_id"]
        assert "Shop Now" not in retried_slot["compiled_prompt"]
        assert "CTA button" in retried_slot["negative_prompt"]
        assert retried_slot["render_spec"].get("cta", "") == ""
        assert retried_slot["copy"].get("cta", "") == ""
        image_studio._run_job(retried_slot["job_id"])
        assert image_ecom.get_project(project_id, user["id"])["status"] == "completed"

        comparison_slot = next(slot for slot in detail["slots"] if slot["slot_key"] == "hero-04")
        with SessionLocal.begin() as session:
            legacy_comparison = session.get(ImageEcomSlot, comparison_slot["id"])
            legacy_comparison.compiled_prompt = "Legacy comparison with a plain bottle and screw cap."
            legacy_comparison.negative_prompt = "identical lid design"
        retried_comparison = image_ecom.retry_slot(project_id, comparison_slot["id"], user["id"])
        retried_comparison_slot = next(
            slot for slot in retried_comparison["slots"]
            if slot["id"] == comparison_slot["id"]
        )
        assert "before/after comparison visualization" in retried_comparison_slot["compiled_prompt"]
        assert "different product type on left" not in retried_comparison_slot["negative_prompt"]
        image_studio._run_job(retried_comparison_slot["job_id"])

        assert image_ecom.get_project(project_id, other["id"]) is None
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_ecom_batch_job_uses_slot_reference_subset(monkeypatch):
    user = create_user("ecom_reference_subset", hash_password("EcomRefSubset12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "电商参考图子集测试",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    first_upload = image_studio.upload_reference(
        user["id"],
        image_studio._fake_png(96, 96, "展开形态", 0),
        "unfolded.png",
        "image/png",
    )
    second_upload = image_studio.upload_reference(
        user["id"],
        image_studio._fake_png(96, 96, "折叠形态", 1),
        "folded.png",
        "image/png",
    )
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project_id = ""
    try:
        payload = _payload("custom")
        payload["allow_text_only"] = False
        payload["references"] = [first_upload["id"], second_upload["id"]]
        payload["slots"] = [{
            "slot_key": "hero-01",
            "section": "hero",
            "title": "折叠形态主图",
            "template_id": "hero-image",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
            "use_reference": True,
            "visual_plan": {
                "subject_state": "folded",
                "camera_angle": "front",
                "framing": "full",
                "reference_indexes": [2],
                "scene": "single folded stroller studio",
            },
        }]
        project = image_ecom.create_project(user["id"], payload, "ecom-reference-subset")
        project_id = project["id"]
        batch = image_studio.get_batch(project["batch_id"], user["id"])
        assert batch and batch["jobs"]
        with SessionLocal() as session:
            job = session.get(ImageJob, batch["jobs"][0]["id"])
            job_params = json.loads(job.params_json)
        assert job_params["references"] == [second_upload["id"]]
    finally:
        if project_id:
            detail = image_ecom.get_project(project_id, user["id"])
            if detail:
                for slot in detail["slots"]:
                    if slot.get("job_id"):
                        image_studio.delete_job(slot["job_id"], user["id"])
            image_ecom.delete_project(project_id, user["id"])
        image_studio.delete_upload(first_upload["id"], user["id"])
        image_studio.delete_upload(second_upload["id"], user["id"])
        image_studio.delete_channel(channel["id"])


def _clear_ecom_settings():
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, image_ecom.ECOM_SETTINGS_KEY))
        if row is not None:
            session.delete(row)


def test_ecom_admin_settings_filter_templates_and_default_package():
    _clear_ecom_settings()
    channel = image_studio.save_channel({
        "name": "电商策划测试渠道",
        "provider": "fake",
        "model": "vision-model",
        "priority": 2,
    })
    try:
        saved = image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "default_candidate_count": 2,
            "analysis_channel_id": channel["id"],
            "analysis_model": "vision-model",
            "analysis_path": "chat/completions",
            "disabled_template_ids": ["packaging", "poster-banner"],
            "platform_rules": {
                "Temu": {
                    "hero_size": "4:3",
                    "detail_size": "3:4",
                    "safe_margin_pct": 6,
                    "whitespace_pct": 25,
                    "reserved_canvas": [1000, 1000],
                    "reserved_zones": [
                        {
                            "name": "顶部价格区",
                            "section": "hero",
                            "position": "top_center",
                            "x": 260,
                            "y": 0,
                            "width": 480,
                            "height": 80,
                        },
                        {
                            "name": "详情页页脚",
                            "section": "detail",
                            "position": "bottom_center",
                            "x": 100,
                            "y": 920,
                            "width": 800,
                            "height": 80,
                        },
                    ],
                },
            },
        })
        assert saved["assistant"]["configured"] is True
        assert saved["default_package_key"] == "hero"
        assert saved["default_candidate_count"] == 2
        assert saved["platform_rules"]["Temu"]["hero_size"] == "4:3"
        assert {item["id"] for item in saved["templates"] if not item["enabled"]} == {
            "packaging",
            "poster-banner",
        }

        catalog = image_ecom.catalog()
        assert catalog["default_package_key"] == "hero"
        assert catalog["default_candidate_count"] == 2
        assert catalog["platform_rules"]["Temu"]["safe_margin_pct"] == 6
        assert catalog["assistant"]["configured"] is True
        assert len(catalog["templates"]) == 23
        hero = next(item for item in catalog["packages"] if item["key"] == "hero")
        full = next(item for item in catalog["packages"] if item["key"] == "full")
        assert len(hero["slots"]) == 4
        assert all(slot["candidate_count"] == 2 for slot in hero["slots"])
        assert len(full["slots"]) == 11
        assert all(slot["template_id"] not in {"packaging", "poster-banner"} for slot in full["slots"])

        default_plan = image_ecom.preview_project(_payload("hero"))
        assert len(default_plan["slots"]) == 4
        assert all(slot["size"] == "4:3" for slot in default_plan["slots"])
        assert all(slot["candidate_count"] == 2 for slot in default_plan["slots"])
        assert default_plan["platform_rule"]["safe_margin_pct"] == 6
        assert len(default_plan["platform_rule"]["reserved_zones"]) == 2
        assert "reserve at least 25% clean whitespace" in default_plan["slots"][0]["compiled_prompt"]
        assert "Fixed reserved zones" in default_plan["slots"][0]["compiled_prompt"]
        assert "顶部价格区" in default_plan["slots"][0]["compiled_prompt"]
        assert "详情页页脚" not in default_plan["slots"][0]["compiled_prompt"]

        disabled_payload = _payload("custom")
        disabled_payload["slots"] = [{
            "slot_key": "disabled-slot",
            "section": "detail",
            "title": "停用模板",
            "template_id": "packaging",
            "size": "3:4",
        }]
        try:
            image_ecom.preview_project(disabled_payload)
            assert False, "停用模板不应进入提示词规划"
        except image_studio.ImageStudioError as exc:
            assert exc.code == "IMAGE_ECOM_TEMPLATE_DISABLED"

        try:
            image_ecom.save_admin_settings({
                "default_package_key": "full",
                "disabled_template_ids": sorted(image_ecom._templates()),
            })
            assert False, "不能停用全部模板"
        except image_studio.ImageStudioError as exc:
            assert exc.code == "IMAGE_ECOM_TEMPLATE_EMPTY"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_admin_custom_templates_and_package_configuration():
    _clear_ecom_settings()
    try:
        created = image_ecom.create_admin_template({
            "id": "gift-guide",
            "name": "礼盒指南",
            "groups": ["marketing"],
            "keywords": ["礼盒", "gift"],
            "trigger_phrases": ["礼盒图"],
            "prompt_template": {
                "type": "gift guide visual",
                "subject": "{product_description}",
                "background": "{bg}",
                "composition": "exact product beside a custom-fit gift box",
            },
            "variants": {
                "premium": {
                    "description": "高级礼盒",
                    "overrides": {"background": "warm premium studio background"},
                },
            },
            "supports_image_reference": True,
        })
        custom_gift = next(item for item in created["templates"] if item["id"] == "gift-guide")
        assert custom_gift["custom"] is True
        assert custom_gift["prompt_template"]["composition"].startswith("exact product")

        before_flat = next(item for item in created["templates"] if item["id"] == "flat-lay")
        updated = image_ecom.update_admin_template("flat-lay", {"name": "平铺场景"})
        after_flat = next(item for item in updated["templates"] if item["id"] == "flat-lay")
        assert after_flat["name"] == "平铺场景"
        assert after_flat["overridden"] is True
        assert after_flat["version"] != before_flat["version"]

        saved = image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "disabled_package_keys": ["detail"],
            "custom_packages": [{
                "key": "gift-pack",
                "name": "礼盒方案",
                "description": "礼盒封面 + 平铺主图",
                "slots": [
                    {
                        "slot_key": "marketing-gift-1",
                        "section": "marketing",
                        "title": "礼盒封面",
                        "template_id": "gift-guide",
                        "variant": "premium",
                        "size": "1:1",
                    },
                    {
                        "slot_key": "hero-flat-1",
                        "section": "hero",
                        "title": "平铺主图",
                        "template_id": "flat-lay",
                        "variant": "minimal",
                        "size": "4:3",
                    },
                ],
            }],
        })
        detail_package = next(item for item in saved["packages"] if item["key"] == "detail")
        gift_package = next(item for item in saved["packages"] if item["key"] == "gift-pack")
        assert detail_package["enabled"] is False
        assert gift_package["builtin"] is False
        assert len(gift_package["slots"]) == 2

        catalog = image_ecom.catalog()
        assert "detail" not in {item["key"] for item in catalog["packages"]}
        assert "gift-pack" in {item["key"] for item in catalog["packages"]}
        assert next(item for item in catalog["templates"] if item["id"] == "flat-lay")["name"] == "平铺场景"
        planned = image_ecom.preview_project(_payload("gift-pack"))
        assert [slot["template_id"] for slot in planned["slots"]] == ["gift-guide", "flat-lay"]
        assert planned["slots"][1]["size"] == "4:3"
        assert "custom-fit gift box" in planned["slots"][0]["compiled_prompt"]
        assert "top-down" in planned["slots"][1]["compiled_prompt"].lower()

        try:
            image_ecom.delete_admin_template("gift-guide")
            assert False, "正在被方案使用的自定义模板不能直接删除"
        except image_studio.ImageStudioError as exc:
            assert exc.code == "IMAGE_ECOM_TEMPLATE_IN_USE"

        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "disabled_package_keys": [],
            "custom_packages": [],
        })
        deleted = image_ecom.delete_admin_template("gift-guide")
        assert "gift-guide" not in {item["id"] for item in deleted["templates"]}
        restored = image_ecom.delete_admin_template("flat-lay")
        restored_flat = next(item for item in restored["templates"] if item["id"] == "flat-lay")
        assert restored_flat["name"] == "平铺图"
        assert restored_flat["overridden"] is False
    finally:
        _clear_ecom_settings()


def test_ecom_analyze_returns_chinese_product_and_cross_border_generation_localizes_to_english(monkeypatch):
    _clear_ecom_settings()
    fake_channel = image_studio.save_channel({
        "name": "电商识别中文测试",
        "provider": "fake",
        "model": "fake-vision",
        "priority": 2,
    })
    user = create_user("ecom_chinese_ui_owner", hash_password("{{SECRET_4mPz7qR2}}"), status="approved")
    open_channel = None
    upload = None
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": fake_channel["id"],
            "analysis_model": "fake-vision",
        })
        upload = image_studio.upload_reference(
            user["id"],
            image_studio._fake_png(96, 96, "商品参考图", 0),
            "product.png",
            "image/png",
        )
        analyzed = image_ecom.assist_project(user["id"], {
            "mode": "analyze",
            "platform": "Temu",
            "copy_language": "auto",
            "references": [upload["id"]],
            "product_name": "黑色婴儿推车",
            "product": {
                "description": "可折叠轻便婴儿推车",
                "material": "铝合金与织物",
                "selling_points": ["一键折叠", "避震车轮"],
                "headline": "轻松出发",
                "subtitle": "城市亲子出行",
                "usage_steps": "展开车架\n打开遮阳篷\n推行",
            },
        })
        assert analyzed["product"]["copy_language"] == "zh"
        assert analyzed["product"]["selling_points"] == ["一键折叠", "避震车轮"]
        assert analyzed["product"]["headline"] == "轻松出发"
        assert analyzed["product"]["usage_steps"].startswith("展开车架")

        open_channel = image_studio.save_channel({
            "name": "电商自动英译测试",
            "provider": "openai-compatible",
            "protocol": "openai",
            "base_url": "https://ai.example.com/v1",
            "auth_mode": "none",
            "model": "chat-model",
            "priority": 2,
        })
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": open_channel["id"],
            "analysis_model": "chat-model",
        })
        captured = {}

        def fake_chat(_channel, _settings, messages, **_kwargs):
            captured["messages"] = messages
            return json.dumps({
                "product": {
                    "name": "Black Folding Stroller",
                    "description": "Lightweight folding stroller for city travel",
                    "material": "Aluminum frame and black fabric",
                    "selling_points": ["One-hand Fold", "Reclining Seat", "Shock-Absorbing Wheels"],
                    "dimensions": "Unfolded 100 x 58 x 105 cm",
                    "headline": "Fold and Go",
                    "subtitle": "City travel made simple",
                    "price": "",
                    "usage_steps": "Unfold the frame\nOpen the canopy\nPush the stroller",
                },
            }, ensure_ascii=False)

        monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
        payload = _payload("hero")
        payload.update({
            "platform": "Temu",
            "copy_language": "auto",
            "text_render_mode": "overlay",
            "references": [],
            "allow_text_only": True,
        })
        plan = image_ecom.preview_project(payload)
        assert plan["product"]["copy_language"] == "en"
        assert plan["product"]["name"] == "Black Folding Stroller"
        assert plan["product"]["selling_points"] == ["One-hand Fold", "Reclining Seat", "Shock-Absorbing Wheels"]
        assert plan["slots"][4]["render_spec"]["headline"] == "Fold and Go"
        assert all("轻松出发" not in slot["compiled_prompt"] for slot in plan["slots"])
        assert captured["messages"]
    finally:
        if upload:
            image_studio.delete_upload(upload["id"], user["id"])
        _clear_ecom_settings()
        image_studio.delete_channel(fake_channel["id"])
        if open_channel:
            image_studio.delete_channel(open_channel["id"])


def test_ecom_assistant_fake_analyzes_image_and_recommends_plan():
    _clear_ecom_settings()
    user = create_user("ecom_assistant_owner", hash_password("{{SECRET_3vBN8m2p}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "电商策划本地测试",
        "provider": "fake",
        "model": "fake-vision",
        "priority": 3,
    })
    upload = None
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "fake-vision",
        })
        upload = image_studio.upload_reference(
            user["id"],
            image_studio._fake_png(96, 96, "商品参考图", 0),
            "product.png",
            "image/png",
        )
        analyzed = image_ecom.assist_project(user["id"], {
            "mode": "analyze",
            "references": [upload["id"]],
            "product_name": "陶瓷手冲滤杯",
            "product": {
                "description": "带分享壶与滤纸的手冲套装",
                "brand_colors": ["#E8E1D5", "#2F3437"],
            },
        })
        assert analyzed["mode"] == "analyze"
        assert analyzed["title"] == "陶瓷手冲滤杯 · 电商套图"
        assert analyzed["product"]["name"] == "陶瓷手冲滤杯"
        assert analyzed["product"]["selling_points"] == []
        assert analyzed["product"]["headline"] == ""
        assert "模拟" in analyzed["reason"]
        assert analyzed["style_lock"]["palette"]
        assert analyzed["reason"]
        assert {item["field"] for item in analyzed["missing_info"]} == {
            "category",
            "material",
            "selling_points",
        }

        planned = image_ecom.assist_project(user["id"], {
            "mode": "plan",
            "product_name": "陶瓷手冲滤杯",
            "platform": "Temu",
            "copy_language": "zh",
            "product": {
                "description": "带分享壶与滤纸的手冲套装",
                "selling_points": ["细密滤孔", "分享壶刻度清晰"],
                "brand_colors": ["#E8E1D5", "#2F3437"],
            },
            "references": [],
        })
        assert planned["mode"] == "plan"
        assert planned["package_key"] == "hero"
        assert len(planned["slots"]) == 5
        assert planned["product"]["selling_points"] == ["细密滤孔", "分享壶刻度清晰"]
        assert planned["product"]["headline"] == ""
        assert planned["style_lock"]["camera"]
        planned_missing = {item["field"] for item in planned["missing_info"]}
        assert {"category", "material"} <= planned_missing
        assert {
            "target_audience",
            "usage_scenario",
            "brand_restrictions",
            "before_state",
            "after_state",
        } <= planned_missing
    finally:
        if upload:
            image_studio.delete_upload(upload["id"], user["id"])
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_assist_task_runs_in_background_and_is_owner_scoped():
    _clear_ecom_settings()
    channel = image_studio.save_channel({
        "name": "后台识别测试",
        "provider": "fake",
        "model": "fake-vision",
        "priority": 2,
    })
    user = create_user(f"assist_task_{uuid.uuid4().hex[:8]}", hash_password("AssistOwner12345"), status="approved")
    other = create_user(f"assist_other_{uuid.uuid4().hex[:8]}", hash_password("AssistOwner12345"), status="approved")
    upload = None
    task_id = ""
    try:
        image_ecom.save_admin_settings({
            "analysis_channel_id": channel["id"],
            "analysis_model": "fake-vision",
        })
        upload = image_studio.upload_reference(
            user["id"],
            image_studio._fake_png(96, 96, "后台识别", 0),
            "product.png",
            "image/png",
        )
        created = image_ecom.create_assist_task(user["id"], {
            "mode": "analyze",
            "platform": "Temu",
            "references": [upload["id"]],
            "product_name": "黑色婴儿推车",
            "product": {"description": "可折叠婴儿推车"},
        })
        task_id = created["id"]
        assert created["action"] == "analyze"
        deadline = time.monotonic() + 5
        task = created
        while task["status"] in {"queued", "running"} and time.monotonic() < deadline:
            time.sleep(0.05)
            task = image_ecom.get_assist_task(user["id"], task_id)
        assert task["status"] == "succeeded"
        assert task["result"]["mode"] == "analyze"
        assert task["result"]["product"]["name"]
        assert image_ecom.get_assist_task(other["id"], task_id) is None
    finally:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id) if task_id else None
            if row:
                session.delete(row)
        if upload:
            image_studio.delete_upload(upload["id"], user["id"])
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_assist_tasks_are_recovered_as_failed_after_restart():
    owner = create_user(f"assist_restart_{uuid.uuid4().hex[:8]}", hash_password("AssistOwner12345"), status="approved")
    task_id = uuid.uuid4().hex
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=owner["id"],
            action="analyze",
            status="running",
            payload_json="{}",
            result_json="",
            error_code="",
            error_message="",
            created_at=moment,
            updated_at=moment,
        ))
    try:
        image_ecom.recover_interrupted_assist_tasks()
        task = image_ecom.get_assist_task(owner["id"], task_id)
        assert task["status"] == "failed"
        assert task["error_code"] == "IMAGE_ECOM_AI_INTERRUPTED"
        assert "重新发起" in task["error_message"]
    finally:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row:
                session.delete(row)


def test_ecom_assistant_plan_keeps_per_slot_copy():
    settings = {
        "default_package_key": "full",
        "default_candidate_count": 1,
        "disabled_template_ids": [],
    }
    payload = {
        "platform": "Temu",
        "copy_language": "en",
        "product_name": "保温杯",
        "product": {"name": "保温杯"},
    }
    raw = {
        "package_key": "detail",
        "product": {
            "name": "保温杯",
            "headline": "日常随行",
            "selling_points": ["12小时保温", "防漏杯盖"],
        },
        "style_lock": {
            "palette": ["#FFFFFF", "#2D2D2D", "#E5E7EB"],
            "lighting": "soft studio light",
            "background": "clean studio",
            "typography": "clean sans",
            "camera": "commercial product photography",
            "negative": "watermark",
        },
        "slots": [
            {
                "slot_key": "detail-03",
                "copy": {
                    "headline": "Locking Lid Mechanism",
                    "selling_points": ["One-touch Latch", "Sealed Lid"],
                },
            },
            {
                "slot_key": "detail-04",
                "copy": {
                    "headline": "Everyday Benefits",
                    "selling_points": ["Keeps Cold", "Keeps Hot"],
                },
            },
            {
                "slot_key": "detail-06",
                "copy": {
                    "headline": "Three Places, One Bottle",
                    "labels": ["Home", "Park", "Travel"],
                },
            },
            {
                "slot_key": "detail-07",
                "headline": "Flat Craft Details",
                "selling_points": ["Flat Material Badge"],
            },
        ],
        "reason": "test",
    }
    plan = image_ecom._normalize_assistant_plan(
        payload,
        raw,
        settings,
        set(image_ecom._templates()),
    )
    slots = {slot["slot_key"]: slot for slot in plan["slots"]}
    assert plan["product"]["headline"] == "日常随行"
    assert plan["product"]["selling_points"] == ["12小时保温", "防漏杯盖"]
    assert plan["product"]["copy_language"] == "zh"
    assert slots["detail-03"]["copy"] == {
        "headline": "Locking Lid Mechanism",
        "selling_points": ["One-touch Latch", "Sealed Lid"],
    }
    assert slots["detail-04"]["copy"] == {
        "headline": "Everyday Benefits",
        "selling_points": ["Keeps Cold", "Keeps Hot"],
    }
    assert slots["detail-06"]["copy"]["labels"] == ["Home", "Park", "Travel"]
    assert slots["detail-07"]["copy"] == {
        "headline": "Flat Craft Details",
        "selling_points": ["Flat Material Badge"],
    }

    preview = image_ecom.preview_project({
        "platform": "Temu",
        "package_key": "custom",
        "copy_language": "en",
        "text_render_mode": "overlay",
        "allow_text_only": True,
        "product_name": "保温杯",
        "product": {"name": "保温杯"},
        "style_lock": raw["style_lock"],
        "slots": plan["slots"],
    })
    preview_slots = {slot["slot_key"]: slot for slot in preview["slots"]}
    assert preview_slots["detail-03"]["render_spec"]["headline"] == "Locking Lid Mechanism"
    assert preview_slots["detail-03"]["render_spec"]["features"] == ["One-touch Latch", "Sealed Lid"]
    assert preview_slots["detail-04"]["render_spec"]["headline"] == "Everyday Benefits"
    assert preview_slots["detail-06"]["render_spec"]["labels"] == ["Home", "Park", "Travel"]
    assert preview_slots["detail-06"]["render_spec"]["headline"] == "Three Places, One Bottle"


def test_ecom_assistant_parses_fenced_json_and_ignores_unknown_slots(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_assistant_json", hash_password("{{SECRET_0xgqK9a7}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "电商策划 JSON 测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://ai.example.com/v1",
        "auth_mode": "none",
        "model": "chat-model",
        "priority": 4,
    })
    monkeypatch.setattr(
        image_ecom,
        "_assistant_chat",
        lambda *_args, **_kwargs: "```json\n" + json.dumps({
            "package_key": "hero",
            "title": "手冲杯套图",
            "product": {
                "name": "陶瓷手冲滤杯",
                "description": "陶瓷滤杯与分享壶",
                "selling_points": ["细密滤孔", "稳定萃取"],
                "brand_colors": ["#E8E1D5", "#2F3437"],
                "headline": "稳定萃取",
                "subtitle": "让每次手冲更从容",
                "cta": "立即选购",
            },
            "style_lock": {
                "palette": ["#E8E1D5", "#2F3437"],
                "lighting": "柔和侧逆光，保留陶瓷质感",
                "background": "干净温暖的木纹桌面",
                "typography": "简洁中文无衬线",
                "camera": "商业静物摄影，浅景深",
                "negative": "水印、乱码、变形",
            },
            "slots": [
                {
                    "slot_key": "hero-01",
                    "variant": "fresh",
                    "candidate_count": 2,
                    "enabled": True,
                },
                {
                    "slot_key": "unknown-slot",
                    "variant": "fresh",
                    "candidate_count": 4,
                },
            ],
            "reason": "突出材质与萃取体验",
        }, ensure_ascii=False) + "\n```",
    )
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "full",
            "analysis_channel_id": channel["id"],
            "analysis_model": "chat-model",
        })
        suggestion = image_ecom.assist_project(user["id"], {
            "mode": "plan",
            "platform": "Temu",
            "product_name": "陶瓷手冲滤杯",
            "product": {"description": "陶瓷滤杯与分享壶"},
        })
        assert suggestion["package_key"] == "hero"
        assert [slot["slot_key"] for slot in suggestion["slots"]] == ["hero-01"]
        assert suggestion["slots"][0]["variant"] == "fresh"
        assert suggestion["slots"][0]["candidate_count"] == 2
        assert suggestion["product"]["headline"] == "稳定萃取"
        assert suggestion["product"]["cta"] == ""
        assert suggestion["product"]["selling_points"] == ["细密滤孔", "稳定萃取"]
        assert suggestion["style_lock"]["background"] == "干净温暖的木纹桌面"
        assert suggestion["reason"] == "突出材质与萃取体验"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_extract_json_object_handles_wrappers_comments_and_literal_newlines():
    raw = """策划结果如下：
```json
{
  "title": "测试方案", // 模型自行添加的注释
  "slots": [
    {
      "slot_key": "hero-01",
      "note": "第一行
第二行",
    },
  ],
}
```
已完成。"""
    parsed = image_ecom._extract_json_object(raw)
    assert parsed["title"] == "测试方案"
    assert parsed["slots"][0]["slot_key"] == "hero-01"
    assert parsed["slots"][0]["note"] == "第一行\n第二行"

    multiple = '示例 {"ok": false}\n最终结果：{"slots":[{"slot_key":"detail-01"}]}\n结束'
    assert image_ecom._extract_json_object(multiple) == {
        "slots": [{"slot_key": "detail-01"}],
    }


def test_extract_json_object_rejects_truncated_response():
    with pytest.raises(image_studio.ImageStudioError) as exc_info:
        image_ecom._extract_json_object('{"slots":[{"slot_key":"hero-01"}')
    assert exc_info.value.code == "IMAGE_ECOM_AI_INVALID_RESPONSE"


def test_assistant_json_object_retries_once_after_invalid_json(monkeypatch):
    responses = iter(["无法解析的结果", '{"ok": true}'])
    calls: list[list[dict]] = []

    def fake_chat(_channel, _settings, messages, **_kwargs):
        calls.append(list(messages))
        return next(responses)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    result = image_ecom._assistant_json_object(
        {"base_url": "https://planner.example.test/v1"},
        {"analysis_path": "chat/completions", "analysis_model": "planner-model"},
        [
            {"role": "system", "content": "只返回 JSON"},
            {"role": "user", "content": "生成方案"},
        ],
    )
    assert result == {"ok": True}
    assert len(calls) == 2
    assert "JSON 无法解析" in calls[1][-1]["content"]


def test_ecom_full_plan_generates_detail_prompts_in_batches(monkeypatch):
    _clear_ecom_settings()
    user = create_user(
        "ecom_full_plan_batches",
        hash_password("{{SECRET_batchPlan2026}}"),
        status="approved",
    )
    channel = image_studio.save_channel({
        "name": "完整套图分批策划测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://planner.example.test/v1",
        "auth_mode": "none",
        "model": "planner-model",
        "priority": 2,
    })
    calls: list[list[dict]] = []
    try:
        image_ecom.save_admin_settings({
            "default_package_key": "full",
            "analysis_channel_id": channel["id"],
            "analysis_model": "planner-model",
        })
        settings = image_ecom._current_ecom_settings()
        enabled_ids = set(image_ecom._templates()) - set(settings["disabled_template_ids"])
        packages = image_ecom._effective_packages(settings)
        full_slots = image_ecom._package_slots("full", enabled_ids, packages)
        blueprint_slots = [
            {
                **slot,
                "title": slot.get("title") or slot["slot_key"],
                "size": slot.get("size") or ("1:1" if slot["section"] == "hero" else "3:4"),
                "variant": slot.get("variant") or "",
                "candidate_count": 1,
                "enabled": True,
                "use_reference": True,
                "purpose": f"展示 {slot['slot_key']}",
            }
            for slot in full_slots
        ]

        def fake_chat(_channel, _settings, messages, **_kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return "```json\n" + json.dumps({
                    "package_key": "full",
                    "title": "黑色婴儿推车 · 完整套图",
                    "slots": blueprint_slots,
                    "reason": "生成完整套图",
                }, ensure_ascii=False) + "\n```"
            content = messages[1]["content"]
            batch_line = next(
                line for line in content.splitlines()
                if line.startswith("本批需要返回的 slot_key：")
            )
            batch_keys = json.loads(batch_line.split("：", 1)[1])
            return json.dumps({
                "slots": [
                    {
                        "slot_key": slot_key,
                        "copy": {"headline": f"文案 {slot_key}"},
                        "visual_plan": {
                            "scene": f"scene for {slot_key}",
                            "camera_angle": "front",
                            "framing": "full",
                            "composition": f"composition for {slot_key}",
                            "focus": f"focus for {slot_key}",
                            "final_prompt": f"Final prompt for {slot_key}.",
                            "prompt_mode": "direct",
                            "reference_indexes": [],
                        },
                    }
                    for slot_key in batch_keys
                ],
            }, ensure_ascii=False)

        monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
        payload = _payload("full")
        payload["mode"] = "plan"
        suggestion = image_ecom.assist_project(user["id"], payload)
        expected_batches = (
            len(blueprint_slots) + image_ecom.ECOM_AI_PLAN_SLOTS_PER_BATCH - 1
        ) // image_ecom.ECOM_AI_PLAN_SLOTS_PER_BATCH
        assert len(calls) == 1 + expected_batches
        assert len(suggestion["slots"]) == len(blueprint_slots)
        assert all(
            slot["visual_plan"]["final_prompt"].startswith("Final prompt for ")
            for slot in suggestion["slots"]
        )
        for detail_call in calls[1:]:
            content = detail_call[1]["content"]
            batch_line = next(
                line for line in content.splitlines()
                if line.startswith("本批需要返回的 slot_key：")
            )
            batch_keys = json.loads(batch_line.split("：", 1)[1])
            assert 0 < len(batch_keys) <= image_ecom.ECOM_AI_PLAN_SLOTS_PER_BATCH
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_assistant_chat_uses_channel_auth_and_chat_endpoint(monkeypatch):
    captured = {}
    api_key = "unit" + "-token"

    class FakeResponse:
        def __init__(self):
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            if self.calls:
                return b""
            self.calls += 1
            return json.dumps({
                "choices": [{"message": {"content": "{\"ok\":true}"}}],
            }).encode("utf-8")

    class FakeOpener:
        def open(self, request, timeout):
            captured["url"] = request.full_url
            captured["authorization"] = request.get_header("Authorization")
            captured["user_agent"] = request.get_header("User-agent")
            captured["accept_language"] = request.get_header("Accept-language")
            captured["content_type"] = request.get_header("Content-type")
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse()

    monkeypatch.setattr(
        image_ecom.urllib.request,
        "build_opener",
        lambda _handler: FakeOpener(),
    )
    content = image_ecom._assistant_chat(
        {
            "base_url": "https://gateway.example.com/v1",
            "auth_mode": "bearer",
            "api_key": api_key,
        },
        {
            "analysis_path": "chat/completions",
            "analysis_model": "vision-model",
        },
        [{"role": "user", "content": "分析商品"}],
    )
    assert content == '{"ok":true}'
    assert captured["url"] == "https://gateway.example.com/v1/chat/completions"
    assert captured["authorization"] == f"Bearer {api_key}"
    assert captured["user_agent"] == image_studio.UPSTREAM_USER_AGENT
    assert "Chrome/" in captured["user_agent"]
    assert captured["accept_language"] == image_studio.UPSTREAM_ACCEPT_LANGUAGE
    assert captured["content_type"] == "application/json"
    assert captured["body"]["model"] == "vision-model"
    assert captured["body"]["max_tokens"] == image_ecom.ECOM_AI_DEFAULT_MAX_TOKENS
    assert captured["body"]["stream"] is False
    assert captured["timeout"] == image_ecom.ECOM_AI_TIMEOUT_SECONDS


def test_ecom_assistant_chat_enforces_total_response_deadline(monkeypatch):
    class SlowResponse:
        def read(self, _limit):
            return b"x"

    ticks = iter([0.0, 0.0, 11.0])
    monkeypatch.setattr(image_ecom.time, "monotonic", lambda: next(ticks))
    with pytest.raises(socket.timeout):
        image_ecom._read_limited_response(SlowResponse(), 1024, deadline=10.0)


def test_conversion_driver_diagnosis_manual_override_and_prompt_rules():
    payload = _payload("hero")
    payload["conversion_driver"] = "auto"
    payload["product"]["description"] = "解决收纳困难，省时省力，一键折叠，保护婴幼儿安全"
    auto_plan = image_ecom.preview_project(payload)
    assert auto_plan["conversion_driver"] == "pain"
    assert auto_plan["conversion_driver_source"] == "auto"
    assert "Conversion driver: pain-point-led" in auto_plan["slots"][0]["compiled_prompt"]

    payload["conversion_driver"] = "emotion"
    manual_plan = image_ecom.preview_project(payload)
    assert manual_plan["conversion_driver"] == "emotion"
    assert manual_plan["conversion_driver_source"] == "manual"
    assert "Conversion driver: emotional-value-led" in manual_plan["slots"][0]["compiled_prompt"]


def test_custom_detail_sequence_enforces_adaptive_angle_constraints():
    payload = _payload("custom")
    payload["slots"] = [
        {
            "slot_key": f"detail-custom-{index}",
            "section": "detail",
            "title": f"详情槽位 {index}",
            "template_id": "hero-image",
            "variant": "",
            "size": "3:4",
            "candidate_count": 1,
        }
        for index in range(1, 9)
    ]
    plan = image_ecom.preview_project(payload)
    sequence = plan["shot_sequence"]
    categories = sequence["categories"]
    assert len(set(categories)) >= 4
    assert not any(
        categories[index] == categories[index - 1] == categories[index - 2]
        for index in range(2, len(categories))
    )
    assert sequence["full_ratio"] <= 0.4
    assert sequence["macro_count"] >= 2
    assert all("full-product framing" not in line or sequence["framing"][index] == "full"
               for index, slot in enumerate(plan["slots"])
               for line in slot["compiled_prompt"].splitlines()
               if line.startswith("Shot direction:"))


def test_reference_angle_warning_only_checks_required_special_views():
    payload = _payload("custom")
    payload["slots"] = [
        {
            "slot_key": "flat-1",
            "section": "hero",
            "title": "平铺 1",
            "template_id": "flat-lay",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        },
        {
            "slot_key": "hero-2",
            "section": "hero",
            "title": "白底主图",
            "template_id": "hero-image",
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
        },
    ]
    payload["reference_views"] = ["front", "side"]
    missing = image_ecom.preview_project(payload)
    assert any("参考图未确认俯视视角" in item for item in missing["shot_sequence"]["warnings"])

    payload["reference_views"] = ["front", "side", "top"]
    confirmed = image_ecom.preview_project(payload)
    assert not any("参考图未确认" in item for item in confirmed["shot_sequence"]["warnings"])


def test_ecommerce_statistics_track_template_model_and_durations():
    before = image_ecom.statistics()
    owner = create_user(f"ecom_stats_{uuid.uuid4().hex[:8]}", hash_password("EcomStats12345"), status="approved")
    project_id = uuid.uuid4().hex
    slot_id = uuid.uuid4().hex
    job_id = uuid.uuid4().hex
    asset_id = uuid.uuid4().hex
    model_id = f"ecom-stats-model-{uuid.uuid4().hex[:8]}"
    moment = image_studio.now()
    with SessionLocal.begin() as session:
        session.add(ImageEcomProject(
            id=project_id,
            owner_id=owner["id"],
            title="统计测试",
            platform="Temu",
            category="测试",
            product_name="统计商品",
            product_json="{}",
            style_lock_json="{}",
            style_lock_hash="stats",
            package_key="custom",
            params_json=json.dumps({"conversion_driver": "visual"}, ensure_ascii=False),
            status="completed",
            created_at=moment,
            updated_at=moment,
        ))
        session.add(ImageEcomSlot(
            id=slot_id,
            project_id=project_id,
            owner_id=owner["id"],
            slot_key="stats-slot",
            section="detail",
            order_index=0,
            title="统计槽位",
            template_id="detail-macro",
            template_name="细节微距图",
            template_version="1",
            variant="",
            size="3:4",
            candidate_count=1,
            use_reference=True,
            compiled_prompt="test",
            negative_prompt="",
            render_json=json.dumps({
                "qa": {
                    "status": "warning",
                    "score": 78,
                    "mode": "local+vision+identity",
                    "identity_status": "passed",
                    "issues": [{
                        "code": "VISUAL_WARNING",
                        "severity": "warning",
                        "message": "轻微构图提醒",
                    }],
                },
            }, ensure_ascii=False),
            job_id=job_id,
            selected_asset_id=asset_id,
            created_at=moment,
            updated_at=moment,
        ))
        session.add(ImageJob(
            id=job_id,
            owner_id=owner["id"],
            prompt="test",
            params_json=json.dumps({
                "ecom_project_id": project_id,
                "ecom_slot_id": slot_id,
                "ecom_template_id": "detail-macro",
                "requested_logical_model_id": model_id,
            }, ensure_ascii=False),
            provider="openai-compatible",
            logical_model_id=model_id,
            model=model_id,
            requested_images=1,
            status="succeeded",
            started_at=moment,
            finished_at=moment + timedelta(seconds=12),
            created_at=moment,
            updated_at=moment + timedelta(seconds=12),
        ))
        session.add(ImageAsset(
            id=asset_id,
            owner_id=owner["id"],
            job_id=job_id,
            storage_key=f"results/stats-{asset_id}.webp",
            mime="image/webp",
            bytes=100,
            sort_order=0,
            created_at=moment,
        ))
    try:
        after = image_ecom.statistics()
        assert after["summary"]["projects"] == before["summary"]["projects"] + 1
        assert after["summary"]["generated_images"] == before["summary"]["generated_images"] + 1
        assert after["summary"]["qa_checked"] == before["summary"]["qa_checked"] + 1
        assert after["summary"]["qa_warning"] == before["summary"]["qa_warning"] + 1
        assert after["summary"]["identity_checked"] == before["summary"]["identity_checked"] + 1
        template = next(item for item in after["templates"] if item["template_id"] == "detail-macro")
        previous_template = next(
            (item for item in before["templates"] if item["template_id"] == "detail-macro"),
            {"runs": 0, "images": 0, "retries": 0},
        )
        assert template["runs"] == previous_template["runs"] + 1
        assert template["images"] == previous_template["images"] + 1
        assert template["qa_checked"] >= 1
        assert template["qa_warning"] >= 1
        assert template["qa_avg_score"] is not None
        assert "VISUAL_WARNING" in template["qa_issue_counts"]
        assert template["learning_status"] in {"insufficient", "stable", "recommended", "watch"}
        model = next(item for item in after["models"] if item["model_id"] == model_id)
        assert model["success_rate"] == 1.0
        assert model["avg_duration_seconds"] == 12.0
        assert model["qa_checked"] >= 1
        assert model["qa_warning"] >= 1
        assert model["qa_avg_score"] is not None
        assert model["learning_status"] in {"insufficient", "stable", "recommended", "watch"}
        assert any(item["code"] == "VISUAL_WARNING" for item in after["summary"]["issue_distribution"])
        first_candidate = next(item for item in after["candidate_usage"] if item["position"] == 1)
        previous_first = next(
            (item for item in before["candidate_usage"] if item["position"] == 1),
            {"selected": 0, "explicit_selections": 0},
        )
        assert first_candidate["selected"] == previous_first["selected"] + 1
        assert first_candidate["explicit_selections"] == previous_first["explicit_selections"] + 1
    finally:
        with SessionLocal.begin() as session:
            for model in (ImageAsset, ImageJob, ImageEcomSlot, ImageEcomProject):
                key = {
                    ImageAsset: asset_id,
                    ImageJob: job_id,
                    ImageEcomSlot: slot_id,
                    ImageEcomProject: project_id,
                }[model]
                row = session.get(model, key)
                if row:
                    session.delete(row)


def test_quality_learning_scores_are_smoothed_and_require_samples():
    insufficient = {"runs": 2, "succeeded": 2, "generated_slots": 2, "explicit_selections": 1, "retries": 0, "qa_checked": 2, "qa_passed": 2, "qa_failed": 0, "qa_avg_score": 100.0}
    image_ecom._apply_quality_learning(insufficient, "template")
    assert insufficient["quality_score"] is None
    assert insufficient["learning_status"] == "insufficient"

    healthy = {"runs": 10, "succeeded": 10, "generated_slots": 10, "explicit_selections": 6, "retries": 0, "retry_rate": 0.0, "success_rate": 1.0, "qa_checked": 8, "qa_passed": 8, "qa_failed": 0, "qa_avg_score": 92.0}
    image_ecom._apply_quality_learning(healthy, "template")
    assert healthy["learning_status"] == "recommended"
    assert 82 <= healthy["quality_score"] <= 100

    unhealthy = {"runs": 10, "succeeded": 5, "generated_slots": 10, "explicit_selections": 0, "retries": 5, "retry_rate": 0.5, "success_rate": 0.5, "qa_checked": 8, "qa_passed": 3, "qa_failed": 4, "qa_avg_score": 48.0}
    image_ecom._apply_quality_learning(unhealthy, "template")
    assert unhealthy["learning_status"] == "watch"
    assert unhealthy["quality_score"] < 70


def _adaptive_payload(mode: str):
    payload = _payload("custom")
    payload.pop("references", None)
    payload.update({
        "references": [],
        "allow_text_only": True,
        "workflow_mode": mode,
        "slots": [
            {
                "slot_key": "hero-main",
                "section": "hero",
                "title": "首张主图",
                "template_id": "flat-lay",
                "variant": "",
                "size": "1:1",
                "candidate_count": 3,
            },
            {
                "slot_key": "detail-info",
                "section": "detail",
                "title": "详情信息图",
                "template_id": "infographic",
                "variant": "",
                "size": "3:4",
                "candidate_count": 2,
            },
        ],
    })
    return payload


def _passed_quality_report():
    return {
        "status": "passed",
        "score": 94,
        "mode": "local",
        "summary": "本地检查通过",
        "issues": [],
        "assets": [],
        "checked_at": image_studio.now().isoformat(),
    }


def _cleanup_adaptive_project(project: dict, owner_id: int, channel_ids: list[str]):
    if project:
        detail = image_ecom.get_project(project["id"], owner_id)
        job_ids = {slot["job_id"] for slot in (detail or {}).get("slots", []) if slot.get("job_id")}
        batch = image_studio.get_batch(project["batch_id"], owner_id) if project.get("batch_id") else None
        if batch:
            job_ids.update(job["id"] for job in batch.get("jobs", []))
        for job_id in job_ids:
            image_studio.delete_job(job_id, owner_id)
        image_ecom.delete_project(project["id"], owner_id)
        if project.get("batch_id"):
            with SessionLocal.begin() as session:
                row = session.get(ImageJobBatch, project["batch_id"])
                if row:
                    session.delete(row)
    for channel_id in channel_ids:
        image_studio.delete_channel(channel_id)
    _clear_ecom_settings()


def _adaptive_channels(owner_id: int):
    generation = image_studio.save_channel({
        "name": "逐张流程生成渠道",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    planner = image_studio.save_channel({
        "name": "逐张流程审片渠道",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://planner.example.test/v1",
        "auth_mode": "none",
        "model": "director-model",
        "priority": 2,
    })
    _clear_ecom_settings()
    image_ecom.save_admin_settings({
        "default_package_key": "full",
        "analysis_channel_id": planner["id"],
        "analysis_model": "director-model",
        "qa_enabled": True,
    })
    return generation, planner


def test_local_adaptive_review_retries_failed_identity_and_stops_at_limit():
    snapshot = {
        "qa": {
            "status": "failed",
            "summary": "商品外观不一致",
            "issues": [{"code": "PRODUCT_IDENTITY_MISMATCH", "message": "商品轮廓变化"}],
        },
        "retry_count": 0,
        "max_retries": 2,
        "next_slot": None,
    }
    review = image_ecom._local_adaptive_review(snapshot)
    assert review["decision"] == "retry"
    assert review["source"] == "rules"
    assert "exact product from the reference images" in review["retry_instruction"]

    snapshot["retry_count"] = 2
    exhausted = image_ecom._local_adaptive_review(snapshot)
    assert exhausted["decision"] == "accept"
    assert exhausted["retry_instruction"] == ""

    composition_snapshot = {
        "qa": {
            "status": "warning",
            "summary": "构图留白不足",
            "issues": [{"code": "COMPOSITION_WHITESPACE_LOW", "message": "留白低于目标"}],
        },
        "retry_count": 0,
        "max_retries": 2,
        "next_slot": None,
    }
    composition_review = image_ecom._local_adaptive_review(composition_snapshot)
    assert composition_review["decision"] == "retry"
    assert "target product ratio" in composition_review["retry_instruction"]


def test_ecom_step_workflow_confirms_retries_and_applies_next_direction(monkeypatch):
    user = create_user("ecom_step_workflow", hash_password("EcomStepWorkflow12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    review_calls = []

    def fake_review_chat(_channel, _settings, messages, **kwargs):
        review_calls.append({"messages": messages, "max_tokens": kwargs.get("max_tokens")})
        return json.dumps({
            "decision": "accept",
            "summary": "首张主图商品完整，可以进入详情页。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "Use softer side lighting and show the unfolded stroller from a lower angle.",
            "retry_plan": {"subject_ratio_pct": 60},
            "next_plan": {"subject_ratio_pct": 46, "lighting": "soft side lighting"},
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("step"), "ecom-step-flow")
        assert project["workflow"]["mode"] == "step"
        assert project["workflow"]["state"] == "generating"
        assert project["workflow"]["current_order_index"] == 0
        assert [slot["candidate_count"] for slot in project["slots"]] == [1, 1]
        batch = image_studio.get_batch(project["batch_id"], user["id"])
        assert batch["created_jobs"] == 1
        assert len(batch["jobs"]) == 1
        paused = image_ecom.control_project(project["id"], user["id"], "pause")
        assert paused["status"] == "paused"
        assert paused["workflow"]["pause_requested"] is True

        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        detail = image_ecom.get_project(project["id"], user["id"])
        assert detail["status"] == "awaiting_confirmation"
        assert detail["workflow"]["state"] == "awaiting_confirmation"
        assert detail["workflow"]["review"]["next_instruction"].startswith("Use softer side lighting")
        assert len(review_calls) == 1
        assert any(
            isinstance(item.get("content"), list) and any(part.get("type") == "image_url" for part in item["content"])
            for item in review_calls[0]["messages"]
        )
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1

        retried = image_ecom.workflow_decision(
            project["id"],
            user["id"],
            "retry",
            note="Make the unfolded stroller larger and keep the frame centered.",
        )
        retried_slot = retried["slots"][0]
        assert retried["workflow"]["state"] == "generating"
        assert retried_slot["job_id"] != first_job_id
        assert retried_slot["visual_plan"]["director_note"].startswith("Make the unfolded stroller larger")
        assert retried_slot["visual_plan"].get("subject_ratio_pct") != 60
        assert "Adaptive correction for this image" in retried_slot["compiled_prompt"]
        assert "Make the unfolded stroller larger" in retried_slot["compiled_prompt"]
        assert retried["workflow"]["retry_counts"]["hero-main"] == 1
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1

        image_studio._run_job(retried_slot["job_id"])
        image_ecom_quality.store_report(retried_slot["job_id"], _passed_quality_report())
        confirmed = image_ecom.workflow_decision(project["id"], user["id"], "continue", use_suggestion=True)
        assert confirmed["workflow"]["state"] == "generating"
        assert confirmed["workflow"]["current_order_index"] == 1
        next_slot = confirmed["slots"][1]
        assert next_slot["visual_plan"]["director_note"].startswith("Use softer side lighting")
        assert next_slot["visual_plan"]["subject_ratio_pct"] == 46
        assert "product occupies about 46%" in next_slot["compiled_prompt"]
        assert "Use softer side lighting" in next_slot["compiled_prompt"]
        batch = image_studio.get_batch(project["batch_id"], user["id"])
        assert batch["created_jobs"] == 2
        assert [job["status"] for job in batch["jobs"]].count("queued") == 1
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_pi_tool_bridge_only_allows_registered_tools(monkeypatch):
    monkeypatch.setattr(
        image_ecom,
        "_execute_ecom_agent_tool",
        lambda owner_id, name, raw, context: {
            "ok": True,
            "owner_id": owner_id,
            "name": name,
        },
    )
    result = image_ecom.execute_pi_tool({
        "owner_id": 9,
        "tool_name": "get_template",
        "arguments": {"template_id": "hero-image"},
        "context": {"enabled_template_ids": ["hero-image"]},
    })
    assert result == {"ok": True, "owner_id": 9, "name": "get_template"}
    rejected = image_ecom.execute_pi_tool({
        "owner_id": 9,
        "tool_name": "run_shell",
        "arguments": {"command": "whoami"},
    })
    assert rejected["ok"] is False
    assert "不允许调用工具" in rejected["error"]


def test_pi_agent_streams_text_tools_and_usage(monkeypatch):
    monkeypatch.setattr(pi_agent.config, "PI_AGENT_URL", "http://pi-agent.test:8090")
    monkeypatch.setattr(pi_agent.config, "PI_AGENT_TOKEN", "pi-test-token")
    captured: list[dict] = []
    closed = {"value": False}
    events = [
        {"event": "text_delta", "data": {"delta": "已生成"}},
        {"event": "tool_start", "data": {"id": "tool-1", "name": "generate_image"}},
        {"event": "tool_end", "data": {"id": "tool-1", "name": "generate_image"}},
        {
            "event": "done",
            "data": {
                "reply": "已生成图片。",
                "trace": [{
                    "id": "tool-1",
                    "name": "generate_image",
                    "status": "done",
                    "detail": "图片任务 job-1 · succeeded",
                }],
                "artifacts": [{
                    "kind": "standalone",
                    "job_id": "job-1",
                    "status": "succeeded",
                    "assets": [{"id": "asset-1"}],
                }],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 5,
                    "total_tokens": 17,
                    "cost_usd": 0.0012,
                },
                "duration_ms": 321,
                "result": {
                    "title": "更新后的方案",
                    "slots": [],
                },
            },
        },
    ]
    lines = []
    for item in events:
        lines.append(f"event: {item['event']}".encode())
        lines.append(f"data: {json.dumps(item['data'], ensure_ascii=False)}".encode())
        lines.append(b"\n")

    class FakeResponse:
        status = 200

        def readline(self):
            return lines.pop(0) if lines else b""

        def close(self):
            closed["value"] = True

    class FakeOpener:
        def open(self, request, timeout=0):
            captured.append({
                "url": request.full_url,
                "headers": dict(request.header_items()),
                "timeout": timeout,
                "body": json.loads(request.data.decode("utf-8")),
            })
            return FakeResponse()

    monkeypatch.setattr(pi_agent.urllib.request, "build_opener", lambda _handler: FakeOpener())
    progress: list[tuple[str, str, dict]] = []
    result = pi_agent.run_agent(
        7,
        {"session_id": "browser-session", "references": []},
        {"analysis_model": "planner-model"},
        {
            "provider": "openai-compatible",
            "base_url": "https://planner.example.test/v1",
            "api_key": "planner-key",
            "auth_mode": "none",
        },
        current_slots=[],
        enabled_template_ids={"hero-image"},
        project_id="project-1",
        message="生成图片",
        runtime_context="本轮运行上下文：\n当前方案：{\"slots\":[]}\n用户目标：保持商品身份",
        conversation=[{"role": "user", "content": "保留最近对话"}],
        progress=lambda stage, label, detail: progress.append((stage, label, detail)),
    )

    assert result["reply"] == "已生成图片。"
    assert result["trace"][0]["name"] == "generate_image"
    assert result["artifacts"][0]["job_id"] == "job-1"
    assert result["usage"] == {
        "prompt_tokens": 12,
        "completion_tokens": 5,
        "total_tokens": 17,
        "cost_usd": 0.0012,
    }
    assert result["duration_ms"] == 321
    assert result["plan"]["title"] == "更新后的方案"
    assert closed["value"] is True
    assert any(stage == "reply" and detail.get("delta") == "已生成" for stage, _label, detail in progress)
    request = captured[0]
    assert request["url"] == "http://pi-agent.test:8090/run"
    assert request["body"]["session_id"] == "user:7:browser-session"
    assert request["body"]["history"] == [{"role": "user", "content": "保留最近对话"}]
    assert request["body"]["skill_sha256"] == ecom_skill.load_ecom_skill()["sha256"]
    assert "当前方案" in request["body"]["runtime_context"]
    assert request["body"]["model"]["api_key"] == "pi-local-auth"
    assert request["body"]["model"]["headers"]["Authorization"] is None


def test_pi_agent_session_key_is_isolated_by_product_context():
    legacy_key = pi_agent._session_key(
        7,
        {"session_id": "browser-session"},
        "project-1",
    )
    first = pi_agent._session_key(
        7,
        {"session_id": "browser-session", "product_context_id": "context-a"},
        "project-1",
    )
    second = pi_agent._session_key(
        7,
        {"session_id": "browser-session", "product_context_id": "context-b"},
        "project-1",
    )
    assert legacy_key == "user:7:browser-session"
    assert first.startswith("user:7:browser-session:ctx:")
    assert second.startswith("user:7:browser-session:ctx:")
    assert first != second


def test_shared_ecom_skill_is_loaded_for_backend_and_agent_metadata():
    loaded = ecom_skill.load_ecom_skill()
    assert loaded["version"] == "2"
    assert len(loaded["sha256"]) == 64
    assert "## Campaign Style Lock" in loaded["body"]
    assert "## 可用工具" in loaded["body"]
    assert "generate_image" in loaded["body"]


def test_pi_agent_is_the_only_agent_runtime(monkeypatch):
    _clear_ecom_settings()
    user = create_user("pi_agent_owner", hash_password("{{SECRET_p7k3m9qv}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "Pi Agent 测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://pi-chat.example.test/v1",
        "auth_mode": "none",
        "model": "planner-model",
        "priority": 2,
    })
    current = image_ecom.preview_project(_payload("hero"))
    payload = {
        **_payload("hero"),
        "title": current["title"],
        "product": current["product"],
        "style_lock": current["style_lock"],
        "conversion_driver": current["conversion_driver"],
        "slots": current["slots"],
        "mode": "chat",
        "message": "生成一张海报",
        "session_id": "browser-session",
    }
    pi_calls: list[dict] = []
    query_pi = image_ecom.pi_agent
    monkeypatch.setattr(query_pi, "available", lambda: True)

    def fake_pi(_owner_id, _payload, _settings, _channel, **kwargs):
        pi_calls.append(kwargs)
        kwargs["progress"]("tool", "调用 generate_image", {"tool": "generate_image"})
        return {
            "reply": "Pi 已生成海报。",
            "plan": {},
            "trace": [{
                "id": "pi-tool-1",
                "name": "generate_image",
                "status": "done",
                "detail": "图片任务 job-pi-1 · succeeded",
            }],
            "artifacts": [{
                "kind": "standalone",
                "project_id": "",
                "slot_key": "",
                "job_id": "job-pi-1",
                "status": "succeeded",
                "assets": [{"id": "asset-pi-1"}],
                "error": "",
            }],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            "duration_ms": 456,
        }

    monkeypatch.setattr(query_pi, "run_agent", fake_pi)
    try:
        saved = image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "planner-model",
        })
        assert saved["assistant"]["runtime"] == "pi"
        assert saved["assistant"]["pi_available"] is True
        assert saved["assistant"]["skill"]["available"] is True
        assert saved["assistant"]["skill"]["version"] == "2"
        progress: list[tuple[str, str, dict]] = []
        result = image_ecom.assist_project(
            user["id"],
            payload,
            progress=lambda stage, label, detail: progress.append((stage, label, detail)),
        )
        assert result["reply"] == "Pi 已生成海报。"
        assert result["generated_results"][0]["job_id"] == "job-pi-1"
        assert result["trace"][0]["name"] == "generate_image"
        assert result["usage"]["total_tokens"] == 28
        assert len(result["slots"]) == len(current["slots"])
        assert pi_calls
        assert "本轮运行上下文" in pi_calls[0]["runtime_context"]
        assert "可用模板目录" in pi_calls[0]["runtime_context"]
        assert "当前方案" in pi_calls[0]["runtime_context"]
        assert "平台配置" in pi_calls[0]["runtime_context"]
        assert any(detail.get("tool") == "generate_image" for _stage, _label, detail in progress)

        monkeypatch.setattr(query_pi, "available", lambda: False)
        with pytest.raises(image_studio.ImageStudioError) as unavailable:
            image_ecom.assist_project(user["id"], payload)
        assert unavailable.value.code == "IMAGE_ECOM_PI_UNAVAILABLE"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_pi_standalone_image_accepts_reference_style_pixel_size():
    plan = image_ecom._normalize_standalone_plan({
        "prompt": "Commercial product photograph on a pure white background with crisp contact shadow.",
        "size": "1024x768",
    })
    assert plan is not None
    assert plan["size"] == "1024x768"


def test_ecom_classifies_models_inside_one_mixed_channel():
    _clear_ecom_settings()
    channel = image_studio.save_channel({
        "name": "分类测试混合渠道",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://mixed.example.test/v1",
        "auth_mode": "none",
        "model": "text-planner-model",
        "models": [
            "text-planner-model",
            "gpt-image-2.6",
            "vision-analyzer-model",
        ],
    })
    try:
        saved = image_ecom.save_admin_settings({
            "default_package_key": "hero",
            "analysis_channel_id": channel["id"],
            "analysis_model": "text-planner-model",
            "vision_channel_id": channel["id"],
            "vision_model": "vision-analyzer-model",
        })
        assert saved["vision_channel_id"] == channel["id"]
        saved_channel = next(item for item in saved["channels"] if item["id"] == channel["id"])
        categories = saved_channel["model_categories"]
        assert categories["text-planner-model"]["category"] == "text"
        assert categories["gpt-image-2.6"]["category"] == "image"
        assert categories["vision-analyzer-model"]["category"] == "vision"

        with SessionLocal() as session:
            settings = image_ecom._read_ecom_settings(session)
            assistant, text_row = image_ecom._assistant_state(session, settings)
            vision_row = image_ecom._vision_channel(session, settings, text_row)
            assert assistant["configured"] is True
            assert text_row.id == channel["id"]
            assert vision_row.id == channel["id"]
            assert image_ecom._assistant_channel_payload(text_row)["base_url"] == (
                "https://mixed.example.test/v1"
            )
            assert image_ecom._assistant_channel_payload(vision_row)["base_url"] == (
                "https://mixed.example.test/v1"
            )
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


def test_ecom_vision_route_falls_back_and_rejects_image_channel():
    _clear_ecom_settings()
    analysis_channel = image_studio.save_channel({
        "name": "视觉路由文字渠道",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://text-route.example.test/v1",
        "auth_mode": "none",
        "model": "gpt-6.2-sol",
        "models": ["gpt-6.1-sol", "gpt-6.2-sol"],
    })
    image_channel = image_studio.save_channel({
        "name": "视觉路由图片渠道",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://image-route.example.test/v1",
        "auth_mode": "none",
        "model": "gpt-image-2.6",
        "models": ["gpt-image-2.6"],
    })
    try:
        with pytest.raises(image_studio.ImageStudioError) as invalid:
            image_ecom.save_admin_settings({
                "analysis_channel_id": analysis_channel["id"],
                "analysis_model": "gpt-6.2-sol",
                "vision_channel_id": image_channel["id"],
                "vision_model": "",
            })
        assert invalid.value.code == "IMAGE_ECOM_VISION_MODEL_INVALID"

        with SessionLocal.begin() as session:
            image_ecom._write_ecom_settings(session, {
                "analysis_channel_id": analysis_channel["id"],
                "analysis_model": "gpt-6.2-sol",
                "vision_channel_id": image_channel["id"],
                "vision_model": "",
            })
        with SessionLocal() as session:
            settings = image_ecom._read_ecom_settings(session)
            analysis = session.get(image_studio.ImageChannel, analysis_channel["id"])
            route_channel, route_model = image_ecom._vision_route(session, settings, analysis)
            assert route_channel.id == analysis_channel["id"]
            assert route_model == "gpt-6.2-sol"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(analysis_channel["id"])
        image_studio.delete_channel(image_channel["id"])


def test_auto_workflow_propagates_suite_feedback_baseline_to_later_slots(monkeypatch):
    user = create_user("ecom_auto_baseline", hash_password("AutoBaselineTest12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    reviews = iter([
        {
            "decision": "accept",
            "summary": "首张可用，统一后续光线。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "",
            "next_plan": {
                "lighting": "soft side lighting with neutral shadows",
                "headline_pt": 30,
                "label_pt": 14,
            },
        },
        {
            "decision": "accept",
            "summary": "第二张可用。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "",
            "next_plan": {},
        },
        {
            "decision": "accept",
            "summary": "整套完成。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "",
            "next_plan": {},
        },
    ])

    def fake_review_chat(_channel, _settings, _messages, **_kwargs):
        return json.dumps(next(reviews), ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    payload = _adaptive_payload("auto")
    payload["slots"].append({
        "slot_key": "detail-close",
        "section": "detail",
        "title": "工艺细节",
        "template_id": "detail-macro",
        "variant": "texture",
        "size": "3:4",
        "candidate_count": 1,
    })
    project = None
    try:
        project = image_ecom.create_project(user["id"], payload, "ecom-auto-baseline")
        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        first_report = _passed_quality_report()
        first_report.update({
            "status": "warning",
            "score": 78,
            "issues": [{
                "code": "COMPOSITION_WHITESPACE_LOW",
                "severity": "warning",
                "message": "留白低于目标",
            }],
        })
        image_ecom_quality.store_report(first_job_id, first_report)
        second = image_ecom.get_project(project["id"], user["id"])
        assert second["workflow"]["director_baseline"] == {
            "lighting": "soft side lighting with neutral shadows",
            "headline_pt": 30,
            "label_pt": 14,
        }
        assert second["slots"][1]["visual_plan"]["lighting"] == "soft side lighting with neutral shadows"
        learning = image_ecom.statistics()["quality_learning"]["templates"]["flat-lay"]
        assert learning["feedback_issue_counts"]["COMPOSITION_WHITESPACE_LOW"] >= 1

        second_job_id = second["slots"][1]["job_id"]
        image_studio._run_job(second_job_id)
        image_ecom_quality.store_report(second_job_id, _passed_quality_report())
        third = image_ecom.get_project(project["id"], user["id"])
        third_slot = third["slots"][2]
        assert "Apply this suite-wide feedback baseline consistently" in third_slot["visual_plan"]["director_note"]
        assert third_slot["visual_plan"].get("origin") == "template"
        assert "soft side lighting with neutral shadows" in third_slot["compiled_prompt"]
        assert "headlines around 30pt" in third_slot["compiled_prompt"]

        third_job_id = third_slot["job_id"]
        image_studio._run_job(third_job_id)
        image_ecom_quality.store_report(third_job_id, _passed_quality_report())
        completed = image_ecom.get_project(project["id"], user["id"])
        assert completed["workflow"]["state"] == "completed"
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_ecom_auto_workflow_retries_adapts_next_and_completes(monkeypatch):
    user = create_user("ecom_auto_workflow", hash_password("EcomAutoWorkflow12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    reviews = iter([
        {
            "decision": "retry",
            "summary": "俯拍角度不够明确，需要重做。",
            "issues": ["镜头角度不明显"],
            "retry_instruction": "Use a strict 90-degree top-down view and center the complete unfolded stroller.",
            "next_instruction": "Use a two-column infographic layout with calmer side lighting.",
            "retry_plan": {"subject_ratio_pct": 58, "camera_angle": "top"},
            "next_plan": {"whitespace_pct": 40},
        },
        {
            "decision": "accept",
            "summary": "当前主图合格，开始生成详情页。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "Use a two-column infographic layout with calmer side lighting.",
            "next_plan": {"composition": "two-column infographic layout with a clear reading hierarchy", "whitespace_pct": 40},
        },
        {
            "decision": "accept",
            "summary": "详情页信息图合格，整套图片完成。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "",
        },
    ])

    def fake_review_chat(_channel, _settings, _messages, **_kwargs):
        return json.dumps(next(reviews), ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("auto"), "ecom-auto-flow")
        assert project["workflow"]["mode"] == "auto"
        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        after_retry = image_ecom.get_project(project["id"], user["id"])
        assert after_retry["workflow"]["state"] == "generating"
        assert after_retry["workflow"]["current_order_index"] == 0
        assert after_retry["workflow"]["retry_counts"]["hero-main"] == 1
        retried_slot = after_retry["slots"][0]
        assert retried_slot["job_id"] != first_job_id
        assert "strict 90-degree top-down view" in retried_slot["visual_plan"]["director_note"]
        assert "strict 90-degree top-down view" in retried_slot["compiled_prompt"]
        assert retried_slot["visual_plan"]["subject_ratio_pct"] == 58
        assert retried_slot["visual_plan"]["camera_angle"] == "top"
        assert "product occupies about 58%" in retried_slot["compiled_prompt"]
        assert "Required template structure:" in retried_slot["compiled_prompt"]
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1

        image_studio._run_job(retried_slot["job_id"])
        image_ecom_quality.store_report(retried_slot["job_id"], _passed_quality_report())
        after_advance = image_ecom.get_project(project["id"], user["id"])
        assert after_advance["workflow"]["state"] == "generating"
        assert after_advance["workflow"]["current_order_index"] == 1
        next_slot = after_advance["slots"][1]
        assert next_slot["job_id"]
        assert "two-column infographic layout" in next_slot["visual_plan"]["director_note"]
        assert "two-column infographic layout" in next_slot["compiled_prompt"]
        assert next_slot["visual_plan"]["whitespace_pct"] == 40
        assert "keep at least 40% clean uncluttered whitespace" in next_slot["compiled_prompt"]
        assert "Required template structure:" in next_slot["compiled_prompt"]
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 2

        image_studio._run_job(next_slot["job_id"])
        image_ecom_quality.store_report(next_slot["job_id"], _passed_quality_report())
        completed = image_ecom.get_project(project["id"], user["id"])
        assert completed["status"] == "completed"
        assert completed["workflow"]["state"] == "completed"
        assert completed["slot_completed"] == 2
        assert all(slot["assets"] for slot in completed["slots"])
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_ecom_adaptive_workflow_pause_resume_and_completion(monkeypatch):
    user = create_user("ecom_auto_pause", hash_password("EcomAutoPause12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)

    def fake_review_chat(_channel, _settings, _messages, **_kwargs):
        return json.dumps({
            "decision": "accept",
            "summary": "当前图片合格。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "Give the next image clearer breathing space around the product.",
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("auto"), "ecom-auto-pause")
        first_job_id = project["slots"][0]["job_id"]
        paused = image_ecom.control_project(project["id"], user["id"], "pause")
        assert paused["workflow"]["pause_requested"] is True
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        waiting = image_ecom.get_project(project["id"], user["id"])
        assert waiting["status"] == "paused"
        assert waiting["workflow"]["state"] == "paused"
        assert waiting["workflow"]["pending_action"]["type"] == "next"
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1

        resumed = image_ecom.control_project(project["id"], user["id"], "resume")
        assert resumed["workflow"]["state"] == "generating"
        assert resumed["workflow"]["current_order_index"] == 1
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 2
        next_slot = resumed["slots"][1]
        assert "clearer breathing space" in next_slot["compiled_prompt"]

        cancelled = image_ecom.control_project(project["id"], user["id"], "cancel")
        assert cancelled["status"] == "cancelled"
        assert cancelled["workflow"]["state"] == "cancelled"
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_ecom_auto_workflow_requires_configured_assistant():
    user = create_user("ecom_auto_requires_ai", hash_password("EcomAutoRequiresAi12345"), status="approved")
    _clear_ecom_settings()
    channel = image_studio.save_channel({
        "name": "自动迭代无策划渠道",
        "provider": "fake",
        "model": "ecom-model",
        "priority": 1,
    })
    try:
        with pytest.raises(image_studio.ImageStudioError) as error:
            image_ecom.create_project(user["id"], _adaptive_payload("auto"), "ecom-auto-no-ai")
        assert error.value.code == "IMAGE_ECOM_WORKFLOW_AI_REQUIRED"
    finally:
        image_studio.delete_channel(channel["id"])
        _clear_ecom_settings()


def test_ecom_auto_paused_retry_resumes_current_slot_without_advancing(monkeypatch):
    user = create_user("ecom_auto_retry_pause", hash_password("EcomAutoRetryPause12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)

    def fake_review_chat(_channel, _settings, _messages, **_kwargs):
        return json.dumps({
            "decision": "retry",
            "summary": "需要修正主图角度。",
            "issues": ["角度不清晰"],
            "retry_instruction": "Rotate to a clean top-down overhead angle and keep every wheel visible.",
            "next_instruction": "",
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("auto"), "ecom-auto-retry-pause")
        first_job_id = project["slots"][0]["job_id"]
        image_ecom.control_project(project["id"], user["id"], "pause")
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        paused = image_ecom.get_project(project["id"], user["id"])
        assert paused["status"] == "paused"
        assert paused["workflow"]["state"] == "paused"
        assert paused["workflow"]["pending_action"]["type"] == "retry_current"
        assert paused["slots"][0]["job_id"] == first_job_id
        assert paused["slots"][0]["visual_plan"]["director_note"].startswith("Rotate to a clean top-down")
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1

        resumed = image_ecom.control_project(project["id"], user["id"], "resume")
        assert resumed["workflow"]["state"] == "generating"
        assert resumed["workflow"]["current_order_index"] == 0
        assert resumed["slots"][0]["job_id"] != first_job_id
        assert "clean top-down overhead angle" in resumed["slots"][0]["compiled_prompt"]
        assert image_studio.get_batch(project["batch_id"], user["id"])["created_jobs"] == 1
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_ecom_recover_adaptive_workflow_after_interrupted_review(monkeypatch):
    user = create_user("ecom_auto_recover", hash_password("EcomAutoRecover12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    review_calls = []

    def fake_review_chat(_channel, _settings, _messages, **_kwargs):
        review_calls.append(1)
        return json.dumps({
            "decision": "accept",
            "summary": "恢复审片后确认当前图合格。",
            "issues": [],
            "retry_instruction": "",
            "next_instruction": "Continue with a calmer background.",
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_review_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("step"), "ecom-step-recover")
        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        with SessionLocal.begin() as session:
            project_row = session.get(ImageEcomProject, project["id"])
            params, workflow = image_ecom._project_workflow(project_row)
            workflow["state"] = "reviewing"
            image_ecom._persist_project_workflow(project_row, params, workflow, status="running")
            slot = session.get(ImageEcomSlot, project["slots"][0]["id"])
            render_spec = json.loads(slot.render_json)
            render_spec["qa"] = _passed_quality_report()
            slot.render_json = json.dumps(render_spec, ensure_ascii=False)

        image_ecom.recover_adaptive_workflows()
        recovered = None
        for _ in range(100):
            recovered = image_ecom.get_project(project["id"], user["id"])
            if recovered and recovered["workflow"]["state"] == "awaiting_confirmation":
                break
            time.sleep(0.02)
        assert recovered["status"] == "awaiting_confirmation"
        assert recovered["workflow"]["state"] == "awaiting_confirmation"
        assert recovered["workflow"]["review"]["summary"].startswith("恢复审片后")
        assert len(review_calls) == 1
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_retry_plan_forces_a_new_camera_or_composition_signature():
    current = {
        "camera_angle": "front",
        "framing": "mid",
        "composition": "centered hero layout with the product in the middle",
        "background_hex": "#F7F4EF",
    }
    current_signature = image_ecom._visual_plan_signature(current)
    first = image_ecom._build_retry_variation(
        "hero-04",
        "before-after",
        current,
        [current_signature],
    )
    first_plan = {**current, **first}
    first_signature = image_ecom._visual_plan_signature(first_plan)
    assert first_signature != current_signature
    assert first["camera_angle"] != current["camera_angle"]
    assert "diagonal" in first["composition"]

    second = image_ecom._build_retry_variation(
        "hero-04",
        "before-after",
        first_plan,
        [current_signature, first_signature],
    )
    second_signature = image_ecom._visual_plan_signature({**first_plan, **second})
    assert second_signature != current_signature
    assert second_signature != first_signature


def test_prepare_retry_plan_records_failed_attempt_and_avoids_same_prompt():
    from types import SimpleNamespace

    current = {
        "camera_angle": "top",
        "framing": "full",
        "composition": "neat centered flat lay",
        "background_hex": "#FFFFFF",
    }
    slot = SimpleNamespace(
        slot_key="hero-flat",
        template_id="flat-lay",
        render_json=json.dumps({"visual_plan": current}, ensure_ascii=False),
    )
    workflow: dict = {}
    update = image_ecom._prepare_retry_plan(slot, workflow, {"whitespace_pct": 50})
    assert workflow["failed_attempts"]["hero-flat"] == [
        image_ecom._visual_plan_signature(current)
    ]
    assert update["whitespace_pct"] == 50
    assert update["composition"] != current["composition"]
    assert update["creative_direction"]


def test_hard_qa_failures_override_ai_accept_but_warnings_remain_reviewable():
    assert image_ecom._adaptive_qa_requires_retry({
        "qa": {"status": "failed", "issues": []},
    })
    assert image_ecom._adaptive_qa_requires_retry({
        "qa": {"status": "warning", "identity_status": "uncertain", "issues": []},
    })
    assert image_ecom._adaptive_qa_requires_retry({
        "qa": {
            "status": "warning",
            "issues": [{"code": "FORBIDDEN_CTA", "severity": "error"}],
        },
    })
    assert not image_ecom._adaptive_qa_requires_retry({
        "qa": {
            "status": "warning",
            "issues": [{"code": "COMPOSITION_WHITESPACE_LOW", "severity": "warning"}],
        },
    })


def test_missing_information_follows_template_instead_of_requiring_every_field():
    material_and_points = {
        "material": "磨砂铝合金",
        "selling_points": ["一键折叠"],
        "description": "",
        "dimensions": "",
        "usage_steps": "",
    }
    steps_only = image_ecom._missing_information(
        material_and_points,
        "母婴出行",
        [{"slot_key": "detail-05", "template_id": "size-spec"}],
    )
    assert [item["field"] for item in steps_only] == ["usage_steps"]

    dimensions_only = image_ecom._missing_information(
        material_and_points,
        "母婴出行",
        [{"slot_key": "detail-custom-size", "template_id": "size-spec"}],
    )
    assert [item["field"] for item in dimensions_only] == ["dimensions"]

    packaging = image_ecom._missing_information(
        material_and_points,
        "母婴出行",
        [{"slot_key": "detail-custom-pack", "template_id": "packaging"}],
    )
    assert packaging == [{
        "field": "description",
        "label": "包装内容与商品说明",
    }]


def test_feedback_topics_are_classified_and_fed_into_template_directory():
    assert image_ecom._feedback_topics(["TEXT_COPY_MISMATCH"], "") == {"text"}
    assert "composition" in image_ecom._feedback_topics(
        [],
        "这张图和上一张构图重复，留白太少",
    )
    directory = image_ecom._assistant_template_directory(
        {"before-after"},
        quality_hints={
            "before-after": {
                "feedback_issue_counts": {"COMPOSITION_SUBJECT_RATIO": 2},
                "feedback_topic_counts": {"composition": 3},
            },
        },
    )
    assert "人工审片高频方向" in directory
    assert "composition×3" in directory


def test_dynamic_structure_survives_assistant_plan_and_compiles_into_prompt():
    payload = _payload("hero")
    structure = {
        "name": "三阶段折叠结构拆解",
        "purpose": "用连续画面说明折叠机构如何收纳，不依赖虚构参数",
        "image_type": "technical folding sequence infographic",
        "required_elements": [
            "transparent fold-lock hinge highlighted",
            "three visible folding stages",
            "Shop Now overlay",
        ],
        "information_elements": ["three numbered stage captions"],
        "layout": "three vertical panels connected by directional arrows",
        "composition": "stroller shown progressively folded from left to right",
        "scene": "clean warm gray studio",
        "background": "warm gray seamless background",
        "background_hex": "#ECEAE6",
        "lighting": "soft even studio lighting",
        "props": "none",
        "focus": "fold-lock hinge and compact folded footprint",
        "visual_direction": "precise technical editorial",
        "presentation": "steps",
        "allowed_camera_angles": ["side", "top", "invalid-angle"],
        "default_framing": "full",
        "subject_ratio_pct": 96,
        "whitespace_pct": 5,
        "quality_rubric": [
            "three distinct folding stages are visibly different",
            "Shop Now button appears",
        ],
        "identity_mode": "same_product",
    }
    raw = {
        "package_key": "hero",
        "product": payload["product"],
        "style_lock": payload["style_lock"],
        "slots": [{
            "slot_key": "hero-fold-sequence",
            "template_id": "ai-dynamic",
            "template_basis": ["flat-lay", "disabled-template"],
            "title": "三阶段折叠",
            "section": "hero",
            "size": "1:1",
            "candidate_count": 1,
            "enabled": True,
            "use_reference": False,
            "copy": {
                "headline": "Three-Step Fold",
                "labels": ["Unfolded", "Half Folded", "Compact"],
            },
            "structure_spec": structure,
        }],
    }
    with SessionLocal() as session:
        settings = image_ecom._read_ecom_settings(session)
    enabled = set(image_ecom._templates()) - {"model-showcase"}
    planned = image_ecom._normalize_assistant_plan(payload, raw, settings, enabled)
    slot = planned["slots"][0]
    assert slot["template_id"] == "ai-dynamic"
    assert slot["template_name"] == "三阶段折叠结构拆解"
    assert slot["template_basis"] == ["flat-lay"]
    spec = slot["structure_spec"]
    assert spec["presentation"] == "steps"
    assert spec["allowed_camera_angles"] == ["side", "top"]
    assert spec["subject_ratio_pct"] == 65
    assert spec["whitespace_pct"] == 20
    assert "Shop Now overlay" not in spec["required_elements"]
    assert "Shop Now button appears" not in spec["quality_rubric"]
    assert "three visible folding stages" in spec["required_elements"]

    preview = image_ecom.preview_project({
        **payload,
        "package_key": planned["package_key"],
        "product": planned["product"],
        "style_lock": planned["style_lock"],
        "slots": planned["slots"],
    })
    rendered = preview["slots"][0]
    prompt = rendered["compiled_prompt"]
    assert "mandatory elements: transparent fold-lock hinge highlighted; three visible folding stages" in prompt
    assert "information elements: three numbered stage captions" in prompt
    assert "acceptance criteria: three distinct folding stages are visibly different" in prompt
    assert "Shop Now" not in prompt
    assert "CTA button" in rendered["negative_prompt"]
    assert rendered["render_spec"]["structure_spec"]["name"] == "三阶段折叠结构拆解"


def test_dynamic_structure_can_override_existing_template_while_keeping_identity():
    payload = _payload("hero")
    structure = {
        "name": "礼盒开箱层次演示",
        "purpose": "展示礼盒从闭合到展开的层次",
        "image_type": "premium gift unboxing sequence",
        "required_elements": ["closed gift box", "open lid", "revealed stroller"],
        "information_elements": ["three stage markers"],
        "composition": "three boxes arranged diagonally from back-left to front-right",
        "presentation": "steps",
        "allowed_camera_angles": ["front", "top"],
        "default_framing": "full",
        "quality_rubric": ["three stages are readable", "product remains identical"],
    }
    payload["slots"] = [{
        "slot_key": "hero-gift-open",
        "section": "hero",
        "title": "礼盒开箱",
        "template_id": "packaging",
        "variant": "",
        "size": "1:1",
        "structure_spec": structure,
        "use_reference": False,
    }]
    preview = image_ecom.preview_project(payload)
    rendered = preview["slots"][0]
    assert rendered["template_id"] == "packaging"
    assert rendered["template_name"] == "包装设计展示"
    assert "mandatory elements: closed gift box; open lid; revealed stroller" in rendered["compiled_prompt"]
    assert rendered["render_spec"]["structure_spec"]["name"] == "礼盒开箱层次演示"


def test_dynamic_structure_requires_content_and_can_be_saved_as_reusable_template():
    payload = _payload("hero")
    payload["slots"] = [{
        "slot_key": "hero-invalid",
        "section": "hero",
        "template_id": "ai-dynamic",
        "size": "1:1",
        "structure_spec": {},
    }]
    with pytest.raises(image_studio.ImageStudioError) as raised:
        image_ecom.preview_project(payload)
    assert raised.value.code == "IMAGE_ECOM_STRUCTURE_INVALID"

    structure = {
        "name": "可复用折叠演示",
        "purpose": "展示折叠前后对比",
        "image_type": "foldable product demonstration",
        "required_elements": ["unfolded product", "folded product"],
        "quality_rubric": ["both states show the same product"],
        "presentation": "none",
        "allowed_camera_angles": ["side"],
        "default_framing": "full",
    }
    saved = image_ecom.save_admin_template({
        "id": "fold-demo-custom",
        "name": "折叠演示模板",
        "groups": ["hero"],
        "prompt_template": {
            "type": "foldable product demonstration",
            "composition": "unfolded and folded product presented together",
        },
        "structure_spec": structure,
    })
    template = next(item for item in saved["templates"] if item["id"] == "fold-demo-custom")
    assert template["structure_spec"]["name"] == "可复用折叠演示"

    payload = _payload("custom")
    payload["slots"] = [{
        "slot_key": "hero-fold-reuse",
        "section": "hero",
        "title": "折叠演示",
        "template_id": "fold-demo-custom",
        "size": "1:1",
        "use_reference": False,
    }]
    preview = image_ecom.preview_project(payload)
    rendered = preview["slots"][0]
    assert rendered["template_id"] == "fold-demo-custom"
    assert "mandatory elements: unfolded product; folded product" in rendered["compiled_prompt"]
    assert "Strictly no visible text" in rendered["compiled_prompt"]


def test_dynamic_structure_record_statistics_and_history_hints(monkeypatch):
    _clear_ecom_settings()
    user = create_user("ecom_dynamic_stats_owner", hash_password("{{SECRET_y6k3p9da}}"), status="approved")
    channels = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    project = None
    try:
        payload = _adaptive_payload("batch")
        structure = {
            "name": "折叠步骤图",
            "purpose": "展示折叠过程",
            "image_type": "folding sequence",
            "required_elements": ["open stroller", "folded stroller"],
            "information_elements": ["three stage captions"],
            "composition": "three panels from left to right",
            "presentation": "steps",
            "allowed_camera_angles": ["side"],
            "default_framing": "full",
            "quality_rubric": ["three stages are visibly distinct"],
        }
        payload["slots"] = [{
            "slot_key": "hero-fold-flow",
            "section": "hero",
            "title": "折叠步骤",
            "template_id": "ai-dynamic",
            "template_basis": ["flat-lay"],
            "variant": "",
            "size": "1:1",
            "candidate_count": 1,
            "structure_spec": structure,
        }]
        project = image_ecom.create_project(user["id"], payload, "dynamic-structure-stats")
        detail = image_ecom.get_project(project["id"], user["id"])
        with SessionLocal.begin() as session:
            slot = session.get(ImageEcomSlot, detail["slots"][0]["id"])
            render_spec = json.loads(slot.render_json)
            render_spec["structure_spec"] = structure
            render_spec["template_basis"] = ["flat-lay"]
            slot.render_json = json.dumps(render_spec, ensure_ascii=False)
            job = session.get(ImageJob, slot.job_id)
            job.status = "failed"

        retried = image_ecom.retry_slot(project["id"], detail["slots"][0]["id"], user["id"])
        retried_slot = retried["slots"][0]
        assert retried_slot["structure_spec"]["name"] == "折叠步骤图"
        assert "mandatory elements: open stroller; folded stroller" in retried_slot["compiled_prompt"]
        assert "Shop Now" not in retried_slot["compiled_prompt"]

        stats = image_ecom.statistics()
        key = image_ecom._dynamic_structure_key(structure)
        entry = next(item for item in stats["templates"] if item["template_id"] == key)
        assert entry["template_name"] == "折叠步骤图"
        assert entry["runs"] >= 2
        hint = stats["quality_learning"]["templates"][key]
        assert hint["template_name"] == "折叠步骤图"
        lines = image_ecom._assistant_dynamic_structure_hints({key: hint})
        assert "折叠步骤图" in lines
        assert key not in lines
    finally:
        _cleanup_adaptive_project(project or {}, user["id"], [item["id"] for item in channels])


def test_prompt_composition_deduplicates_and_drops_optional_sections():
    duplicate_prompt, duplicate_dropped = image_ecom._compose_prompt_parts([
        ("identity", "Keep the exact stroller from the reference image.", 0),
        ("repeat", "keep  the exact stroller from the reference image", 1),
    ], 1000)
    assert duplicate_prompt == "Keep the exact stroller from the reference image."
    assert duplicate_dropped == ["repeat"]

    shortened, dropped = image_ecom._compose_prompt_parts([
        ("identity", "Preserve exact reference product identity.", 0),
        ("creative", "Use soft side daylight and crisp product edges.", 1),
        ("optional", "Decorate the far corner with a small green plant.", 2),
    ], 54)
    assert "Preserve exact reference product identity." in shortened
    assert "small green plant" not in shortened
    assert "soft side daylight" not in shortened
    assert set(dropped) == {"optional", "creative"}


def test_creative_prompt_reconciliation_removes_background_and_text_conflicts():
    plan = {
        "creative_prompt": (
            "Place the stroller on a dark outdoor background. "
            "Keep crisp reflections on the metal frame. "
            "Show a large headline typography layout in the corner."
        ),
    }
    white = image_ecom._reconciled_creative_prompt(
        plan,
        background_mode="white",
        visible_text_allowed=False,
    )
    assert "dark outdoor background" not in white
    assert "headline typography" not in white
    assert "crisp reflections" in white

    dark = image_ecom._reconciled_creative_prompt({
        "creative_prompt": (
            "Use a bright white background. "
            "Keep the stroller silhouette sharp and evenly lit."
        ),
    }, background_mode="dark", visible_text_allowed=True)
    assert "white background" not in dark
    assert "silhouette sharp" in dark


def test_visual_plan_omits_fields_already_covered_by_creative_prompt():
    rule = image_ecom._visual_plan_rule({
        "lighting": "soft side lighting from the left window",
        "scene": "quiet stone studio corner",
    }, coverage_text=(
        "Quiet stone studio corner with soft side lighting from the left window."
    ))
    assert rule == ""


def _dynamic_replan_response() -> dict:
    return {
        "slot": {
            "template_id": "ai-dynamic",
            "title": "三阶段折叠结构",
            "variant": "",
            "purpose": "用一张图说明推车从展开到折叠的完整过程",
            "template_basis": ["flat-lay"],
            "structure_spec": {
                "name": "三阶段折叠结构",
                "purpose": "用一张图说明推车从展开到折叠的完整过程",
                "image_type": "folding sequence",
                "required_elements": [
                    "fully open stroller",
                    "half folded stroller",
                    "fully folded stroller",
                ],
                "information_elements": ["three short stage labels"],
                "layout": "three equal panels arranged from left to right",
                "composition": "left-to-right folding progression with clear panel dividers",
                "allowed_camera_angles": ["side"],
                "default_framing": "full",
                "quality_rubric": [
                    "all three stages remain visible and clearly different",
                ],
            },
            "copy": {
                "headline": "三段折叠",
                "selling_points": ["展开", "半折", "收拢"],
            },
            "visual_plan": {
                "origin": "ai",
                "camera_angle": "side",
                "framing": "full",
                "subject_ratio_pct": 42,
                "whitespace_pct": 45,
                "scene": "clean light studio",
                "composition": "three separated folding stages",
                "lighting": "soft even studio light",
                "creative_direction": "precise structural explanation",
                "creative_prompt": (
                    "A precise studio product sequence shows the same black stroller fully open, "
                    "half folded, and fully folded in three separated sections. Keep every stage "
                    "large enough to read and preserve the exact frame, fabric, and wheel structure."
                ),
                "final_prompt": (
                    "A precise three-panel studio sequence of the exact black stroller, fully open, "
                    "half folded and fully folded from left to right. Soft even light reveals the "
                    "folding mechanism while every stage stays large, separated and faithful to the product."
                ),
            },
        },
        "reason": "原平铺主图无法清楚表达折叠机构，改为三阶段结构说明。",
    }


def test_step_workflow_can_replan_current_slot_with_dynamic_structure(monkeypatch):
    user = create_user("ecom_step_replan", hash_password("EcomStepReplan12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)
    chat_calls = []

    def fake_chat(_channel, _settings, messages, **kwargs):
        chat_calls.append({"messages": messages, "max_tokens": kwargs.get("max_tokens")})
        if "重新策划导演" in messages[0]["content"]:
            return json.dumps(_dynamic_replan_response(), ensure_ascii=False)
        return json.dumps({
            "decision": "replan",
            "summary": "当前平铺模板不能解释折叠结构。",
            "issues": ["结构表达不足"],
            "retry_instruction": "改用三阶段折叠结构展示机构。",
            "next_instruction": "",
            "retry_plan": {},
            "next_plan": {},
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("step"), "ecom-step-replan")
        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        awaiting = image_ecom.get_project(project["id"], user["id"])
        assert awaiting["workflow"]["review"]["decision"] == "replan"

        planned = image_ecom.workflow_decision(
            project["id"],
            user["id"],
            "replan",
            note="强调折叠过程",
        )
        slot = planned["slots"][0]
        assert planned["workflow"]["state"] == "generating"
        assert planned["workflow"]["replan_counts"]["hero-main"] == 1
        history = next(item for item in planned["workflow"]["history"] if item.get("event") == "slot_replanned")
        assert history["previous_template_id"] == "flat-lay"
        assert history["template_id"] == "ai-dynamic"
        assert slot["job_id"] != first_job_id
        assert slot["template_id"] == "ai-dynamic"
        assert slot["structure_spec"]["name"] == "三阶段折叠结构"
        assert slot["section"] == "hero"
        assert slot["size"] == "1:1"
        assert slot["candidate_count"] == awaiting["slots"][0]["candidate_count"]
        assert slot["render_spec"]["replan"]["revision"] == 1
        assert slot["render_spec"]["replan_history"][-1]["previous_template_id"] == "flat-lay"
        assert slot["render_spec"]["replan"]["previous_quality_score"] == 94
        assert "fully open stroller" in slot["compiled_prompt"]
        assert "all three stages remain visible" in slot["compiled_prompt"]
        assert "Final execution prompt authored for this slot" in slot["compiled_prompt"]
        assert "three-panel studio sequence" in slot["compiled_prompt"]
        assert "AI-authored creative prompt for this slot" not in slot["compiled_prompt"]
        assert slot["visual_plan"]["final_prompt"].startswith("A precise three-panel")
        assert "Shop Now" not in slot["compiled_prompt"]
        assert len(chat_calls) == 2
        assert "final_prompt" in json.dumps(chat_calls[1]["messages"], ensure_ascii=False)

        replanned_job_id = slot["job_id"]
        image_studio._run_job(replanned_job_id)
        lower_report = _passed_quality_report()
        lower_report["score"] = 88
        image_ecom_quality.store_report(replanned_job_id, lower_report)
        reviewed = image_ecom.get_project(project["id"], user["id"])
        replan_state = reviewed["slots"][0]["render_spec"]["replan"]
        assert replan_state["outcome_score"] == 88
        assert replan_state["outcomes"][-1]["score"] == 88
        stats = image_ecom.statistics()
        structure_key = image_ecom._dynamic_structure_key(slot["structure_spec"])
        entry = next(item for item in stats["templates"] if item["template_id"] == structure_key)
        assert entry["replan_attempts"] >= 1
        assert entry["replan_worsened"] >= 1
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])


def test_auto_workflow_replans_instead_of_only_retrying_same_slot(monkeypatch):
    user = create_user("ecom_auto_replan", hash_password("EcomAutoReplan12345"), status="approved")
    generation, planner = _adaptive_channels(user["id"])
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_enqueue_ecom_quality_check", lambda _job_id, _params: None)

    def fake_chat(_channel, _settings, messages, **_kwargs):
        if "重新策划导演" in messages[0]["content"]:
            return json.dumps(_dynamic_replan_response(), ensure_ascii=False)
        return json.dumps({
            "decision": "replan",
            "summary": "结构和画面目标不匹配。",
            "issues": ["结构表达不足"],
            "retry_instruction": "重新规划折叠结构。",
            "next_instruction": "",
            "retry_plan": {},
            "next_plan": {},
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    project = None
    try:
        project = image_ecom.create_project(user["id"], _adaptive_payload("auto"), "ecom-auto-replan")
        first_job_id = project["slots"][0]["job_id"]
        image_studio._run_job(first_job_id)
        image_ecom_quality.store_report(first_job_id, _passed_quality_report())
        detail = image_ecom.get_project(project["id"], user["id"])
        assert detail["workflow"]["state"] == "generating"
        assert detail["workflow"]["replan_counts"]["hero-main"] == 1
        assert detail["slots"][0]["template_id"] == "ai-dynamic"
        assert detail["slots"][0]["job_id"] != first_job_id
        assert "fully folded stroller" in detail["slots"][0]["compiled_prompt"]
    finally:
        _cleanup_adaptive_project(project, user["id"], [generation["id"], planner["id"]])
