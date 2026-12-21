from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from app.services import pdf_tools


def _image_bytes(color: str, image_format: str = "PNG") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (16, 12), color).save(output, format=image_format)
    return output.getvalue()


def _docx_bytes() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types />")
        archive.writestr("word/document.xml", "<document />")
    return output.getvalue()


def test_pdf_to_word_converts_a_valid_pdf(monkeypatch):
    class FakeDocument:
        needs_pass = False
        page_count = 1

        def close(self):
            pass

    class FakeConverter:
        def __init__(self, _source_path):
            pass

        def convert(self, output_path):
            Path(output_path).write_bytes(b"PK-generated-docx")

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: FakeDocument()))
    monkeypatch.setitem(sys.modules, "pdf2docx", SimpleNamespace(Converter=FakeConverter))

    assert pdf_tools.pdf_to_word(b"%PDF-1.7 test") == b"PK-generated-docx"


def test_pdf_to_word_rejects_encrypted_documents(monkeypatch):
    class FakeDocument:
        needs_pass = True
        page_count = 1

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: FakeDocument()))
    with pytest.raises(pdf_tools.PdfToolError, match="密码"):
        pdf_tools.pdf_to_word(b"%PDF-1.7 test")


def test_word_to_pdf_uses_headless_libreoffice(monkeypatch):
    expected_pdf = b"%PDF-1.7 converted"
    monkeypatch.setattr(pdf_tools.shutil, "which", lambda name: "soffice" if name == "soffice" else None)

    def fake_run(command, **_kwargs):
        source_path = Path(command[-1])
        (source_path.parent / "source.pdf").write_bytes(expected_pdf)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(pdf_tools.subprocess, "run", fake_run)

    assert pdf_tools.word_to_pdf(_docx_bytes(), "报价单.docx") == expected_pdf


def test_images_to_pdf_combines_multiple_images():
    result = pdf_tools.images_to_pdf([
        ("first.png", _image_bytes("red")),
        ("second.png", _image_bytes("blue")),
    ])

    assert result.startswith(b"%PDF-")
    assert len(result) > 100


def test_images_to_pdf_rejects_extension_mismatch():
    with pytest.raises(pdf_tools.PdfToolError, match="扩展名"):
        pdf_tools.images_to_pdf([("image.jpg", _image_bytes("green"))])


def test_image_pdf_settings_control_page_dpi_and_image_count():
    import fitz

    settings = pdf_tools.runtime_settings()
    settings.update({"image_dpi": 75, "max_images": 1})
    low_dpi = pdf_tools.images_to_pdf([("first.png", _image_bytes("red"))], settings)
    with pytest.raises(pdf_tools.PdfToolError, match="最多合并 1 张"):
        pdf_tools.images_to_pdf([
            ("first.png", _image_bytes("red")),
            ("second.png", _image_bytes("blue")),
        ], settings)

    settings["image_dpi"] = 300
    high_dpi = pdf_tools.images_to_pdf([("first.png", _image_bytes("red"))], settings)
    with fitz.open(stream=low_dpi, filetype="pdf") as low_document:
        low_width = low_document[0].rect.width
    with fitz.open(stream=high_dpi, filetype="pdf") as high_document:
        high_width = high_document[0].rect.width

    assert low_width == pytest.approx(high_width * 4, rel=0.02)


def test_conversion_limiter_applies_updated_limit_without_dropping_active_slots():
    limiter = pdf_tools._ConversionLimiter(2)
    assert limiter.acquire(wait=False)
    assert limiter.acquire(wait=False)
    limiter.configure(1)

    assert not limiter.acquire(wait=False)
    limiter.release()
    assert not limiter.acquire(wait=False)
    limiter.release()
    assert limiter.acquire(wait=False)
    limiter.release()


def test_output_filename_removes_paths_and_control_characters():
    filename = f"../报价单{chr(13)}{chr(10)}.docx"
    assert pdf_tools.output_filename(filename, "pdf") == "报价单.pdf"


def test_content_disposition_uses_utf8_filename_and_safe_fallback():
    header = pdf_tools.content_disposition("图片合集.pdf")

    assert 'filename="converted.pdf"' in header
    assert "filename*=UTF-8''" in header


def test_pdf_tool_routes_use_its_tool_permission():
    from app.main import _module_rule, app
    from app.services import permissions
    from app.tool_catalog import TOOLS, tool_module_key

    tool = next(item for item in TOOLS if item["code"] == "pdf-tools")
    module_key = tool_module_key(tool["code"])
    routes = {route.path for route in app.routes}

    assert any(item["key"] == module_key and item["parent"] == "tools" for item in permissions.MODULES)
    assert _module_rule("/api/tools/pdf-tools/pdf-to-word", "POST") == (module_key, None)
    assert _module_rule("/api/tools/pdf-tools/word-to-pdf", "POST") == (module_key, None)
    assert _module_rule("/api/tools/pdf-tools/images-to-pdf", "POST") == (module_key, None)
    assert permissions.resolve_admin_module("/api/admin/tools/pdf-tools/settings") == "tools"
    assert "/api/tools/pdf-tools/pdf-to-word" in routes
    assert "/api/tools/pdf-tools/word-to-pdf" in routes
    assert "/api/tools/pdf-tools/images-to-pdf" in routes
    assert "/api/tools/pdf-tools/jobs/{mode}" in routes
    assert "/api/tools/pdf-tools/jobs/{job_id}" in routes
    assert "/api/tools/pdf-tools/jobs/{job_id}/result" in routes
    assert "/api/admin/tools/pdf-tools/settings" in routes
