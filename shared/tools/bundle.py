#!/usr/bin/env python3
"""Bundle a talk into one HTML file that opens from disk, with no server (any talk; standard library only).

    python3 shared/tools/bundle.py <talk>                  # -> <talk>-standalone/index.html, then checks it in Chrome
    python3 shared/tools/bundle.py <talk> --compare 8765   # + photographs every click of the served deck and of the
                                                           #   bundle, and reports any click whose picture differs
    python3 shared/tools/bundle.py <talk> --no-notes       # a copy to send -> <talk>-slides/: no speaker notes, no
                                                           #   HTML comments, no rehearsal strip; checked for each
    options: --out DIR   --include GLOB   --exclude GLOB (both repeatable)   --max-inline MB (25)   --wait MS (400)
             --no-check   --no-number-check   --force

Why: the decks fetch their data, and Chrome refuses fetch() from a page opened as a file, so a deck normally runs only
through shared/serve.py. The bundle carries what the deck loads inside its own HTML:
  - stylesheets (with their @import and url() files) and scripts become inline <style> and <script> blocks, their other
    attributes kept (rehearse.js still reads data-wpm);
  - images, icons, fonts and captions named in tags, attributes and CSS become data: URIs;
  - files the deck's code reads at run time are found by following every quoted path in the deck's own scripts, its
    HTML attributes and the files so found (the icon paths inside a JSON file come too, but not the source files a
    JSON "meta" block names; a template path such as `data/${x}.json` is followed as data/*.json). JSON, CSV and
    images among them go into <script type="application/x-talk-file"> blocks, and a small runtime at the top of the
    page answers fetch() and image src/href from those blocks. Everything else is passed to the browser unchanged;
  - videos and audio, and images over --max-inline, are copied next to the HTML at the same relative paths (media/...).
    Besides them the folder holds manifest.json, which lists every source file, its sha256 and how it went in.
Not covered: paths assembled by string concatenation, XMLHttpRequest, ES-module imports, workers, CSS url() set from
JavaScript. Name such files with --include; the check finds what is missing.

The check (on unless --no-check) opens the bundle from disk in headless Chrome with every host unreachable. It walks every
slide and click with Reveal.next(), opens the speaker view and reports: exceptions, console errors, broken images, files
asked of the runtime that it does not hold, any network request, and any file read from outside the bundle's folder
(which would work on this machine and fail from a USB stick). The exit status is 1 if it saw a problem.

--no-notes removes every <aside class="notes"> and data-notes= from the deck's HTML, every HTML comment in it (they hold
the author's working remarks), and the rehearse.js script tag (the strip only shows notes). The speaker view (S) still
opens, with slides and timer and an empty notes pane. It then checks that the written page holds no note or comment
but the bundler's own banner, that no slide of the running deck has notes (reveal's getSlideNotes, so notes a script
adds count too) and that the speaker view shows none. Comments inside scripts and stylesheets are their code and stay.

shared/js/edit.js (edit mode) is left out of every bundle: it saves through shared/serve.py, which a bundle runs without
(live reload, shared/js/live.js, is added only by the server and never reaches a bundle).

A talk written in markdown (<talk>/slides.md) is compiled into its index.html first (shared/tools/md_deck.py).

Then shared/tools/check_numbers.py checks that every number shown traces to data/ (no number typed by hand, every data
file and image with a current record). The bundle is written either way; the exit status is 1 if that check fails.
--no-number-check skips it.

The output is a build product: never edit it, bundle again. Notes edited in its rehearsal strip (E) cannot be saved;
edit them in the served deck.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import fnmatch
import glob
import hashlib
import html
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

TALKS = Path(__file__).resolve().parents[2]
TOOL = "shared/tools/bundle.py"

TEXT = {".json": "application/json", ".geojson": "application/geo+json", ".topojson": "application/json",
        ".csv": "text/csv", ".tsv": "text/tab-separated-values", ".txt": "text/plain", ".xml": "application/xml",
        ".vtt": "text/vtt"}
IMAGE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".avif": "image/avif", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp"}
FONT = {".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf"}
MEDIA = {".mp4", ".m4v", ".webm", ".mov", ".ogv", ".ogg", ".mp3", ".m4a", ".wav", ".aac", ".flac", ".opus"}
CODE = {".js", ".mjs", ".css"}

# attributes whose value the browser itself loads (the reveal.js ones included); "*" = on any element
LOADERS = {
    "src": {"img", "video", "audio", "source", "track", "iframe", "embed", "input", "frame"},
    "href": {"link", "image", "use", "feimage"},
    "xlink:href": {"image", "use", "feimage"},
    "poster": {"video"}, "data": {"object"}, "srcset": {"img", "source"},
    "data-src": {"img", "video", "audio", "source", "iframe", "track"},          # reveal.js lazy loading
    "data-background": "*", "data-background-image": "*", "data-background-video": "*",
    "data-background-iframe": "*", "data-preview-image": "*", "data-preview-video": "*",
}
LISTS = {"srcset", "data-background-video"}   # comma-separated values
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
# a quoted path in code or JSON: preceded by a quote, ending in an extension, followed by a quote (or ?query / #hash)
QUOTED_PATH = re.compile(r"""(?<=["'`])((?:[^"'`\s<>{}$\\]|\$\{[^}`]*\})+?\.[A-Za-z0-9]{1,6})(?=[?#][^"'`\s]*["'`]|["'`])""")
TEMPLATE = re.compile(r"\$\{[^}`]*\}")
PATH_LIKE = re.compile(r"^[^\s<>\"'`]+\.[A-Za-z0-9]{1,6}(?:[?#].*)?$")
CSS_IMPORT = re.compile(r"""@import\s+(?:url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)|"([^"]*)"|'([^']*)')\s*([^;]*);""", re.I)
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"\s]*))\s*\)""", re.I)
UNSAFE_IN_SCRIPT = re.compile(r"</script|<!--", re.I)


def kind_of(path: Path) -> str:
    s = path.suffix.lower()
    if s in TEXT:
        return "text"
    if s in IMAGE:
        return "image"
    if s in FONT:
        return "font"
    if s in MEDIA:
        return "media"
    if s in CODE:
        return "code"
    return "other"


def mime_of(path: Path) -> str:
    s = path.suffix.lower()
    return TEXT.get(s) or IMAGE.get(s) or FONT.get(s) or "application/octet-stream"


def mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} KB"


def script_safe(text: str) -> str:
    """JavaScript that can sit inside <script>: no </script or <!-- the HTML parser would act on (\\x3C is the same
    character inside strings, template literals and regular expressions)."""
    return re.sub(r"<(?=/script|!--)", r"\\x3C", text, flags=re.I)


