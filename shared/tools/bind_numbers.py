"""For each number typed into a talk's slides and notes, list the values in its data/ that show as exactly that text,
ranked by the words around it; then bind the ones a person chose: the typed text becomes
<span data-num="file:path" data-fmt="..."></span>, which shared/js/nums.js fills with the same text from the data file.

    python3 shared/tools/bind_numbers.py <talk>                    # list each typed number (@offset) and its candidates
    python3 shared/tools/bind_numbers.py <talk> --bind 18234=numbers:n.worms|d --bind 18890=final:r|f2
    python3 shared/tools/bind_numbers.py <talk> --json

A value is a candidate when one of nums.js's formats (d, d,, f0-f4, s1-s3, pct, pct1, pct2, x, x0-x2, p, raw) writes it
as the typed text, sign and unit included ("−0.35", "12 %", "1.5×"; a typed minus is never left outside), and the words
around the number or in the slide's title occur in the value's name: its key or parent key count twice, the file and
the rest of the path once. A value that shares no word matches by chance and is not offered.

It does not choose. Tried on four talks, the best-ranked candidate was often wrong: "speed 0.47 drops to 0.37" offers
another condition's 0.47 first, a p of 0.064 matches an unrelated value of the same size. Which value a number states is a
reading of the analysis, so a person (or Claude, reading the notes and the data files) picks; --bind then checks that
the chosen value and format show exactly the typed text and writes the span, or refuses. Many typed numbers have no
value in data/ at all: thresholds (p 0.05), and design constants (time points, settings) that need a data file that
states them, or a line in literals.txt. A number in a run of text with an HTML entity before it, or in a deck written
in markdown (slides.md: write {{file:path|fmt}} there), is listed and never edited. Undo a binding with git.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_numbers as cn  # noqa: E402

TALKS = cn.TALKS
THIN = " "
SPACES = {" ": " ", " ": " ", " ": " "}
STOP = {"the", "and", "for", "with", "from", "per", "are", "was", "were", "this", "that", "than", "into", "each",
        "about", "after", "before", "between", "one", "two", "all", "not", "its", "their", "over", "under", "data",
        "json", "value", "values", "mean", "number"}
SAFE_KEY = re.compile(r"[^\s.:|\"'<>{}]+")
MAX_ARRAY = 50          # leaves of longer arrays (a curve, a path) are not quoted on slides
FORMATS = ["d", "d,", "f0", "f1", "f2", "f3", "f4", "s1", "s2", "s3", "pct", "pct1", "pct2", "x", "x0", "x2", "p", "raw"]


def fixed(v: float, k: int) -> str:
    """JavaScript's toFixed: the exact binary value rounded half away from zero."""
    q = Decimal(v).quantize(Decimal(1).scaleb(-k), rounding=ROUND_HALF_UP)
    return format(q, "f")


def minus(s: str) -> str:
    return "−" + s[1:] if s.startswith("-") else s


