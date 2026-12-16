"""The markdown example's numbers, from data/raw.csv (standard library only).

    python3 example-markdown/scripts/export.py

-> data/numbers.json    group means, their difference, samples per group, the share of samples above zero

Written with a record (shared/tools/provenance.py): edit mode's "code" on a bound number opens this script. The figure
has its own script, scripts/figures/means.py.
"""

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TALK = HERE.parent
sys.path.insert(0, str(TALK.parent / "shared" / "tools"))
from provenance import write_data  # noqa: E402

SOURCE = TALK / "data" / "raw.csv"

rows = list(csv.DictReader(SOURCE.open()))
groups = {}
for r in rows:
    groups.setdefault(r["group"], []).append(float(r["value"]))
means = {g: sum(v) / len(v) for g, v in groups.items()}
values = [v for vs in groups.values() for v in vs]

write_data(TALK / "data" / "numbers.json", {
    "n": {"per_group": min(len(v) for v in groups.values()), "groups": len(groups)},
    "mean": {g.lower(): round(m, 4) for g, m in means.items()},
    "diff": round(means["B"] - means["A"], 4),
    "frac_above": round(sum(v > 0 for v in values) / len(values), 4),
}, sources=[SOURCE])
print("wrote data/numbers.json")
