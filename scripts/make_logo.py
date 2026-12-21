"""Build the UniLoad Pro logo (icon + "UniLoad Pro" wordmark) into brand/logo.

The wordmark is set in Manrope (brand/fonts, SIL OFL 1.1) and converted to outlines, so the
SVG files look the same everywhere without the font installed. Run again after changing the
icon or the colours below:
    .venv\\Scripts\\python.exe scripts\\make_logo.py
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QRectF  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
ICON_SVG: Final[Path] = PROJECT_ROOT / "uniload_ui" / "assets" / "icon.svg"
FONT_FILE: Final[Path] = PROJECT_ROOT / "brand" / "fonts" / "Manrope-VariableFont_wght.ttf"
OUT_DIR: Final[Path] = PROJECT_ROOT / "brand" / "logo"

FONT_PX: Final[float] = 100.0
WEIGHT_NAME: Final[int] = 800  # "UniLoad"
WEIGHT_PRO: Final[int] = 500  # "Pro"
TRACKING: Final[float] = -1.5  # px between letters at 100 px: a tighter, logo-like set
PNG_SCALE: Final[int] = 2


@dataclass(frozen=True)
class Colors:
    name: str
    pro: str


# Light backgrounds: near-black slate and a deeper emerald that keeps 4.5:1 contrast on white
ON_LIGHT: Final[Colors] = Colors(name="#0F172A", pro="#047857")
ON_DARK: Final[Colors] = Colors(name="#F8FAFC", pro="#34D399")


def load_family() -> str:
    font_id = QFontDatabase.addApplicationFont(str(FONT_FILE))
    families = QFontDatabase.applicationFontFamilies(font_id)
    if not families:
        raise RuntimeError(f"Cannot load {FONT_FILE}")
    return families[0]


def make_font(family: str, weight: int) -> QFont:
    font = QFont(family)
    font.setPixelSize(int(FONT_PX))
    font.setVariableAxis(QFont.Tag("wght"), float(weight))
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, TRACKING)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def path_to_svg(path: QPainterPath, dx: float, dy: float) -> str:
    """Turn a QPainterPath into SVG path data, shifted by (dx, dy)."""
    parts: list[str] = []
    i = 0
    while i < path.elementCount():
        e = path.elementAt(i)
        x, y = e.x + dx, e.y + dy
        if e.type == QPainterPath.ElementType.MoveToElement:
            parts.append(f"M{x:.2f} {y:.2f}")
        elif e.type == QPainterPath.ElementType.LineToElement:
            parts.append(f"L{x:.2f} {y:.2f}")
        elif e.type == QPainterPath.ElementType.CurveToElement:
            c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
            control2 = f"{c2.x + dx:.2f} {c2.y + dy:.2f}"
            parts.append(f"C{x:.2f} {y:.2f} {control2} {end.x + dx:.2f} {end.y + dy:.2f}")
            i += 2
        i += 1
    return "".join(parts) + "Z"


def icon_body() -> str:
    """The icon's SVG content without the outer <svg> element and comments."""
    text = ICON_SVG.read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    inner = text.split(">", 1)[1].rsplit("</svg>", 1)[0]
    return inner.strip()


@dataclass(frozen=True)
class Wordmark:
    name_path: QPainterPath
    pro_path: QPainterPath
    width: float
    cap_top: float  # y of the capital letters' top, baseline at 0
    descent: float


def build_wordmark(family: str) -> Wordmark:
    name_font, pro_font = make_font(family, WEIGHT_NAME), make_font(family, WEIGHT_PRO)
    name_path, pro_path = QPainterPath(), QPainterPath()
    name_path.addText(0, 0, name_font, "UniLoad")
    space = QFontMetricsF(pro_font).horizontalAdvance(" ") * 0.9
    pro_x = name_path.boundingRect().right() + space
    pro_path.addText(pro_x, 0, pro_font, "Pro")
    metrics = QFontMetricsF(name_font)
    return Wordmark(
        name_path=name_path,
        pro_path=pro_path,
        width=pro_path.boundingRect().right(),
        cap_top=-metrics.capHeight(),
        descent=max(name_path.boundingRect().bottom(), pro_path.boundingRect().bottom()),
    )


def text_group(mark: Wordmark, colors: Colors, dx: float, dy: float) -> str:
    # Variable-font glyphs are built from overlapping contours: only "nonzero" fills them whole
    rule = "nonzero"
    return (
        f'<path fill="{colors.name}" fill-rule="{rule}" d="{path_to_svg(mark.name_path, dx, dy)}"/>'
        f'<path fill="{colors.pro}" fill-rule="{rule}" d="{path_to_svg(mark.pro_path, dx, dy)}"/>'
    )


def horizontal(mark: Wordmark, colors: Colors) -> str:
    cap = -mark.cap_top
    icon = round(cap * 1.75)
    gap = round(cap * 0.42)
    pad = round(cap * 0.12)
    height = icon + 2 * pad
    baseline = pad + (icon + cap) / 2  # capitals centred on the icon
    width = pad + icon + gap + mark.width + pad
    return svg_document(
        width,
        height,
        placed_icon(pad, pad, icon) + text_group(mark, colors, pad + icon + gap, baseline),
    )


def stacked(mark: Wordmark, colors: Colors) -> str:
    cap = -mark.cap_top
    icon = round(cap * 2.6)
    pad = round(cap * 0.2)
    gap = round(cap * 0.45)
    width = max(icon, mark.width) + 2 * pad
    baseline = pad + icon + gap + cap
    height = baseline + mark.descent + pad
    return svg_document(
        width,
        height,
        placed_icon((width - icon) / 2, pad, icon)
        + text_group(mark, colors, (width - mark.width) / 2, baseline),
    )


def placed_icon(x: float, y: float, size: float) -> str:
    """The icon (drawn on a 100 x 100 grid) moved to (x, y) and scaled to size.

    A transformed group, not a nested <svg>: Qt's SVG renderer and many tools ignore those.
    """
    return f'<g transform="translate({x:.2f} {y:.2f}) scale({size / 100:.4f})">{icon_body()}</g>'


def svg_document(width: float, height: float, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.2f} {height:.2f}">'
        "<title>UniLoad Pro</title>"
        f"{body}</svg>\n"
    )


def save(name: str, svg: str) -> None:
    (OUT_DIR / f"{name}.svg").write_text(svg, encoding="utf-8")
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    size = renderer.defaultSize() * PNG_SCALE
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size.width(), size.height()))
    painter.end()
    image.save(str(OUT_DIR / f"{name}.png"))


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    del app
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    mark = build_wordmark(load_family())
    save("uniload_logo_horizontal_on_light", horizontal(mark, ON_LIGHT))
    save("uniload_logo_horizontal_on_dark", horizontal(mark, ON_DARK))
    save("uniload_logo_stacked_on_light", stacked(mark, ON_LIGHT))
    save("uniload_logo_stacked_on_dark", stacked(mark, ON_DARK))
    print(f"Logo written to {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
