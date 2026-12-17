"""Check that every number a deck shows can be traced to a file in data/ and the script that wrote it (any talk).

    python3 shared/tools/check_numbers.py <talk>              # a report; exit 1 if anything fails
    python3 shared/tools/check_numbers.py <talk> --all        # list every item, not the first few of each kind
    python3 shared/tools/check_numbers.py <talk> --json       # the same as JSON (edit mode reads it via serve.py)
    python3 shared/tools/check_numbers.py <talk> --rebuild [--python PY] [--only GLOB] [--record]
                                                              # re-run the scripts in a scratch copy and compare

What fails (the talks/CLAUDE.md rules "no numbers typed by hand" and "every quantitative claim traces to data/"):

  typed numbers   digits in slide text or speaker notes (brackets included) that are not inside a
                  <span data-num> bound to data/. Not counted: identifiers (PC1, CA1, unc-13, v3.2, 3D), years,
                  dates and times (2026-11-21, 11/21, 21 November, 21:54), references to parts (Fig. 2, Table 1),
                  text in <code>/<pre>, and anything marked as a literal: data-literal="why" on the element (or an
                  element around it), or a line of <talk>/literals.txt:
                      # a comment
                      class: tag          text inside elements with this class (section numbers, say)
                      re: \\d+ ms           a whole word matching this regular expression
                      d′ ≈ 2              this exact text, wherever it appears
  bound numbers   a data-num that names no file, no value, or a format nums.js does not know
  data files      every JSON in data/ needs a meta block naming its script (which must exist); a file whose recorded
                  hashes (shared/tools/provenance.py) no longer match is stale (its script or a source changed since)
                  or was edited by hand. A file no script wrote (a download) is recorded with provenance.py --asset.
  images          every image and video the deck shows from the talk folder needs an entry in provenance.json in its
                  folder (record_figure in the script that drew it, or provenance.py --asset), and a matching hash;
                  and its own script: one whose script also made other images the deck shows fails, unless it is named
                  after the script (scripts/figures/aib.py may make aib.png and aib_2.png, not lambda.png)

Warnings do not fail: records without hashes (written before provenance.py), sources not on this machine.

Not covered: text a script draws at run time (a d3 axis, a label from data): it comes from data or from the script,
which the file's record covers. Run with --all to see every typed number, then bind it (data-num) or mark it.

--rebuild (on request only; it can take long): copies the talk to a scratch folder, runs every script named in a
record there, in an order where a file is written before a script that reads it, and compares each output with the
talk's: JSON by its data (the meta block is the record, not the result), images by their pixels.
Nothing in the talk folder is written. Scripts run with the interpreter in their record, or --python. An output
the rerun did not write again counts as a difference.
--rebuild --record: a data file written before write_data (a meta block without hashes) whose data the rerun
made again gets the full record (provenance.adopt): hashes of the script, its sources and the talk's modules it
imports, so a later change to any of them shows as stale. Only its meta block changes.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_edit  # noqa: E402
import provenance  # noqa: E402

TALKS = Path(__file__).resolve().parents[2]
GRAMMAR = re.compile(r"(f|s|d|pct|p|x|e|raw)(\d?)(,?)")          # shared/js/nums.js, format()
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".mp4", ".webm", ".mov", ".m4v")
EXEMPT_TAGS = {"code", "pre", "kbd", "samp", "script", "style", "template", "math"}
MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
EXEMPT_SPANS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b"),                 # ISO dates
    re.compile(r"(?<![\d/])\d{1,2}/\d{1,2}(?:/\d{2,4})?(?:\s*[–-]\s*\d{1,2}(?:/\d{1,2})?)?(?![\d/])"),  # 11/21, 11/19–20
    re.compile(r"\b(?:19|20)\d{2}-\d{2}\b"),                                                 # 2026-12
    re.compile(r"\b10\.\d{4,9}/\S+"),                                                          # DOIs
    re.compile(r"\bCC[ -]BY(?:[ -](?:SA|NC|ND))*[ -]\d\.\d\b"),                                # licences
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b"),                                         # 21:54
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s|&nbsp;|\xa0)+{MONTHS}(?:\s+(?:19|20)\d{{2}})?", re.I),
    re.compile(rf"\b{MONTHS}(?:\s|\xa0)+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+(?:19|20)\d{{2}})?", re.I),
    re.compile(r"(?<![\d.])(?:1[89]|20)\d{2}[a-z]?s?(?!\d|\.\d|\s?%)"),                  # years (2026, 2019a, 1990s, 2005.)
    re.compile(r"\b(?:Figs?|Figures?|Tables?|Eqs?|Equations?|Sections?|Sect|Panels?|Box|Refs?|Movies?|Videos?|Slides?|"
               r"Steps?|Chapters?|Parts?|Appendix|Supplementary|Suppl|Extended Data Fig)\.?(?:\s|\xa0)*S?\d+[a-z]?"
               r"(?:\s*[–-]\s*S?\d+[a-z]?)?", re.I),
    re.compile(r"(?<=[A-Za-z])\d+[a-z]?\s*[–-]\s*\d+[a-z]?\b"),                          # PC3–5, AVA1–2
    # an item's name, not a quantity: pair 1, trials 7 and 8, rep 0, PC 2 (the label word comes before the number)
    re.compile(r"\b(?:pairs?|trials?|reps?|replicates?|worms?|plates?|chips?|rounds?|sessions?|groups?|columns?|rows?|"
               r"conditions?|cohorts?|batch(?:es)?|days?|PCs?|components?|channels?|cells?|animals?|neurons?|windows?|"
               r"versions?|items?|options?|models?|cases?|levels?|classes?|clusters?)(?:\s|\xa0)+\d+[a-z]?"
               r"(?:(?:\s*(?:,|and|or|to|–|-)\s*)\d+[a-z]?)*\b", re.I),
]
NUMBER = re.compile(r"[0-9]+(?:[.,][0-9]+)*")
WORD_CHARS = re.compile(r"[A-Za-z0-9_.\-−/′'’+%×µ°Α-Ωα-ω]")
UNITS = re.compile(r"(%|×|x|fold|h|hr|hrs|min|mins|s|sec|ms|µs|us|ns|d|day|days|wk|wks|mo|yr|yrs|y|Hz|kHz|MHz|"
                   r"mm|cm|m|km|µm|um|nm|mL|ml|µL|uL|L|mg|µg|ug|ng|g|kg|M|mM|µM|uM|nM|pM|°|°C|C|K|V|mV|µV|A|mA|"
                   r"nA|pA|W|mW|J|bp|kb|kbp|Mb|px|fps|dpi|k|SD|SEM)")                     # 21st, 3D, 2b: names, not quantities
SKIP_DATA = {"provenance.json", "manifest.json"}


# ---------------------------------------------------------------- reading the deck

class TextParser(deck_edit.Parser):
    """deck_edit's parser (the elements as a browser nests them), keeping each run of text with its open elements."""

    def __init__(self, source, base):
        super().__init__(source, base)
        self.runs = []

    def handle_data(self, data):
        super().handle_data(data)
        self.runs.append((self.here(), data, list(self.stack)))


