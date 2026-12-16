"""Write the example talk's data files (simulated numbers, fixed seed; standard library only).

    python3 example-talk/scripts/export_example.py

-> example-talk/data/bars.json    a measured value per condition, with a mean and a 95% interval (for the chart slide)
-> example-talk/data/paths.json   two panels of 3-D paths for shared/js/paths3d.js

Every number the deck shows comes from these files. shared/tools/provenance.py writes each with a "meta" block: this
script, its hash, the seed, the interpreter and the commit, so a number on a slide can be traced back to the code that
made it, and shared/tools/check_numbers.py can tell when a file is stale or was edited by hand.
"""

import math
import random
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "shared" / "tools"))
from provenance import write_data  # noqa: E402

SEED = 7
OUT = HERE.parent / "data"


def bars(rng):
    conditions = [("A", 1.0), ("B", 1.6), ("C", 1.3)]
    rows = []
    for name, centre in conditions:
        values = [rng.gauss(centre, 0.4) for _ in range(12)]
        mean = statistics.fmean(values)
        half = 1.96 * statistics.stdev(values) / math.sqrt(len(values))
        rows.append({"condition": name, "n": len(values), "mean": round(mean, 3),
                     "lo": round(mean - half, 3), "hi": round(mean + half, 3),
                     "values": [round(v, 3) for v in values]})
    return {"what": "a value per condition, 12 samples each; mean and 95% interval (normal approximation)",
            "unit": "a.u.", "samples": len(rows[0]["values"]), "rows": rows}


def helix(rng, turns, rise, radius, noise, n=80):
    """One path: a helix around the vertical axis, points as [up, x, y]."""
    pts = []
    for i in range(n):
        t = i / (n - 1)
        a = 2 * math.pi * turns * t
        pts.append([round(-2 + rise * t + rng.gauss(0, noise), 3),
                    round(radius * math.cos(a) + rng.gauss(0, noise), 3),
                    round(radius * math.sin(a) + rng.gauss(0, noise), 3)])
    return pts


def mean_path(paths):
    return [[round(statistics.fmean(p[i][k] for p in paths), 3) for k in range(3)] for i in range(len(paths[0]))]


def paths(rng):
    panels = []
    for key, title, turns, radius in (("first", "Condition A", 1.0, 1.8), ("second", "Condition B", 1.5, 1.2)):
        series = {}
        for skey, rise in (("up", 4.0), ("flat", 1.0)):
            single = [helix(rng, turns, rise, radius, 0.12) for _ in range(6)]
            series[skey] = {"mean": mean_path(single), "paths": single}
        panels.append({"key": key, "title": title, "subtitle": "6 simulated paths per series", "series": series})
    return {"what": "simulated helical paths, 6 per series, and their pointwise mean",
            "panels": panels,
            "series": [{"key": "up", "label": "rising", "color": "#4FB3BF"},
                       {"key": "flat", "label": "flat", "color": "#E69F00"}],
            "axes": {"up": "height", "x": "x", "y": "y"},
            "extent": {"up": [-2.5, 2.5], "plane": 2.5, "ray": 2},
            "view": {"yaw": -0.75, "pitch": 0.35}}


def main():
    rng = random.Random(SEED)
    for name, data in (("bars.json", bars(rng)), ("paths.json", paths(rng))):
        print("wrote", write_data(OUT / name, data, seed=SEED, note="simulated: no real data"))


if __name__ == "__main__":
    main()
