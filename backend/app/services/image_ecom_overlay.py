"""电商图片固定排版叠字。

生图模型只产出无字背景图，本模块使用受控字体和固定布局绘制标题、卖点、
CTA 与步骤，避免模型直接生成乱码文字。
"""
from __future__ import annotations

import io
import os
import re
from contextvars import ContextVar
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)?|[\u3400-\u9fff]|[^\s]")
_ACTIVE_FONT_BYTES: ContextVar[bytes | None] = ContextVar("ecom_overlay_font_bytes", default=None)


def _clean(value: object, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _hex_rgb(value: object, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    raw = str(value or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(char * 2 for char in raw)
    if len(raw) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        return fallback
    return tuple(int(raw[index:index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]


def _luminance(color: tuple[int, int, int]) -> float:
    red, green, blue = (channel / 255 for channel in color)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _palette(spec: dict) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    colors = [_hex_rgb(item, (17, 24, 39)) for item in (spec.get("palette") or [])]
    colors = colors or [(45, 45, 45), (255, 255, 255), (176, 131, 80)]
    surface = str(spec.get("surface") or "light")
    ordered = sorted(colors, key=_luminance)

    def is_neutral(color: tuple[int, int, int]) -> bool:
        return max(color) - min(color) < 12

    if surface == "dark":
        background = next((color for color in ordered if _luminance(color) <= 0.35), (24, 20, 18))
        foreground = next((color for color in reversed(ordered) if _luminance(color) >= 0.75), (255, 255, 255))
        if _luminance(foreground) - _luminance(background) < 0.55:
            foreground = (255, 255, 255)
        candidates = [
            color for color in colors
            if color not in {background, foreground}
            and abs(_luminance(color) - _luminance(background)) >= 0.18
        ]
        colored = [color for color in candidates if not is_neutral(color)]
        accent = (colored or candidates or [(216, 163, 90)])[0]
        if is_neutral(accent):
            accent = (216, 163, 90)
        return background, foreground, accent

    warm_lights = [
        color for color in colors
        if color != (255, 255, 255)
        and 0.82 <= _luminance(color) <= 0.97
        and color[0] >= color[1] >= color[2]
    ]
    background = max(warm_lights, key=_luminance) if warm_lights else (247, 244, 239)
    darks = [color for color in colors if _luminance(color) <= 0.35]
    foreground = min(darks, key=_luminance) if darks else (45, 45, 45)
    candidates = [
        color for color in colors
        if color not in {background, foreground}
        and abs(_luminance(color) - _luminance(background)) >= 0.18
    ]
    colored = [color for color in candidates if not is_neutral(color)]
    accent = (colored or [(176, 131, 80)])[0]
    if abs(_luminance(accent) - _luminance(background)) < 0.18:
        accent = (176, 131, 80)
    return background, foreground, accent


def _font_path(*, bold: bool, cjk: bool) -> str:
    env_key = "ECOM_OVERLAY_FONT_BOLD" if bold else "ECOM_OVERLAY_FONT_REGULAR"
    configured = os.environ.get(env_key, "").strip()
    candidates: list[str] = [configured] if configured else []
    if cjk:
        candidates.extend([
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
            r"C:\Windows\Fonts\simhei.ttf",
        ])
    candidates.extend([
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
    ])
    return next((item for item in candidates if item and Path(item).is_file()), "")


def _font(size: int, *, bold: bool, cjk: bool):
    custom_font = _ACTIVE_FONT_BYTES.get()
    if custom_font:
        try:
            return ImageFont.truetype(io.BytesIO(custom_font), max(8, int(size)))
        except OSError:
            pass
    path = _font_path(bold=bold, cjk=cjk)
    if path:
        try:
            return ImageFont.truetype(path, max(8, int(size)))
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=max(8, int(size)))
    except TypeError:
        return ImageFont.load_default()


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text)


def _wrap_text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    max_lines: int,
) -> tuple[list[str], bool]:
    text = _clean(text, 700)
    if not text:
        return [], False
    if max_lines <= 0:
        return [], True
    tokens = _tokens(text)
    lines: list[str] = []
    current = ""
    index = 0
    while index < len(tokens):
        token = tokens[index]
        candidate = current + token if _CJK_RE.search(token) else (f"{current} {token}".strip())
        if not current or draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            index += 1
            continue
        if len(lines) + 1 >= max_lines:
            lines.append(current.strip())
            last = lines[-1]
            while last and draw.textlength(last + "…", font=font) > max_width:
                last = last[:-1]
            lines[-1] = (last.rstrip() + "…").strip() if last else "…"
            return lines, True
        lines.append(current.strip())
        current = token
        index += 1
    if current:
        if len(lines) >= max_lines:
            last = lines[-1]
            while last and draw.textlength(last + "…", font=font) > max_width:
                last = last[:-1]
            lines[-1] = (last.rstrip() + "…").strip() if last else "…"
            return lines, True
        lines.append(current.strip())
    truncated = False
    for line_index, line in enumerate(lines):
        if draw.textlength(line, font=font) <= max_width:
            continue
        trimmed = line
        while trimmed and draw.textlength(trimmed + "…", font=font) > max_width:
            trimmed = trimmed[:-1]
        lines[line_index] = (trimmed.rstrip() + "…").strip() if trimmed else "…"
        truncated = True
    return lines, truncated


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    return _wrap_text_lines(draw, text, font, max_width, max_lines)[0]


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: int,
    max_height: int,
    max_size: int,
    min_size: int,
    max_lines: int,
    bold: bool,
    cjk: bool,
):
    clean = _clean(text, 700)
    if not clean:
        return None, []
    best = None
    for size in range(max(8, max_size), max(8, min_size) - 1, -2):
        font = _font(size, bold=bold, cjk=cjk)
        lines, truncated = _wrap_text_lines(draw, clean, font, max_width, max_lines)
        line_height = int(size * 1.24)
        if lines and not truncated and len(lines) * line_height <= max_height:
            return font, lines
        best = (font, lines)
    return best if best else (None, [])


def _contains_cjk(*values: object) -> bool:
    return any(_CJK_RE.search(str(value or "")) for value in values)


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    position: tuple[int, int],
    lines: list[str],
    font,
    fill: tuple[int, int, int],
) -> int:
    x, y = position
    if not font or not lines:
        return y
    line_height = int(font.size * 1.24) if hasattr(font, "size") else 20
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


