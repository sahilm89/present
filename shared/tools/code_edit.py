"""The code behind a slide's figures, edited and run from edit mode (shared/js/edit.js, "code") through shared/serve.py.

Which code made an item on a slide:
    an image or video       its record in <folder>/provenance.json (shared/tools/provenance.py, record_figure) names the
                            script, its arguments, the folder it ran in and the interpreter, then the talk's own modules
                            the script imported (a style module several figures share); without a record, the talk's
                            scripts that mention the file's name are offered ("mentions it")
    a bound number          the meta block of the data file it is read from (write_data) names the script
    a box a script draws    the talk's js/ files that name its id (or one of its classes that few elements share), and the
                            scripts of the data files it reads (data-src and the like)

Files that can be edited: text files inside the talk folder (.py .js .css .json .R ...), not index.html or slides.md
(edit mode itself edits those), not notes/, parked/ or review/, and not a data file a script wrote (one with a meta block
naming its script: change the script and run it). A save is refused if the file changed on disk since it was opened.
Every save is logged in <talk>/notes/code-edits.jsonl with the hashes before and after and a unified diff.

Running: a Python script inside the talk folder, with the interpreter, arguments and folder of its record (the record of
the item it was opened for, else its latest), else python3; edit mode shows them and they can be changed. One run at a
time per talk; its output is streamed to the page; files it changed are listed when it ends. MPLBACKEND=Agg, so no
plotting window opens. Live reload holds back while a run is going, then swaps the changed images in place (or reloads
the page once, at the same slide, for data and scripts).
"""

from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provenance  # noqa: E402

TEXT = {".py", ".js", ".mjs", ".css", ".json", ".sh", ".r", ".jl", ".m", ".txt", ".yaml", ".yml", ".toml", ".md",
        ".csv", ".tsv", ".svg", ".html"}
RUNNABLE = {".py"}
NOT_HERE = {"index.html", "slides.md", "parked.html"}               # the deck itself: edit mode edits those
NO_DIRS = {".git", "notes", "parked", "review", "node_modules", "__pycache__", ".ipynb_checkpoints"}
CODE_DIRS_SKIP = NO_DIRS | {"media", "data", "figures", "vendor"}  # where scripts are not looked for
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".mp4", ".webm", ".mov", ".pdf")
MAX_BYTES = 2_000_000
PYTHON = None                                                         # serve.py --python


class CodeError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def rel(talk: Path, path: Path) -> str:
    path = Path(path).resolve()
    try:
        return path.relative_to(talk).as_posix()
    except ValueError:
        return provenance.written_as(path, talk)


def inside(talk: Path, path: Path) -> bool:
    path = Path(path).resolve()
    return talk == path or talk in path.parents


def target(talk: Path, file: str) -> Path:
    """The file a request names, from the talk folder (or ~/... or absolute for files outside it, read only)."""
    p = provenance.resolve(file, talk)
    return p.resolve()


def editable(talk: Path, path: Path) -> str | None:
    """None if the file can be edited here, else why not."""
    if not inside(talk, path):
        return "it is outside the talk folder (read only here)"
    parts = path.relative_to(talk).parts
    if NO_DIRS & set(parts[:-1]):
        return f"files in {'/'.join(parts[:-1])}/ are not edited here"
    if len(parts) == 1 and path.name in NOT_HERE:
        return f"{path.name} is the deck: edit its slides in edit mode"
    if path.suffix.lower() not in TEXT:
        return f"{path.suffix or 'this kind of'} files are not edited here"
    if path.exists() and path.stat().st_size > MAX_BYTES:
        return "it is too large to edit here"
    if path.suffix.lower() == ".json" and path.exists():
        try:
            meta, _ = provenance.read_meta(path)
        except ValueError:
            meta = None
        if isinstance(meta, dict) and meta.get("script"):
            return f"a script wrote it ({meta['script']}): change the script and run it"
    if path.name == "provenance.json":
        return "it is written by record_figure: change the script and run it"
    return None


# ---------------------------------------------------------------- which code made an item

def records(talk: Path) -> list:
    """Every record in the talk: (output from the talk folder, record) for data files and recorded images."""
    out = []
    for f in sorted(talk.rglob("provenance.json")):
        if NO_DIRS & set(f.relative_to(talk).parts):
            continue
        try:
            entries = json.loads(f.read_text())
        except ValueError:
            continue
        for name, rec in entries.items():
            if isinstance(rec, dict):
                out.append(((f.parent / name).relative_to(talk).as_posix(), rec))
    data = talk / "data"
    for f in sorted(data.rglob("*.json")) if data.is_dir() else []:
        if f.name == "provenance.json":
            continue
        try:
            meta, _ = provenance.read_meta(f)
        except (ValueError, OSError):
            continue
        if isinstance(meta, dict) and meta.get("script"):
            out.append((f.relative_to(talk).as_posix(), meta))
    return out


