"""Build the UniLoad Pro icon files from the SVG sources in uniload_ui/assets.

Writes:
  uniload_ui/assets/uniload.ico          - Windows icon (EXE, windows, taskbar, uninstaller)
  installer/wizard_small_*.png           - the icon in the top corner of the installer wizard
  installer/wizard_image_*.png           - the left-hand picture of the installer's last page

Run again after changing icon.svg or icon_small.svg:
    .venv\\Scripts\\python.exe scripts\\make_icon.py
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path
from typing import Final

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
ASSETS: Final[Path] = PROJECT_ROOT / "uniload_ui" / "assets"
INSTALLER: Final[Path] = PROJECT_ROOT / "installer"

# Sizes Windows asks for at 100-250 % scaling; up to 24 px the simplified drawing is used
ICO_SIZES: Final[tuple[int, ...]] = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SMALL_DRAWING_MAX: Final[int] = 24
# Inno Setup picks the best match for the display scaling
WIZARD_SMALL: Final[tuple[int, ...]] = (55, 64, 69, 83, 92, 110, 138)
WIZARD_IMAGE: Final[tuple[tuple[int, int], ...]] = ((164, 314), (246, 471), (328, 628))


def render(svg: Path, width: int, height: int | None = None) -> QImage:
    """Render an SVG into a transparent ARGB image of the given size."""
    image = QImage(width, height or width, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(svg)).render(painter, QRectF(0, 0, width, height or width))
    painter.end()
    return image


def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    # PySide6 stubs want bytes here, the runtime wants str
    image.save(buffer, "PNG")  # type: ignore[call-overload]
    return bytes(data.data())


def icon_image(size: int) -> QImage:
    source = "icon_small.svg" if size <= SMALL_DRAWING_MAX else "icon.svg"
    return render(ASSETS / source, size)


def write_ico(path: Path, sizes: tuple[int, ...]) -> None:
    """Write a multi-size .ico whose entries are PNG images (Windows Vista and later)."""
    images = [png_bytes(icon_image(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    for size, data in zip(sizes, images, strict=True):
        side = 0 if size >= 256 else size  # 0 means 256 in the ICO format
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(header + entries + b"".join(images))


def wizard_image(width: int, height: int) -> QImage:
    """Emerald panel with the icon, for the installer's welcome and finish pages."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, 0, height)
    gradient.setColorAt(0, QColor("#065A51"))
    gradient.setColorAt(1, QColor("#03302B"))
    painter.fillRect(0, 0, width, height, gradient)
    side = int(width * 0.62)
    QSvgRenderer(str(ASSETS / "icon.svg")).render(
        painter, QRectF((width - side) / 2, height * 0.30, side, side)
    )
    painter.end()
    return image


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    del app
    write_ico(ASSETS / "uniload.ico", ICO_SIZES)
    for size in WIZARD_SMALL:
        # An opaque white square: the wizard header is white in every Windows theme
        image = QImage(size, size, QImage.Format.Format_RGB32)
        image.fill(QColor("#FFFFFF"))
        painter = QPainter(image)
        painter.drawImage(0, 0, icon_image(size))
        painter.end()
        image.save(str(INSTALLER / f"wizard_small_{size}.png"))
    for width, height in WIZARD_IMAGE:
        wizard_image(width, height).save(str(INSTALLER / f"wizard_image_{width}.png"))
    print(f"Icon written: {ASSETS / 'uniload.ico'} ({', '.join(map(str, ICO_SIZES))} px)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