def _draw_chip(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    *,
    max_width: int,
    background: tuple[int, int, int],
    foreground: tuple[int, int, int],
    cjk: bool,
) -> tuple[int, int]:
    clean = _clean(text, 90)
    if not clean:
        return x, y
    available = max(24, max_width - 34)
    font, lines = _fit_text(
        draw,
        clean,
        max_width=available,
        max_height=48,
        max_size=max(14, min(26, max_width // 12)),
        min_size=10,
        max_lines=1,
        bold=True,
        cjk=cjk,
    )
    width = min(max_width, int(draw.textlength(lines[0] if lines else clean, font=font)) + 34)
    height = int(getattr(font, "size", 20) * 1.75)
    draw.rounded_rectangle((x, y, x + width, y + height), radius=height // 2, fill=background)
    if lines:
        text_width = draw.textlength(lines[0], font=font)
        text_y = y + (height - getattr(font, "size", 20)) // 2 - 1
        draw.text((x + (width - text_width) / 2, text_y), lines[0], font=font, fill=foreground)
    return y + height, width


def _apply_overlay_bytes(content: bytes, mime: str, spec: dict) -> bytes:
    if not isinstance(spec, dict) or spec.get("mode") != "fixed_overlay":
        return content
    with Image.open(io.BytesIO(content)) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    width, height = image.size
    if width < 128 or height < 128:
        return content
    background, foreground, accent = _palette(spec)
    minimum = min(width, height)
    rule = spec.get("platform_rule") if isinstance(spec.get("platform_rule"), dict) else {}
    margin = max(int(width * 0.025), int(minimum * float(rule.get("safe_margin_pct", 4)) / 100))
    margin = min(margin, max(8, width // 5))
    radius = max(16, int(minimum * 0.035))
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    surface = str(spec.get("surface") or "light")
    panel_fill = (*background, 236 if surface == "dark" else 240)
    if surface == "dark":
        card_fill = tuple(round(background[index] * 0.88 + 255 * 0.12) for index in range(3)) + (255,)
        card_outline = tuple(round(background[index] * 0.55 + accent[index] * 0.45) for index in range(3)) + (255,)
    else:
        card_fill = (255, 255, 255, 255)
        card_outline = tuple(round(background[index] * 0.65 + accent[index] * 0.35) for index in range(3)) + (255,)
    accent_foreground = (
        background
        if abs(_luminance(accent) - _luminance(background)) >= abs(_luminance(accent) - _luminance(foreground))
        else foreground
    )
    chip_fill = (*accent, 255)
    if surface == "dark":
        light_chip_fill = (247, 244, 239, 255)
        light_chip_text = background
    else:
        light_chip_fill = card_fill
        light_chip_text = foreground
    headline = _clean(spec.get("headline"), 160)
    subtitle = _clean(spec.get("subtitle"), 320)
    # CTA 已停用；旧项目保存过的字段也只作为历史数据忽略。
    cta = ""
    features = [_clean(item, 100) for item in (spec.get("features") or []) if _clean(item, 100)][:5]
    steps = [_clean(item, 120) for item in (spec.get("steps") or []) if _clean(item, 120)][:4]
    labels = [_clean(item, 60) for item in (spec.get("labels") or []) if _clean(item, 60)][:3]
    dimensions = [_clean(item, 80) for item in (spec.get("dimensions") or []) if _clean(item, 80)][:5]
    price = _clean(spec.get("price"), 80)
    cjk = _contains_cjk(headline, subtitle, cta, *features, *steps, *labels, *dimensions, price)
    layout = str(spec.get("layout") or "poster")
    presentation = str(spec.get("presentation") or layout)
    inner = max(18, margin)

    def header_block(x: int, y: int, box_width: int, box_height: int) -> None:
        if not headline and not subtitle:
            return
        draw.rounded_rectangle((x, y, x + box_width, y + box_height), radius=radius, fill=panel_fill)
        cursor = y + inner
        available = max(24, box_width - inner * 2)
        headline_font, headline_lines = _fit_text(
            draw,
            headline,
            max_width=available,
            max_height=max(30, int(box_height * 0.44)),
            max_size=max(34, int(minimum * 0.068)),
            min_size=20,
            max_lines=2,
            bold=True,
            cjk=cjk,
        )
        cursor = _draw_lines(draw, (x + inner, cursor), headline_lines, headline_font, foreground)
        if subtitle:
            subtitle_font, subtitle_lines = _fit_text(
                draw,
                subtitle,
                max_width=available,
                max_height=max(24, box_height - (cursor - y) - inner),
                max_size=max(22, int(minimum * 0.036)),
                min_size=14,
                max_lines=2,
                bold=False,
                cjk=cjk,
            )
            _draw_lines(draw, (x + inner, cursor + 6), subtitle_lines, subtitle_font, foreground)

    if presentation == "pain-points":
        labels_y = margin
        if headline or subtitle:
            top_h = max(84, int(height * 0.20))
            header_block(margin, margin, width - margin * 2, top_h)
            labels_y = margin + top_h + max(10, int(minimum * 0.018))
        left_w = int((width - margin * 2) * 0.42)
        right_x = margin + left_w + max(12, int(minimum * 0.022))
        right_w = width - margin - right_x
        label_h = max(54, int(height * 0.085))
        for index, (x, box_w, fallback) in enumerate((
            (margin, left_w, "Pain Points"),
            (right_x, right_w, "Our Product"),
        )):
            text = labels[index] if index < len(labels) else fallback
            draw.rounded_rectangle((x, labels_y, x + box_w, labels_y + label_h), radius=radius, fill=panel_fill)
            font, lines = _fit_text(
                draw,
                text,
                max_width=max(24, box_w - 28),
                max_height=max(24, label_h - 14),
                max_size=max(24, int(minimum * 0.044)),
                min_size=14,
                max_lines=1,
                bold=True,
                cjk=cjk,
            )
            if lines:
                text_w = draw.textlength(lines[0], font=font)
                draw.text(
                    (x + (box_w - text_w) / 2, labels_y + (label_h - getattr(font, "size", 16)) / 2),
                    lines[0],
                    font=font,
                    fill=foreground,
                )
        content_y = labels_y + label_h + max(12, int(minimum * 0.022))
        bottom = height - margin
        if features and content_y < bottom - 60:
            gap = max(12, int(minimum * 0.022))
            row_h = max(52, (bottom - content_y - gap * (len(features) - 1)) // max(1, len(features)))
            badge_size = max(28, min(48, row_h - 16))
            for index, feature in enumerate(features):
                row_y = content_y + index * (row_h + gap)
                draw.rounded_rectangle(
                    (margin, row_y, margin + left_w, row_y + row_h),
                    radius=max(12, int(radius * 0.7)),
                    fill=card_fill,
                    outline=card_outline,
                    width=max(2, int(minimum * 0.004)),
                )
                badge_x = margin + 14
                badge_y = row_y + (row_h - badge_size) // 2
                draw.ellipse((badge_x, badge_y, badge_x + badge_size, badge_y + badge_size), fill=accent)
                number_font = _font(max(14, badge_size // 2), bold=True, cjk=False)
                number = str(index + 1)
                number_w = draw.textlength(number, font=number_font)
                draw.text(
                    (badge_x + (badge_size - number_w) / 2, badge_y + badge_size * 0.18),
                    number,
                    font=number_font,
                    fill=accent_foreground,
                )
                text_x = badge_x + badge_size + 14
                feature_font, feature_lines = _fit_text(
                    draw,
                    feature,
                    max_width=max(28, margin + left_w - 14 - text_x),
                    max_height=max(24, row_h - 12),
                    max_size=max(20, int(minimum * 0.034)),
                    min_size=13,
                    max_lines=2,
                    bold=True,
                    cjk=cjk,
                )
                if feature_lines:
                    line_h = int(getattr(feature_font, "size", 16) * 1.22)
                    text_y = row_y + max(6, (row_h - line_h * len(feature_lines)) // 2)
                    _draw_lines(draw, (text_x, text_y), feature_lines, feature_font, foreground)
    elif presentation == "comparison":
        half = (width - margin * 3) // 2
        labels_y = margin
        if headline or subtitle:
            top_h = max(84, int(height * 0.18))
            header_block(margin, margin, width - margin * 2, top_h)
            labels_y = margin + top_h + max(10, int(minimum * 0.018))
        for index in range(2):
            text = labels[index] if index < len(labels) else ("Ordinary Option" if index == 0 else "Our Product")
            x = margin + index * (half + margin)
            panel_h = max(54, int(height * 0.095))
            draw.rounded_rectangle((x, labels_y, x + half, labels_y + panel_h), radius=radius, fill=panel_fill)
            font, lines = _fit_text(
                draw,
                text,
                max_width=max(20, half - 36),
                max_height=max(24, panel_h - 16),
                max_size=max(26, int(minimum * 0.05)),
                min_size=16,
                max_lines=1,
                bold=True,
                cjk=cjk,
            )
            if font and lines:
                text_width = draw.textlength(lines[0], font=font)
                draw.text((x + (half - text_width) / 2, labels_y + (panel_h - font.size) / 2), lines[0], font=font, fill=foreground)
    elif presentation in {"infographic", "callouts"}:
        top_h = max(92, int(height * 0.20))
        if headline or subtitle:
            header_block(margin, margin, width - margin * 2, top_h)
        if features:
            bottom_h = max(118, int(height * 0.26)) if presentation == "callouts" else max(100, int(height * 0.22))
            box_y = height - margin - bottom_h
            draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
            columns = 2 if len(features) > 2 else 1
            rows = (len(features) + columns - 1) // columns
            if presentation == "callouts":
                gap = max(10, int(minimum * 0.018))
                cell_w = (width - margin * 2 - inner * 2 - gap * (columns - 1)) // max(1, columns)
                cell_h = max(38, (bottom_h - inner * 2 - gap * (rows - 1)) // max(1, rows))
                for index, feature in enumerate(features):
                    row, column = divmod(index, columns)
                    x = margin + inner + column * (cell_w + gap)
                    y = box_y + inner + row * (cell_h + gap)
                    draw.rounded_rectangle(
                        (x, y, x + cell_w, y + cell_h),
                        radius=max(10, int(radius * 0.65)),
                        fill=card_fill,
                        outline=card_outline,
                        width=max(2, int(minimum * 0.004)),
                    )
                    bar_w = max(5, int(minimum * 0.009))
                    draw.rounded_rectangle(
                        (x + 8, y + 10, x + 8 + bar_w, y + cell_h - 10),
                        radius=bar_w // 2,
                        fill=accent,
                    )
                    feature_font, lines = _fit_text(
                        draw,
                        feature,
                        max_width=max(20, cell_w - bar_w - 34),
                        max_height=max(24, cell_h - 12),
                        max_size=max(15, min(24, cell_h // 2 - 2)),
                        min_size=12,
                        max_lines=2,
                        bold=True,
                        cjk=cjk,
                    )
                    if lines:
                        line_h = int(getattr(feature_font, "size", 16) * 1.2)
                        text_y = y + max(5, (cell_h - line_h * len(lines)) // 2)
                        _draw_lines(draw, (x + bar_w + 20, text_y), lines, feature_font, foreground)
            else:
                cell_w = (width - margin * 2 - inner * 2) // columns
                cell_h = max(28, (bottom_h - inner * 2) // max(1, rows))
                font_size = max(16, min(30, cell_w // 16))
                for index, feature in enumerate(features):
                    row, column = divmod(index, columns)
                    x = margin + inner + column * cell_w
                    y = box_y + inner + row * cell_h
                    radius_dot = max(5, font_size // 5)
                    dot_x, dot_y = x + radius_dot, y + font_size // 2 + 3
                    draw.ellipse((dot_x - radius_dot, dot_y - radius_dot, dot_x + radius_dot, dot_y + radius_dot), fill=accent)
                    feature_font, feature_lines = _fit_text(
                        draw,
                        feature,
                        max_width=max(20, cell_w - radius_dot * 3 - 12),
                        max_height=max(22, cell_h - 4),
                        max_size=font_size,
                        min_size=12,
                        max_lines=1,
                        bold=True,
                        cjk=cjk,
                    )
                    if feature_lines:
                        draw.text((x + radius_dot * 2 + 12, y), feature_lines[0], font=feature_font, fill=foreground)
    elif presentation == "steps":
        top_h = max(84, int(height * 0.16))
        if headline or subtitle:
            header_block(margin, margin, width - margin * 2, top_h)
        if steps:
            entries = steps
            bottom_h = min(max(110, int(height * 0.27)), inner * 2 + len(entries) * max(34, int(minimum * 0.052)))
            box_y = height - margin - bottom_h
            draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
            line_h = max(30, (bottom_h - inner * 2) // max(1, len(entries)))
            font_size = max(16, min(28, line_h - 8))
            for index, entry in enumerate(entries):
                y = box_y + inner + index * line_h
                badge = max(22, font_size + 8)
                badge_y = y + max(0, (line_h - badge) // 2)
                draw.ellipse((margin + inner, badge_y, margin + inner + badge, badge_y + badge), fill=accent)
                number_font = _font(max(13, font_size - 4), bold=True, cjk=False)
                number = str(index + 1)
                number_w = draw.textlength(number, font=number_font)
                draw.text((margin + inner + (badge - number_w) / 2, badge_y + badge * 0.18), number, font=number_font, fill=accent_foreground)
                entry_font, entry_lines = _fit_text(
                    draw,
                    entry,
                    max_width=max(30, width - margin * 2 - inner * 2 - badge - 18),
                    max_height=max(24, line_h - 8),
                    max_size=font_size,
                    min_size=12,
                    max_lines=2,
                    bold=True,
                    cjk=cjk,
                )
                if entry_lines:
                    line_h_text = int(getattr(entry_font, "size", 16) * 1.22)
                    text_y = y + max(2, (line_h - line_h_text * len(entry_lines)) // 2)
                    _draw_lines(draw, (margin + inner + badge + 14, text_y), entry_lines, entry_font, foreground)
    elif presentation in {"benefits", "badges"}:
        panel_x = margin + int((width - margin * 2) * 0.60)
        panel_w = width - margin - panel_x
        panel_y = margin
        panel_h = height - margin * 2
        draw.rounded_rectangle((panel_x, panel_y, width - margin, height - margin), radius=radius, fill=panel_fill)
        pad = max(18, min(inner, max(18, panel_w // 8)))
        available = max(30, panel_w - pad * 2)
        cursor = panel_y + pad
        if headline:
            headline_font, headline_lines = _fit_text(
                draw,
                headline,
                max_width=available,
                max_height=max(36, int(panel_h * 0.22)),
                max_size=max(30, int(minimum * 0.058)),
                min_size=18,
                max_lines=3,
                bold=True,
                cjk=cjk,
            )
            cursor = _draw_lines(draw, (panel_x + pad, cursor), headline_lines, headline_font, foreground)
        if subtitle:
            subtitle_font, subtitle_lines = _fit_text(
                draw,
                subtitle,
                max_width=available,
                max_height=max(28, int(panel_h * 0.18)),
                max_size=max(19, int(minimum * 0.032)),
                min_size=13,
                max_lines=3,
                bold=False,
                cjk=cjk,
            )
            cursor = _draw_lines(draw, (panel_x + pad, cursor + 6), subtitle_lines, subtitle_font, foreground)
        rows_top = cursor + (16 if features and (headline or subtitle) else 0)
        bottom = panel_y + panel_h - pad
        if features and rows_top < bottom - 30:
            if presentation == "badges":
                gap = max(10, int(minimum * 0.018))
                columns = 2 if len(features) > 1 else 1
                rows = (len(features) + columns - 1) // columns
                cell_w = (available - gap * (columns - 1)) // max(1, columns)
                cell_h = min(
                    140,
                    max(56, (bottom - rows_top - gap * (rows - 1)) // max(1, rows)),
                )
                for index, feature in enumerate(features):
                    row, column = divmod(index, columns)
                    x = panel_x + pad + column * (cell_w + gap)
                    y = rows_top + row * (cell_h + gap)
                    draw.rounded_rectangle(
                        (x, y, x + cell_w, y + cell_h),
                        radius=max(12, int(radius * 0.7)),
                        fill=card_fill,
                        outline=card_outline,
                        width=max(2, int(minimum * 0.004)),
                    )
                    feature_font, feature_lines = _fit_text(
                        draw,
                        feature,
                        max_width=max(24, cell_w - 20),
                        max_height=max(24, cell_h - 16),
                        max_size=max(18, int(minimum * 0.032)),
                        min_size=12,
                        max_lines=3,
                        bold=True,
                        cjk=cjk,
                    )
                    if feature_lines:
                        line_h = int(getattr(feature_font, "size", 16) * 1.22)
                        for line_index, line in enumerate(feature_lines):
                            line_w = draw.textlength(line, font=feature_font)
                            draw.text(
                                (x + (cell_w - line_w) / 2, y + (cell_h - line_h * len(feature_lines)) // 2 + line_index * line_h),
                                line,
                                font=feature_font,
                                fill=foreground,
                            )
            else:
                gap = max(10, int(minimum * 0.018))
                row_h = max(44, (bottom - rows_top - gap * (len(features) - 1)) // len(features))
                badge_size = max(22, min(38, row_h - 12))
                for index, feature in enumerate(features):
                    row_y = rows_top + index * (row_h + gap)
                    draw.rounded_rectangle(
                        (panel_x + pad, row_y, panel_x + panel_w - pad, row_y + row_h),
                        radius=max(10, int(radius * 0.65)),
                        fill=card_fill,
                    )
                    badge_x = panel_x + pad + 12
                    badge_y = row_y + (row_h - badge_size) // 2
                    draw.ellipse(
                        (badge_x, badge_y, badge_x + badge_size, badge_y + badge_size),
                        fill=accent,
                    )
                    number_font = _font(max(12, badge_size // 2), bold=True, cjk=False)
                    number = str(index + 1)
                    number_w = draw.textlength(number, font=number_font)
                    draw.text(
                        (badge_x + (badge_size - number_w) / 2, badge_y + badge_size * 0.18),
                        number,
                        font=number_font,
                        fill=accent_foreground,
                    )
                    text_x = badge_x + badge_size + 12
                    feature_font, feature_lines = _fit_text(
                        draw,
                        feature,
                        max_width=max(24, panel_x + panel_w - pad - 10 - text_x),
                        max_height=max(24, row_h - 10),
                        max_size=max(20, int(minimum * 0.034)),
                        min_size=13,
                        max_lines=2,
                        bold=True,
                        cjk=cjk,
                    )
                    if feature_lines:
                        line_h = int(getattr(feature_font, "size", 16) * 1.22)
                        text_y = row_y + max(5, (row_h - line_h * len(feature_lines)) // 2)
                        _draw_lines(draw, (text_x, text_y), feature_lines, feature_font, foreground)
    elif presentation == "coverage":
        if headline or subtitle:
            top_h = max(84, int(height * 0.17))
            header_block(margin, margin, width - margin * 2, top_h)
        if labels:
            count = min(3, len(labels))
            gap = max(10, int(width * 0.018))
            total_w = width - margin * 2
            card_w = max(60, (total_w - gap * (count - 1)) // count)
            card_h = max(58, int(height * 0.10))
            card_y = height - margin - card_h
            for index, label in enumerate(labels[:count]):
                x = margin + index * (card_w + gap)
                draw.rounded_rectangle(
                    (x, card_y, x + card_w, card_y + card_h),
                    radius=max(12, int(radius * 0.75)),
                    fill=panel_fill,
                )
                font, lines = _fit_text(
                    draw,
                    label,
                    max_width=max(24, card_w - 24),
                    max_height=max(24, card_h - 16),
                    max_size=max(22, int(minimum * 0.044)),
                    min_size=14,
                    max_lines=2,
                    bold=True,
                    cjk=cjk,
                )
                if font and lines:
                    line_h = int(getattr(font, "size", 16) * 1.22)
                    text_y = card_y + max(4, (card_h - line_h * len(lines)) // 2)
                    for line_index, line in enumerate(lines):
                        line_w = draw.textlength(line, font=font)
                        draw.text(
                            (x + (card_w - line_w) / 2, text_y + line_index * line_h),
                            line,
                            font=font,
                            fill=foreground,
                        )
    elif presentation == "dimensions":
        top_h = max(84, int(height * 0.16))
        if headline or subtitle:
            header_block(margin, margin, width - margin * 2, top_h)
        items = list(dict.fromkeys([*dimensions, *features]))[:5]
        if items:
            panel_h = max(112, int(height * 0.20))
            box_y = height - margin - panel_h
            draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
            columns = 2 if len(items) > 2 else max(1, len(items))
            rows = (len(items) + columns - 1) // columns
            gap = max(10, int(minimum * 0.018))
            cell_w = (width - margin * 2 - inner * 2 - gap * (columns - 1)) // max(1, columns)
            cell_h = max(34, (panel_h - inner * 2 - gap * (rows - 1)) // max(1, rows))
            for index, item in enumerate(items):
                row, column = divmod(index, columns)
                x = margin + inner + column * (cell_w + gap)
                y = box_y + inner + row * (cell_h + gap)
                draw.rounded_rectangle(
                    (x, y, x + cell_w, y + cell_h),
                    radius=max(10, int(radius * 0.65)),
                    fill=card_fill,
                    outline=card_outline,
                    width=max(2, int(minimum * 0.004)),
                )
                line_w = max(6, int(cell_w * 0.12))
                draw.rounded_rectangle(
                    (x + 10, y + 9, x + 10 + line_w, y + 12),
                    radius=2,
                    fill=accent,
                )
                font, lines = _fit_text(
                    draw,
                    item,
                    max_width=max(24, cell_w - 28),
                    max_height=max(24, cell_h - 18),
                    max_size=max(18, int(minimum * 0.034)),
                    min_size=12,
                    max_lines=2,
                    bold=True,
                    cjk=cjk,
                )
                if lines:
                    line_h = int(getattr(font, "size", 16) * 1.22)
                    text_y = y + max(8, (cell_h - line_h * len(lines)) // 2)
                    for line_index, line in enumerate(lines):
                        line_width = draw.textlength(line, font=font)
                        draw.text(
                            (x + (cell_w - line_width) / 2, text_y + line_index * line_h),
                            line,
                            font=font,
                            fill=foreground,
                        )
            guide_top = margin + (top_h + 12 if headline or subtitle else 0)
            guide_bottom = box_y - max(14, margin // 2)
            if guide_bottom > guide_top + 80:
                guide_color = (*accent, 210)
                line_width = max(2, int(minimum * 0.004))
                arrow = max(7, int(minimum * 0.012))
                left_x = margin + max(14, inner // 2)
                draw.line((left_x, guide_top + arrow, left_x, guide_bottom - arrow), fill=guide_color, width=line_width)
                draw.polygon([(left_x, guide_top), (left_x - arrow, guide_top + arrow), (left_x + arrow, guide_top + arrow)], fill=accent)
                draw.polygon([(left_x, guide_bottom), (left_x - arrow, guide_bottom - arrow), (left_x + arrow, guide_bottom - arrow)], fill=accent)
                right_x = width - margin - max(14, inner // 2)
                draw.line((right_x, guide_top + arrow, right_x, guide_bottom - arrow), fill=guide_color, width=line_width)
                draw.polygon([(right_x, guide_top), (right_x - arrow, guide_top + arrow), (right_x + arrow, guide_top + arrow)], fill=accent)
                draw.polygon([(right_x, guide_bottom), (right_x - arrow, guide_bottom - arrow), (right_x + arrow, guide_bottom - arrow)], fill=accent)
    elif presentation == "social":
        top_w = min(width - margin * 2, max(int(width * 0.72), 280))
        top_h = max(82, int(height * 0.17))
        header_block(margin, margin, top_w, top_h)
        bottom_items = features[:2] + ([cta] if cta else [])
        if bottom_items:
            bottom_h = max(70, int(height * 0.12))
            box_y = height - margin - bottom_h
            draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
            gap = 12
            chip_w = max(90, (width - margin * 2 - inner * 2 - gap * (len(bottom_items) - 1)) // len(bottom_items))
            x = margin + inner
            for item in bottom_items:
                _draw_chip(
                    draw,
                    x,
                    box_y + (bottom_h - max(32, int(minimum * 0.04) * 2)) // 2,
                    item,
                    max_width=chip_w,
                    background=chip_fill if item == cta else light_chip_fill,
                    foreground=accent_foreground if item == cta else light_chip_text,
                    cjk=cjk,
                )
                x += chip_w + gap
    elif presentation == "closing":
        if headline or subtitle:
            top_h = max(84, int(height * 0.16))
            header_block(margin, margin, width - margin * 2, top_h)
        if cta or features or price:
            chips = ([price] if price and features else []) + features[:2 if price and features else 3]
            panel_h = max(126 if chips else 92, int(height * (0.24 if chips else 0.16)))
            box_y = height - margin - panel_h
            draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
            content_w = width - margin * 2 - inner * 2
            cursor = box_y + inner
            if chips:
                gap = 10
                chip_w = max(68, (content_w - gap * (len(chips) - 1)) // len(chips))
                x = margin + inner
                chip_bottom = cursor
                for item in chips:
                    chip_bottom, _ = _draw_chip(
                        draw,
                        x,
                        cursor,
                        item,
                        max_width=chip_w,
                        background=light_chip_fill,
                        foreground=light_chip_text,
                        cjk=cjk,
                    )
                    x += chip_w + gap
                cursor = max(cursor, chip_bottom) + 8
            button_h = max(38, int(minimum * 0.068))
            if cta:
                cta_size = max(17, min(30, int(minimum * 0.03)))
                cta_font = _font(cta_size, bold=True, cjk=cjk)
                button_x = margin + inner
                button_w = content_w
                if price and not chips:
                    price_font = _font(max(15, int(minimum * 0.026)), bold=True, cjk=cjk)
                    price_w = min(content_w // 2, int(draw.textlength(price, font=price_font)) + 24)
                    button_w = max(90, content_w - price_w - 12)
                    draw.text(
                        (button_x, box_y + (panel_h - getattr(price_font, "size", 16)) // 2),
                        price,
                        font=price_font,
                        fill=foreground,
                    )
                    button_x += price_w + 12
                button_y = max(cursor, box_y + panel_h - inner - button_h)
                draw.rounded_rectangle(
                    (button_x, button_y, button_x + button_w, button_y + button_h),
                    radius=button_h // 2,
                    fill=chip_fill,
                )
                cta_lines = _wrap_text(draw, cta, cta_font, max(20, button_w - 28), 1)
                if cta_lines:
                    cta_w = draw.textlength(cta_lines[0], font=cta_font)
                    draw.text(
                        (button_x + (button_w - cta_w) / 2, button_y + (button_h - cta_font.size) / 2 - 1),
                        cta_lines[0],
                        font=cta_font,
                        fill=accent_foreground,
                    )
            elif price and not chips:
                price_font = _font(max(20, int(minimum * 0.04)), bold=True, cjk=cjk)
                price_w = draw.textlength(price, font=price_font)
                draw.text(
                    (width / 2 - price_w / 2, box_y + (panel_h - getattr(price_font, "size", 20)) / 2),
                    price,
                    font=price_font,
                    fill=foreground,
                )
    else:
        panel_h = max(120, int(height * 0.29))
        panel_h = min(panel_h, int(height * 0.38), height - margin * 2)
        box_y = height - margin - panel_h
        draw.rounded_rectangle((margin, box_y, width - margin, height - margin), radius=radius, fill=panel_fill)
        content_w = width - margin * 2 - inner * 2
        cta_width = 0
        cta_font = None
        if cta:
            cta_size = max(18, min(32, int(minimum * 0.03)))
            cta_font = _font(cta_size, bold=True, cjk=cjk)
            cta_width = min(content_w // 3, int(draw.textlength(cta, font=cta_font)) + 48)
        text_width = content_w - (cta_width + 22 if cta_width else 0)
        cursor = box_y + inner
        left_font, left_lines = _fit_text(
            draw,
            headline,
            max_width=max(120, text_width),
            max_height=max(38, int(panel_h * 0.42)),
            max_size=max(36, int(minimum * 0.07)),
            min_size=20,
            max_lines=2,
            bold=True,
            cjk=cjk,
        )
        cursor = _draw_lines(draw, (margin + inner, cursor), left_lines, left_font, foreground)
        if subtitle:
            sub_font, sub_lines = _fit_text(
                draw,
                subtitle,
                max_width=max(120, text_width),
                max_height=max(26, box_y + panel_h - cursor - inner),
                max_size=max(20, int(minimum * 0.035)),
                min_size=14,
                max_lines=2,
                bold=False,
                cjk=cjk,
            )
            _draw_lines(draw, (margin + inner, cursor + 6), sub_lines, sub_font, foreground)
        if cta and cta_font and cta_width:
            button_h = max(44, int(cta_font.size * 1.9))
            button_x = width - margin - inner - cta_width
            button_y = box_y + (panel_h - button_h) // 2
            draw.rounded_rectangle(
                (button_x, button_y, button_x + cta_width, button_y + button_h),
                radius=button_h // 2,
                fill=chip_fill,
            )
            cta_lines = _wrap_text(draw, cta, cta_font, max(20, cta_width - 28), 1)
            if cta_lines:
                cta_w = draw.textlength(cta_lines[0], font=cta_font)
                draw.text(
                    (button_x + (cta_width - cta_w) / 2, button_y + (button_h - cta_font.size) / 2 - 1),
                    cta_lines[0],
                    font=cta_font,
                    fill=accent_foreground,
                )
        if price:
            price_font = _font(max(15, int(minimum * 0.026)), bold=True, cjk=cjk)
            draw.text((margin + inner, box_y + panel_h - inner - price_font.size), price, font=price_font, fill=foreground)

    _clear_reserved_zones(layer, rule, width, height)
    brand_assets = spec.get("brand_assets") if isinstance(spec.get("brand_assets"), dict) else {}
    if brand_assets.get("logo_id"):
        draw.rectangle(_brand_logo_zone_box(rule, width, height), fill=(0, 0, 0, 0))
    composited = Image.alpha_composite(image, layer)
    output = io.BytesIO()
    extension = (mime or "image/png").split("/")[-1]
    if extension in {"jpeg", "jpg"}:
        composited.convert("RGB").save(output, format="JPEG", quality=93, optimize=True)
    elif extension == "webp":
        composited.save(output, format="WEBP", quality=93, method=4)
    else:
        composited.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _reserved_zone_boxes(rule: dict, width: int, height: int) -> list[tuple[int, int, int, int]]:
    canvas = rule.get("reserved_canvas") if isinstance(rule.get("reserved_canvas"), list) else [1000, 1000]
    try:
        canvas_width = max(100, int(canvas[0]))
        canvas_height = max(100, int(canvas[1]))
    except (IndexError, TypeError, ValueError):
        canvas_width, canvas_height = 1000, 1000
    boxes: list[tuple[int, int, int, int]] = []
    for zone in rule.get("reserved_zones") or []:
        if not isinstance(zone, dict):
            continue
        try:
            x = int(zone.get("x", 0))
            y = int(zone.get("y", 0))
            zone_width = int(zone.get("width", 0))
            zone_height = int(zone.get("height", 0))
        except (TypeError, ValueError):
            continue
        if zone_width <= 0 or zone_height <= 0:
            continue
        left = max(0, min(width, round(x / canvas_width * width)))
        top = max(0, min(height, round(y / canvas_height * height)))
        right = max(left, min(width, round((x + zone_width) / canvas_width * width)))
        bottom = max(top, min(height, round((y + zone_height) / canvas_height * height)))
        if right - left >= 2 and bottom - top >= 2:
            boxes.append((left, top, right, bottom))
    return boxes


def _clear_reserved_zones(layer: Image.Image, rule: dict, width: int, height: int) -> None:
    if not isinstance(rule, dict):
        return
    boxes = _reserved_zone_boxes(rule, width, height)
    if not boxes:
        return
    draw = ImageDraw.Draw(layer)
    for box in boxes:
        draw.rectangle(box, fill=(0, 0, 0, 0))


def _brand_logo_zone_box(rule: dict, width: int, height: int) -> tuple[int, int, int, int]:
    canvas = rule.get("reserved_canvas") if isinstance(rule.get("reserved_canvas"), list) else [1000, 1000]
    try:
        canvas_width = max(100, int(canvas[0]))
        canvas_height = max(100, int(canvas[1]))
    except (IndexError, TypeError, ValueError):
        canvas_width, canvas_height = 1000, 1000
    target_zone = next(
        (
            zone for zone in (rule.get("reserved_zones") or [])
            if isinstance(zone, dict)
            and (
                str(zone.get("kind") or "").lower() == "logo"
                or any(token in str(zone.get("name") or "").lower() for token in ("logo", "品牌"))
            )
        ),
        None,
    )
    if target_zone:
        left = round(int(target_zone.get("x", 0)) / canvas_width * width)
        top = round(int(target_zone.get("y", 0)) / canvas_height * height)
        right = round((int(target_zone.get("x", 0)) + int(target_zone.get("width", 0))) / canvas_width * width)
        bottom = round((int(target_zone.get("y", 0)) + int(target_zone.get("height", 0))) / canvas_height * height)
    else:
        margin = max(12, round(min(width, height) * 0.04))
        zone_width = max(48, round(width * 0.18))
        zone_height = max(32, round(height * 0.10))
        right = width - margin
        left = max(0, right - zone_width)
        top = margin
        bottom = min(height, top + zone_height)
    return max(0, left), max(0, top), min(width, right), min(height, bottom)


def apply_brand_logo_bytes(
    content: bytes,
    mime: str,
    spec: dict,
    logo_bytes: bytes | None,
) -> bytes:
    if not logo_bytes or not isinstance(spec, dict):
        return content
    try:
        with Image.open(io.BytesIO(logo_bytes)) as source_logo:
            logo = ImageOps.exif_transpose(source_logo).convert("RGBA")
    except Exception:
        return content
    with Image.open(io.BytesIO(content)) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    width, height = image.size
    if width < 128 or height < 128:
        return content
    rule = spec.get("platform_rule") if isinstance(spec.get("platform_rule"), dict) else {}
    left, top, right, bottom = _brand_logo_zone_box(rule, width, height)
    box_width = max(1, right - left)
    box_height = max(1, bottom - top)
    fitted = logo.copy()
    fitted.thumbnail((max(1, int(box_width * 0.78)), max(1, int(box_height * 0.78))), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    draw.rectangle((left, top, right, bottom), fill=(0, 0, 0, 0))
    offset = ((box_width - fitted.width) // 2, (box_height - fitted.height) // 2)
    image.alpha_composite(fitted, (left + offset[0], top + offset[1]))
    output = io.BytesIO()
    extension = (mime or "image/png").split("/")[-1]
    if extension in {"jpeg", "jpg"}:
        image.convert("RGB").save(output, format="JPEG", quality=93, optimize=True)
    elif extension == "webp":
        image.save(output, format="WEBP", quality=93, method=4)
    else:
        image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def apply_overlay_bytes(
    content: bytes,
    mime: str,
    spec: dict,
    *,
    font_bytes: bytes | None = None,
) -> bytes:
    token = _ACTIVE_FONT_BYTES.set(font_bytes)
    try:
        return _apply_overlay_bytes(content, mime, spec)
    finally:
        _ACTIVE_FONT_BYTES.reset(token)
