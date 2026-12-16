"""Serve the talks/ folder locally for developing and presenting the decks.

Like `python3 -m http.server`, but with a 64-connection listen backlog: the
standard server queues only 5, and a browser opening several connections at once
can then fail to load a script (seen in headless tests of a large deck under load).
Every response says `Cache-Control: no-store`: the standard server sends only
Last-Modified, so a browser may reuse a cached file without asking, and an old
data file beside a new script can break a slide.

    python3 shared/serve.py            # from talks/, then open
                                       # http://localhost:8000/example-talk/
    python3 shared/serve.py 8765            # another port
    python3 shared/serve.py --restart 8765  # stop the server on that port (a serve.py or http.server of yours), then
                                            # serve here; picks up a changed serve.py without hunting for the old one
    python3 shared/serve.py --stop 8765     # stop it          python3 shared/serve.py --status 8765   # what is there
    python3 shared/serve.py --no-live 8765  # without live reload (for presenting)
    python3 shared/serve.py --python ~/miniconda3/envs/lab/bin/python 8765   # the default interpreter for "run" in edit
                                            # mode, when a script's record names none that is on this machine

Live reload: every HTML page served from a talk gets shared/js/live.js, which listens on /__live for changes to the
talk's files (and shared/js, shared/theme): a stylesheet or an image is swapped in place, anything else reloads the page
at the same slide. A change written by the page itself (edit mode, the rehearsal strip) does not reload it. Off with
--no-live (for presenting); bundles never have it.

A talk written in markdown (<talk>/slides.md, shared/tools/md_deck.py) is compiled into its index.html when the page
is requested and whenever slides.md changes; a compile error shows as a banner on the page, which keeps the last good
index.html.

Numbers: shared/tools/check_numbers.py runs on a talk whenever one of its files changes (and when slides.md compiles),
about 0.05 s once its data files have been read. Each change that alters the result prints a line here (what got
typed, what went stale, what was fixed) and is sent to the talk's open pages, where edit mode updates its Numbers count;
a presentation shows nothing. GET /__check?deck=<page> is the full report.

Code (edit mode, "code" on a selected figure, image, bound number or box): GET /__code finds the files behind an item
(its record in provenance.json or the data file's meta; else the scripts and js/ files that name it) and reads one;
POST /__code saves one (logged in <talk>/notes/code-edits.jsonl); POST /__run runs a talk's Python script with the
interpreter, arguments and folder of its record (or python3; --python sets the default) and GET /__run streams its
output. While it runs, live reload waits; then the images it changed are swapped in place, or the page reloads once at
the same slide. shared/tools/code_edit.py has the rules.

Only this machine can use the server: it listens on 127.0.0.1, answers only requests addressed to localhost or
127.0.0.1 (a web page cannot reach it through a renamed host), and every write (POST) must carry the token the server
puts into the pages it serves, which another site's page cannot read.

Edit mode (shared/js/edit.js, M) sends its changes to /__edit: slide text, an element's position and size, and slides
moved, copied, hidden or restored, applied to the deck's index.html by shared/tools/deck_edit.py and logged in
<talk>/notes/slide-edits.jsonl; GET /__edit?deck=<page> lists the slides and the parked ones.

Saving speaker notes from the rehearsal strip (shared/js/rehearse.js, E to edit, Cmd+S to save) is a POST to /__notes
with the deck's path, the slide's index, the notes text the page loaded and the new text. The server finds that slide's
<aside class="notes"> in the deck's file, refuses (409) if its text is no longer the one the page loaded (edited on disk
meanwhile), and otherwise writes the new text in place, HTML-escaped, keeping the file's named entities. Every save is
appended to <talk>/notes/note-edits.jsonl with the old and new text. Only this local server can write; a deck opened
from files, or served any other way, stays read-only.
"""

import argparse
import datetime
import errno
import functools
import html
import http.server
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "tools"))
import deck_edit  # noqa: E402  (edit mode: shared/js/edit.js)
import md_deck  # noqa: E402  (talks written in slides.md)
import check_numbers  # noqa: E402  (GET /__check, and on every change)
import check_hook  # noqa: E402  (what a change did to the numbers)
import code_edit  # noqa: E402  (GET/POST /__code, /__run)