def deck_source(talk: Path) -> tuple:
    """(index.html's text, note) for a talk; a markdown deck is compiled first (shared/tools/md_deck.py)."""
    if (talk / "slides.md").exists():
        import md_deck
        return md_deck.compile_talk(talk, write=False)["html"], "compiled from slides.md"
    return (talk / "index.html").read_text(), ""


def literals(talk: Path) -> dict:
    out = {"class": set(), "re": [], "text": []}
    f = talk / "literals.txt"
    if not f.exists():
        return out
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("class:"):
            out["class"].add(line[6:].strip())
        elif line.startswith("re:"):
            out["re"].append(re.compile(line[3:].strip()))
        else:
            out["text"].append(line[5:].strip() if line.startswith("text:") else line)
    return out


def classify(text: str, a: int, b: int, spans: list, allow: dict) -> str | None:
    """None if the number text[a:b] counts as a typed number, else why it does not."""
    if any(s <= a and b <= e for s, e in spans):
        return "date or reference"
    lo, hi = a, b
    while lo > 0 and WORD_CHARS.match(text[lo - 1]):
        lo -= 1
    while hi < len(text) and WORD_CHARS.match(text[hi]):
        hi += 1
    word = text[lo:hi].rstrip(".,;:'’")
    if any(r.fullmatch(word) or r.fullmatch(text[a:b]) for r in allow["re"]):
        return "literals.txt"
    if re.search(r"[A-Za-zΑ-Ωα-ω]", text[lo:a]):
        return "identifier"                                  # PC1, unc-13, v3.2, CA1, run_20260101b
    suffix = text[b:hi].rstrip(".,;:'’").lstrip("-−")
    if suffix and re.search(r"[A-Za-z]", suffix) and not UNITS.fullmatch(suffix):
        return "identifier"                                  # 3D, 2b
    return None