def record_of(talk: Path, ref: str):
    """The record of one output (an image's entry, or a data file's meta), or None."""
    p = (talk / ref).resolve()
    if p.suffix.lower() == ".json" and p.exists():
        try:
            meta, _ = provenance.read_meta(p)
        except ValueError:
            return None
        return meta if isinstance(meta, dict) else None
    m = p.parent / "provenance.json"
    if m.exists():
        try:
            return json.loads(m.read_text()).get(p.name)
        except ValueError:
            return None
    return None


def code_files(talk: Path, suffixes=(".py", ".r", ".jl", ".sh", ".m")) -> list:
    out = []
    for root, dirs, files in os.walk(talk):
        dirs[:] = sorted(d for d in dirs if d not in CODE_DIRS_SKIP and not d.startswith(".")
                         and not d.endswith(("-standalone", "-slides")))
        for f in sorted(files):
            if f.lower().endswith(suffixes):
                out.append(Path(root) / f)
    return out


def mentions(files, needles) -> dict:
    """{file: number of times any needle appears in it as a quoted string or part of one}."""
    found = {}
    pats = [re.compile(r"""["'`][^"'`\n]*(?<![\w-])""" + re.escape(n) + r"""(?![\w-])[^"'`\n]*["'`]""") for n in needles if n]
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        n = sum(len(p.findall(text)) for p in pats)
        if n:
            found[f] = n
    return found


def candidates(talk: Path, refs, names, deck_html: str = "") -> list:
    """The files behind an item: [{path, why: [...], editable, runnable, for}] (most direct first)."""
    talk = talk.resolve()
    found = {}

    def add(path: Path, why: str, rank: int, for_ref=None):
        path = path.resolve()
        key = str(path)
        entry = found.setdefault(key, {"path": rel(talk, path), "why": [], "rank": rank, "for": for_ref})
        if why not in entry["why"]:
            entry["why"].append(why)
        entry["rank"] = min(entry["rank"], rank)
        entry["for"] = entry["for"] or for_ref

    scripts = None
    for ref in dict.fromkeys(r.split("?")[0].split("#")[0] for r in refs if r):
        p = (talk / ref).resolve()
        if not inside(talk, p) or not p.exists():
            continue
        r = rel(talk, p)
        rec = record_of(talk, r)
        if rec and rec.get("script"):
            add(provenance.script_path(rec["script"], talk), f"made {r}" if p.suffix.lower() in MEDIA else f"wrote {r}", 0, r)
            for m in rec.get("modules") or []:                  # its shared style or helpers: change all that use them
                add(provenance.resolve(m, talk), f"imported by {Path(rec['script']).name} (shared)", 1)
        elif rec and rec.get("source"):
            continue                                            # a photograph or a published figure: no code
        elif p.suffix.lower() in MEDIA or p.suffix.lower() == ".json":
            scripts = scripts if scripts is not None else code_files(talk)
            for f, n in sorted(mentions(scripts, [p.name, p.stem]).items(), key=lambda x: -x[1]):
                add(f, f"mentions {p.name} (no record)", 2, r)
        if p.suffix.lower() in (".js", ".css", ".mjs"):
            add(p, "loaded by this slide", 1)
    ids = [n for n in names if n.startswith("#")]
    classes = [n[1:] for n in names if n.startswith(".")]
    rare = [c for c in classes if len(c) >= 4 and len(re.findall(r'class="[^"]*(?<![\w-])' + re.escape(c) + r'(?![\w-])', deck_html)) <= 2]
    needles = [i[1:] for i in ids if len(i) > 2] + rare
    if needles:
        js = [f for f in code_files(talk, (".js", ".mjs")) if "vendor" not in f.parts]
        for f, n in sorted(mentions(js, needles).items(), key=lambda x: -x[1]):
            add(f, "draws it (names " + ", ".join(needles[:3]) + ")", 1)
    out = sorted(found.values(), key=lambda e: (e["rank"], e["path"]))
    for e in out:
        p = target(talk, e["path"])
        e["editable"] = editable(talk, p) is None
        e["runnable"] = p.suffix.lower() in RUNNABLE and inside(talk, p)
        del e["rank"]
    return out