WRITING = threading.Lock()   # one write to a deck at a time (notes, edit mode, compiling slides.md)
LIVE = True                  # live reload (--no-live turns it off)
OWN = {}                     # path -> (mtime_ns, writer): files this server wrote, and for whom (live reload skips them)
WATCH_SKIP_DIRS = {".git", "notes", "parked", "review", "scripts", "__pycache__", "node_modules", "vendor", "tools"}
WATCH_SKIP_FILES = (".saving", ".writing", ".DS_Store", ".jsonl", "parked.html", "CLAUDE.md", ".pyc", ".py", ".R", ".r",
                    ".jl", ".sh", ".ipynb", ".m")       # code no page loads: changing it reloads nothing
TOKEN = secrets.token_urlsafe(18)    # put into every page served; required on every POST
PORT = 8000
CHECKS = {}                  # talk -> {"sig", "report", "error", "version", "digest"}: the latest number check
ACTIVE = {}                  # talk -> when a page of it was last served or listened to (those are checked on change)
CHECK_LOCK = threading.Lock()
CHECK_SKIP_DIRS = {".git", "notes", "parked", "review", "__pycache__", "node_modules", "vendor"}
NUM_TOKEN = re.compile(r"\{\{[ \t]*([^\s|{}]+)[ \t]*(?:\|[ \t]*([\w,]+)[ \t]*)?\}\}")


def remember(paths, writer):
    for p in paths:
        p = Path(p)
        if p.exists():
            OWN[str(p.resolve())] = (p.stat().st_mtime_ns, writer or "")


def snapshot(talk):
    """{path from talks/: mtime_ns} of the files a talk's page depends on (its folder, shared/js, shared/theme)."""
    out = {}
    for top in (talk, ROOT / "shared" / "js", ROOT / "shared" / "theme"):
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d not in WATCH_SKIP_DIRS and not d.startswith(".")]
            for f in files:
                if f.endswith(WATCH_SKIP_FILES) or f.startswith("."):
                    continue
                full = os.path.join(root, f)
                try:
                    out[os.path.relpath(full, ROOT)] = os.stat(full).st_mtime_ns
                except OSError:
                    pass
    return out


def compile_md(talk):
    """Compile <talk>/slides.md if it changed; returns an error message, or None."""
    if not (talk / "slides.md").exists():
        return None
    with WRITING:
        try:
            result = md_deck.compile_talk(talk)
        except md_deck.CompileError as error:
            return str(error)
        except Exception as error:                      # a bug in the compiler must not take the server down
            return f"md_deck.py failed: {error!r}"
    return None


def check_signature(talk):
    """Changes when any file the number check reads changes (the talk's folder, scripts and data included)."""
    sig = []
    for root, dirs, files in os.walk(talk):
        dirs[:] = sorted(d for d in dirs if d not in CHECK_SKIP_DIRS and not d.startswith("."))
        for f in sorted(files):
            if f.startswith(".") or f.endswith((".saving", ".writing")):
                continue
            try:
                st = os.stat(os.path.join(root, f))
            except OSError:
                continue
            sig.append((root, f, st.st_mtime_ns, st.st_size))
    return hash(tuple(sig))


def numbers_summary(c):
    parts = [f"{c['typed']} typed on slides, {c['typed_notes']} in notes" if c["typed"] or c["typed_notes"] else "none typed",
             f"{c['bound']} bound"]
    if c["bound_problems"]:
        parts.append(f"{c['bound_problems']} bound not found")
    if c["file_problems"]:
        parts.append(f"{c['file_problems']} of {c['files']} data files failing")
    if c["image_problems"]:
        parts.append(f"{c['image_problems']} of {c['images']} images without a current record")
    return "; ".join(parts)