def scan(talk: Path, source: str) -> dict:
    deck = deck_edit.Deck(source, parser_class=TextParser)
    allow = literals(talk)
    starts = {a for a, _ in deck.spans}
    # locators as edit mode makes them: the n-th element of its slide with the same signature
    sigs, locator = {}, {}
    for el in deck.elements:
        key = (el.section, json.dumps(el.sig()))
        locator[id(el)] = (el.sig(), sigs.get(key, 0))
        sigs[key] = sigs.get(key, 0) + 1
    typed, literal, own_text = [], 0, {}
    for at, data, stack in deck.parser.runs:
        slide = next((i for i, (a, b) in enumerate(deck.spans) if a <= at < b), None)
        if slide is None:
            continue
        inner = stack[-1] if stack and stack[-1].start not in starts else None     # None: text right in the <section>
        offset = len(own_text.get(id(inner), ""))       # where this run starts in the element's own text (edit mode)
        own_text[id(inner)] = own_text.get(id(inner), "") + data
        if not re.search(r"[0-9]", data):
            continue
        notes = any(e.tag == "aside" and "notes" in e.attrs.get("class", "").split() for e in stack)
        if any("data-num" in e.attrs for e in stack) or any(e.tag in EXEMPT_TAGS for e in stack):
            continue
        marked = next((e for e in stack if "data-literal" in e.attrs), None)
        classes = {c for e in stack for c in e.attrs.get("class", "").split()}
        spans = [m.span() for r in EXEMPT_SPANS for m in r.finditer(data)]
        spans += [(m.start(), m.start() + len(t)) for t in allow["text"] for m in re.finditer(re.escape(t), data)]
        for m in NUMBER.finditer(data):
            why = classify(data, m.start(), m.end(), spans, allow)
            if why:
                continue
            if marked is not None or classes & allow["class"]:
                literal += 1
                continue
            a, b = m.span()
            context = re.sub(r"\s+", " ", data[max(0, a - 40):a] + "«" + data[a:b] + "»" + data[b:b + 40]).strip()
            item = {"slide": slide, "title": deck.title(slide), "notes": notes, "token": m.group(0), "context": context,
                    "pos": at + a,                                   # its offset in the deck's source (bind_numbers.py)
                    "verbatim": source[at:at + len(data)] == data}   # its run has no entity: the source reads as shown
            if inner is not None and not notes:
                sig, n = locator[id(inner)]
                item.update(sig=sig, n=n, offset=offset + a)
            typed.append(item)
    bound = []
    for el in deck.elements:
        if "data-num" in el.attrs:
            notes = any(e.tag == "aside" and "notes" in e.attrs.get("class", "").split()
                        for e in deck.elements if e.section == el.section and e.start < el.start
                        and e.close_start is not None and el.start < e.close_start)
            bound.append({"slide": el.section, "num": el.attrs["data-num"], "fmt": el.attrs.get("data-fmt", ""),
                          "notes": notes, "typed_inside": deck_edit.norm("".join(el.text))})
    shown = []
    for el in deck.elements:
        for attr in ("src", "poster", "data-src", "href", "xlink:href"):
            ref = el.attrs.get(attr, "")
            if ref and ref.lower().split("?")[0].endswith(IMAGE_EXT) and not ref.startswith(("data:", "http:", "https:")):
                shown.append({"slide": el.section, "ref": ref.split("?")[0].split("#")[0]})
    return {"deck": deck, "typed": typed, "literal": literal, "bound": bound, "shown": shown}


def script_refs(talk: Path) -> list:
    """Image and video paths quoted in the talk's own stylesheets and scripts (drawn at run time)."""
    out = []
    pattern = re.compile(r"""["'(]([\w./-]+\.(?:png|jpe?g|gif|svg|webp|avif|mp4|webm|mov|m4v))["')?#]""", re.I)
    selector = re.compile(r"""\[\s*[\w:-]+\s*[$*^~|]?=\s*["']$""")
    for folder in ("js", "css"):
        for f in sorted((talk / folder).rglob("*")) if (talk / folder).is_dir() else []:
            if f.suffix in (".js", ".css", ".json") and f.is_file():
                text = f.read_text(errors="replace")
                for m in pattern.finditer(text):
                    if selector.search(text, max(0, m.start() - 40), m.start() + 1):
                        continue           # [src$="x.png"] in a selector matches the end of a path; it names no file
                    out.append({"slide": None, "ref": m.group(1), "from": f.relative_to(talk).as_posix()})
    return out


# ---------------------------------------------------------------- checking