def strip_source_maps(text: str) -> str:
    text = re.sub(r"^[ \t]*//[#@][ \t]*sourceMappingURL=.*$", "", text, flags=re.M)
    return re.sub(r"/\*[#@][ \t]*sourceMappingURL=[^*]*\*/", "", text)


def retag(raw: str, changes: dict) -> str:
    """The start tag `raw` with the named attributes' values replaced (value None removes the attribute); spelling,
    order and spacing of everything else kept."""
    head = re.match(r"<[^\s/>]+", raw)
    pos, out = head.end(), [raw[:head.end()]]
    attr = re.compile(r"""(\s*)([^\s"'>/=]+)(\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?""")
    while True:
        m = attr.match(raw, pos)
        if not m or m.end() == pos:
            break
        name = m.group(2).lower()
        if name in changes:
            value = changes[name]
            if value is not None:
                out.append(f'{m.group(1)}{m.group(2)}="{html.escape(value, quote=True)}"')
        else:
            out.append(m.group(0))
        pos = m.end()
    out.append(raw[pos:])
    return "".join(out)


class Tags(HTMLParser):
    """Every start tag with its offsets, the body range of each <script> and <style>, where each <aside> closes, and
    the range of every HTML comment (comments inside scripts and styles are their code, not HTML comments)."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.text, self.items, self.head_end, self._raw = text, [], None, None
        self.comments, self._asides = [], []
        self._lines = [0] + [m.end() for m in re.finditer("\n", text)]
        self.feed(text)
        self.close()

    def _pos(self) -> int:
        line, col = self.getpos()
        return self._lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start, raw = self._pos(), self.get_starttag_text()
        assert self.text.startswith(raw, start), f"parser offset drift at <{tag}>"
        item = {"tag": tag, "attrs": attrs, "start": start, "end": start + len(raw), "raw": raw}
        self.items.append(item)
        if tag in ("script", "style"):
            self._raw = item
        elif tag == "aside":
            self._asides.append(item)

    def handle_startendtag(self, tag, attrs):
        start, raw = self._pos(), self.get_starttag_text()
        self.items.append({"tag": tag, "attrs": attrs, "start": start, "end": start + len(raw), "raw": raw})

    def handle_endtag(self, tag):
        start = self._pos()
        if self._raw is not None and tag == self._raw["tag"]:
            self._raw["body_end"], self._raw["close_end"] = start, self.text.index(">", start) + 1
            self._raw = None
        elif tag == "head" and self.head_end is None:
            self.head_end = start
        elif tag == "aside" and self._asides:
            self._asides.pop()["close_end"] = self.text.index(">", start) + 1

    def handle_comment(self, data):
        start = self._pos()
        assert self.text.startswith("<!--", start), "parser offset drift at a comment"
        self.comments.append((start, self.text.index(">", start + 4 + len(data)) + 1))


RUNTIME = r"""
// Talk bundle runtime (shared/tools/bundle.py). The deck's run-time files sit in the <script type="application/x-talk-file">
// blocks below, keyed by their path relative to the talk folder. A page opened from disk may not fetch() files beside it,
// so fetch() and image src/href are answered from those blocks; anything else is passed to the browser unchanged.
(function () {
  "use strict";
  const DEPTH = __DEPTH__, MARK = "~talk";
  const ROOT = "https://talk-bundle.invalid/" + (MARK + "/").repeat(DEPTH);
  const HERE = new URL(".", location.href).href;
  const misses = [], served = new Set();
  let index = null;

  function key(ref) {                    // a URL as the deck wrote it -> its path relative to the talk folder, or null
    if (typeof ref !== "string" || ref === "" || ref.startsWith("//")) return null;
    try {
      let url;
      if (/^[a-z][a-z\d+.-]*:/i.test(ref)) {
        const abs = new URL(ref).href.split(/[?#]/)[0];
        if (!abs.startsWith(HERE)) return null;                  // only files beside this page
        url = new URL(abs.slice(HERE.length), ROOT);
      } else url = new URL(ref, ROOT);
      const segs = url.pathname.split("/").slice(1).map(decodeURIComponent);
      let i = 0;
      while (i < DEPTH && segs[i] === MARK) i += 1;
      return "../".repeat(DEPTH - i) + segs.slice(i).join("/");
    } catch (e) { return null; }
  }

  function file(k) {
    if (k === null) return null;
    if (!index) {
      index = new Map();
      for (const el of document.querySelectorAll('script[type="application/x-talk-file"]')) index.set(el.dataset.path, { el });
    }
    return index.get(k) || null;
  }

  const type = (f) => f.el.dataset.type;
  const isBase64 = (f) => f.el.dataset.encoding === "base64";
  function body(f) {
    if (!isBase64(f)) return f.el.textContent;
    if (!f.bytes) {
      const s = atob(f.el.textContent), b = new Uint8Array(s.length);
      for (let i = 0; i < s.length; i += 1) b[i] = s.charCodeAt(i);
      f.bytes = b;
    }
    return f.bytes;
  }
  const dataURL = (f) => isBase64(f) ? `data:${type(f)};base64,${f.el.textContent}`
                                     : `data:${type(f)};charset=utf-8,${encodeURIComponent(f.el.textContent)}`;

  const nativeFetch = window.fetch;
  window.fetch = function (input, init) {
    const ref = input instanceof Request ? input.url : String(input);
    const method = String((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const k = key(ref), f = method === "GET" || method === "HEAD" ? file(k) : null;
    if (f) {
      served.add(k);
      const response = new Response(method === "HEAD" ? null : body(f), { status: 200, headers: { "Content-Type": type(f) } });
      Object.defineProperty(response, "url", { value: new URL(ref, location.href).href });
      return Promise.resolve(response);
    }
    if (k !== null && method === "GET") {
      misses.push(k);
      console.error(`talk bundle: ${k} is not in this bundle (add it with bundle.py --include ${k})`);
    }
    return nativeFetch.call(window, input, init);
  };

  // images whose path the deck sets at run time: img.src = ..., setAttribute("src" | "href" | "xlink:href", ...)
  function swap(el, value) {
    if (typeof value !== "string" || !(el instanceof HTMLImageElement || el instanceof SVGImageElement)) return value;
    const k = key(value), f = file(k);
    if (!f || !/^image\//.test(type(f))) return value;
    served.add(k);
    return dataURL(f);
  }
  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  Object.defineProperty(HTMLImageElement.prototype, "src", { ...src, set(value) { src.set.call(this, swap(this, value)); } });
  const IMAGE_ATTR = /^(src|href|xlink:href)$/i;
  const setAttribute = Element.prototype.setAttribute, setAttributeNS = Element.prototype.setAttributeNS;
  Element.prototype.setAttribute = function (name, value) {
    return setAttribute.call(this, name, IMAGE_ATTR.test(name) ? swap(this, value) : value);
  };
  Element.prototype.setAttributeNS = function (ns, name, value) {
    return setAttributeNS.call(this, ns, name, IMAGE_ATTR.test(name) ? swap(this, value) : value);
  };

  window.TalkBundle = { key, has: (ref) => !!file(key(ref)), misses, served };
})();
"""


class Bundle:
    def __init__(self, talk: Path, entry: str, out: Path, max_inline: int, exclude=(), notes: bool = True):
        self.talk, self.entry, self.out, self.max_inline, self.exclude = talk, entry, out, max_inline, list(exclude)
        self.notes = notes     # False: speaker notes, HTML comments and the rehearsal strip are left out
        self.dropped = {"notes": 0, "data-notes": 0, "html_comments": 0, "scripts": []}
        self.excluded = set()
        self.store = {}        # key (path relative to the talk) -> Path, served by the runtime
        self.copies = {}       # Path -> destination relative to the bundle folder
        self.used = {}         # Path -> set of ways it went in
        self.warnings = []
        self.scanned = set()
        self.inlined_code = set()
        self.templates = {}    # template pattern -> number of files it matched

    # ---- paths
    def rel(self, path: Path) -> str:
        return Path(os.path.relpath(path, self.talk)).as_posix()

    def label(self, path: Path) -> str:
        try:
            return path.relative_to(TALKS).as_posix()
        except ValueError:
            return str(path)

    def resolve(self, ref: str, base: Path):
        """A local reference -> (path, '#fragment'), or None for URLs that are not files (data:, http:, #id, ...)."""
        ref = ref.strip()
        if not ref or ref.startswith(("#", "//", "/")) or SCHEME.match(ref):
            return None
        frag = "#" + ref.split("#", 1)[1] if "#" in ref else ""
        ref = urllib.parse.unquote(ref.split("#", 1)[0].split("?", 1)[0])
        return (Path(os.path.normpath(base / ref)), frag) if ref else None

    def warn(self, text: str):
        if text not in self.warnings:
            self.warnings.append(text)

    def mark(self, path: Path, how: str):
        self.used.setdefault(path, set()).add(how)

    # ---- the ways a file goes in
    def data_uri(self, path: Path) -> str:
        self.mark(path, "data-uri")
        return f"data:{mime_of(path)};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"

    def copy(self, path: Path) -> str:
        """Copy beside the HTML at the same relative path (a path above the talk goes under _up/); the URL to it."""
        dest = "/".join("_up" if part == ".." else part for part in self.rel(path).split("/"))
        self.copies[path] = dest
        self.mark(path, "copied")
        return urllib.parse.quote(dest)

    def add_to_store(self, path: Path):
        key = self.rel(path)
        if key in self.store:
            return
        self.store[key] = path
        self.mark(path, "file-block")
        if kind_of(path) != "text":
            return
        text, where = path.read_text(encoding="utf-8", errors="replace"), self.label(path)
        if path.suffix.lower() in (".json", ".geojson", ".topojson"):
            try:
                self.scan_json(json.loads(text), where)
                return
            except ValueError:
                pass
        if path.suffix.lower() in (".csv", ".tsv"):
            for field in re.split(r"[,\t\r\n]", text):
                field = field.strip().strip('"')
                if PATH_LIKE.match(field):
                    self.mention(field, self.talk, where)
            return
        self.scan(text, where)

    def scan_json(self, value, where: str):
        """Every string value that names a file, except inside "meta" blocks: those record where the numbers came from
        (README.md, "Conventions"), and the deck never loads them."""
        if isinstance(value, dict):
            for k, v in value.items():
                if k != "meta":
                    self.scan_json(v, where)
        elif isinstance(value, list):
            for v in value:
                self.scan_json(v, where)
        elif isinstance(value, str) and len(value) < 300 and PATH_LIKE.match(value):
            self.mention(value, self.talk, where)

    # ---- references
    def load(self, ref: str, base: Path, where: str, tag: str = "") -> str:
        """A value the browser loads by itself (img src, CSS url(), ...): the value to write in its place."""
        if ref.strip().lower().startswith(("http:", "https:", "//")):
            self.warn(f"{where} loads {ref} from the network: it will fail offline")
            return ref
        found = self.resolve(ref, base)
        if not found or not PATH_LIKE.match(ref.strip()):     # e.g. data-background="rgb(0, 0, 0)": not a file
            return ref
        path, frag = found
        if not path.is_file():
            self.warn(f"{where} names {ref}, which does not exist")
            return ref
        kind = kind_of(path)
        if tag == "use":
            self.warn(f"{where} uses {ref}: an SVG <use> of another file does not work from disk; inline the SVG")
            return self.copy(path) + frag
        if kind in ("image", "font", "text") and path.stat().st_size <= self.max_inline:
            return self.data_uri(path) + frag
        if kind in ("image", "font"):
            self.warn(f"{self.label(path)} ({mb(path.stat().st_size)}) is over --max-inline: copied beside the HTML")
        elif kind not in ("media",):
            self.warn(f"{where} loads {ref}: copied beside the HTML, but the files it loads itself are not bundled")
        return self.copy(path) + frag

    def mention(self, ref: str, base: Path, where: str):
        """A path the deck's code may read at run time (a data-* attribute, a string in a script or a JSON file)."""
        found = self.resolve(ref, base)
        if not found:
            return
        path = found[0]
        if not path.is_file():
            return
        if any(fnmatch.fnmatch(self.rel(path), pattern) for pattern in self.exclude):
            self.excluded.add(self.rel(path))
            return
        kind = kind_of(path)
        if kind in ("text", "image", "font"):
            self.add_to_store(path)
        elif kind == "media":
            if self.rel(path).startswith("../"):
                self.warn(f"{where} names {ref}, outside the talk folder: copied to {self.copy(path)}, but the deck "
                          f"still asks for {ref}")
            else:
                self.copy(path)
        elif kind == "code" and path not in self.inlined_code:
            self.warn(f"{where} names {ref}, which no <script> or <link> tag loads: if the deck loads it at run time "
                      f"it is missing from the bundle")

    def scan(self, text: str, where: str):
        """Follow every quoted path in `text`; a template literal's ${...} parts match any name within one folder."""
        for m in QUOTED_PATH.finditer(text):
            ref = m.group(1)
            if "${" not in ref:
                self.mention(ref, self.talk, where)
                continue
            parts = TEMPLATE.split(ref)
            if not parts[0] or parts[0].startswith("/"):
                continue                                          # starts with a variable: too wide to follow
            pattern = "*".join(glob.escape(p) for p in parts)
            matches = [Path(p) for p in sorted(glob.glob(os.path.join(self.talk, pattern))) if os.path.isfile(p)]
            self.templates[ref] = len(matches)
            for p in matches:
                self.mention(self.rel(p), self.talk, f"{where} (template {ref})")

    # ---- stylesheets and scripts
    def css(self, text: str, base: Path, where: str, depth: int = 0) -> str:
        imports = []

        def inline_import(m):
            ref = next(g for g in m.groups()[:5] if g is not None)
            media = m.group(6).strip()
            if ref.lower().startswith(("http:", "https:", "//")):
                self.warn(f"{where} imports {ref} from the network: it will fail offline")
                return m.group(0)
            found = self.resolve(ref, base)
            if not found or not found[0].is_file():
                self.warn(f"{where} imports {ref}, which does not exist")
                return ""
            path = found[0]
            if depth > 20:
                sys.exit(f"bundle: @import loop at {self.label(path)}")
            self.mark(path, "css")
            inner = self.css(path.read_text(encoding="utf-8"), path.parent, self.label(path), depth + 1)
            block = f"/* {self.label(path)} */\n{inner}\n"
            imports.append(f"@media {media} {{\n{block}}}\n" if media else block)
            return f"\0import{len(imports) - 1}\0"

        def inline_url(m):
            ref = next(g for g in m.groups() if g is not None)
            if not ref or ref.startswith(("data:", "#")):
                return m.group(0)
            return f'url("{self.load(ref, base, where)}")'

        text = CSS_IMPORT.sub(inline_import, text)
        text = re.sub(r"@charset\s+[^;]+;", "", text)
        text = CSS_URL.sub(inline_url, text)
        text = re.sub(r"\0import(\d+)\0", lambda m: imports[int(m.group(1))], text)
        return strip_source_maps(text)

    def script(self, path: Path, attrs: list, where: str) -> str:
        code = strip_source_maps(path.read_text(encoding="utf-8"))
        self.mark(path, "script")
        self.inlined_code.add(path)
        vendored = path.is_relative_to(TALKS) and "vendor" in path.relative_to(TALKS).parts
        if not vendored:                    # reveal.js and d3 name no deck files; their strings are noise
            self.scan(code, self.label(path))
        names = {k.lower() for k, _ in attrs}
        kept = [(k, v) for k, v in attrs if k.lower() not in ("src", "integrity", "crossorigin", "referrerpolicy")]
        module = (dict(attrs).get("type") or "").strip().lower() == "module"
        if module and re.search(r"^\s*(import|export)\b|\bimport\s*\(", code, re.M):
            self.warn(f"{where}: {self.label(path)} is an ES module with imports, which cannot be inlined; "
                      f"bundle it with a JavaScript bundler first")
        if "onload" in names:
            self.warn(f"{where}: onload= on {self.label(path)} will not fire once the script is inline")
        kept.append(("data-bundled-from", self.rel(path)))
        attr_text = "".join(f" {k}" if v is None else f' {k}="{html.escape(v, quote=True)}"' for k, v in kept)
        if not module and names & {"defer", "async"}:     # keep the timing: an inline script ignores defer/async
            uri = "data:text/javascript;base64," + base64.b64encode(code.encode("utf-8")).decode("ascii")
            return f'<script{attr_text} src="{uri}"></script>'
        return f"<script{attr_text}>{script_safe(code)}</script>"

    # ---- the page
    def build(self) -> str:
        source = self.talk / self.entry
        text = source.read_text(encoding="utf-8")
        self.mark(source, "page")
        tags = Tags(text)
        edits = []                        # (start, end, replacement)
        page = self.entry
        drops = []                        # with --no-notes: each <aside class="notes"> and HTML comment, (start, end)
        if not self.notes:
            for item in tags.items:
                if item["tag"] == "aside" and "notes" in (dict(item["attrs"]).get("class") or "").split():
                    if "close_end" not in item:
                        sys.exit(f"bundle: an <aside class=\"notes\"> in {page} is never closed; cannot remove it safely")
                    drops.append(self.whole_lines(text, item["start"], item["close_end"]))
                    self.dropped["notes"] += 1
            for start, end in tags.comments:
                if not any(s <= start < e for s, e in drops):
                    drops.append(self.whole_lines(text, start, end))
                    self.dropped["html_comments"] += 1
            edits += [(s, e, "") for s, e in drops]
        for item in tags.items:
            tag, attrs, raw = item["tag"], item["attrs"], item["raw"]
            if any(s <= item["start"] < e for s, e in drops):
                continue                  # inside a removed note
            a = {k.lower(): v for k, v in attrs}
            where = f"<{tag}> in {page}"
            if tag == "script":
                src = a.get("src")
                if src is None:
                    if "body_end" in item and (a.get("type") or "text/javascript").lower() in (
                            "text/javascript", "application/javascript", "module"):
                        self.scan(text[item["end"]:item["body_end"]], f"inline script in {page}")
                    continue
                if src.lower().startswith(("http:", "https:", "//")):
                    self.warn(f"{where} loads {src} from the network: it will fail offline")
                    continue
                found = self.resolve(src, self.talk)
                if not found or not found[0].is_file():
                    self.warn(f"{where} names {src}, which does not exist")
                    continue
                # edit mode saves through shared/serve.py, which a bundle has not; the strip shows notes, absent with --no-notes
                if found[0].name in ("edit.js", "live.js") or (not self.notes and found[0].name == "rehearse.js"):
                    gone = self.whole_lines(text, item["start"], item.get("close_end", item["end"]))
                    edits.append((*gone, ""))
                    drops.append(gone)
                    self.dropped["scripts"].append(self.rel(found[0]))
                    continue
                edits.append((item["start"], item.get("close_end", item["end"]), self.script(found[0], attrs, where)))
                continue
            if tag == "style" and "body_end" in item:
                body = text[item["end"]:item["body_end"]]
                done = self.css(body, self.talk, f"<style> in {page}")
                if done != body:
                    edits.append((item["end"], item["body_end"], done.replace("</style", "<\\/style")))
                continue
            if tag == "base":
                self.warn(f"<base> in {page}: relative paths are taken from the talk folder regardless")
            if tag == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy":
                self.warn(f"a Content-Security-Policy in {page} may block the inline scripts")
            if tag == "link":
                rel = (a.get("rel") or "").lower().split()
                href = a.get("href") or ""
                if "stylesheet" in rel:
                    if href.lower().startswith(("http:", "https:", "//")):
                        self.warn(f"{where} loads {href} from the network: it will fail offline")
                        continue
                    found = self.resolve(href, self.talk)
                    if not found or not found[0].is_file():
                        self.warn(f"{where} names {href}, which does not exist")
                        continue
                    path = found[0]
                    self.mark(path, "css")
                    css = self.css(path.read_text(encoding="utf-8"), path.parent, self.label(path))
                    keep = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in attrs
                                   if k.lower() in ("media", "id", "title", "class") and v is not None)
                    css = css.replace("</style", "<\\/style")
                    edits.append((item["start"], item["end"],
                                  f'<style{keep} data-bundled-from="{self.rel(path)}">{css}</style>'))
                    continue
                if rel and set(rel) <= {"preload", "modulepreload", "prefetch", "preconnect", "dns-prefetch"}:
                    edits.append((item["start"], item["end"], ""))
                    continue
            changes = {}
            for name, value in attrs:
                name = name.lower()
                if name == "data-notes" and not self.notes:              # reveal's other way to write a note
                    changes[name] = None
                    self.dropped["data-notes"] += 1
                    continue
                if value is None:
                    continue
                if name == "style" and "url(" in value.lower():
                    done = self.css(value, self.talk, f"style= on {where}")
                    if done != value:
                        changes[name] = done
                    continue
                allowed = LOADERS.get(name)
                loads = allowed == "*" or (allowed is not None and tag in allowed)
                if tag == "link" and name == "href":
                    loads = bool({"icon", "apple-touch-icon", "shortcut", "mask-icon"} & set((a.get("rel") or "").lower().split()))
                if loads:
                    if name in LISTS:
                        new = []
                        for part in value.split(","):
                            bits = part.strip().split(None, 1)
                            if bits:
                                bits[0] = self.load(bits[0], self.talk, f"{name}= on {where}", tag)
                            new.append(" ".join(bits))
                        done = ", ".join(new)
                    else:
                        done = self.load(value, self.talk, f"{name}= on {where}", tag)
                    if done != value:
                        changes[name] = done
                elif name == "href" and tag in ("a", "area"):
                    found = self.resolve(value, self.talk)
                    if found and found[0].is_file():
                        if found[0].suffix.lower() in (".html", ".htm"):
                            self.warn(f"a link in {page} goes to {value}, a local page that is not in the bundle")
                        else:
                            done = self.copy(found[0]) + found[1]
                            if done != value:
                                changes[name] = done
                elif PATH_LIKE.match(value.strip()):
                    self.mention(value, self.talk, f"{name}= on {where}")
            if changes:
                edits.append((item["start"], item["end"], retag(raw, changes)))

        out = text
        for start, end, new in sorted(edits, reverse=True):
            out = out[:start] + new + out[end:]
        # the runtime and the file blocks go before the first script in <head>, else just before </head>
        kept = [i for i in tags.items if not any(s <= i["start"] < e for s, e in drops)]
        heads = [i["start"] for i in kept if i["tag"] == "script" and tags.head_end and i["start"] < tags.head_end]
        at = heads[0] if heads else tags.head_end
        if at is None:
            at = min((i["start"] for i in kept if i["tag"] in ("script", "body")), default=0)
        at = self.shift(at, edits)
        return out[:at] + self.runtime_block() + out[at:]

    @staticmethod
    def whole_lines(text: str, start: int, end: int):
        """(start, end) widened to whole lines when nothing else is on them, so a removal leaves no blank line."""
        line = text.rfind("\n", 0, start) + 1
        stop = text.find("\n", end)
        stop = len(text) if stop < 0 else stop + 1
        if not text[line:start].strip() and not text[end:stop].strip():
            return line, stop
        return start, end

    @staticmethod
    def shift(pos: int, edits: list) -> int:
        """Where `pos` of the source lands in the edited text."""
        return pos + sum(len(new) - (end - start) for start, end, new in edits if end <= pos)

    def runtime_block(self) -> str:
        depth = max([k.count("../") for k in self.store] + [0]) + 1
        blocks = []
        for key in sorted(self.store):
            path = self.store[key]
            data, body, encoding = path.read_bytes(), None, ' data-encoding="base64"'
            if kind_of(path) == "text":
                try:
                    t = data.decode("utf-8")
                    if "\r" not in t and "\0" not in t and not UNSAFE_IN_SCRIPT.search(t):
                        body, encoding = t, ""
                except UnicodeDecodeError:
                    pass
            if body is None:
                body = base64.b64encode(data).decode("ascii")
            blocks.append(f'<script type="application/x-talk-file" data-path="{html.escape(key, quote=True)}" '
                          f'data-type="{mime_of(path)}"{encoding}>{body}</script>')
        commit, dirty = git_state()
        made = f"commit {commit[:10]}{', with uncommitted changes' if dirty else ''}" if commit else "outside git"
        banner = (f"<!-- Bundled by {TOOL} from {self.label(self.talk / self.entry)} ({made}). Opens from disk with no "
                  f"server.{'' if self.notes else ' Speaker notes removed.'}\n     A build product: edit the talk and "
                  f"bundle it again. manifest.json lists every source file. -->\n")
        return (banner + "<script>" + script_safe(RUNTIME.replace("__DEPTH__", str(depth))) + "</script>\n"
                + "\n".join(blocks) + ("\n" if blocks else ""))


def git_state():
    try:
        commit = subprocess.run(["git", "-C", str(TALKS), "rev-parse", "HEAD"], capture_output=True, text=True,
                                check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", str(TALKS), "status", "--porcelain"], capture_output=True,
                                    text=True).stdout.strip())
        return commit, dirty
    except (OSError, subprocess.CalledProcessError):
        return None, False


# ---- the check: headless Chrome over the DevTools protocol, standard library only

class CDP:
    """Just enough of the Chrome DevTools Protocol over a WebSocket (RFC 6455) for the check."""

    def __init__(self, ws_url: str, timeout: float = 90):
        u = urllib.parse.urlsplit(ws_url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = bytearray()
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, _, rest = bytes(self.buf).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"DevTools refused the connection: {head[:80]!r}")
        self.buf, self.next_id, self.events = bytearray(rest), 0, []

    def _fill(self):
        chunk = self.sock.recv(1 << 20)
        if not chunk:
            raise ConnectionError("Chrome closed the DevTools connection")
        self.buf += chunk

    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send(self, payload: bytes, opcode: int = 1):
        n, mask = len(payload), os.urandom(4)
        size = bytes([0x80 | n]) if n < 126 else (bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                                                  else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.sock.sendall(bytes([0x80 | opcode]) + size + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))

    def _message(self) -> dict:
        data = bytearray()
        while True:
            b0, b1 = self._take(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._take(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._take(8))[0]
            mask = self._take(4) if b1 & 0x80 else None
            payload = self._take(n)
            if mask:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            opcode = b0 & 0x0F
            if opcode == 8:
                raise ConnectionError("Chrome closed the DevTools connection")
            if opcode == 9:
                self._send(payload, 10)
                continue
            if opcode == 10:
                continue
            data += payload
            if b0 & 0x80:
                return json.loads(data.decode("utf-8"))

    def call(self, method: str, **params) -> dict:
        self.next_id += 1
        me = self.next_id
        self._send(json.dumps({"id": me, "method": method, "params": params}).encode())
        while True:
            msg = self._message()
            if msg.get("id") == me:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
                if msg["method"] == "Page.javascriptDialogOpening":     # an alert() would stall the page: dismiss it
                    self.next_id += 1
                    self._send(json.dumps({"id": self.next_id, "method": "Page.handleJavaScriptDialog",
                                           "params": {"accept": True}}).encode())

    def eval(self, expression: str, gesture: bool = False):
        r = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True,
                      userGesture=gesture)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError(d.get("exception", {}).get("description") or d.get("text"))
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def find_chrome():
    for c in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and os.path.exists(c):
            return c
    return None


class Chrome:
    def __init__(self, allow_localhost: bool):
        exe = find_chrome()
        if not exe:
            raise FileNotFoundError("no Chrome found (set CHROME=/path/to/chrome)")
        self.profile = tempfile.mkdtemp(prefix="talk-bundle-chrome-")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        rules = "MAP * ~NOTFOUND" + (", EXCLUDE 127.0.0.1" if allow_localhost else "")
        self.proc = subprocess.Popen(
            [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
             "--disable-extensions", "--disable-background-networking", f"--user-data-dir={self.profile}",
             "--window-size=1920,1080", "--force-device-scale-factor=1", f"--host-resolver-rules={rules}",
             f"--remote-debugging-port={self.port}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        page = None
        for _ in range(300):
            time.sleep(0.2)
            page = next((t for t in self.targets() if t.get("type") == "page"), None)
            if page:
                break
        if not page:
            self.close()
            raise RuntimeError("Chrome did not open a page within 60 s")
        self.cdp = CDP(page["webSocketDebuggerUrl"])

    def targets(self) -> list:
        try:
            with self.http.open(f"http://127.0.0.1:{self.port}/json/list", timeout=2) as r:
                return json.load(r)
        except OSError:
            return []

    def close(self):
        if getattr(self, "cdp", None):
            self.cdp.close()
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


def problems_in(events: list, folder) -> list:
    """What went wrong, from the DevTools events. `folder`: the bundle's folder (then any network request, and any
    file read from outside it, is a problem too)."""
    out, urls = [], {}
    inside = folder.resolve().as_uri().rstrip("/") + "/" if folder else None
    for e in events:
        method, p = e.get("method"), e.get("params", {})
        if method == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            out.append("exception: " + (d.get("exception", {}).get("description") or d.get("text", "")).split("\n")[0])
        elif method == "Runtime.consoleAPICalled" and p.get("type") in ("error", "warning", "assert"):
            out.append(f"console.{p['type']}: " + " ".join(str(a.get("value", a.get("description", "")))
                                                         for a in p.get("args", [])))
        elif method == "Log.entryAdded" and p["entry"].get("level") == "error":
            out.append(f"browser: {p['entry'].get('text')} {p['entry'].get('url', '')}".strip())
        elif method == "Network.requestWillBeSent":
            url = p["request"]["url"]
            urls[p["requestId"]] = url
            scheme = url.split(":", 1)[0].lower()
            if inside and scheme in ("http", "https", "ws", "wss"):
                out.append(f"network request: {url[:160]}")
            elif inside and scheme == "file" and not url.startswith(inside):
                out.append(f"reads a file outside the bundle: {urllib.parse.unquote(urllib.parse.urlsplit(url).path)}")
        elif method == "Network.loadingFailed" and not p.get("canceled"):
            out.append(f"failed to load {urls.get(p['requestId'], '?')[:160]}: {p.get('errorText')}")
        elif method == "Page.javascriptDialogOpening":
            out.append(f"a {p.get('type')} dialog opened (dismissed): {p.get('message', '')[:160]}")
    return list(dict.fromkeys(out))


def walk(chrome: Chrome, url: str, wait_ms: int, folder=None, shots=None) -> dict:
    """Open `url`, step through every slide and click with Reveal.next(); optionally photograph each step."""
    cdp = chrome.cdp
    cdp.events.clear()
    for m in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable"):
        cdp.call(m)
    cdp.call("Emulation.setDeviceMetricsOverride", width=1920, height=1080, deviceScaleFactor=1, mobile=False)
    cdp.call("Page.navigate", url=url)
    ready = False
    for _ in range(150):
        time.sleep(0.2)
        try:
            ready = cdp.eval("document.readyState === 'complete' && !!window.Reveal && Reveal.isReady()")
        except RuntimeError:
            ready = False
        if ready:
            break
    if not ready:
        return {"steps": [], "slides": 0, "problems": problems_in(cdp.events, folder) + ["the deck did not start within 30 s"]}
    time.sleep(2.0)                                   # the modules fetch their data and draw
    cdp.eval("Reveal.slide(0, 0, -1); 0")
    time.sleep(wait_ms / 1000)
    steps, indices = [], "JSON.stringify(Reveal.getIndices())"
    while len(steps) < 5000:
        here = cdp.eval(indices)
        steps.append(here)
        if shots:
            png = cdp.call("Page.captureScreenshot", format="png")["data"]
            (shots / f"{len(steps) - 1:04d}.png").write_bytes(base64.b64decode(png))
        cdp.eval("Reveal.next(); 0")
        time.sleep(wait_ms / 1000)
        if cdp.eval(indices) == here:
            break
    broken = cdp.eval("JSON.stringify([...document.images].filter((i) => i.complete && i.naturalWidth === 0 && "
                      "i.getAttribute('src')).map((i) => i.getAttribute('src').slice(0, 120)))")
    facts = cdp.eval("JSON.stringify({ slides: Reveal.getTotalSlides(), notes: Reveal.getSlides().filter((s) => "
                     "((Reveal.getSlideNotes ? Reveal.getSlideNotes(s) : (s.querySelector('aside.notes') || {}).innerHTML)"
                     " || '').trim()).length, misses: window.TalkBundle ? TalkBundle.misses : [], "
                     "served: window.TalkBundle ? [...TalkBundle.served] : [] })")
    facts = json.loads(facts)
    read = set(facts["served"])                       # files the deck read: from the runtime, and from disk beside it
    if folder:
        inside = folder.resolve().as_uri().rstrip("/") + "/"
        read |= {urllib.parse.unquote(e["params"]["request"]["url"][len(inside):].split("?")[0])
                 for e in cdp.events if e.get("method") == "Network.requestWillBeSent"
                 and e["params"]["request"]["url"].startswith(inside)}
    problems = problems_in(cdp.events, folder)
    problems += [f"broken image: {s}" for s in json.loads(broken)]
    problems += [f"asked of the bundle but not in it: {k}" for k in facts["misses"]
                 if not any(k in p for p in problems)]
    return {"steps": steps, "slides": facts["slides"], "notes": facts["notes"], "problems": problems, "read": read}


def speaker_view(chrome: Chrome, notes: bool = True) -> str:
    """Open the speaker view (the S key) and wait until it shows the current slide's notes (with notes=False: until it
    has connected and shown no notes for a second)."""
    before = {t["id"] for t in chrome.targets()}
    chrome.cdp.eval("Reveal.slide(0, 0); Reveal.getPlugin('notes').open(); 0", gesture=True)
    view = None
    for _ in range(50):
        time.sleep(0.2)
        view = next((t for t in chrome.targets() if t["id"] not in before and t.get("type") == "page"), None)
        if view:
            break
    if not view:
        return "did not open"
    cdp = CDP(view["webSocketDebuggerUrl"])
    try:
        state, quiet = {}, 0
        for _ in range(60):
            time.sleep(0.25)
            try:
                state = json.loads(cdp.eval(
                    "JSON.stringify({ waiting: getComputedStyle(document.querySelector('#connection-status')).display "
                    "!== 'none', notes: (document.querySelector('.speaker-controls-notes .value') || {}).textContent "
                    "|| '', frames: document.querySelectorAll('#current-slide iframe, #upcoming-slide iframe').length })"))
            except (RuntimeError, TypeError):
                continue
            if not state["waiting"] and state["notes"].strip():
                words = len(state["notes"].split())
                return (f"connected, notes shown ({words} words on the first slide)" if notes
                        else f"connected, but showed notes ({words} words on the first slide)")
            if not state["waiting"] and not notes:
                quiet += 1
                if quiet >= 4:
                    return "connected, no notes shown"
        return "opened but did not connect" if state.get("waiting", True) else "connected, but showed no notes"
    finally:
        cdp.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("talk", help="the talk folder (name under talks/ or a path)")
    ap.add_argument("--entry", default="index.html", help="the deck's HTML file inside the talk folder")
    ap.add_argument("--out", type=Path,
                    help="output folder (default: talks/<talk>-standalone, or talks/<talk>-slides with --no-notes)")
    ap.add_argument("--no-notes", dest="notes", action="store_false",
                    help="a copy to send: leave out the speaker notes, the HTML comments in the deck and the rehearsal "
                         "strip, and check that no slide has notes")
    ap.add_argument("--include", action="append", default=[], metavar="GLOB",
                    help="extra files (relative to the talk) the deck reads at run time by paths the scan cannot see")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="leave out files the scan follows but the deck never needs, e.g. 'media/*_raw.mp4' (the check "
                         "lists the bundled files the walk did not read)")
    ap.add_argument("--max-inline", type=float, default=25, metavar="MB",
                    help="images and fonts larger than this are copied beside the HTML instead (default 25)")
    ap.add_argument("--no-check", action="store_true", help="skip the walk through the bundle in headless Chrome")
    ap.add_argument("--no-number-check", action="store_true",
                    help="skip shared/tools/check_numbers.py (typed numbers, data records, image records)")
    ap.add_argument("--compare", type=int, metavar="PORT",
                    help="also walk the deck served by shared/serve.py on PORT and compare every click's picture")
    ap.add_argument("--wait", type=int, default=400, metavar="MS", help="pause after each click in the check")
    ap.add_argument("--force", action="store_true", help="replace an output folder that bundle.py did not write")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)          # progress shows as it happens, also through a pipe

    talk = Path(os.path.abspath(TALKS / args.talk if (TALKS / args.talk).is_dir() else args.talk))
    if (talk / "slides.md").exists() and args.entry == "index.html":     # a talk written in markdown: compile it first
        import md_deck
        try:
            md_deck.compile_talk(talk)
        except md_deck.CompileError as e:
            sys.exit(f"bundle: slides.md: {e}")
    if not (talk / args.entry).is_file():
        sys.exit(f"bundle: no {args.entry} in {talk}")
    out = Path(os.path.abspath(args.out or TALKS / f"{talk.name}-{'standalone' if args.notes else 'slides'}"))
    if out in (talk, TALKS, TALKS / "shared") or talk.is_relative_to(out):
        sys.exit(f"bundle: refusing to write into {out}")
    if out.exists() and any(out.iterdir()):
        ours = out / "manifest.json"
        try:
            ours = json.loads(ours.read_text()).get("tool") == TOOL
        except (OSError, ValueError):
            ours = False
        if not ours and not args.force:
            sys.exit(f"bundle: {out} exists and was not written by {TOOL}; choose another --out, or --force")

    b = Bundle(talk, args.entry, out, int(args.max_inline * 1e6), args.exclude, notes=args.notes)
    for pattern in args.include:              # before the page: the file blocks are written at the end of build()
        matches = [Path(os.path.normpath(p)) for p in sorted(glob.glob(os.path.join(talk, pattern), recursive=True))
                   if os.path.isfile(p)]
        if not matches:
            b.warn(f"--include {pattern} matched no file")
        for p in matches:
            if kind_of(p) in ("text", "image", "font"):
                b.add_to_store(p)
            else:
                b.copy(p)
    page = b.build()
    left = []                                 # with --no-notes: notes or comments still in the written page's HTML
    if not args.notes:
        done = Tags(page)
        left += [f"an <aside class=\"notes\"> at character {i['start']}" for i in done.items
                 if i["tag"] == "aside" and "notes" in (dict(i["attrs"]).get("class") or "").split()]
        left += [f"data-notes= on a <{i['tag']}>" for i in done.items if "data-notes" in dict(i["attrs"])]
        left += [f"an HTML comment: {page[s:e][:60]!r}" for s, e in done.comments
                 if not page.startswith(f"<!-- Bundled by {TOOL}", s)]

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / args.entry).write_text(page, encoding="utf-8")
    for src, dest in sorted(b.copies.items()):
        (out / dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out / dest)

    html_bytes = (out / args.entry).stat().st_size
    copied_bytes = sum(p.stat().st_size for p in b.copies)
    commit, dirty = git_state()
    manifest = {
        "tool": TOOL, "talk": b.label(talk), "entry": args.entry,
        "source_commit": commit, "uncommitted_changes": dirty,
        "built": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "html_bytes": html_bytes, "copied": sorted(b.copies.values()),
        "files": [{"path": b.label(p), "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                   "as": sorted(how)} for p, how in sorted(b.used.items(), key=lambda kv: b.label(kv[0]))],
        "template_paths": b.templates, "warnings": b.warnings,
        "speaker_notes": "kept" if args.notes else {"removed": b.dropped["notes"] + b.dropped["data-notes"],
                                                    "html_comments_removed": b.dropped["html_comments"]},
        "scripts_left_out": b.dropped["scripts"],
    }

    def count(how):
        return sum(1 for hows in b.used.values() if how in hows)

    print(f"{b.label(talk)} -> {b.label(out / args.entry)} ({mb(html_bytes)})")
    print(f"  inline: {count('script')} scripts, {count('css')} stylesheets, {count('data-uri')} files as data: URIs")
    print(f"  served to the deck's code at run time: {len(b.store)} file(s)"
          + (f" ({', '.join(sorted(b.store)[:6])}{', ...' if len(b.store) > 6 else ''})" if b.store else ""))
    print(f"  copied beside it: {len(b.copies)} file(s)" + (f", {mb(copied_bytes)}" if b.copies else ""))
    for ref, n in b.templates.items():
        print(f"  template path {ref}: followed as a pattern, {n} file(s)")
    if b.excluded:
        print(f"  left out by --exclude: {len(b.excluded)} file(s)")
    manifest["excluded"] = sorted(b.excluded)
    if not args.notes:
        d = b.dropped
        print(f"  speaker notes removed: {d['notes'] + d['data-notes']}; HTML comments removed: {d['html_comments']}")
    if b.dropped["scripts"]:
        print(f"  left out: {', '.join(b.dropped['scripts'])} (edit mode saves through the deck server; the rehearsal "
              "strip shows notes)")
    for w in b.warnings:
        print(f"  warning: {w}")

    status = 0
    if left:
        status = 1
        print("  PROBLEMS: still in the page despite --no-notes:\n" + "\n".join(f"    {p}" for p in left))
        manifest["speaker_notes"]["still_in_page"] = left
    if not args.no_check:
        try:
            chrome = Chrome(allow_localhost=args.compare is not None)
        except (FileNotFoundError, RuntimeError) as e:
            print(f"  check skipped: {e}")
            chrome = None
        if chrome:
            print("  checking: walking the bundle from disk in headless Chrome ...")
            try:
                work = Path(tempfile.mkdtemp(prefix="talk-bundle-compare-")) if args.compare else None
                if work:
                    (work / "bundle").mkdir()
                    (work / "served").mkdir()
                result = walk(chrome, (out / args.entry).resolve().as_uri(), args.wait, folder=out,
                              shots=work / "bundle" if work else None)
                result["speaker_view"] = speaker_view(chrome, args.notes) if result["steps"] else "not tried"
                if not result["speaker_view"].startswith("connected") or (
                        not args.notes and result["speaker_view"] != "connected, no notes shown"):
                    result["problems"].append(f"speaker view {result['speaker_view']}")
                if not args.notes and result.get("notes"):
                    result["problems"].append(f"{result['notes']} slide(s) still have speaker notes in the running deck")
                print(f"  check: {result['slides']} slides, {len(result['steps'])} steps (entries and clicks) walked "
                      f"from disk with the network off; {result.get('notes', 0)} slides with notes; speaker view "
                      f"{result['speaker_view']}")
                if work:
                    served_url = f"http://127.0.0.1:{args.compare}/{talk.relative_to(TALKS).as_posix()}/{args.entry}"
                    served = walk(chrome, served_url, args.wait, shots=work / "served")
                    result["compare"] = compare(served, result, work)
                    print(f"  compare with {served_url}: {result['compare']['summary']}")
                    if result["compare"]["differs"]:
                        result["problems"].append(f"pictures differ from the served deck: {result['compare']['summary']}")
                    else:
                        shutil.rmtree(work, ignore_errors=True)
                # bundled but never read in the walk: provenance a JSON names outside "meta", or a file the deck reads only
                # on an interaction the walk does not make (a button). Information, not a problem.
                sizes = {k: p.stat().st_size for k, p in b.store.items()}
                sizes.update({dest: p.stat().st_size for p, dest in b.copies.items()})
                unread = sorted(k for k in sizes if k not in result["read"])
                if unread and result["steps"]:
                    print(f"  not read during the walk: {len(unread)} of {len(sizes)} bundled file(s), "
                          f"{mb(sum(sizes[k] for k in unread))}: {', '.join(unread[:8])}{', ...' if len(unread) > 8 else ''}"
                          f"\n    if the deck never needs them, leave them out with --exclude (list in manifest.json)")
                manifest["check"] = {k: v for k, v in result.items() if k not in ("steps", "read")}
                manifest["check"].update(steps=len(result["steps"]), not_read=unread)
                if result["problems"]:
                    status = 1
                    print("  PROBLEMS:\n" + "\n".join(f"    {p}" for p in result["problems"]))
                else:
                    print("  no problems")
            finally:
                chrome.close()
    if not args.no_number_check:                # the bundle is written either way; a failure sets the exit status
        import check_numbers
        report = check_numbers.check(talk)
        check_numbers.print_report(report, brief=True)
        manifest["numbers"] = {"ok": report["ok"], **report["counts"]}
        status |= 0 if report["ok"] else 1
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"open: {(out / args.entry).resolve().as_uri()}")
    sys.exit(status)


def compare(served: dict, bundle: dict, work: Path) -> dict:
    a, b = served["steps"], bundle["steps"]
    if not a:
        return {"differs": True, "summary": "the served deck did not run (is shared/serve.py running on that port?)"}
    if a != b:
        first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        return {"differs": True, "summary": f"the click sequences differ from step {first} "
                                            f"({len(a)} steps served, {len(b)} in the bundle); pictures in {work}"}
    same = [i for i in range(len(a)) if (work / "served" / f"{i:04d}.png").read_bytes()
            == (work / "bundle" / f"{i:04d}.png").read_bytes()]
    differ = [i for i in range(len(a)) if i not in set(same)]
    if not differ:
        return {"differs": False, "summary": f"all {len(a)} steps identical, pixel for pixel"}
    return {"differs": True, "steps": differ,
            "summary": f"{len(differ)} of {len(a)} steps differ (steps {', '.join(map(str, differ[:12]))}"
                       f"{' ...' if len(differ) > 12 else ''}); pictures in {work}/served and {work}/bundle"}


if __name__ == "__main__":
    main()
