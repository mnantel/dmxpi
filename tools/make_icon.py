#!/usr/bin/env python3
"""Draws the app icon (four glowing lights on black) into the Xcode asset catalog.

No image library needed: the picture is computed pixel by pixel and written as a PNG.
Run it again after changing the numbers below; the result is committed.
"""
import json
import math
import struct
import zlib
from pathlib import Path

SIZE = 1024
OUT = Path(__file__).resolve().parent.parent / "ios" / "DMXPi" / "Assets.xcassets"
LIGHTS = [((342, 342), (255, 176, 74)), ((682, 342), (58, 214, 112)),      # amber, green
          ((342, 682), (64, 140, 255)), ((682, 682), (255, 78, 170))]      # blue, magenta
RADIUS = 132


def pixel(x, y):
    shade = 1 - y / SIZE
    r, g, b = 11 + 11 * shade, 11 + 11 * shade, 15 + 14 * shade          # near-black, a touch lighter at the top
    for (cx, cy), col in LIGHTS:
        d = math.hypot(x - cx, y - cy)
        if d > RADIUS * 3.2:
            continue
        glow = .55 * math.exp(-max(d - RADIUS, 0) / (RADIUS * .42))        # the halo around the light
        edge = min(max(RADIUS + 1 - d, 0.0), 1.0)                          # 1 inside the lens, soft at its rim
        hot = math.hypot(x - (cx - RADIUS * .3), y - (cy - RADIUS * .34)) / RADIUS
        body = max(0.0, 1 - .35 * (d / RADIUS) ** 2)                       # lens: brighter in the middle
        shine = math.exp(-(hot / .42) ** 2)                                # the highlight
        for i, c in enumerate(col):
            lens = c * body + (255 - c) * shine * .9
            v = (r, g, b)[i] * (1 - edge) + lens * edge + c * glow * (1 - edge)
            if i == 0:
                r = v
            elif i == 1:
                g = v
            else:
                b = v
    return bytes(min(255, max(0, round(v))) for v in (r, g, b))


def main():
    rows = bytearray()
    for y in range(SIZE):
        rows.append(0)
        for x in range(SIZE):
            rows += pixel(x + .5, y + .5)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))
    icon = OUT / "AppIcon.appiconset"
    icon.mkdir(parents=True, exist_ok=True)
    (icon / "AppIcon.png").write_bytes(png)
    (icon / "Contents.json").write_text(json.dumps({
        "images": [{"filename": "AppIcon.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}],
        "info": {"author": "xcode", "version": 1}}, indent=2) + "\n")
    (OUT / "Contents.json").write_text(json.dumps({"info": {"author": "xcode", "version": 1}}, indent=2) + "\n")
    print("wrote", icon / "AppIcon.png", len(png), "bytes")


if __name__ == "__main__":
    main()