def fmt(v, f: str) -> str | None:
    """shared/js/nums.js format(), for the formats tried here."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    m = cn.GRAMMAR.fullmatch(f)
    base, digits, comma = m.groups()
    k = int(digits) if digits else None
    if base == "f":
        return minus(fixed(v, 2 if k is None else k))
    if base == "s":
        return ("+" if v >= 0 else "−") + fixed(abs(v), 2 if k is None else k)
    if base == "d":
        s = str(math.floor(v + 0.5))
        return minus(re.sub(r"\B(?=(\d{3})+(?!\d))", THIN, s) if comma else s)
    if base == "pct":
        return minus(fixed(v * 100, 0 if k is None else k)) + " %"
    if base == "p":
        return "< 0.001" if v < 0.001 else fixed(v, 3) if v < 0.01 else fixed(v, 2)
    if base == "x":
        return minus(fixed(v, 1 if k is None else k)) + "×"
    if base == "raw":
        return str(int(v)) if isinstance(v, float) and v.is_integer() and abs(v) < 1e21 else str(v)
    return None


def norm(s: str) -> str:
    for a, b in SPACES.items():
        s = s.replace(a, b)
    return s


def words(text: str) -> set:
    return {w for w in re.findall(r"[a-z][a-z0-9]+", text.lower().replace("_", " ")) if len(w) >= 3 and w not in STOP}


def leaves(v, path=()):
    if isinstance(v, dict):
        for k, x in v.items():
            if not path and k == "meta":
                continue
            if isinstance(k, str) and SAFE_KEY.fullmatch(k):    # a key a data-num path can name
                yield from leaves(x, path + (k,))
    elif isinstance(v, list):
        if len(v) <= MAX_ARRAY:
            for i, x in enumerate(v):
                yield from leaves(x, path + (str(i),))
    elif isinstance(v, (int, float)) and not isinstance(v, bool) and path:
        yield ".".join(path), v


def candidates(talk: Path) -> dict:
    """{the digits a format writes: [(file spec, path, fmt, text it writes)]} over the talk's data/*.json."""
    out = {}
    for f in sorted((talk / "data").rglob("*.json")):
        if f.name in cn.SKIP_DATA or f.stat().st_size > 5_000_000:
            continue
        try:
            data = json.loads(f.read_text())
        except ValueError:
            continue
        rel = f.relative_to(talk / "data").with_suffix("").as_posix()
        for path, v in leaves(data):
            seen = set()
            for form in FORMATS:
                if form == "d," and abs(v) < 1000:
                    continue
                if form.startswith("d") and isinstance(v, float) and not v.is_integer() and form != "d,":
                    continue                                   # a fraction shown rounded is not the typed integer
                text = fmt(v, form)
                if text is None or text in seen:
                    continue
                seen.add(text)
                core = cn.NUMBER.search(norm(text).replace(" ", ""))
                if core:
                    digits = re.search(r"[0-9][0-9 .,]*[0-9]|[0-9]", norm(text)).group(0)
                    out.setdefault(digits, []).append((rel, path, form, text))
    return out


def signed(before: str) -> bool:
    """Whether the text just before a number is a sign of its own (−, +, or a hyphen not joining two words)."""
    return before[-1:] in ("−", "+") or before.endswith("-") and (len(before) < 2 or not before[-2].isalnum())


def match(source: str, item: dict, cands: dict):
    """The candidates whose text stands in the source around the typed digits: [(score, full, spec, fmt, start, end)]."""
    pos, token = item["pos"], item["token"]
    if source[pos:pos + len(token)] != token:
        return []
    ctx = words(item["context"].replace("«", " ").replace("»", " ") + " " + item.get("title", ""))
    before = norm(source[max(0, pos - 3):pos])
    found = []
    for rel, path, form, text in cands.get(token, []):
        t = norm(text)
        i = t.find(token)
        if i < 0:
            continue
        prefix, suffix = t[:i], t[i + len(token):]
        if prefix and not before.endswith(prefix):
            continue
        if norm(source[pos + len(token):pos + len(token) + len(suffix)]) != suffix:
            continue
        if not prefix and signed(before):
            continue                                                 # a typed sign would be left outside the binding
        keys = [k for k in path.split(".") if not k.lstrip("-").isdigit()]
        score = 2 * len(ctx & words(" ".join(keys[-2:]))) + len(ctx & (words(rel) | words(" ".join(keys[:-2]))))
        found.append((score, bool(prefix or suffix), f"{rel}:{path}", form, pos - len(prefix), pos + len(token) + len(suffix),
                      sum(k.lstrip("-").isdigit() for k in path.split("."))))
    found.sort(key=lambda c: (-c[0], -c[1], c[6], len(c[2])))       # context, then sign or unit, then plain paths
    return found


def run(talk: Path) -> dict:
    source, note = cn.deck_source(talk)
    scan = cn.scan(talk, source)
    cands = candidates(talk)
    rows = []
    for item in scan["typed"]:
        found = match(source, item, cands)
        rows.append({**{k: item[k] for k in ("slide", "title", "notes", "token", "context", "pos", "verbatim")},
                     "candidates": [{"num": c[2], "fmt": c[3], "context": c[0]} for c in found[:5] if c[0] > 0]})
    return {"talk": talk.name, "markdown": bool(note), "rows": rows}


