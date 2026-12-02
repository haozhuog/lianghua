# -*- coding: utf-8 -*-
"""生成 packaging/量化面板.ico（多尺寸，不依赖外部素材）。

用法：python packaging/make_icon.py
"""
import os
import sys

from PIL import Image, ImageDraw


def _configure_stdio():
    """Windows 管道/重定向时默认是 cp1252/cp936，中文日志会 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_configure_stdio()

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "量化面板.ico")
SIZE = 256


def make_icon():
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 深色圆角底板
    d.rounded_rectangle((8, 8, 248, 248), radius=52,
                        fill=(11, 18, 32, 255), outline=(30, 64, 100, 255), width=4)

    # 网格
    for y in (78, 128, 178):
        d.line((36, y, 220, y), fill=(24, 39, 63, 255), width=2)

    # K 线：绿涨红跌
    candles = [
        (58, 120, 176, (34, 197, 94, 255)),
        (88, 96, 158, (34, 197, 94, 255)),
        (118, 132, 190, (239, 68, 68, 255)),
        (148, 72, 140, (34, 197, 94, 255)),
        (178, 92, 160, (34, 197, 94, 255)),
        (208, 52, 124, (34, 197, 94, 255)),
    ]
    for x, top, bottom, color in candles:
        d.line((x, max(20, top - 12), x, min(236, bottom + 12)), fill=color, width=4)
        d.rounded_rectangle((x - 9, top, x + 9, bottom), radius=3, fill=color)

    # 上升趋势线
    points = [(38, 188), (78, 168), (108, 172), (138, 136), (168, 144), (198, 104), (224, 86)]
    d.line(points, fill=(34, 211, 238, 255), width=7, joint="curve")
    for px, py in points:
        d.ellipse((px - 5, py - 5, px + 5, py + 5), fill=(224, 242, 254, 255))

    img.save(ICON, format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"✅ {ICON} ({os.path.getsize(ICON)} bytes)")


if __name__ == "__main__":
    make_icon()
