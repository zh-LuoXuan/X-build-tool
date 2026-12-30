#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 X-build-tool 品牌图标（SVG + PNG + 多尺寸 ICO，纯 Python 标准库）。

用途：
    - 前端 favicon：webui/assets/app-icon.svg / app-icon.ico / app-icon.png
    - 打包 exe / 安装包图标：build_exe_web.ps1 传 --icon 与 Inno SetupIconFile

图标设计：蓝色渐变圆角方块 + 白色 X + 右上角黄色圆点（X-build-tool 品牌）。\n
修改配色/形状时改本文件常量后重新运行：
    python tools/make_icon.py
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "webui" / "assets"

# 64x64 设计坐标系下的形状参数（与 app-icon.svg 保持一致）
SIZE = 64.0
RECT_X0, RECT_Y0, RECT_X1, RECT_Y1, RECT_R = 2.0, 2.0, 62.0, 62.0, 14.0
X_HALF_WIDTH = 4.0          # X 两笔半宽（总宽 8）
X_SEGMENTS = ((18.0, 18.0, 46.0, 46.0), (46.0, 18.0, 18.0, 46.0))
DOT_CX, DOT_CY, DOT_R = 49.5, 13.5, 4.2
BG_TOP_LEFT = (37, 99, 235)     # #2563eb
BG_BOTTOM_RIGHT = (30, 58, 138)  # #1e3a8a
FG_WHITE = (255, 255, 255)
FG_YELLOW = (251, 191, 36)      # #fbbf24

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _rounded_rect_contains(x: float, y: float) -> bool:
    if not (RECT_X0 <= x <= RECT_X1 and RECT_Y0 <= y <= RECT_Y1):
        return False
    cx = min(max(x, RECT_X0 + RECT_R), RECT_X1 - RECT_R)
    cy = min(max(y, RECT_Y0 + RECT_R), RECT_Y1 - RECT_R)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= RECT_R * RECT_R + 1e-9


def _distance_to_segment(px: float, py: float, x1: float, y1: float,
                         x2: float, y2: float) -> float:
    vx, vy = x2 - x1, y2 - y1
    length_sq = vx * vx + vy * vy
    t = 0.0 if length_sq == 0 else _clamp(((px - x1) * vx + (py - y1) * vy) / length_sq)
    qx, qy = x1 + t * vx, y1 + t * vy
    return math.hypot(px - qx, py - qy)


def _sample(x: float, y: float) -> tuple[int, int, int, int]:
    """在 64x64 设计坐标中采样一个点，返回 RGBA（非预乘）。"""
    if not _rounded_rect_contains(x, y):
        return (0, 0, 0, 0)
    # 背景斜向渐变（从左上到右下）
    t = _clamp(((x - RECT_X0) + (y - RECT_Y0)) / ((RECT_X1 - RECT_X0) + (RECT_Y1 - RECT_Y0)))
    r = round(BG_TOP_LEFT[0] + (BG_BOTTOM_RIGHT[0] - BG_TOP_LEFT[0]) * t)
    g = round(BG_TOP_LEFT[1] + (BG_BOTTOM_RIGHT[1] - BG_TOP_LEFT[1]) * t)
    b = round(BG_TOP_LEFT[2] + (BG_BOTTOM_RIGHT[2] - BG_TOP_LEFT[2]) * t)
    # 黄色圆点
    if math.hypot(x - DOT_CX, y - DOT_CY) <= DOT_R:
        r, g, b = FG_YELLOW
    # 白色 X 两笔（圆头线段）
    for x1, y1, x2, y2 in X_SEGMENTS:
        if _distance_to_segment(x, y, x1, y1, x2, y2) <= X_HALF_WIDTH:
            r, g, b = FG_WHITE
            break
    return (r, g, b, 255)