def numbers(talk):
    """The number check of a talk, run again only if one of its files changed; prints what a change did."""
    talk = talk.resolve()
    sig = check_signature(talk)
    with CHECK_LOCK:
        entry = CHECKS.get(talk)
        if entry and entry["sig"] == sig:
            return entry
        try:
            report, error = check_numbers.check(talk), None
        except Exception as e:                           # the check is information; never a server error
            report, error = None, f"check_numbers.py failed: {e!r}"
        digest = json.dumps([report and check_hook.state(report)[0].most_common(), report and
                             sorted(map(list, check_hook.state(report)[2])), report and report["counts"], error],
                            default=str, sort_keys=True)
        old = entry["report"] if entry else None
        version = (entry["version"] + (entry["digest"] != digest)) if entry else 1
        CHECKS[talk] = entry = {"sig": sig, "report": report, "error": error, "version": version, "digest": digest}
    announce(talk, old, report, error)
    return entry


def announce(talk, old, report, error):
    """One line in the server's terminal when the check's result changes (and once for a talk's first page)."""
    stamp = time.strftime("%H:%M:%S")
    if error:
        print(f"[{stamp}] {talk.name}: {error}", flush=True)
        return
    if old is None:
        print(f"[{stamp}] {talk.name}: numbers: {numbers_summary(report['counts'])}", flush=True)
        return
    typed0, _, problems0 = check_hook.state(old)
    typed1, where, problems1 = check_hook.state(report)
    news = []
    for key, n in list((typed1 - typed0).items())[:3]:
        slide, _ = where[key]
        news.append(f"typed {key[1]} on slide {slide}{' (notes)' if key[0] == 'notes' else ''}: {key[2][:70]}")
    gone = sum((typed0 - typed1).values())
    if gone:
        news.append(f"{gone} typed number(s) gone")
    news += [f"{what}: {problem}" for (what, problem) in list((problems1 - problems0))[:3]]
    fixed = list(problems0 - problems1)
    if fixed:
        news.append("fixed: " + ", ".join(sorted({w for w, _ in fixed}))[:160])
    if news or report["counts"] != old["counts"]:
        print(f"[{stamp}] {talk.name}: " + "; ".join(news + [f"now {numbers_summary(report['counts'])}"]), flush=True)


def checker():
    """Checks the talks that have a page open whenever their files change (not while one of their scripts runs)."""
    while True:
        time.sleep(1.0)
        for talk, seen in list(ACTIVE.items()):
            if time.time() - seen > 6 * 3600:
                ACTIVE.pop(talk, None)
                continue
            if code_edit.running(talk):
                continue
            try:
                numbers(talk)
            except Exception as error:                   # never take the server down
                print(f"number check of {talk.name} failed: {error!r}", flush=True)
# characters written back as the named entities the decks already use, so a saved note diffs only where it was edited
ENTITIES = {"≥": "&ge;", "≤": "&le;", "—": "&mdash;", "–": "&ndash;", "−": "&minus;", "→": "&rarr;", "θ": "&theta;",
            "×": "&times;", "·": "&middot;", "τ": "&tau;"}


def note_plain(fragment):
    """A note's text as the rehearsal strip edits it: textContent, whitespace collapsed, and each number bound to data
    (<span data-num>) as {{file:path|fmt}} (rehearse.js sends the same)."""
    def token(m):
        attrs = m.group(1)
        num = re.search(r'data-num="([^"]*)"', attrs).group(1)
        fmt = re.search(r'data-fmt="([^"]*)"', attrs)
        return "{{" + html.unescape(num) + (f"|{fmt.group(1)}" if fmt and fmt.group(1) else "") + "}}"
    fragment = re.sub(r'<span\b([^>]*\bdata-num="[^"]*"[^>]*)>.*?</span>', token, fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def save_note(deck, index, original, text):
    """Write `text` as the speaker notes of top-level slide `index` in `deck` (a path under talks/)."""
    source = deck_edit.read(deck)
    sections = list(re.finditer(r"<section\b[^>]*>(.*?)</section>", source, re.S))
    if not 0 <= index < len(sections):
        return 404, f"slide {index} not found ({len(sections)} slides)", None
    section = sections[index]
    aside = re.search(r'(<aside class="notes">)(.*?)(</aside>)', section.group(0), re.S)
    if not aside:
        return 404, f"slide {index} has no <aside class=\"notes\">", None
    old = note_plain(aside.group(2))
    if old != re.sub(r"\s+", " ", original).strip():
        return 409, "these notes changed on disk since the page loaded; reload the page and edit again", None
    new = html.escape(re.sub(r"\s+", " ", text).strip(), quote=False)
    for char, entity in ENTITIES.items():
        new = new.replace(char, entity)
    new = NUM_TOKEN.sub(lambda m: f'<span data-num="{html.escape(m.group(1))}"'
                                  + (f' data-fmt="{m.group(2)}"' if m.group(2) else "") + "></span>", new)
    start = section.start() + aside.start(2)
    end = section.start() + aside.end(2)
    deck_edit.write(deck, source[:start] + new + source[end:])
    log = deck.parent / "notes" / "note-edits.jsonl"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "file": str(deck.relative_to(ROOT)),
                            "slide": index, "old": old, "new": note_plain(new)}, ensure_ascii=False) + "\n")
    return 200, "saved", new