def listing(talk: Path) -> list:
    """Every file of the talk that can be edited here (for the file list)."""
    out = []
    for root, dirs, files in os.walk(talk):
        dirs[:] = sorted(d for d in dirs if d not in NO_DIRS | {"media", "vendor"} and not d.startswith("."))
        for f in sorted(files):
            p = Path(root) / f
            if f.startswith(".") or p.suffix.lower() not in TEXT - {".svg", ".csv", ".tsv", ".html", ".md", ".txt"}:
                continue
            if editable(talk, p) is None:
                out.append(rel(talk, p))
    return out


# ---------------------------------------------------------------- reading and saving

def python_for(rec) -> str:
    """The interpreter to run a script with: its record's if it is on this machine, else serve.py --python, else python3."""
    recorded = rec.get("python") if rec else None
    if recorded:
        p = Path(os.path.expanduser(recorded))
        if p.exists() and os.access(p, os.X_OK):
            return str(p)
    if PYTHON:
        return PYTHON
    return shutil.which("python3") or sys.executable


def run_spec(talk: Path, path: Path, for_ref=None) -> dict:
    """How to run a script: from the record of the item it was opened for, else its latest record, else defaults."""
    script = rel(talk, path)
    mine = [(out, rec) for out, rec in records(talk) if rec.get("script")
            and provenance.resolve(rec["script"], talk).resolve() == path]
    chosen = next((rec for out, rec in mine if out == for_ref), None)
    if chosen is None and mine:
        chosen = max(mine, key=lambda x: x[1].get("written") or "")[1]
    run = (chosen or {}).get("run") or {}
    cwd = run.get("cwd") or "."
    cwd_path = provenance.resolve(cwd, talk) if cwd != "." else talk
    if not cwd_path.is_dir():
        cwd, cwd_path = ".", talk
    return {"python": python_for(chosen), "script": script, "args": shlex.join(run.get("args") or []), "cwd": cwd,
            "outputs": sorted({out for out, _ in mine}),
            "from_record": chosen is not None}


def read(talk: Path, file: str, for_ref=None) -> dict:
    p = target(talk, file)
    if not inside(talk.parent, p):
        raise CodeError(403, f"{file} is outside the repository: not shown here")
    if not p.is_file():
        raise CodeError(404, f"{file} does not exist")
    if p.suffix.lower() not in TEXT or p.stat().st_size > MAX_BYTES:
        raise CodeError(415, f"{file} is not a text file that can be shown here")
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise CodeError(415, f"{file} is not UTF-8 text")
    why_not = editable(talk, p)
    out = {"path": rel(talk, p), "text": text, "sha": sha(text), "editable": why_not is None, "why_not": why_not,
           "language": p.suffix.lower().lstrip("."), "runnable": p.suffix.lower() in RUNNABLE and inside(talk, p)}
    if out["runnable"]:
        out["run"] = run_spec(talk, p, for_ref)
    return out


def save(talk: Path, file: str, base: str, text: str) -> dict:
    p = target(talk, file)
    why_not = editable(talk, p)
    if why_not:
        raise CodeError(403, f"{file}: {why_not}")
    if not isinstance(text, str) or not isinstance(base, str):
        raise CodeError(400, "text and sha must be strings")
    if not p.parent.is_dir() or p.is_dir():
        raise CodeError(400, f"{file}: no such folder, or it is a folder")
    try:
        raw = p.read_bytes() if p.exists() else b""
        old = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")   # as read() gave it to the editor
    except (OSError, UnicodeDecodeError) as e:
        raise CodeError(409, f"{file} cannot be read as UTF-8 text: {e}")
    if sha(old) != base:
        raise CodeError(409, f"{file} changed on disk since it was opened; reopen it (your text stays in the editor until you do)")
    text = text.replace("\r\n", "\n")
    if text == old:
        return {"ok": True, "sha": base, "changed": False}
    tmp = p.with_name(p.name + ".saving")
    with open(tmp, "w", encoding="utf-8", newline="\r\n" if b"\r\n" in raw else "\n") as f:
        f.write(text)                                     # a script written with CRLF stays CRLF
    if p.exists():
        os.chmod(tmp, p.stat().st_mode & 0o7777)
    os.replace(tmp, p)
    diff = "".join(difflib.unified_diff(old.splitlines(True), text.splitlines(True), f"a/{rel(talk, p)}", f"b/{rel(talk, p)}", n=2))
    log = talk / "notes" / "code-edits.jsonl"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "file": rel(talk, p),
                            "old_sha256": sha(old), "new_sha256": sha(text), "diff": diff}, ensure_ascii=False) + "\n")
    return {"ok": True, "sha": sha(text), "changed": True}


# ---------------------------------------------------------------- running

RUNS = {}          # id -> Run
LOCK = threading.Lock()


