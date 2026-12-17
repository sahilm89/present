"""Write a talk's data files and figures with a record of what made them, so every number can be traced and checked.

From an export or figure script (any talk; standard library only):

    import sys; sys.path.insert(0, "../shared/tools")          # or the path to talks/shared/tools
    from provenance import write_data, record_figure

    write_data("data/numbers.json", {"n": {"worms": 42}}, sources=["~/data/worms.csv"], seed=7)
    fig.savefig("figures/lambda.png", dpi=200)
    record_figure("figures/lambda.png", sources=["data/lambda.json"], seed=7)

write_data writes the JSON with a "meta" block first:

    script       the script that called it, from the talk folder (scripts/export_data.py)
    sources      the files and folders it read, as given (from the talk folder, ~/..., or absolute)
    modules      the talk's own modules the script had imported (a shared style module, say), found by itself
    sha256       the hash of the script, of every source and module when the file was written, and "body": the hash
                 of the file's own data (everything but meta), so an edit by hand shows
    seed         the random seed, if given
    run          the script's arguments and the folder it ran in (from the talk folder): what --rebuild runs again
    python       the interpreter (~ for the home folder)
    commit       the repository's commit, and "uncommitted": true if the script or a source had uncommitted changes
    written      date and time

Anything else in meta is kept: extra keyword arguments (boot=1000), or a "meta" already in the data.

record_figure adds the same record for an image to <folder>/provenance.json, keyed by the file's name, with the image's
own hash. An image a script in another language made (node, swift, R) is recorded by that script's last step, or after it:

    python3 shared/tools/provenance.py --figure <talk>/data/qr.svg --script <talk>/scripts/export_qr.mjs --runner node

and an image no script made (a photograph, a figure from a paper, a screen recording) gets an entry with its source:

    python3 shared/tools/provenance.py --asset <talk>/figures/photo.png --source "Smith et al. 2020, Fig. 2"
    python3 shared/tools/provenance.py --show <talk>/data/numbers.json        # the record, and whether it is current

shared/tools/check_numbers.py reads these records: a hash that no longer matches means the file is stale (its script
or a source changed since) or was edited by hand.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import inspect
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HOME = str(Path.home())
SKIP_DIRS = {".git", "__pycache__", ".ipynb_checkpoints", "node_modules"}
VOLATILE = ("written", "commit", "uncommitted", "python")       # meta fields that change on every run


# ---------------------------------------------------------------- hashing

_MEMO = {}     # (kind, path, mtime_ns, size) -> result: a long-running process (shared/serve.py) checks the same
               # files again and again; a file that changes gets a new key


def _key(kind: str, path: Path):
    st = os.stat(path)
    return (kind, str(path), st.st_mtime_ns, st.st_size)


def sha256_file(path: Path) -> str:
    key = _key("sha", path)
    if key in _MEMO:
        return _MEMO[key]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    _MEMO[key] = h.hexdigest()
    return _MEMO[key]


def sha256_path(path: Path) -> str | None:
    """A file's hash; for a folder, one hash over the names and hashes of every file in it. None if it is not there."""
    if path.is_file():
        return sha256_file(path)
    if not path.is_dir():
        return None
    h = hashlib.sha256()
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.startswith("."):
                continue
            p = Path(root) / name
            h.update(f"{p.relative_to(path).as_posix()}\0{sha256_file(p)}\n".encode())
    return h.hexdigest()


def body_hash(data: dict) -> str:
    """The hash of a data file's content without its meta block (key order and spacing do not matter)."""
    body = {k: v for k, v in data.items() if k != "meta"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=True).encode()).hexdigest()


# ---------------------------------------------------------------- paths

def talk_of(path: Path) -> Path:
    """The talk folder a file belongs to: the nearest folder above it with an index.html, slides.md or CLAUDE.md."""
    path = Path(path).resolve()
    for d in [path] + list(path.parents):
        if d.is_dir() and any((d / f).exists() for f in ("index.html", "slides.md", "CLAUDE.md")):
            return d
    return path.parent


