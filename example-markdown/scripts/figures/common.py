"""What the figure scripts beside this file share (one script per figure: <name>.py writes figures/<name>.png).
Here: the folders, the group colours, reading data/raw.csv, and writing a PNG without a plotting library. A change here
changes every figure that imports it, and its record shows it stale until it is run again."""

import csv
import struct
import sys
import zlib
from pathlib import Path

TALK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TALK.parent / "shared" / "tools"))
from provenance import record_figure  # noqa: E402,F401

RAW = TALK / "data" / "raw.csv"
COLOURS = {"A": (0x2F, 0x6D, 0xB5), "B": (0xC2, 0x5B, 0x12)}   # blue and orange: apart under red-green colour blindness


def groups():
    """{group: [values]} from data/raw.csv."""
    out = {}
    for r in csv.DictReader(RAW.open()):
        out.setdefault(r["group"], []).append(float(r["value"]))
    return out


def png(path, w, h, pixels):
    """Write an RGB image (a list of rows of (r, g, b)) as a PNG."""
    raw = b"".join(b"\x00" + bytes(c for px in row for c in px) for row in pixels)
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
