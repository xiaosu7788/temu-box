import io
from pathlib import Path

import pytest
from PIL import Image

from app.services import image_brand_assets, image_ecom, image_ecom_overlay, image_studio


def _png(color: tuple[int, int, int], size: tuple[int, int] = (120, 60)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


def _payload(logo_id: str = "", font_id: str = "") -> dict:
    return {
        "platform": "Temu",
        "product_name": "折叠婴儿推车",
        "category": "母婴出行",
        "copy_language": "zh",
        "references": ["ref-1"],
        "package_key": "hero",
        "slots": [{
            "slot_key": "hero-01",
            "section": "hero",
            "title": "白底主图",
            "template_id": "hero-image",
            "size": "1:1",
            "candidate_count": 1,
        }],
        "brand_assets": {
            "logo_id": logo_id,
            "font_id": font_id,
            "icon_ids": [],
        },
    }


def test_brand_asset_library_isolated_and_postprocessed(monkeypatch):
    owner_id = 101
    other_owner = 102
    uploaded = image_brand_assets.upload_asset(
        owner_id,
        "logo",
        "测试品牌",
        "logo.png",
        _png((220, 30, 30)),
    )
    assert uploaded["kind"] == "logo"
    assert uploaded["metadata"]["width"] == 120
    assert [item["id"] for item in image_brand_assets.list_assets(owner_id, "logo")] == [uploaded["id"]]
    assert image_brand_assets.list_assets(other_owner) == []
    with pytest.raises(image_studio.ImageStudioError):
        image_brand_assets.read_asset(other_owner, uploaded["id"])

    font_id = ""
    font_path = image_ecom_overlay._font_path(bold=False, cjk=False)
    if font_path:
        font = image_brand_assets.upload_asset(
            owner_id,
            "font",
            "测试字体",
            Path(font_path).name,
            Path(font_path).read_bytes(),
        )
        font_id = font["id"]

    plan = image_ecom.preview_project(_payload(uploaded["id"], font_id), owner_id=owner_id)
    slot = plan["slots"][0]
    assert slot["render_spec"]["mode"] == "brand_only"
    assert slot["render_spec"]["brand_assets"]["logo_id"] == uploaded["id"]
    assert "verified brand logo will be composited" in slot["compiled_prompt"]
    if font_id:
        assert "Brand typography reference" in slot["compiled_prompt"]

    raw = _png((245, 245, 245), (320, 320))
    processed = image_studio._postprocess_image_output(
        {
            "ecom_overlay": {
                **slot["render_spec"],
                "platform_rule": {
                    "safe_margin_pct": 4,
                    "whitespace_pct": 20,
                    "reserved_canvas": [1000, 1000],
                    "reserved_zones": [{
                        "id": "logo-zone",
                        "name": "Logo",
                        "section": "hero",
                        "position": "top_right",
                        "x": 800,
                        "y": 20,
                        "width": 180,
                        "height": 120,
                        "kind": "logo",
                    }],
                },
            },
            "brand_asset_owner_id": owner_id,
        },
        ("image/png", raw),
    )
    assert processed is not None
    assert processed[1] != raw
    with Image.open(io.BytesIO(processed[1])) as image:
        assert image.size == (320, 320)
        assert image.convert("RGB").getpixel((300, 30)) != (245, 245, 245)

    renamed = image_brand_assets.rename_asset(owner_id, uploaded["id"], "新名称")
    assert renamed["name"] == "新名称"
    image_brand_assets.delete_asset(owner_id, uploaded["id"])
    assert image_brand_assets.list_assets(owner_id, "logo") == []


def test_brand_asset_rejects_unsafe_or_invalid_files():
    with pytest.raises(image_studio.ImageStudioError):
        image_brand_assets.upload_asset(1, "logo", "SVG", "logo.svg", b"<svg></svg>")
    with pytest.raises(image_studio.ImageStudioError):
        image_brand_assets.upload_asset(1, "font", "假字体", "font.ttf", b"not-a-font")


def test_fixed_overlay_keeps_reserved_pixel_zone_clear():
    raw = _png((250, 250, 250), (512, 512))
    spec = {
        "mode": "fixed_overlay",
        "layout": "poster",
        "presentation": "poster",
        "surface": "dark",
        "headline": "TEST TITLE",
        "subtitle": "Reserved zone check",
        "cta": "",
        "features": [],
        "palette": ["#202020", "#FFFFFF", "#D8A35A"],
        "platform_rule": {
            "safe_margin_pct": 4,
            "whitespace_pct": 20,
            "reserved_canvas": [1000, 1000],
            "reserved_zones": [{
                "id": "bottom-ui",
                "name": "底部操作区",
                "section": "hero",
                "position": "bottom_center",
                "x": 0,
                "y": 600,
                "width": 1000,
                "height": 400,
                "kind": "ui",
            }],
        },
    }
    rendered = image_ecom_overlay.apply_overlay_bytes(raw, "image/png", spec)
    with Image.open(io.BytesIO(rendered)) as image:
        pixel = image.convert("RGB").getpixel((256, 450))
        assert min(pixel) >= 245