def written_as(path, talk: Path) -> str:
    """How a path is recorded: from the talk folder if inside it, ~/... under the home folder, else absolute."""
    p = Path(os.path.expanduser(str(path)))
    p = (Path.cwd() / p).resolve() if not p.is_absolute() else p.resolve()
    try:
        return p.relative_to(talk).as_posix()
    except ValueError:
        s = str(p)
        return "~" + s[len(HOME):] if s.startswith(HOME + os.sep) else s


def resolve(recorded: str, talk: Path) -> Path:
    """The file a recorded path names (the inverse of written_as). Older records name paths from talks/ instead of the
    talk folder (my-talk/scripts/x.py), or from the folder above it (talks/my-talk/scripts/x.py); those are
    found too."""
    p = Path(os.path.expanduser(recorded))
    if p.is_absolute():
        return p
    if (talk / p).exists():
        return talk / p
    if (talk.parent / p).exists():
        return talk.parent / p
    if len(p.parts) > 1 and p.parts[0] == talk.parent.name and (talk.parent / Path(*p.parts[1:])).exists():
        return talk.parent / Path(*p.parts[1:])
    return talk / p


_SCRIPT_ARGS = re.compile(r"^(.+?\.(?:py|mjs|cjs|js|swift|r|sh|jl))\s+(\S.*)$", re.IGNORECASE)


def split_script(recorded: str) -> tuple:
    """(path, arguments) of a record's script. Records written by record() keep the arguments in run.args; older ones
    wrote them after the path: "scripts/x.py --merge", "scripts/x.py (--threshold 2)"."""
    m = _SCRIPT_ARGS.match(recorded.strip())
    if not m:
        return recorded.strip(), []
    rest = m.group(2).strip()
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1]
    try:
        return m.group(1), shlex.split(rest)
    except ValueError:
        return m.group(1), rest.split()


def script_path(recorded: str, talk: Path) -> Path:
    """The script file a record names, without the arguments an older record wrote after it."""
    return resolve(split_script(recorded)[0], talk)


# ---------------------------------------------------------------- the record

def git_state(paths) -> tuple:
    """(commit, True if any of paths has uncommitted changes) for the repository holding the first path; (None, None)."""
    paths = [Path(p) for p in paths if Path(p).exists()]
    if not paths:
        return None, None
    where = paths[0] if paths[0].is_dir() else paths[0].parent
    try:
        commit = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=where, capture_output=True, text=True,
                                timeout=10).stdout.strip() or None
        if not commit:
            return None, None
        status = subprocess.run(["git", "status", "--porcelain", "--", *map(str, paths)], cwd=where, capture_output=True,
                                text=True, timeout=10).stdout
        return commit, bool(status.strip())
    except (OSError, subprocess.SubprocessError):
        return None, None


def caller_script() -> Path:
    """The script that called write_data / record_figure (the first frame outside this file)."""
    here = Path(__file__).resolve()
    for frame in inspect.stack()[2:]:
        f = Path(frame.filename)
        if f.exists() and f.resolve() != here:
            return f.resolve()
    return Path(sys.argv[0]).resolve()


def local_modules(talk: Path, script: Path) -> list:
    """The modules inside the talk folder that the running script has imported (not the script itself, not shared/):
    a change to one changes what the script makes, so they are hashed with it."""
    out = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if not f or not f.endswith(".py"):
            continue
        p = Path(f).resolve()
        if p == script or talk not in p.parents:
            continue
        parts = p.relative_to(talk).parts
        if any(x in SKIP_DIRS or x in ("site-packages", "venv", ".venv") for x in parts):
            continue
        out.add(p)
    return sorted(out)


