"""PDF、Word 与图片格式转换。"""

from __future__ import annotations

import io
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Sequence
from urllib.parse import quote

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_OUTPUT_BYTES = 100 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_IMAGE_COUNT = 30
MAX_IMAGE_PIXELS_PER_FILE = 40_000_000
MAX_IMAGE_PIXELS_TOTAL = 80_000_000
MAX_DOCX_UNCOMPRESSED_BYTES = 300 * 1024 * 1024
WORD_CONVERSION_TIMEOUT_SECONDS = 120
_CONVERSION_SLOTS = threading.BoundedSemaphore(2)

_IMAGE_SUFFIX_FORMATS = {
    ".jpg": {"JPEG"},
    ".jpeg": {"JPEG"},
    ".png": {"PNG"},
    ".webp": {"WEBP"},
}
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
PUBLIC_SETTINGS_KEYS = (
    "pdf_upload_limit_mb",
    "pdf_output_limit_mb",
    "pdf_max_pages",
    "pdf_max_images",
    "pdf_max_image_pixels_millions",
    "pdf_max_total_image_pixels_millions",
    "pdf_max_docx_uncompressed_mb",
    "pdf_word_timeout_seconds",
    "pdf_image_dpi",
    "pdf_conversion_workers",
)


class _ConversionLimiter:
    """可在运行中调整上限的进程级转换并发控制。"""

    def __init__(self, limit: int):
        self._condition = threading.Condition()
        self._limit = limit
        self._active = 0

    def configure(self, limit: int) -> None:
        with self._condition:
            self._limit = limit
            self._condition.notify_all()

    def acquire(self, wait: bool) -> bool:
        with self._condition:
            if wait:
                self._condition.wait_for(lambda: self._active < self._limit)
            elif self._active >= self._limit:
                return False
            self._active += 1
            return True

    def release(self) -> None:
        with self._condition:
            self._active -= 1
            self._condition.notify_all()


_CONVERSION_LIMITER = _ConversionLimiter(2)