def files_of(talk: Path) -> dict:
    out = {}
    for root, dirs, files in os.walk(talk):
        dirs[:] = [d for d in dirs if d not in NO_DIRS and not d.startswith(".")]
        for f in files:
            if f.startswith(".") or f.endswith((".saving", ".writing")):
                continue
            full = os.path.join(root, f)
            try:
                st = os.stat(full)
                out[os.path.relpath(full, talk)] = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass
    return out


class Run:
    def __init__(self, talk: Path, cmd: list, cwd: Path, script: str):
        self.id = hashlib.sha1(f"{time.time()}{script}".encode()).hexdigest()[:10]
        self.talk, self.cmd, self.cwd, self.script = talk, cmd, cwd, script
        self.lines, self.code, self.changed, self.dropped = [], None, [], 0
        self.started, self.ended = time.time(), None
        self.where = os.path.relpath(cwd, talk) if cwd != talk else "."
        self.before = files_of(talk)
        env = {**os.environ, "MPLBACKEND": "Agg", "PYTHONUNBUFFERED": "1"}
        self.proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     text=True, errors="replace", bufsize=1, env=env, start_new_session=True)
        threading.Thread(target=self.pump, daemon=True).start()

    def pump(self):
        for line in self.proc.stdout:
            self.lines.append(line.rstrip("\n"))
            if len(self.lines) > 20000:              # keep the last lines; line numbers (since, next) stay absolute
                del self.lines[:5000]
                self.dropped += 5000
        self.code = self.proc.wait()
        after = files_of(self.talk)
        self.changed = sorted(k for k in set(after) | set(self.before) if after.get(k) != self.before.get(k))
        self.ended = time.time()

    @property
    def done(self):
        return self.ended is not None

    def stop(self):
        if self.done:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except OSError:
            return
        def kill():
            time.sleep(3)
            if not self.done:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
        threading.Thread(target=kill, daemon=True).start()

    def state(self, since=0):
        lines = self.lines[max(0, since - self.dropped):]
        if since < self.dropped:
            lines = [f"... ({self.dropped - since} earlier lines left out)"] + lines
        return {"id": self.id, "lines": lines, "next": self.dropped + len(self.lines), "done": self.done, "code": self.code,
                "seconds": round((self.ended or time.time()) - self.started, 1), "changed": self.changed,
                "command": shlex.join(self.cmd), "cwd": self.where}


def running(talk: Path) -> bool:
    talk = talk.resolve()
    return any(r.talk == talk and not r.done for r in list(RUNS.values()))


def start(talk: Path, file: str, python: str, args: str, cwd: str) -> dict:
    talk = talk.resolve()
    p = target(talk, file)
    if not inside(talk, p) or p.suffix.lower() not in RUNNABLE or not p.is_file():
        raise CodeError(403, f"{file}: only a Python script inside the talk folder is run from here")
    exe = os.path.expanduser((python or "python3").strip())
    if "/" not in exe:
        exe = shutil.which(exe) or ""
    exe = Path(exe) if exe else None
    if not exe or not exe.is_file() or not os.access(exe, os.X_OK):
        raise CodeError(400, f"no interpreter at {python!r}")
    if not re.fullmatch(r"python[\d.]*w?(\.exe)?", exe.name, re.I) and str(exe) != str(PYTHON or ""):
        raise CodeError(400, f"{exe.name} is not a Python interpreter (python, python3, python3.11, ...)")
    where = talk if cwd in ("", ".", None) else provenance.resolve(cwd, talk).resolve()
    root = talk.parent
    if not where.is_dir() or not (where == root or root in where.parents):
        raise CodeError(400, f"cannot run in {cwd!r}")
    try:
        extra = shlex.split(args or "")
    except ValueError as e:
        raise CodeError(400, f"arguments: {e}")
    with LOCK:
        if running(talk):
            raise CodeError(409, "a script of this talk is still running; wait for it or stop it")
        try:
            run = Run(talk, [str(exe), str(p), *extra], where, rel(talk, p))
        except OSError as e:
            raise CodeError(500, f"could not start: {e}")
        RUNS[run.id] = run
        for old in [r for r in RUNS.values() if r.done and time.time() - r.ended > 3600]:
            RUNS.pop(old.id, None)
    return run.state()


def poll(run_id: str, since: int = 0) -> dict:
    run = RUNS.get(run_id)
    if not run:
        raise CodeError(404, "no such run (the server was restarted?)")
    return run.state(since)


def stop_all():
    """Stop every run still going (the server is exiting: a script must not outlive it unseen)."""
    for run in list(RUNS.values()):
        run.stop()


def stop(run_id: str) -> dict:
    run = RUNS.get(run_id)
    if not run:
        raise CodeError(404, "no such run")
    run.stop()
    return run.state()