def record(talk: Path, script: Path, sources, seed=None) -> dict:
    sources = [written_as(s, talk) for s in (sources or [])]
    modules = local_modules(talk, script)
    hashes = {written_as(script, talk): sha256_path(script)}
    for s in sources:
        hashes[s] = sha256_path(resolve(s, talk))
    for m in modules:
        hashes[written_as(m, talk)] = sha256_path(m)
    commit, dirty = git_state([script] + [resolve(s, talk) for s in sources] + modules)
    meta = {"script": written_as(script, talk), "sources": sources, "sha256": hashes}
    if modules:
        meta["modules"] = [written_as(m, talk) for m in modules]
    if seed is not None:
        meta["seed"] = seed
    meta["run"] = {"args": sys.argv[1:] if Path(sys.argv[0]).resolve() == script else [], "cwd": run_folder(talk)}
    meta["python"] = written_as(Path(sys.executable), Path("/nonexistent"))
    meta["commit"], meta["uncommitted"] = commit, dirty
    meta["written"] = datetime.datetime.now().isoformat(timespec="seconds")
    return meta


def run_folder(talk: Path) -> str:
    """The folder the script ran in: "." for the talk folder, relative if inside the repository (".." for talks/),
    else as written_as gives it."""
    here = Path.cwd().resolve()
    if here == talk:
        return "."
    if talk.parent == here or talk.parent in here.parents:
        return os.path.relpath(here, talk)
    return written_as(here, talk)