_LOADED = {}    # path -> (mtime_ns, size, parsed): the latest version of each bound file (serve.py checks often)


def load_json(p: Path):
    """A bound data file parsed (None if missing, the ValueError if it does not parse); reused until it changes."""
    try:
        st = p.stat()
    except OSError:
        return None
    hit = _LOADED.get(str(p))
    if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
        return hit[2]
    def nonstandard(word):
        raise ValueError(f"holds {word}, which a browser's JSON reader refuses (write null)")
    try:
        data = json.loads(p.read_text(encoding="utf-8"), parse_constant=nonstandard)
    except ValueError as e:
        data = e
    _LOADED[str(p)] = (st.st_mtime_ns, st.st_size, data)
    return data


def resolve_value(talk: Path, num: str, cache: dict):
    if ":" not in num:
        return None, f'"{num}" is not file:path'
    file, path = num.split(":", 1)
    rel = file if file.endswith(".json") else f"data/{file}.json"
    if rel not in cache:
        cache[rel] = load_json(talk / rel)
    data = cache[rel]
    if data is None:
        return None, f"{rel} does not exist"
    if isinstance(data, ValueError):
        return None, f"{rel} is not valid JSON" + (f": it {data}" if "holds" in str(data) else "")
    v = data
    for key in path.split("."):
        if isinstance(v, list) and key.lstrip("-").isdigit() and -len(v) <= int(key) < len(v):
            v = v[int(key)]
        elif isinstance(v, dict) and key in v:
            v = v[key]
        else:
            return None, f"{rel} has no {path}"
    if v is None or isinstance(v, (dict, list)):
        return None, f"{rel}: {path} is {'empty' if v is None else 'not a single value'}"
    return v, None


def check(talk: Path) -> dict:
    talk = talk.resolve()
    source, how = deck_source(talk)
    found = scan(talk, source)
    report = {"talk": talk.name, "deck": how or "index.html", "typed": found["typed"], "literal": found["literal"],
              "bound": [], "files": {}, "images": {}}
    cache, files_used = {}, set()
    for b in found["bound"]:
        value, problem = resolve_value(talk, b["num"], cache)
        fmt = b["fmt"]
        if not problem and fmt and not GRAMMAR.fullmatch(fmt):
            problem = f'unknown format "{fmt}" (shared/js/nums.js)'
        if not problem and fmt and fmt != "raw" and not isinstance(value, (int, float)):
            problem = f'format "{fmt}" needs a number, the value is {value!r}'
        file = b["num"].split(":", 1)[0]
        files_used.add(file if file.endswith(".json") else f"data/{file}.json")
        report["bound"].append({**b, "value": value, "problem": problem,
                                "warning": "text typed inside is replaced when the page fills it" if b["typed_inside"] else None})
    data_dir = talk / "data"
    for f in sorted(data_dir.rglob("*.json")) if data_dir.is_dir() else []:
        if f.name in SKIP_DATA or f.name.endswith(".writing"):
            continue
        rel = f.relative_to(talk).as_posix()
        asset = provenance.image_status(f, talk) if (f.parent / "provenance.json").exists() else None
        if asset and asset["entry"]:
            st = asset
        else:
            st = provenance.data_status(f, talk)
        report["files"][rel] = {"problems": st["problems"], "warnings": st["warnings"], "used": rel in files_used,
                                "record": summary(st.get("meta") or st.get("entry"))}
    for rel in sorted(files_used - set(report["files"])):
        if (talk / rel).exists():                       # a bound file outside data/
            st = provenance.data_status(talk / rel, talk)
            report["files"][rel] = {"problems": st["problems"], "warnings": st["warnings"], "used": True,
                                    "record": summary(st.get("meta"))}
    for item in found["shown"] + script_refs(talk):
        path = (talk / item["ref"]).resolve()
        if talk not in path.parents:
            continue                                    # ../shared/... and the like: not the talk's
        rel = path.relative_to(talk).as_posix()
        entry = report["images"].setdefault(rel, {"ref": item["ref"], "slides": [], "from": []})
        if item["slide"] is not None and item["slide"] not in entry["slides"]:
            entry["slides"].append(item["slide"])
        if item.get("from") and item["from"] not in entry["from"]:
            entry["from"].append(item["from"])
    made = {}                                           # script -> the images shown that it made
    for rel, entry in report["images"].items():
        path = talk / rel
        if not path.exists():
            entry.update(problems=["the file does not exist"], warnings=[], record=None)
            continue
        st = provenance.image_status(path, talk)
        entry.update(problems=st["problems"], warnings=st["warnings"], record=summary(st["entry"]))
        if st["entry"] and st["entry"].get("script"):
            made.setdefault(provenance.script_path(st["entry"]["script"], talk).resolve(), []).append(rel)
    for script, rels in made.items():
        for rel in own_script(script, rels):
            others = [Path(r).name for r in rels if r != rel]
            report["images"][rel]["problems"].append(
                f"its script {provenance.written_as(script, talk)} also makes {len(others)} other figure(s) shown "
                f"({', '.join(others[:3])}{', ...' if len(others) > 3 else ''}): give each figure its own script")
    report["counts"] = counts(report)
    report["ok"] = not any(report["counts"][k] for k in ("typed", "bound_problems", "file_problems", "image_problems"))
    return report


