import math
import struct
import zlib

S = 256
K = S / 1024
CX = CY = S / 2
R = 488 * K
HX, HY = CX - R * 0.30, CY - R * 0.38
INNER, OUTER = (79, 140, 255), (24, 22, 70)
WHITE, GLOW_C, RING_C, DOT_C = (255, 255, 255), (170, 205, 255), (190, 215, 255), (215, 232, 255)
RING_R, RING_W = 448 * K, 10 * K
HALF = 46 * K
PTS = [(300 * K, 700 * K), (300 * K, 330 * K), (512 * K, 560 * K), (724 * K, 330 * K), (724 * K, 700 * K)]
SEGS = list(zip(PTS, PTS[1:]))
DOTS = [(CX + (i - 1) * 78 * K, 810 * K, r * K) for i, r in enumerate((20, 26, 20))]


def mix(c, o, a):
    return [c[i] * (1 - a) + o[i] * a for i in range(3)]


def seg_dist(px, py, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def sample(x, y):
    d = math.hypot(x - CX, y - CY)
    if d > R:
        return None
    t = min(1.0, math.hypot(x - HX, y - HY) / (R * 1.45))
    col = [INNER[i] * (1 - t) + OUTER[i] * t for i in range(3)]
    if abs(d - RING_R) < RING_W / 2:
        col = mix(col, RING_C, 0.59)
    dm = min(seg_dist(x, y, a, b) for a, b in SEGS)
    if dm <= HALF:
        col = list(WHITE)
    elif dm < HALF + 20 * K * 4:
        col = mix(col, GLOW_C, 0.6 * math.exp(-(((dm - HALF) / 7) ** 2)))
    for dx, dy, dr in DOTS:
        if math.hypot(x - dx, y - dy) <= dr:
            col = mix(col, DOT_C, 0.92)
    return col


OFFS = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))
raw = bytearray()
for y in range(S):
    raw.append(0)
    for x in range(S):
        acc, n = [0.0, 0.0, 0.0], 0
        for ox, oy in OFFS:
            c = sample(x + ox, y + oy)
            if c:
                n += 1
                for i in range(3):
                    acc[i] += c[i]
        if n == 0:
            raw += b"\x00\x00\x00\x00"
        else:
            raw += bytes([int(acc[i] / n) for i in range(3)]) + bytes([int(255 * n / 4)])


def chunk(tag, data):
    body = tag + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


png = (b"\x89PNG\r\n\x1a\n"
       + chunk(b"IHDR", struct.pack(">IIBBBBB", S, S, 8, 6, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
       + chunk(b"IEND", b""))
open("mellisa_icon.png", "wb").write(png)
print("saved mellisa_icon.png")