def bind(talk: Path, choices: list) -> list:
    """Apply ["<offset>=file:path|fmt", ...] to index.html; every one is checked first, and nothing is written if one
    fails. Returns what was written."""
    source, note = cn.deck_source(talk)
    if note:
        raise SystemExit("a deck written in markdown: bind in slides.md by hand ({{file:path|fmt}}); nothing written")
    typed = {t["pos"]: t for t in cn.scan(talk, source)["typed"]}
    cache, edits = {}, []
    for choice in choices:
        m = re.fullmatch(r"(\d+)=([^|\s]+:[^|\s]+)\|?(\S*)", choice)
        if not m:
            raise SystemExit(f"{choice!r}: write <offset>=file:path|fmt (the offset as the list shows it)")
        pos, num, form = int(m.group(1)), m.group(2), m.group(3)
        item = typed.get(pos)
        if item is None:
            raise SystemExit(f"{choice}: no typed number starts at {pos} (the deck changed? list again)")
        if not item["verbatim"]:
            raise SystemExit(f"{choice}: an HTML entity stands before it in its text: bind it by hand")
        v, err = cn.resolve_value(talk, num, cache)
        if err:
            raise SystemExit(f"{choice}: {err}")
        if form and not cn.GRAMMAR.fullmatch(form):
            raise SystemExit(f"{choice}: unknown format {form!r}")
        shown = fmt(v, form) if form else (lambda r: r and minus(r))(fmt(v, "raw"))    # nums.js: no format, a "−"
        if shown is None:
            raise SystemExit(f"{choice}: {num} is not a number this helper formats")
        t, token = norm(shown), item["token"]
        i = t.find(token)
        before, after = norm(source[max(0, pos - 3):pos]), norm(source[pos + len(token):pos + len(token) + 3])
        if i < 0 or not before.endswith(t[:i]) or not after.startswith(t[i + len(token):]):
            raise SystemExit(f"{choice}: shows as {shown!r}; the slide has {item['context']!r}: not bound")
        if not t[:i] and signed(before):
            raise SystemExit(f"{choice}: shows as {shown!r}, without the sign typed before it ({item['context']!r}): "
                             "not bound")
        edits.append((pos - i, pos + len(token) + len(t) - i - len(token), f'<span data-num="{num}" data-fmt="{form}"></span>',
                      item))
    edits.sort(key=lambda e: -e[0])
    if any(a < edits[k - 1][1] and edits[k - 1][0] < b for k, (a, b, _, _) in enumerate(edits) if k):
        raise SystemExit("two bindings overlap: nothing written")
    for a, b, span, _ in edits:
        source = source[:a] + span + source[b:]
    (talk / "index.html").write_text(source)
    return [(item, span) for _, _, span, item in edits]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("talk")
    ap.add_argument("--bind", action="append", default=[], metavar="OFFSET=file:path|fmt",
                    help="bind the typed number at this offset (as listed) to this value; repeat for more")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    talk = (TALKS / a.talk).resolve() if not Path(a.talk).is_absolute() else Path(a.talk)
    if a.bind:
        for item, span in bind(talk, a.bind):
            print(f"bound slide {item['slide'] + 1}{' notes' if item['notes'] else ''}: {item['context']}  ->  {span}")
        print("check them on the slides; shared/tools/check_numbers.py now counts them as bound")
        return
    res = run(talk)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    some = [r for r in res["rows"] if r["candidates"]]
    print(f"bind_numbers: {res['talk']}: {len(res['rows'])} typed number(s); {len(some)} with candidates in data/, "
          f"{len(res['rows']) - len(some)} with none (thresholds, design constants, or an export that is missing)")
    for r in res["rows"]:
        where = f"slide {r['slide'] + 1}{' notes' if r['notes'] else ''}"
        flag = "" if r["verbatim"] and not res["markdown"] else "  (by hand)"
        print(f"  @{r['pos']:<7} {where:<16} {r['context']}{flag}")
        for c in r["candidates"][:3]:
            print(f"      {c['num']}|{c['fmt']}   (context {c['context']})")


if __name__ == "__main__":
    main()