def own_script(script: Path, rels: list) -> list:
    """Of the images one script made, those that break "one figure, one script": none if it made one; else every one
    not named after the script (its states or variants may be: aib.png, aib_2.png, aib-click1.png from aib.py)."""
    if len(rels) < 2:
        return []
    stem = script.stem
    return [r for r in rels if not (Path(r).stem == stem or Path(r).stem.startswith((stem + "_", stem + "-")))]


def summary(record):
    if not record:
        return None
    keep = ("script", "source", "sources", "seed", "commit", "uncommitted", "written", "note")
    return {k: record[k] for k in keep if k in record}


def counts(r: dict) -> dict:
    return {
        "typed": sum(1 for t in r["typed"] if not t["notes"]), "typed_notes": sum(1 for t in r["typed"] if t["notes"]),
        "typed_slides": len({t["slide"] for t in r["typed"]}), "literal": r["literal"],
        "bound": len(r["bound"]), "bound_problems": sum(1 for b in r["bound"] if b["problem"]),
        "files": len(r["files"]), "file_problems": sum(1 for f in r["files"].values() if f["problems"]),
        "file_warnings": sum(1 for f in r["files"].values() if f["warnings"] and not f["problems"]),
        "images": len(r["images"]), "image_problems": sum(1 for i in r["images"].values() if i["problems"]),
        "image_warnings": sum(1 for i in r["images"].values() if i["warnings"] and not i["problems"]),
    }


def print_report(r: dict, everything=False, out=sys.stdout, brief=False):
    """The report as text; brief: the counts only (bundle.py and export_pdf.py), indented under their own output."""
    c = r["counts"]
    if brief:
        typed = c["typed"] + c["typed_notes"]
        parts = [f"{typed} typed number(s) ({c['typed']} on slides, {c['typed_notes']} in notes)" if typed else "",
                 f"{c['bound_problems']} of {c['bound']} bound number(s) not found" if c["bound_problems"] else "",
                 f"{c['file_problems']} of {c['files']} data file(s) failing" if c["file_problems"] else "",
                 f"{c['image_problems']} of {c['images']} image(s) without a current record" if c["image_problems"] else ""]
        parts = [x for x in parts if x]
        print(f"  numbers: {c['bound']} bound to data/, {c['files']} data files, {c['images']} images: "
              + ("ok" if not parts else "FAILED: " + "; ".join(parts) +
                 f"\n    details: python3 shared/tools/check_numbers.py {r['talk']}"), file=out)
        return
    limit = None if everything else 12
    w = lambda s="": print(s, file=out)  # noqa: E731
    w(f"check_numbers: {r['talk']} ({r['deck']})")
    typed_total = c["typed"] + c["typed_notes"]
    w(f"  typed numbers: {c['typed']} on slides, {c['typed_notes']} in notes, on {c['typed_slides']} slide(s)"
      + (f"; {c['literal']} marked as literals" if c["literal"] else ""))
    for t in r["typed"][:limit]:
        w(f"    slide {t['slide'] + 1:>3} {'notes ' if t['notes'] else 'slide '} {t['context']}")
    if limit and typed_total > limit:
        w(f"    ... {typed_total - limit} more (--all)")
    w(f"  bound numbers (data-num): {c['bound']}, {c['bound_problems']} not found")
    for b in [b for b in r["bound"] if b["problem"]][:limit]:
        w(f"    slide {b['slide'] + 1:>3}  {b['num']}: {b['problem']}")
    for b in [b for b in r["bound"] if b["warning"]][:limit]:
        w(f"    slide {b['slide'] + 1:>3}  {b['num']}: {b['warning']}")
    w(f"  data files: {c['files']}, {c['file_problems']} failing, {c['file_warnings']} with warnings")
    shown = [(k, v) for k, v in r["files"].items() if v["problems"] or (everything and v["warnings"])]
    for rel, f in shown[:limit]:
        for p in f["problems"]:
            w(f"    {rel}: {p}")
        for p in (f["warnings"] if everything else []):
            w(f"    {rel}: (warning) {p}")
    if not everything and c["file_warnings"]:
        reasons = sorted({p.split(":")[0] if " is not on this machine" not in p else "sources not on this machine"
                          for f in r["files"].values() if not f["problems"] for p in f["warnings"]})
        w(f"    warnings: {'; '.join(reasons)[:200]} (--all lists them)")
    w(f"  images and videos shown: {c['images']}, {c['image_problems']} failing (no record, a stale one, or a script "
      f"shared with other figures)")
    bad = [(k, v) for k, v in r["images"].items() if v["problems"]]
    for rel, i in bad[:limit]:
        w(f"    {rel}: {i['problems'][0]}")
    if limit and len(bad) > limit:
        w(f"    ... {len(bad) - limit} more (--all)")
    if any("no record" in i["problems"][0] for _, i in bad):
        w("    record each: record_figure(path, sources=[...]) in the script that draws it (shared/tools/provenance.py),\n"
          "    or for a photograph or a published figure: python3 shared/tools/provenance.py --asset <file> --source \"...\"")
    failed = [f"{typed_total} typed number(s)" if typed_total else "",
              f"{c['bound_problems']} bound number(s) not found" if c["bound_problems"] else "",
              f"{c['file_problems']} data file(s)" if c["file_problems"] else "",
              f"{c['image_problems']} image(s)" if c["image_problems"] else ""]
    failed = [f for f in failed if f]
    w("  FAILED: " + ", ".join(failed) if failed else "  ok: every number shown traces to data/ and its script")