def write_data(path, data: dict, sources=(), seed=None, indent=1, script=None, **extra) -> Path:
    """Write `data` to `path` as JSON with a meta block recording what made it; returns the path."""
    path = Path(path)
    if not path.is_absolute():
        path = Path.cwd() / path
    talk = talk_of(path)
    script = Path(script).resolve() if script else caller_script()
    if not isinstance(data, dict):
        raise TypeError("write_data: data must be a dict (it gets a 'meta' key)")
    meta = dict(data.get("meta") or {})
    meta.update(extra)
    meta.update(record(talk, script, sources, seed))
    body = {k: v for k, v in data.items() if k != "meta"}
    meta["sha256"]["body"] = body_hash(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = json.dumps({"meta": meta, **body}, indent=indent, ensure_ascii=False, allow_nan=False) + "\n"
    except ValueError:
        raise ValueError(f"write_data: {path.name} would hold NaN or Infinity, which a browser cannot read as JSON "
                         "(every number bound to the file would stay blank): write None (null) or a string instead")
    tmp = path.with_suffix(path.suffix + ".writing")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def static_modules(talk: Path, script: Path) -> list:
    """The talk's own modules a script imports, read from its code (modulefinder), for a script that was not run here."""
    import modulefinder
    where = [str(script.parent)] + [str(d) for d in (talk / "scripts", talk) if d != script.parent]
    finder = modulefinder.ModuleFinder(path=where)
    try:
        finder.run_script(str(script))
    except Exception:                  # code this interpreter cannot compile: its modules are not listed
        return []
    out = set()
    for m in finder.modules.values():
        f = getattr(m, "__file__", None)
        if not f or not f.endswith(".py"):
            continue
        q = Path(f).resolve()
        if q != script and talk in q.parents and not any(x in SKIP_DIRS for x in q.relative_to(talk).parts):
            out.add(q)
    return sorted(out)


def find_source(recorded: str, talk: Path) -> Path | None:
    """A source an older record names, if it is on this machine: from the talk, talks/, or the folder holding talks/
    (sibling repositories, "whole-brain-learning/Output/...")."""
    for p in (resolve(recorded, talk), talk.parent.parent / os.path.expanduser(recorded)):
        if p.exists():
            return p
    return None


def adopt(path, script, args=(), cwd=".", python=None, rerun_meta=None) -> dict:
    """Give a data file written before write_data a full record, once a rerun of its script made the same data
    (shared/tools/check_numbers.py --rebuild --record checks that first): the hashes are of the script, the sources
    and the talk's modules that have just made this data, so a later change to any of them shows as stale. The record
    says what the rerun's own meta block said (rerun_meta: the sources the script reads now), else what the old one
    said; "written" stays the date the data was first written. Only the meta block changes. Returns the new meta."""
    path = Path(path).resolve()
    talk = talk_of(path)
    script = Path(script).resolve()
    text = path.read_text()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise TypeError(f"adopt: {path.name} is not a JSON object, so it has no meta block")
    first = dict(data.get("meta") or {})
    old = dict(rerun_meta) if isinstance(rerun_meta, dict) else dict(first)
    if "written" in first:
        old["written"] = first["written"]
    listed = old.get("sources")
    named = [s for s in listed if isinstance(s, str)] if isinstance(listed, list) else []
    if isinstance(old.get("source"), str):
        named.append(old["source"])
    hashes = {written_as(script, talk): sha256_path(script)}
    found, sources = [], []
    for s in named:
        f = find_source(s, talk)
        if f is None:
            sources.append(s)                             # not on this machine: listed, not hashed
            continue
        found.append(f)
        sources.append(written_as(f, talk))
        hashes[written_as(f, talk)] = sha256_path(f)
    modules = static_modules(talk, script)
    for m in modules:
        hashes[written_as(m, talk)] = sha256_path(m)
    body = {k: v for k, v in data.items() if k != "meta"}
    hashes["body"] = body_hash(body)
    meta = dict(old)
    meta["script"] = written_as(script, talk)
    if isinstance(listed, list) or "sources" not in old:
        meta["sources"] = sources
    meta["sha256"] = hashes
    if modules:
        meta["modules"] = [written_as(m, talk) for m in modules]
    meta["run"] = {"args": list(args), "cwd": cwd}
    if python:
        meta["python"] = written_as(Path(python), Path("/nonexistent"))
    meta["commit"], meta["uncommitted"] = git_state([script] + found + modules)
    meta["recorded"] = {"on": datetime.datetime.now().isoformat(timespec="seconds"),
                        "how": "check_numbers.py --rebuild --record: a rerun of the script made the same data"}
    compact = "\n" not in text.strip()
    out = json.dumps({"meta": meta, **body}, ensure_ascii=False, allow_nan=True,
                     **({"separators": (",", ":")} if compact else {"indent": 1})) + "\n"
    tmp = path.with_suffix(path.suffix + ".writing")
    tmp.write_text(out, encoding="utf-8")
    os.replace(tmp, path)
    return meta


def manifest_of(image: Path) -> Path:
    return image.parent / "provenance.json"


def update_manifest(image: Path, entry: dict):
    m = manifest_of(image)
    current = json.loads(m.read_text()) if m.exists() else {}
    current[image.name] = entry
    tmp = m.with_suffix(".json.writing")
    tmp.write_text(json.dumps(dict(sorted(current.items())), indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, m)


def record_figure(path, sources=(), seed=None, script=None, runner=None, **extra) -> dict:
    """Record what made the image at `path` (call after saving it) in <its folder>/provenance.json; returns the entry.
    runner: the program that runs a script not in Python ("node", "swift"), in place of the interpreter."""
    path = Path(path)
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.is_file():
        raise FileNotFoundError(f"record_figure: {path} does not exist; save the figure first")
    talk = talk_of(path)
    script = Path(script).resolve() if script else caller_script()
    entry = {**extra, **record(talk, script, sources, seed)}
    if runner:
        entry.pop("python", None)
        entry["runner"] = runner
        entry["run"]["args"] = []
    entry["sha256"]["image"] = sha256_file(path)
    update_manifest(path, entry)
    return entry


def record_asset(path, source: str, note: str = "") -> dict:
    """An image no script made: where it came from, and its hash (so a changed file shows)."""
    path = Path(path).resolve()
    entry = {"source": source, "sha256": {"image": sha256_file(path)},
             "written": datetime.datetime.now().isoformat(timespec="seconds")}
    if note:
        entry["note"] = note
    update_manifest(path, entry)
    return entry


# ---------------------------------------------------------------- checking

def data_status(path: Path, talk: Path | None = None) -> dict:
    """What a data file's meta says and whether it still holds: {"meta", "problems": [...], "warnings": [...]}."""
    path = Path(path).resolve()
    talk = talk or talk_of(path)
    out = {"meta": None, "problems": [], "warnings": []}
    try:
        meta, body = read_meta(path)
    except ValueError as e:
        out["problems"].append(f"not valid JSON: {e}")
        return out
    if not isinstance(meta, dict):
        out["problems"].append("no meta block: no record of the script that wrote it")
        return out
    out["meta"] = meta
    entry_status(meta, talk, out)
    hashes = meta.get("sha256") or {}
    if "body" in hashes and hashes["body"] != body:
        out["problems"].append("its data changed after the script wrote it (edited by hand?)")
    return out


def read_meta(path: Path) -> tuple:
    """(meta block or None, hash of the rest) of a data file; parsed once per version of the file."""
    key = _key("meta", path)
    if key not in _MEMO:
        data = json.loads(Path(path).read_text())
        if isinstance(data, dict):
            _MEMO[key] = (data.get("meta"), body_hash(data))
        else:
            _MEMO[key] = (None, None)
    return _MEMO[key]


def entry_status(meta: dict, talk: Path, out: dict, image: Path | None = None):
    """Check one record (a data file's meta or an image's entry) into out["problems"] / out["warnings"]."""
    if "source" in meta and "script" not in meta:            # an asset: a photograph, a figure from a paper
        pass
    elif not meta.get("script"):
        out["problems"].append("meta names no script")
    elif not script_path(meta["script"], talk).exists():
        out["problems"].append(f"its script {meta['script']} does not exist")
    hashes = meta.get("sha256")
    if image is not None and hashes and hashes.get("image") and hashes["image"] != sha256_file(image):
        out["problems"].append("the image changed after it was recorded (re-run its script, or record it again)")
    if not hashes:
        if meta.get("script"):
            out["warnings"].append("no hashes recorded, so staleness cannot be checked; write it with "
                                   "shared/tools/provenance.py (write_data / record_figure)")
        return
    for name, digest in hashes.items():
        if name in ("body", "image"):
            continue
        now = sha256_path(resolve(name, talk))
        if now is None:
            out["warnings"].append(f"{name} is not on this machine, so it cannot be checked")
        elif now != digest:
            what = ("script" if name == meta.get("script") else "module" if name in (meta.get("modules") or [])
                    else "source")
            out["problems"].append(f"stale: its {what} {name} changed since it was written")


def image_status(image: Path, talk: Path) -> dict:
    image = Path(image).resolve()
    out = {"entry": None, "problems": [], "warnings": []}
    m = manifest_of(image)
    entries = json.loads(m.read_text()) if m.exists() else {}
    entry = entries.get(image.name)
    if not entry:
        out["problems"].append(f"no record in {written_as(m, talk)}")
        return out
    out["entry"] = entry
    entry_status(entry, talk, out, image=image)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--asset", type=Path, help="record an image no script made")
    ap.add_argument("--source", action="append", help="where the asset comes from (with --asset); a file the script read "
                    "(with --figure, once per file)")
    ap.add_argument("--figure", type=Path, help="record an image a script in another language made (with --script)")
    ap.add_argument("--script", type=Path, help="the script that made the --figure image")
    ap.add_argument("--runner", default=None, help="the program that runs --script (node, swift); default: from its suffix")
    ap.add_argument("--note", default="")
    ap.add_argument("--show", type=Path, help="a data file or image: its record and whether it holds")
    args = ap.parse_args()
    if args.asset:
        if not args.source:
            ap.error("--asset needs --source")
        print(json.dumps(record_asset(args.asset, "; ".join(args.source), args.note), indent=1))
    elif args.figure:
        if not args.script or not args.script.is_file():
            ap.error("--figure needs --script, the file that made it")
        runner = args.runner or {".mjs": "node", ".js": "node", ".swift": "swift", ".r": "Rscript", ".sh": "bash",
                                 ".jl": "julia"}.get(args.script.suffix.lower())
        entry = record_figure(args.figure, sources=args.source or [], script=args.script, runner=runner)
        print(json.dumps({k: entry[k] for k in ("script", "sources", "runner") if k in entry}, ensure_ascii=False))
    elif args.show:
        p = args.show.resolve()
        talk = talk_of(p)
        st = data_status(p, talk) if p.suffix == ".json" else image_status(p, talk)
        print(json.dumps(st, indent=1, ensure_ascii=False))
        sys.exit(1 if st["problems"] else 0)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
