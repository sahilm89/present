"""A bar per group (its mean) with its samples as dots, from data/raw.csv.

    python3 example-markdown/scripts/figures/means.py      -> figures/means.png, recorded in figures/provenance.json

In edit mode, select the figure and press C: this script opens beside the slide (then common.py, which it imports);
change it, press Cmd+Enter, and the figure redraws in place.
"""

from common import COLOURS, RAW, TALK, groups, png, record_figure

data = groups()
means = {g: sum(v) / len(v) for g, v in data.items()}
values = [v for vs in data.values() for v in vs]

W, H, PAD = 1100, 600, 60
lo, hi = min(0.0, min(values)) - 0.1, max(values) + 0.1
y_of = lambda v: int(PAD + (hi - v) / (hi - lo) * (H - 2 * PAD))
img = [[(255, 255, 255)] * W for _ in range(H)]
names = sorted(data)
slot = (W - 2 * PAD) // len(names)
for i, g in enumerate(names):
    left, right = PAD + i * slot + slot // 4, PAD + (i + 1) * slot - slot // 4
    top, base = sorted((y_of(means[g]), y_of(0.0)))
    light = tuple(int(c + (255 - c) * 0.55) for c in COLOURS[g])
    for y in range(top, base + 1):
        for x in range(left, right):
            img[y][x] = light
    for k, v in enumerate(data[g]):                         # the samples, spread across the bar
        cx = left + (k + 1) * (right - left) // (len(data[g]) + 1)
        cy = y_of(v)
        for y in range(cy - 7, cy + 8):
            for x in range(cx - 7, cx + 8):
                if (x - cx) ** 2 + (y - cy) ** 2 <= 49 and 0 <= y < H:
                    img[y][x] = COLOURS[g]
for x in range(PAD // 2, W - PAD // 2):                     # the zero line
    for y in (y_of(0.0), y_of(0.0) + 1):
        img[y][x] = (60, 60, 60)

fig = TALK / "figures" / "means.png"
png(fig, W, H, img)
record_figure(fig, sources=[RAW])
print("wrote figures/means.png")