def _render_rgba(size: int, samples: int = 4) -> bytearray:
    """按目标像素尺寸做 samples x samples 超采样，返回 RGBA 像素（行优先）。"""
    data = bytearray(size * size * 4)
    scale = SIZE / size
    sub = 1.0 / samples
    for py in range(size):
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(samples):
                for sx in range(samples):
                    x = (px + (sx + 0.5) * sub) * scale
                    y = (py + (sy + 0.5) * sub) * scale
                    r, g, b, a = _sample(x, y)
                    if a:
                        alpha = a / 255.0
                        acc[0] += r * alpha
                        acc[1] += g * alpha
                        acc[2] += b * alpha
                        acc[3] += alpha
            total = samples * samples
            alpha = acc[3] / total
            if alpha <= 0.0:
                continue
            index = (py * size + px) * 4
            data[index] = round(acc[0] / acc[3])
            data[index + 1] = round(acc[1] / acc[3])
            data[index + 2] = round(acc[2] / acc[3])
            data[index + 3] = round(alpha * 255)
    return data


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def _png_bytes(size: int, rgba: bytes) -> bytes:
    raw = bytearray()
    stride = size * 4
    for row in range(size):
        raw.append(0)  # filter type 0
        raw.extend(rgba[row * stride:(row + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + _png_chunk(b"IEND", b""))


def _ico_dib(size: int, rgba: bytes, mask_row_bytes: int) -> bytes:
    """32bpp BGRA DIB 帧（bottom-up）+ 1bpp AND mask；兼容 PyInstaller/Inno/Explorer。"""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4, 0, 0, 0, 0)
    pixels = bytearray()
    mask = bytearray()
    for row in range(size - 1, -1, -1):
        line = bytearray()
        mask_bits = 0
        mask_bytes = bytearray()
        for col in range(size):
            idx = (row * size + col) * 4
            r, g, b, a = rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3]
            line.extend((b, g, r, a))
            if a < 128:
                mask_bits |= 1 << (7 - (col % 8))
            if col % 8 == 7 or col == size - 1:
                mask_bytes.append(mask_bits)
                mask_bits = 0
        pixels.extend(line)
        mask.extend(mask_bytes)
        if len(mask_bytes) < mask_row_bytes:
            mask.extend(b"\x00" * (mask_row_bytes - len(mask_bytes)))
    return header + bytes(pixels) + bytes(mask)


def _ico_bytes(images: list[tuple[int, bytes]]) -> bytes:
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    directory = bytearray()
    offset = 6 + 16 * count
    for size, payload in images:
        width = 0 if size >= 256 else size
        height = 0 if size >= 256 else size
        directory.extend(struct.pack("<BBBBHHII", width, height, 0, 0, 1, 32,
                                     len(payload), offset))
        offset += len(payload)
    return header + bytes(directory) + b"".join(payload for _, payload in images)


def _svg_text() -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!-- X-build-tool 品牌图标（由 tools/make_icon.py 生成，改设计请改脚本后重新生成） -->
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <defs>
    <linearGradient id="xbt-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#{BG_TOP_LEFT[0]:02x}{BG_TOP_LEFT[1]:02x}{BG_TOP_LEFT[2]:02x}"/>
      <stop offset="1" stop-color="#{BG_BOTTOM_RIGHT[0]:02x}{BG_BOTTOM_RIGHT[1]:02x}{BG_BOTTOM_RIGHT[2]:02x}"/>
    </linearGradient>
  </defs>
  <rect x="{RECT_X0:g}" y="{RECT_Y0:g}" width="{RECT_X1 - RECT_X0:g}" height="{RECT_Y1 - RECT_Y0:g}" rx="{RECT_R:g}" fill="url(#xbt-bg)"/>
  <path d="M{X_SEGMENTS[0][0]:g} {X_SEGMENTS[0][1]:g} L{X_SEGMENTS[0][2]:g} {X_SEGMENTS[0][3]:g}" fill="none" stroke="#ffffff" stroke-width="{X_HALF_WIDTH * 2:g}" stroke-linecap="round"/>
  <path d="M{X_SEGMENTS[1][0]:g} {X_SEGMENTS[1][1]:g} L{X_SEGMENTS[1][2]:g} {X_SEGMENTS[1][3]:g}" fill="none" stroke="#ffffff" stroke-width="{X_HALF_WIDTH * 2:g}" stroke-linecap="round"/>
  <circle cx="{DOT_CX:g}" cy="{DOT_CY:g}" r="{DOT_R:g}" fill="#{FG_YELLOW[0]:02x}{FG_YELLOW[1]:02x}{FG_YELLOW[2]:02x}"/>
</svg>
'''


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "app-icon.svg").write_text(_svg_text(), encoding="utf-8")
    rendered = {size: _render_rgba(size) for size in ICON_SIZES}
    (OUT_DIR / "app-icon.png").write_bytes(_png_bytes(256, rendered[256]))
    images: list[tuple[int, bytes]] = []
    for size in ICON_SIZES:
        rgba = rendered[size]
        mask_row_bytes = ((size + 31) // 32) * 4
        images.append((size, _ico_dib(size, rgba, mask_row_bytes)))
    (OUT_DIR / "app-icon.ico").write_bytes(_ico_bytes(images))
    print(f"已生成：{OUT_DIR / 'app-icon.svg'}")
    print(f"已生成：{OUT_DIR / 'app-icon.png'}")
    print(f"已生成：{OUT_DIR / 'app-icon.ico'}（{len(ICON_SIZES)} 个尺寸）")


if __name__ == "__main__":
    main()
