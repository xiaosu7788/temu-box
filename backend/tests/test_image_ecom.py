import io
import json
import socket
import time
import uuid
from datetime import timedelta

import pytest
from PIL import Image, ImageDraw

from app.database import AppSetting, ImageAsset, ImageEcomAssistTask, ImageEcomProject, ImageEcomSlot, ImageJob, ImageJobBatch, SessionLocal, SYSTEM_COMPANY_ID, create_user
from app.services import image_ecom, image_ecom_overlay, image_ecom_quality, image_studio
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
    assert {"layout", "before_state", "after_state", "divider", "metrics"} <= set(
        templates["before-after"]["prompt_template"]
    )
    assert "transformation" in templates["before-after"]["variants"]

    payload = _payload("custom")
    payload["slots"] = [{
        "slot_key": "before-after-transformation",
        "section": "detail",
        "title": "使用前后对比",
        "template_id": "before-after",
        "variant": "transformation",
        "size": "3:4",
        "candidate_count": 1,
    }]
    slot = image_ecom.preview_project(payload)["slots"][0]
    assert "before/after usage transformation visualization" in slot["compiled_prompt"]
    assert "exact same product identity" in slot["compiled_prompt"]
    assert "same product or subject in its before-use state" in slot["compiled_prompt"]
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
    assert "Template structure guardrails" in ai_slot["compiled_prompt"]
    assert "both panels aligned side-by-side" in ai_slot["compiled_prompt"]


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
        assert suggestion["slots"][1]["copy"]["headline"] == "折叠后更省空间"
        assert suggestion["slots"][0]["purpose"] == "俯拍展示整套出行装备"
    finally:
        _clear_ecom_settings()
        image_studio.delete_channel(channel["id"])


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
    assert "one ordinary competing model of the exact same product type" in hero_comparison["compiled_prompt"]
    assert "never become an unrelated object" in hero_comparison["compiled_prompt"]
    assert "never make a recolored copy" in hero_comparison["compiled_prompt"]
    assert "bottle" not in hero_comparison["compiled_prompt"].lower()
    assert "screw cap" not in hero_comparison["compiled_prompt"].lower()
    assert slots["hero-04"]["render_spec"]["labels"] == ["Ordinary Option", "Our Product"]
    assert "duplicate product" not in slots["hero-04"]["negative_prompt"].lower()
    assert "recolored reference product" in slots["hero-04"]["negative_prompt"]
    assert "different product type on left" in slots["hero-04"]["negative_prompt"]

    assert "pain-point comparison" in slots["detail-02"]["compiled_prompt"]
    assert slots["detail-02"]["render_spec"]["labels"] == ["Pain Points", "Our Product"]
    assert "ordinary competing model" not in slots["detail-02"]["compiled_prompt"]
    assert "do not draw a bottom benefit strip" in slots["detail-02"]["compiled_prompt"]
    assert "Reserve the top 16% and bottom 18%" not in slots["detail-02"]["compiled_prompt"]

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
    assert slots["detail-02"]["render_spec"]["headline"] == "Everyday Problems"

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
    assert len(set(shot_lines)) == 13
    assert len(set(slot["compiled_prompt"] for slot in plan["slots"])) == 13
    assert {image_ecom.SLOT_PROFILES[key]["background_mode"] for key in slots} == {
        "white", "light", "dark", "scene",
    }

    ai_payload = _minimal_full_payload()
    ai_payload["text_render_mode"] = "ai"
    ai_slots = {slot["slot_key"]: slot for slot in image_ecom.preview_project(ai_payload)["slots"]}
    assert "do not draw a bottom benefit strip" in ai_slots["detail-02"]["compiled_prompt"]
    assert "「Pain Points」 / 「Our Product」" in ai_slots["detail-02"]["compiled_prompt"]
    assert "E-commerce scene-coverage infographic" in ai_slots["detail-06"]["compiled_prompt"]


def test_comparison_alternative_stays_in_the_same_product_category():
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
        assert "same product category and intended use" in hero_prompt
        assert "compact folding stroller" in hero_prompt
        assert "bottle" not in hero_prompt
        assert "lid" not in hero_prompt
        assert "different product type on left" in hero_slot["negative_prompt"].lower()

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
        assert "same product category and intended use" in prompt
        assert "compact folding stroller" in prompt
        assert "never become an unrelated object" in prompt
        assert "never an unrelated object" in prompt
        assert "bottle" not in prompt
        assert "screw cap" not in prompt
        assert "different product type on left" in negative
        assert "unrelated object on left" in negative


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
    assert slots["detail-02"]["render_spec"]["layout"] == "pain-points"
    assert slots["detail-02"]["render_spec"]["labels"] == ["Pain Points", "Our Product"]
    assert slots["detail-02"]["render_spec"]["headline"] == "Three Everyday Hassles"
    assert slots["detail-02"]["render_spec"]["features"] == ["Heavy Bottles", "Leaky Lids", "Warm Drinks"]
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
    assert len(set(outputs)) == len(outputs)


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
        "Everyday Problems",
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
    assert "Everyday Problems" in ai_slots["detail-02"]["compiled_prompt"]
    assert "「Pain Points」 / 「Our Product」" in ai_slots["detail-02"]["compiled_prompt"]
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
    assert "background: seamless pure white #FFFFFF studio sweep" in prompt
    assert "red kitchen scene" not in prompt

    payload["slots"][0]["variant"] = "tech"
    prompt = image_ecom.preview_project(payload)["slots"][0]["compiled_prompt"]
    assert "background: dark minimalist studio background" in prompt
    assert "seamless pure white #FFFFFF studio sweep" not in prompt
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
    assert "same product category and intended use" in comparison["compiled_prompt"]
    assert "clearly different silhouette or component layout" in comparison["compiled_prompt"]
    assert "never a recolored copy" in comparison["compiled_prompt"]
    assert "dull, dry" not in comparison["compiled_prompt"]
    assert comparison["render_spec"]["labels"] == ["普通方案", "本产品"]
    assert comparison["render_spec"]["features"] == []
    assert comparison["render_spec"]["cta"] == ""

    macro = slots["custom-macro"]
    assert "55-65% of the frame" in macro["compiled_prompt"]
    assert "never a full-product view" in macro["compiled_prompt"]
    assert "dedicated macro lens" in macro["compiled_prompt"]
    assert macro["render_spec"] == {}

    packaging = slots["custom-packaging"]
    assert "custom-fit packaging box" in packaging["compiled_prompt"]
    assert "product occupies 40%" in packaging["compiled_prompt"]
    assert "premium marble" not in packaging["compiled_prompt"].lower()
    assert "pearls" not in packaging["compiled_prompt"].lower()
    assert "packaging design showcase photography" in packaging["compiled_prompt"].lower()
    assert "extreme macro" not in packaging["compiled_prompt"].lower()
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
        assert "same product category and intended use" in retried_comparison_slot["compiled_prompt"]
        assert "bottle" not in retried_comparison_slot["compiled_prompt"].lower()
        assert "different product type on left" in retried_comparison_slot["negative_prompt"]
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
        assert {item["field"] for item in planned["missing_info"]} == {"category", "material"}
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
            "slot_key": f"flat-{index}",
            "section": "detail",
            "title": f"平铺 {index}",
            "template_id": "flat-lay",
            "variant": "",
            "size": "3:4",
            "candidate_count": 1,
        }
        for index in range(1, 4)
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
        assert "fully open stroller" in slot["compiled_prompt"]
        assert "all three stages remain visible" in slot["compiled_prompt"]
        assert "Shop Now" not in slot["compiled_prompt"]
        assert len(chat_calls) == 2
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
