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
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# characters written back as the named entities the decks already use, so a saved note diffs only where it was edited
ENTITIES = {"≥": "&ge;", "≤": "&le;", "—": "&mdash;", "–": "&ndash;", "−": "&minus;", "→": "&rarr;", "θ": "&theta;",
            "×": "&times;", "·": "&middot;", "τ": "&tau;"}


def note_plain(fragment):
    """A note's text as the browser's textContent sees it, whitespace collapsed (rehearse.js sends the same)."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def save_note(deck, index, original, text):
    """Write `text` as the speaker notes of top-level slide `index` in `deck` (a path under talks/)."""
    source = deck.read_text()
    sections = list(re.finditer(r"<section\b[^>]*>(.*?)</section>", source, re.S))
    if not 0 <= index < len(sections):
        return 404, f"slide {index} not found ({len(sections)} slides)"
    section = sections[index]
    aside = re.search(r'(<aside class="notes">)(.*?)(</aside>)', section.group(0), re.S)
    if not aside:
        return 404, f"slide {index} has no <aside class=\"notes\">"
    old = note_plain(aside.group(2))
    if old != re.sub(r"\s+", " ", original).strip():
        return 409, "these notes changed on disk since the page loaded; reload the page and edit again"
    new = html.escape(re.sub(r"\s+", " ", text).strip(), quote=False)
    for char, entity in ENTITIES.items():
        new = new.replace(char, entity)
    start = section.start() + aside.start(2)
    end = section.start() + aside.end(2)
    tmp = deck.with_suffix(deck.suffix + ".saving")
    tmp.write_text(source[:start] + new + source[end:])
    os.replace(tmp, deck)
    log = deck.parent / "notes" / "note-edits.jsonl"
    log.parent.mkdir(exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "file": str(deck.relative_to(ROOT)),
                            "slide": index, "old": old, "new": note_plain(new)}, ensure_ascii=False) + "\n")
    return 200, "saved"


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128     # a browser opens many connections at once; a short queue shows up as a reset script
    daemon_threads = True        # a stray request never keeps the server alive after Ctrl-C


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")  # always the files as they are now
        super().end_headers()

    def do_POST(self):
        if self.path != "/__notes":
            return self.send_error(404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            deck = (ROOT / body["deck"].lstrip("/")).resolve()
            if deck.is_dir():
                deck = deck / "index.html"
            if ROOT not in deck.parents or deck.suffix != ".html" or not deck.exists():
                status, message = 400, f"not a deck under {ROOT.name}/: {body['deck']}"
            else:
                status, message = save_note(deck, int(body["index"]), body["original"], body["text"])
        except (KeyError, ValueError, TypeError) as error:
            status, message = 400, f"bad request: {error}"
        reply = json.dumps({"ok": status == 200, "message": message}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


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
    if "serve.py" not in command and "http.server" not in command:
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
    parser = argparse.ArgumentParser(description="Serve talks/ locally (and save speaker notes from the rehearsal strip).")
    parser.add_argument("port", nargs="?", type=int, default=8000)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--restart", action="store_true", help="stop the deck server on this port, then serve")
    action.add_argument("--stop", action="store_true", help="stop the deck server on this port")
    action.add_argument("--status", action="store_true", help="say what listens on this port")
    args = parser.parse_args()
    port = args.port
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
    with server:
        print(f"serving {ROOT} at http://localhost:{port}/")
        server.serve_forever()


if __name__ == "__main__":
    main()
