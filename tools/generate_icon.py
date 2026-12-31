from __future__ import annotations

import io
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "windows" if sys.platform == "win32" else "offscreen"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from yixuan.theme import make_app_icon  # noqa: E402

SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def pixmap_png(icon, size: int) -> bytes:
    pixmap = icon.pixmap(size, size)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not pixmap.save(buffer, "PNG"):
        raise RuntimeError(f"failed to render {size}px icon")
    return bytes(buffer.data())


def main() -> int:
    QGuiApplication([])
    icon = make_app_icon()
    images = []
    for size in SIZES:
        with Image.open(io.BytesIO(pixmap_png(icon, size))) as image:
            images.append(image.convert("RGBA").copy())

    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    png_path = assets / "app.png"
    ico_path = assets / "app.ico"
    images[-1].save(png_path, format="PNG", optimize=True)
    images[-1].save(
        ico_path,
        format="ICO",
        sizes=[(size, size) for size in SIZES],
        append_images=images[:-1],
    )

    with Image.open(ico_path) as saved:
        actual = sorted(saved.ico.sizes())
    expected = sorted((size, size) for size in SIZES)
    if actual != expected:
        raise RuntimeError(f"ICO size mismatch: expected {expected}, got {actual}")
    print(f"generated {ico_path} sizes={actual}")
    print(f"generated {png_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())