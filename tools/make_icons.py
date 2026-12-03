"""Draws MailHub's icon (blue rounded square, white envelope) as PNGs without any packages."""
import os
import struct
import sys
import zlib

BLUE = (31, 111, 235)


def inside_round_rect(x, y, r):
    cx = min(max(x, r), 1 - r)
    cy = min(max(y, r), 1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def dist_seg(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5


def color(x, y, full_bleed):
    if not full_bleed and not inside_round_rect(x, y, 0.22):
        return None
    ex0, ey0, ex1, ey1 = 0.2, 0.29, 0.8, 0.71
    if ex0 <= x <= ex1 and ey0 <= y <= ey1:
        if dist_seg(x, y, ex0, ey0, 0.5, 0.52) < 0.03 or dist_seg(x, y, ex1, ey0, 0.5, 0.52) < 0.03:
            return BLUE
        return (255, 255, 255)
    return BLUE


def png(size, path, full_bleed=False, ss=3):
    rows = []
    for j in range(size):
        row = bytearray([0])
        for i in range(size):
            acc = [0, 0, 0, 0]
            for sj in range(ss):
                for si in range(ss):
                    c = color((i + (si + .5) / ss) / size, (j + (sj + .5) / ss) / size, full_bleed)
                    if c:
                        acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]; acc[3] += 255
            n = ss * ss
            a = acc[3] // n
            if a:
                row += bytes([acc[0] * 255 // acc[3], acc[1] * 255 // acc[3], acc[2] * 255 // acc[3], a])
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", raw) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    web = os.path.join(root, "server", "core", "web")
    png(192, os.path.join(web, "icon-192.png"))
    png(512, os.path.join(web, "icon-512.png"), ss=2)
    png(1024, os.path.join(root, "apps", "icon-source.png"), ss=1)
    png(1024, os.path.join(root, "apps", "ios", "Resources", "Assets.xcassets", "AppIcon.appiconset", "icon-1024.png"),
        full_bleed=True, ss=1)  # iOS rounds the corners itself
    print("icons written")