class PdfToolError(ValueError):
    """可安全返回给用户的转换错误。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def public_settings() -> dict:
    """用户端转换页所需的有效全局设置。"""
    from app.services import system

    settings = system.get()
    return {key: settings[key] for key in PUBLIC_SETTINGS_KEYS}


def runtime_settings(settings: dict | None = None) -> dict:
    """把系统设置转换为本模块使用的字节、像素等运行限制。"""
    if settings is None:
        from app.services import system

        settings = system.get()
    return {
        "upload_limit_bytes": settings["pdf_upload_limit_mb"] * 1024 * 1024,
        "output_limit_bytes": settings["pdf_output_limit_mb"] * 1024 * 1024,
        "max_pages": settings["pdf_max_pages"],
        "max_images": settings["pdf_max_images"],
        "max_image_pixels": settings["pdf_max_image_pixels_millions"] * 1_000_000,
        "max_total_image_pixels": settings["pdf_max_total_image_pixels_millions"] * 1_000_000,
        "max_docx_uncompressed_bytes": settings["pdf_max_docx_uncompressed_mb"] * 1024 * 1024,
        "word_timeout_seconds": settings["pdf_word_timeout_seconds"],
        "image_dpi": settings["pdf_image_dpi"],
        "conversion_workers": settings["pdf_conversion_workers"],
    }


def apply_settings(settings: dict) -> None:
    # 测试或旧版调用方可能只传入部分开关；缺少 PDF 配置时使用默认并发数。
    workers = settings.get("pdf_conversion_workers", 2)
    _CONVERSION_LIMITER.configure(int(workers))


@contextmanager
def _conversion_slot(wait: bool = True):
    if not _CONVERSION_LIMITER.acquire(wait):
        raise PdfToolError("当前转换任务较多，请稍后重试。", 429)
    try:
        yield
    finally:
        _CONVERSION_LIMITER.release()


def output_filename(input_filename: str, extension: str) -> str:
    """只保留输入文件名，不让路径或控制字符进入响应头。"""
    basename = str(input_filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = Path(basename).stem
    stem = "".join(char for char in stem if char.isprintable() and char not in "/\\")
    stem = stem.strip(" .")[:100] or "converted"
    return f"{stem}.{extension.lstrip('.')}"


def content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", ascii_name)
    if not ascii_name or ascii_name.startswith("."):
        ascii_name = f"converted{Path(filename).suffix}"
    else:
        ascii_name = ascii_name.strip("_-")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _validate_pdf(content: bytes, settings: dict):
    if not content:
        raise PdfToolError("请选择有效的 PDF 文件。")
    if len(content) > settings["upload_limit_bytes"]:
        raise PdfToolError(f"文件不能超过 {settings['upload_limit_bytes'] // (1024 * 1024)} MB。", 413)
    if not content.startswith(b"%PDF-"):
        raise PdfToolError("文件内容不是有效的 PDF。")
    try:
        import fitz
    except ImportError as exc:
        raise PdfToolError("PDF 转 Word 组件尚未安装，请联系管理员。", 503) from exc

    try:
        document = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise PdfToolError("PDF 无法读取，文件可能已损坏。", 422) from exc

    try:
        if document.needs_pass:
            raise PdfToolError("暂不支持带密码的 PDF。")
        if document.page_count < 1:
            raise PdfToolError("PDF 中没有可转换的页面。")
        if document.page_count > settings["max_pages"]:
            raise PdfToolError(f"PDF 页数不能超过 {settings['max_pages']} 页。", 413)
    finally:
        document.close()
    return fitz


def pdf_to_word(content: bytes, settings: dict | None = None) -> bytes:
    settings = settings or runtime_settings()
    fitz = _validate_pdf(content, settings)
    try:
        from pdf2docx import Converter
    except ImportError as exc:
        raise PdfToolError("PDF 转 Word 组件尚未安装，请联系管理员。", 503) from exc

    with _conversion_slot():
        with tempfile.TemporaryDirectory(prefix="temubox-pdf-") as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            output_path = Path(temp_dir) / "converted.docx"
            source_path.write_bytes(content)
            converter = None
            try:
                converter = Converter(str(source_path))
                converter.convert(str(output_path))
                if not output_path.is_file():
                    raise PdfToolError("PDF 转 Word 未生成结果，请检查文件后重试。", 422)
                if output_path.stat().st_size > settings["output_limit_bytes"]:
                    limit_mb = settings["output_limit_bytes"] // (1024 * 1024)
                    raise PdfToolError(f"转换后的 Word 文件超过 {limit_mb} MB。", 413)
                result = output_path.read_bytes()
                if not result.startswith(b"PK"):
                    raise PdfToolError("生成的 Word 文件无效，请检查 PDF 后重试。", 422)
                return result
            except PdfToolError:
                raise
            except Exception as exc:
                logger.warning("PDF 转 Word 失败，异常类型=%s", type(exc).__name__)
                raise PdfToolError("PDF 转 Word 失败，请检查文件或稍后重试。", 422) from exc
            finally:
                if converter is not None:
                    converter.close()


def _validate_word(content: bytes, filename: str, settings: dict) -> str:
    if not content:
        raise PdfToolError("请选择有效的 Word 文件。")
    if len(content) > settings["upload_limit_bytes"]:
        raise PdfToolError(f"文件不能超过 {settings['upload_limit_bytes'] // (1024 * 1024)} MB。", 413)

    suffix = Path(filename.replace("\\", "/").rsplit("/", 1)[-1]).suffix.lower()
    if suffix == ".doc":
        if not content.startswith(_OLE_SIGNATURE):
            raise PdfToolError("文件内容与 .doc 格式不匹配。")
        return suffix
    if suffix != ".docx":
        raise PdfToolError("仅支持 .doc 和 .docx 文件。")
    if not content.startswith(b"PK"):
        raise PdfToolError("文件内容与 .docx 格式不匹配。")

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 10_000:
                raise PdfToolError("Word 文件包含过多内容，无法安全转换。", 413)
            uncompressed_bytes = sum(entry.file_size for entry in entries)
            if uncompressed_bytes > settings["max_docx_uncompressed_bytes"]:
                limit_mb = settings["max_docx_uncompressed_bytes"] // (1024 * 1024)
                raise PdfToolError(f"Word 文件解压后超过 {limit_mb} MB，无法转换。", 413)
            names = {entry.filename for entry in entries}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise PdfToolError("文件内容不是有效的 .docx 文档。")
    except PdfToolError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise PdfToolError("Word 文件无法读取，文件可能已损坏。", 422) from exc
    return suffix


def word_to_pdf(content: bytes, filename: str, settings: dict | None = None) -> bytes:
    settings = settings or runtime_settings()
    suffix = _validate_word(content, filename, settings)
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if not executable:
        raise PdfToolError("Word 转 PDF 服务尚未配置，请联系管理员。", 503)

    with _conversion_slot():
        with tempfile.TemporaryDirectory(prefix="temubox-word-") as temp_dir:
            working_dir = Path(temp_dir)
            source_path = working_dir / f"source{suffix}"
            output_path = working_dir / "source.pdf"
            source_path.write_bytes(content)
            profile_url = (working_dir / "lo-profile").as_uri()
            command = [
                executable,
                "--headless",
                "--nologo",
                "--nodefault",
                "--nofirststartwizard",
                "--nolockcheck",
                f"-env:UserInstallation={profile_url}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(working_dir),
                str(source_path),
            ]
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    check=False,
                    cwd=working_dir,
                    timeout=settings["word_timeout_seconds"],
                )
            except subprocess.TimeoutExpired as exc:
                raise PdfToolError("Word 转 PDF 超时，请缩小文件后重试。", 504) from exc
            except OSError as exc:
                logger.warning("Word 转 PDF 启动失败，异常类型=%s", type(exc).__name__)
                raise PdfToolError("Word 转 PDF 服务暂时不可用。", 503) from exc

            if result.returncode != 0 or not output_path.is_file():
                logger.warning("Word 转 PDF 失败，转换器返回码=%s", result.returncode)
                raise PdfToolError("Word 转 PDF 失败，请检查文件或稍后重试。", 422)
            if output_path.stat().st_size > settings["output_limit_bytes"]:
                limit_mb = settings["output_limit_bytes"] // (1024 * 1024)
                raise PdfToolError(f"转换后的 PDF 文件超过 {limit_mb} MB。", 413)
            output = output_path.read_bytes()
            if not output.startswith(b"%PDF-"):
                raise PdfToolError("生成的 PDF 文件无效，请检查 Word 文档后重试。", 422)
            return output


def images_to_pdf(
    files: Sequence[tuple[str, bytes]],
    settings: dict | None = None,
    *,
    wait_for_slot: bool = False,
) -> bytes:
    settings = settings or runtime_settings()
    if not files:
        raise PdfToolError("请至少选择一张图片。")
    if len(files) > settings["max_images"]:
        raise PdfToolError(f"一次最多合并 {settings['max_images']} 张图片。", 413)

    total_bytes = 0
    total_pixels = 0
    pages: list[Image.Image] = []
    try:
        with _conversion_slot(wait=wait_for_slot):
            for filename, content in files:
                if not content:
                    raise PdfToolError(f"{filename} 是空文件。")
                total_bytes += len(content)
                if total_bytes > settings["upload_limit_bytes"]:
                    limit_mb = settings["upload_limit_bytes"] // (1024 * 1024)
                    raise PdfToolError(f"图片总大小不能超过 {limit_mb} MB。", 413)
                suffix = Path(filename.replace("\\", "/").rsplit("/", 1)[-1]).suffix.lower()
                if suffix not in _IMAGE_SUFFIX_FORMATS:
                    raise PdfToolError("仅支持 JPG、PNG 和 WebP 图片。")

                try:
                    with Image.open(io.BytesIO(content)) as source:
                        if source.format not in _IMAGE_SUFFIX_FORMATS[suffix]:
                            raise PdfToolError(f"{filename} 的扩展名与图片格式不匹配。")
                        width, height = source.size
                        pixels = width * height
                        if pixels > settings["max_image_pixels"]:
                            raise PdfToolError(f"{filename} 的像素尺寸过大。", 413)
                        total_pixels += pixels
                        if total_pixels > settings["max_total_image_pixels"]:
                            raise PdfToolError("图片总像素过大，请减少图片数量或尺寸。", 413)
                        source.load()
                        pages.append(ImageOps.exif_transpose(source).convert("RGB"))
                except PdfToolError:
                    raise
                except Exception as exc:
                    logger.warning("图片转 PDF 读取失败，异常类型=%s", type(exc).__name__)
                    raise PdfToolError(f"{filename} 无法读取，请检查图片文件。", 422) from exc

            with io.BytesIO() as output:
                pages[0].save(
                    output,
                    format="PDF",
                    save_all=True,
                    append_images=pages[1:],
                    resolution=float(settings["image_dpi"]),
                )
                result = output.getvalue()
            if len(result) > settings["output_limit_bytes"]:
                limit_mb = settings["output_limit_bytes"] // (1024 * 1024)
                raise PdfToolError(f"生成的 PDF 文件超过 {limit_mb} MB。", 413)
            return result
    except PdfToolError:
        raise
    except Exception as exc:
        logger.warning("图片转 PDF 失败，异常类型=%s", type(exc).__name__)
        raise PdfToolError("图片转 PDF 失败，请检查图片后重试。", 422) from exc
    finally:
        for page in pages:
            page.close()