# ---------------------------------------------------------------- --rebuild

def png_pixels(path: Path):
    """The decompressed image data of a PNG (its filtered scanlines) and its header, or None; text chunks ignored."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    i, ihdr, idat = 8, None, b""
    while i < len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        if kind == b"IHDR":
            ihdr = body
        elif kind == b"IDAT":
            idat += body
        i += 12 + n
    try:
        return ihdr, unfilter(zlib.decompress(idat), ihdr)
    except (zlib.error, ValueError):
        return ihdr, zlib.decompress(idat)


def unfilter(raw: bytes, ihdr: bytes) -> bytes:
    width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", ihdr)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    bpp = max(1, channels * depth // 8)
    stride = (width * channels * depth + 7) // 8
    if interlace:
        raise ValueError("interlaced")
    out, prev, pos = bytearray(), bytearray(stride), 0
    for _ in range(height):
        f = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += line
        prev = line
    return bytes(out)


def body_of(data):
    """A data file without its record: what the rerun must reproduce."""
    return {k: v for k, v in data.items() if k != "meta"} if isinstance(data, dict) else data


def json_diff(a, b, path="", out=None, limit=6):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}.{k}: {'added' if k not in a else 'gone'}")
            else:
                json_diff(a[k], b[k], f"{path}.{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            json_diff(x, y, f"{path}.{i}", out, limit)
    elif a != b:
        out.append(f"{path or '.'}: {json.dumps(a)[:60]} -> {json.dumps(b)[:60]}")
    return out


REL_TOL = 1e-12     # a rerun may sum in another order (threads, BLAS): the last digits of a float can change,
ABS_TOL = 1e-15     # and a value that is zero up to rounding (1e-17) can come out as 0


def close(a, b) -> bool:
    """Equal, except that numbers may differ in their last digits (relative REL_TOL)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, (int, float)) and not isinstance(b, bool) or \
            isinstance(b, float) and isinstance(a, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL) or (math.isnan(a) and math.isnan(b))
    return a == b


def same_output(old: Path, new: Path) -> tuple:
    if not new.exists():
        return False, "not written by the rerun"
    if old.suffix == ".json":
        try:
            ja, jb = json.loads(old.read_text()), json.loads(new.read_text())
        except ValueError:
            return old.read_bytes() == new.read_bytes(), "bytes differ"
        a, b = body_of(ja), body_of(jb)
        seeds = [(x.get("meta") or {}).get("seed") if isinstance(x, dict) else None for x in (ja, jb)]
        note = f" (the seed was {seeds[0]}, the rerun's is {seeds[1]})" if seeds[0] != seeds[1] else ""
        if a == b:
            return True, ""
        if close(a, b):
            return True, (f"numbers equal to {-int(math.log10(REL_TOL))} significant digits (or both below "
                          f"{ABS_TOL:g}), not bit for bit")
        return False, "; ".join(json_diff(a, b)) + note
    if old.suffix.lower() == ".png":
        pa, pb = png_pixels(old), png_pixels(new)
        if pa and pb:
            return (pa == pb), ("" if pa == pb else "same size, pixels differ" if pa[0] == pb[0] else "size differs")
    return old.read_bytes() == new.read_bytes(), "bytes differ"