def save_note_md(talk, index, original, text):
    """The same for a talk written in slides.md: the note is written there and index.html compiled again."""
    status, message, info = md_deck.save_note(talk, index, original, text)
    if status == 200:
        log = talk / "notes" / "note-edits.jsonl"
        log.parent.mkdir(exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"),
                                "file": str((talk / "slides.md").relative_to(ROOT)), "slide": index,
                                "old": info["old"], "new": info["new"]}, ensure_ascii=False) + "\n")
    return status, message, info["html"] if info else None


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128     # a browser opens many connections at once; a short queue shows up as a reset script
    daemon_threads = True        # a stray request never keeps the server alive after Ctrl-C


class Handler(http.server.SimpleHTTPRequestHandler):
    QUIET = ("/__run?", "/__live?", "/__check?", "/__code?")       # polled often: logged only when they fail

    def log_request(self, code="-", size="-"):
        if str(code).startswith(("2", "3")) and self.path.startswith(self.QUIET):
            return
        super().log_request(code, size)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")  # always the files as they are now
        self.send_header("X-Frame-Options", "SAMEORIGIN")   # no other site may frame a deck (the speaker view may)
        super().end_headers()

    def deck(self, path, own=False):
        """The deck file a page path names (a talk's folder means its index.html), or None if it is not one. With
        own=True only a talk's own index.html: what edit mode, notes and code change (never parked.html or a file in
        a subfolder, whose folder would pass for the talk)."""
        try:
            deck = (ROOT / urllib.parse.unquote(str(path)).lstrip("/")).resolve()
            if deck.is_dir():
                deck = deck / "index.html"
            ok = ROOT in deck.parents and deck.suffix == ".html" and deck.exists()
        except (ValueError, OSError):                 # a NUL byte or an unreadable name
            return None
        talk = talk_of(deck) if ok else None
        if not talk or (own and deck != talk / "index.html"):
            return None
        return deck

    def reply(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, write=False):
        """Requests from this machine's own pages only: addressed to localhost or 127.0.0.1 on this port (a page of
        another site that renames its host to this address is refused), from such a page (Origin), and for a write with
        the token this server put into the page."""
        local = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        host = self.headers.get("Host")
        if host is not None and host not in local:
            self.send_error(403, "this server answers only http://localhost and http://127.0.0.1")
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{h}" for h in local}:
            self.send_error(403, "requests from other sites are refused")
            return False
        if self.path.startswith("/__") and self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            self.send_error(403, "requests from other sites are refused")      # e.g. <img src=".../__live"> elsewhere
            return False
        if write and self.headers.get("X-Deck-Token") != TOKEN:
            self.reply(403, {"ok": False, "message": "not saved: this page was served by an earlier run of the deck "
                                                     "server; reload the page (Cmd+R) and try again"})
            return False
        return True

    def do_GET(self):
        guarded(self, self._get)

    def _get(self):
        url = urllib.parse.urlsplit(self.path)
        if not self.allowed(write=url.path in ("/__run", "/__code")):   # reading code or a run's output: the token too
            return
        query = urllib.parse.parse_qs(url.query)
        if url.path == "/__run":
            try:
                return self.reply(200, {"ok": True, **code_edit.poll(query.get("id", [""])[0], int(query.get("since", ["0"])[0]))})
            except code_edit.CodeError as error:
                return self.reply(error.status, {"ok": False, "message": error.message})
        if url.path in ("/__edit", "/__check", "/__live", "/__code"):
            page = query.get("deck", [""])[0]
            deck = self.deck(page, own=url.path in ("/__edit", "/__code"))
            if not deck:
                return self.reply(400, {"ok": False, "message": f"not a deck under {ROOT.name}/: {page}"})
            if url.path == "/__live":
                return self.live(deck.parent)
            if url.path == "/__check":
                ACTIVE[deck.parent.resolve()] = time.time()
                entry = numbers(deck.parent)
                if entry["error"]:
                    return self.reply(200, {"ok": False, "message": entry["error"]})
                return self.reply(200, {"ok": True, "report": entry["report"]})
            if url.path == "/__code":
                return self.code_get(deck, query)
            compile_md(deck.parent)
            with WRITING:
                try:
                    return self.reply(200, {"ok": True, **deck_edit.state(deck)})
                except deck_edit.EditError as error:
                    return self.reply(error.status, {"ok": False, "message": error.message})
        page = self.page(url.path)
        if page:
            return self.serve_page(page)
        return super().do_GET()

    def page(self, path):
        """The HTML file a GET names, if it is a page of a talk (not a bundle, an export or a vendor file)."""
        if not path.endswith((".html", "/")):
            return None
        target = (ROOT / urllib.parse.unquote(path).lstrip("/")).resolve()
        if path.endswith("/"):
            target = target / "index.html"
        if ROOT not in target.parents or target.suffix != ".html":
            return None
        top = target.relative_to(ROOT).parts[0]
        if top.endswith(("-standalone", "-slides")) or top == "shared" or "review" in target.relative_to(ROOT).parts:
            return None
        if not target.exists() and not (target.name == "index.html" and (target.parent / "slides.md").exists()):
            return None
        return target

    def serve_page(self, page):
        """A talk's page: compiled from slides.md first if it has one, with live reload (and any compile error)."""
        problem = compile_md(page.parent) if page.name == "index.html" else None
        ACTIVE[page.parent.resolve()] = time.time()
        if not page.exists():
            return self.send_error(500, f"slides.md did not compile: {problem}")
        text = page.read_text()
        extra = ""
        if problem:
            extra += ('<div style="position:fixed;left:0;right:0;top:0;z-index:99;padding:10px 16px;background:#7a1f1f;'
                      'color:#fff;font:15px/1.4 -apple-system,Helvetica,sans-serif">slides.md: '
                      + html.escape(problem) + " (showing the last index.html that compiled)</div>")
        extra += f"<script>window.DeckToken = {json.dumps(TOKEN)};</script>"   # for saving from the page (POST)
        if LIVE:
            extra += '<script src="/shared/js/live.js"></script>'
        if extra:
            cut = text.rfind("</body>")
            text = text[:cut] + extra + text[cut:] if cut != -1 else text + extra
        data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def live(self, talk):
        """Server-sent events: which of the talk's files changed (and who wrote them), as they change."""
        if not LIVE:
            self.send_response(204)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        before = snapshot(talk)
        last_error, quiet = None, time.time()
        talk_key = talk.resolve()
        seen = CHECKS.get(talk_key, {}).get("version")
        try:
            self.wfile.write(b": live\n\n")
            self.wfile.flush()
            while True:
                time.sleep(0.35)
                ACTIVE[talk_key] = time.time()
                entry = CHECKS.get(talk_key)
                if entry and entry["version"] != seen:
                    seen = entry["version"]
                    self.event({"numbers": entry["report"]["counts"] if entry["report"] else None, "problem": entry["error"]})
                    quiet = time.time()
                if code_edit.running(talk):              # a script is writing: one change when it is done
                    if time.time() - quiet > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        quiet = time.time()
                    continue
                now = snapshot(talk)
                changed = sorted(set(now.items()) ^ set(before.items()))
                if not changed:
                    if time.time() - quiet > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        quiet = time.time()
                    continue
                paths = sorted({p for p, _ in changed})
                if any(p.endswith("/slides.md") for p in paths):
                    error = compile_md(talk)
                    if error != last_error:
                        self.event({"error": error})
                        last_error = error
                    now = snapshot(talk)
                    paths = sorted({p for p, _ in set(now.items()) ^ set(before.items())})
                items = []
                for p in paths:
                    own = OWN.get(str((ROOT / p).resolve()))
                    items.append({"path": p, "writer": own[1] if own and own[0] == now.get(p) else None})
                self.event({"changed": items})
                before, quiet = now, time.time()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def event(self, payload):
        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
        self.wfile.flush()

    def do_HEAD(self):
        if self.allowed():
            super().do_HEAD()

    def do_POST(self):
        guarded(self, self._post)

    def _post(self):
        if not self.allowed(write=True):
            return
        if self.path == "/__edit":
            return self.edit()
        if self.path in ("/__code", "/__run"):
            return self.code_post()
        if self.path != "/__notes":
            return self.send_error(404)
        try:
            body = request_body(self)
            deck = self.deck(body["deck"], own=True)
            fragment = None
            if not deck:
                status, message = 400, f"not a deck under {ROOT.name}/: {body['deck']}"
            elif deck.name == "index.html" and (deck.parent / "slides.md").exists():
                with WRITING:
                    status, message, fragment = save_note_md(deck.parent, int(body["index"]), body["original"], body["text"])
                    remember([deck, deck.parent / "slides.md"], self.headers.get("X-Deck-Writer"))
            else:
                with WRITING:
                    status, message, fragment = save_note(deck, int(body["index"]), body["original"], body["text"])
                    remember([deck], self.headers.get("X-Deck-Writer"))
        except (KeyError, ValueError, TypeError) as error:
            status, message = 400, f"bad request: {error}"
        except md_deck.CompileError as error:
            status, message = 409, str(error)
        reply = json.dumps({"ok": status == 200, "message": message, "html": fragment}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def edit(self):
        """A change from edit mode (shared/js/edit.js), applied by shared/tools/deck_edit.py."""
        try:
            body = request_body(self)
            deck = self.deck(body["deck"], own=True)
            if not deck:
                return self.reply(400, {"ok": False, "message": f"not a talk's index.html under {ROOT.name}/: {body['deck']}"})
            with WRITING:
                try:
                    return self.reply(200, deck_edit.apply(deck, body, ROOT))
                finally:
                    remember([deck, deck.parent / "slides.md"], self.headers.get("X-Deck-Writer"))
        except deck_edit.EditError as error:
            return self.reply(error.status, {"ok": False, "message": error.message})
        except (KeyError, ValueError, TypeError) as error:
            return self.reply(400, {"ok": False, "message": f"bad request: {error!r}"})


def talk_of(path):
    """The talk a file belongs to: the folder right under ROOT that holds it, if that folder is a talk (index.html or
    slides.md; not shared/, a dot folder or a bundle)."""
    try:
        rel = Path(path).resolve().relative_to(ROOT)
    except ValueError:
        return None
    if len(rel.parts) < 2:
        return None
    top = rel.parts[0]
    if top.startswith(".") or top == "shared" or top.endswith(("-standalone", "-slides")):
        return None
    talk = ROOT / top
    return talk if (talk / "index.html").is_file() or (talk / "slides.md").is_file() else None


def request_body(handler):
    """The JSON object a POST carries (ValueError if it is not one)."""
    body = json.loads(handler.rfile.read(int(handler.headers.get("Content-Length", 0) or 0)) or b"null")
    if not isinstance(body, dict):
        raise ValueError("the body must be a JSON object")
    return body


def guarded(handler, fn):
    """Run a request; a bug answers 500 with the error (and prints the traceback here) instead of closing the
    connection without a word."""
    try:
        fn()
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as error:                     # noqa: BLE001 - every route answers, whatever went wrong
        import traceback
        traceback.print_exc()
        try:
            handler.reply(500, {"ok": False, "message": f"the deck server failed on this request: {error!r}"})
        except Exception:                          # noqa: BLE001 - the reply had already started
            pass


def code_reply(handler, fn):
    try:
        return handler.reply(200, {"ok": True, **fn()})
    except code_edit.CodeError as error:
        return handler.reply(error.status, {"ok": False, "message": error.message})
    except (KeyError, ValueError, TypeError) as error:
        return handler.reply(400, {"ok": False, "message": f"bad request: {error!r}"})


def _code_get(self, deck, query):
    """GET /__code: ?find=<json {refs, names}> the files behind an item (and every editable file of the talk);
    ?file=<path>[&for=<output>] one file, with how to run it."""
    talk = deck.parent.resolve()
    if "find" in query:
        def find():
            ask = json.loads(query["find"][0])
            return {"candidates": code_edit.candidates(talk, ask.get("refs", []), ask.get("names", []), deck.read_text()),
                    "files": code_edit.listing(talk)}
        return code_reply(self, find)
    return code_reply(self, lambda: code_edit.read(talk, query.get("file", [""])[0], query.get("for", [None])[0]))


def _code_post(self):
    """POST /__code {deck, file, sha, text}: save. POST /__run {deck, file, python, args, cwd} or {deck, stop}."""
    try:
        body = request_body(self)
    except ValueError as error:
        return self.reply(400, {"ok": False, "message": f"bad request: {error}"})
    deck = self.deck(body.get("deck", ""), own=True)
    if not deck:
        return self.reply(400, {"ok": False, "message": f"not a deck under {ROOT.name}/: {body.get('deck')}"})
    talk = deck.parent.resolve()
    if self.path == "/__code":
        return code_reply(self, lambda: code_edit.save(talk, body["file"], body["sha"], body["text"]))
    if body.get("stop"):
        return code_reply(self, lambda: code_edit.stop(body["stop"]))
    return code_reply(self, lambda: code_edit.start(talk, body["file"], body.get("python"), body.get("args", ""), body.get("cwd", ".")))


Handler.code_get = _code_get
Handler.code_post = _code_post


def listener(port):
    """(pid, command) of the process listening on 127.0.0.1:port, or None."""
    found = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout.split()
    if not found:
        return None
    pid = int(found[0])
    command = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return pid, command


def stop(port):
    """Stop a deck server on the port; refuse anything that is not one (another app may own the port)."""
    found = listener(port)
    if not found:
        print(f"nothing is listening on port {port}")
        return True
    pid, command = found
    if not re.search(r"(^|[\s/])shared/serve\.py\b|\bhttp\.server\b", command):
        print(f"port {port} belongs to something else, left alone: pid {pid}: {command}")
        return False
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not listener(port):
            print(f"stopped pid {pid} on port {port}")
            return True
        time.sleep(0.1)
    print(f"pid {pid} did not stop within 5 s; stop it by hand: kill {pid}")
    return False


def main():
    parser = argparse.ArgumentParser(description="Serve talks/ locally (and save notes and slide edits from the browser).")
    parser.add_argument("port", nargs="?", type=int, default=8000)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--restart", action="store_true", help="stop the deck server on this port, then serve")
    action.add_argument("--stop", action="store_true", help="stop the deck server on this port")
    action.add_argument("--status", action="store_true", help="say what listens on this port")
    parser.add_argument("--no-live", action="store_true", help="no live reload (for presenting)")
    parser.add_argument("--python", help="the interpreter edit mode runs a script with when its record names none here")
    args = parser.parse_args()
    global LIVE, PORT
    LIVE = not args.no_live
    port = PORT = args.port
    if args.python:
        code_edit.PYTHON = os.path.expanduser(args.python)
    if args.status:
        found = listener(port)
        print(f"port {port}: " + (f"pid {found[0]}: {found[1]}" if found else "free"))
        return
    if args.stop:
        sys.exit(0 if stop(port) else 1)
    if args.restart and not stop(port):
        sys.exit(1)
    handler = functools.partial(Handler, directory=str(ROOT))
    try:
        server = Server(("127.0.0.1", port), handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        found = listener(port)
        print(f"port {port} is taken" + (f" by pid {found[0]}: {found[1]}" if found else "") +
              "\nserve on another port, replacing a deck server already there: python3 shared/serve.py --restart 8765")
        sys.exit(1)
    threading.Thread(target=checker, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # --stop: end as on Ctrl-C
    with server:
        print(f"serving {ROOT} at http://localhost:{port}/" + ("" if LIVE else " (no live reload)"), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            code_edit.stop_all()                   # a script started from edit mode does not outlive the server


if __name__ == "__main__":
    main()