def jobs_of(talk: Path) -> dict:
    """{(script, args, cwd): {"outputs": [...], "sources": [...], "python": ...}} from every record in the talk."""
    jobs = {}

    def add(rel, rec):
        if not rec or not rec.get("script"):
            return
        run = rec.get("run") if isinstance(rec.get("run"), dict) else {}      # older records: none, or a note as text
        path, written_args = provenance.split_script(rec["script"])           # older records: "x.py --merge"
        full = provenance.resolve(path, talk)
        try:
            script = full.resolve().relative_to(talk.resolve()).as_posix()
        except ValueError:
            script = str(full)                                                # outside the talk: not rerun
        key = (script, tuple(run["args"] if "args" in run else written_args), run.get("cwd", "."))
        job = jobs.setdefault(key, {"outputs": [], "sources": set(), "python": rec.get("python"), "runner": rec.get("runner"),
                                    "legacy": not isinstance(rec.get("run"), dict)})
        job["outputs"].append(rel)
        for src in rec.get("sources") or []:                                  # from the talk folder when inside it
            if isinstance(src, str):
                p = provenance.resolve(src, talk)
                try:
                    src = os.path.normpath(p).replace(os.sep, "/") if not p.exists() else \
                        p.resolve().relative_to(talk.resolve()).as_posix()
                except ValueError:
                    pass
                job["sources"].add(src)

    for f in sorted(talk.rglob("*.json")):
        if any(part in ("review", "node_modules", ".git") or part.endswith(("-standalone", "-slides"))
               for part in f.relative_to(talk).parts):
            continue
        if f.name == "provenance.json":
            for name, rec in json.loads(f.read_text()).items():
                add((f.parent / name).relative_to(talk).as_posix(), rec)
        elif f.name not in SKIP_DATA:
            try:
                data = json.loads(f.read_text())
            except ValueError:
                continue
            if isinstance(data, dict) and isinstance(data.get("meta"), dict):
                add(f.relative_to(talk).as_posix(), data["meta"])
    return jobs


def order(jobs: dict) -> list:
    keys = list(jobs)
    made_by = {o: k for k in keys for o in jobs[k]["outputs"]}
    done, out = set(), []

    def visit(k, trail=()):
        if k in done or k in trail:
            return
        for s in jobs[k]["sources"]:
            if s in made_by and made_by[s] != k:
                visit(made_by[s], trail + (k,))
        done.add(k)
        out.append(k)

    for k in keys:
        visit(k)
    return out


def rebuild(talk: Path, python=None, only=None, timeout=3600, record=False) -> int:
    """Rerun every script named in a record in a scratch copy and compare its outputs with the talk's. With record,
    a data file written before write_data (a meta block without hashes) whose data the rerun made again gets the full
    record (provenance.adopt); nothing else in the talk is written."""
    talk = talk.resolve()
    jobs = jobs_of(talk)
    if only:
        jobs = {k: v for k, v in jobs.items() if fnmatch.fnmatch(k[0], only)}
    if not jobs:
        print("rebuild: no records name a script (data files need a meta block; images an entry in provenance.json)")
        return 1
    scratch = Path(tempfile.mkdtemp(prefix=f"rebuild-{talk.name}-"))
    copy = scratch / "talks" / talk.name
    skip = shutil.ignore_patterns(".git", "review", "node_modules", "__pycache__", "*.writing", "*.saving")
    print(f"rebuild: copying {talk.name} to {copy} ...")
    shutil.copytree(talk, copy, ignore=skip, symlinks=True)
    shutil.copytree(TALKS / "shared", scratch / "talks" / "shared", ignore=shutil.ignore_patterns("vendor", "__pycache__"))
    (scratch / "talks" / "shared" / "vendor").symlink_to(TALKS / "shared" / "vendor")   # read by scripts (a QR encoder)
    status, rows, adopted = 0, [], []
    for key in order(jobs):
        script, args, cwd = key
        job = jobs[key]
        if Path(script).is_absolute():       # its script is not in the talk: rerunning it would write outside the copy
            print(f"  not running {script}: it is outside the talk")
            rows += [(out, False, f"its script is outside the talk ({script}): not rerun") for out in sorted(job["outputs"])]
            continue
        if job.get("runner"):                                   # a script in another language (node, swift)
            interp = shutil.which(job["runner"]) or job["runner"]
        else:
            interp = python or (os.path.expanduser(job["python"]) if job["python"] and
                                Path(os.path.expanduser(job["python"])).exists() else sys.executable)
        cmd = [interp, str(copy / script), *args]
        where = copy / cwd if cwd != "." else copy
        if cwd != "." and not Path(cwd).is_absolute() and not where.exists():
            where = copy
        stamp = lambda out: (copy / out).stat().st_mtime_ns if (copy / out).exists() else None
        before = {out: stamp(out) for out in job["outputs"]}      # the copy holds the talk's files: a rerun must rewrite
        t0 = time.time()
        print(f"  running {script} {' '.join(args)}".rstrip() + (" (no run record: from the talk folder)" if job["legacy"] else ""))
        try:
            done = subprocess.run(cmd, cwd=where, capture_output=True, text=True, timeout=timeout,
                                  env={**os.environ, "PYTHONHASHSEED": "0", "MPLBACKEND": "Agg"})
            ok, tail = done.returncode == 0, (done.stderr or done.stdout).strip().splitlines()[-4:]
        except subprocess.TimeoutExpired:
            ok, tail = False, [f"timed out after {timeout} s"]
        print(f"    {'ran' if ok else 'FAILED'} in {time.time() - t0:.0f} s" + ("" if ok else ":\n      " + "\n      ".join(tail)))
        for out in sorted(job["outputs"]):
            if not ok:
                rows.append((out, False, "its script failed"))
                continue
            if before[out] is not None and stamp(out) == before[out]:
                rows.append((out, False, "the rerun did not write it"))
                continue
            same, why = same_output(talk / out, copy / out)
            rows.append((out, same, why))
            if record and same and out.endswith(".json") and not out.endswith("provenance.json"):
                adopted.append((out, script, args, cwd, interp))
    if adopted:
        print("  records:")
        for out, script, args, cwd, interp in adopted:
            meta, _ = provenance.read_meta(talk / out)
            if not isinstance(meta, dict) or meta.get("sha256"):
                continue                                             # a full record already
            if provenance.sha256_path(talk / script) != provenance.sha256_path(copy / script):
                print(f"    not recorded  {out}  (its script changed during the rebuild)")
                continue
            rerun, _ = provenance.read_meta(copy / out)
            if isinstance(rerun, dict):                     # paths the rerun wrote name the copy: name the talk
                text = json.dumps(rerun, ensure_ascii=False)
                for c in sorted({str(copy), str(copy.resolve())}, key=len, reverse=True):
                    text = text.replace(c, str(talk))
                rerun = json.loads(text)
            provenance.adopt(talk / out, talk / script, args, cwd, interp, rerun_meta=rerun)
            print(f"    recorded      {out}")
    print("  outputs:")
    for out, same, why in rows:
        print(f"    {'same   ' if same else 'DIFFERS'}  {out}" + (f"  ({why})" if why else ""))
        status |= not same
    if status:
        print(f"rebuild: differences; the rerun's files are in {copy} (delete it when done)")
    else:
        shutil.rmtree(scratch, ignore_errors=True)
        print(f"rebuild: all {len(rows)} output(s) reproduced")
    return status


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("talk")
    ap.add_argument("--all", action="store_true", help="list every item")
    ap.add_argument("--json", action="store_true", help="the report as JSON")
    ap.add_argument("--rebuild", action="store_true", help="re-run the scripts in a scratch copy and compare")
    ap.add_argument("--python", help="interpreter for --rebuild (default: the one each record names, else this one)")
    ap.add_argument("--only", metavar="GLOB", help="--rebuild only the scripts matching this (e.g. scripts/export_*)")
    ap.add_argument("--timeout", type=int, default=3600, help="seconds per script in --rebuild")
    ap.add_argument("--record", action="store_true", help="with --rebuild: give the full record to each data file "
                    "written before write_data whose data the rerun made again")
    args = ap.parse_args()
    talk = Path(args.talk) if Path(args.talk).is_dir() else TALKS / args.talk
    if not talk.is_dir():
        sys.exit(f"check_numbers: no talk folder {args.talk}")
    if args.rebuild:
        sys.exit(rebuild(talk, args.python, args.only, args.timeout, args.record))
    if args.record:
        ap.error("--record goes with --rebuild")
    report = check(talk)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    else:
        print_report(report, args.all)
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
