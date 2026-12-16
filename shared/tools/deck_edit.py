"""Apply the browser's edit mode (shared/js/edit.js) to a deck's index.html; called by shared/serve.py (any talk).

Every change is a splice of the file: the text inside one element, one element's style attribute, or whole slides moved,
copied, parked or restored. Nothing else in the file is touched, so a change and its undo leave the file byte for byte
as it was, and unchanged text keeps the characters and entities it was written with.

Finding an element. The page names the element it shows by the slide it is on (top-level <section>, counted from 0)
and a signature, [tag, id, class, src, style, text], with the n-th of the elements in that slide that share it. Text is
the element's text as written in the file (numbers a script fills in are not part of it), whitespace collapsed. This
module parses the file the way a browser would for these decks (an open <p> closes at a block, <li> at the next
<li>, ...) and finds the same element; if the file no longer holds it (changed on disk since the page loaded), the
change is refused.

Text. The page sends the element's new content as parts: text, the source of an element of the old content kept
whole ("keep", e.g. a number a script fills in), an old element's start and end tags around new content ("open",
"close"), and new <b>, <i>, <em>, <strong>, <sub>, <sup>, <u>, <s> or <br>. Text that did not change is copied from the
file as it was; new text is written with the named entities the file already uses.

Every change is logged in <talk>/notes/slide-edits.jsonl (time, slide, title, what it was and what it became) with
what undo needs; `undo` reverses an entry if the file still holds what that entry wrote.

    python3 shared/tools/deck_edit.py <talk> --state       # the slides and parked slides as the editor lists them
    python3 shared/tools/deck_edit.py <talk> --log         # the edits made in edit mode
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import itertools
import json
import os
import re
import sys
from html.entities import html5
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import park  # noqa: E402  (deck_spans, title_of, park, restore, parked_files, body_of)

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
# a start tag of one of these closes an open <p> (HTML parsing: "close a p element")
P_CLOSERS = {"address", "article", "aside", "blockquote", "details", "dialog", "div", "dl", "fieldset", "figcaption",
             "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "main", "menu",
             "nav", "ol", "p", "pre", "section", "table", "ul"}
BUTTON_SCOPE = {"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template", "button"}
LIST_SCOPE = {"ul", "ol", "table", "td", "th", "section", "article", "aside", "nav", "body", "html"}
SRC_TAGS = {"img", "video", "audio", "source", "iframe", "embed"}
NEW_TAGS = {"b", "strong", "i", "em", "sub", "sup", "u", "s"}
STYLE_PROPS = {"translate", "width", "height"}
RUNTIME_CLASSES = {"present", "past", "future", "visible", "current-fragment"}   # reveal.js adds these; edit.js drops them too
LENGTH = re.compile(r"-?\d+(\.\d+)?px")
ATTR = re.compile(r"""\s+([^\s/>"'=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
_ids = itertools.count()


class EditError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def norm(text):
    return re.sub(r"\s+", " ", text).strip()


class Element:
    __slots__ = ("tag", "attrs", "start", "open_end", "close_start", "close_end", "section", "text")

    def sig(self):
        a = self.attrs
        cls = " ".join(c for c in (a.get("class") or "").split() if c not in RUNTIME_CLASSES)
        return [self.tag, a.get("id") or "", cls, (a.get("src") or "") if self.tag in SRC_TAGS else "",
                norm(a.get("style") or ""), norm("".join(self.text))]


class Parser(HTMLParser):
    """Elements of the slides container with their offsets in the file, nested as a browser would nest them."""

    def __init__(self, source, base):
        super().__init__(convert_charrefs=True)
        self.base, self.stack, self.elements = base, [], []
        self.lines = [0]
        for m in re.finditer("\n", source):
            self.lines.append(m.end())

    def here(self):
        line, col = self.getpos()
        return self.base + self.lines[line - 1] + col

    def close_until(self, tag, scope):
        """Pop up to and including the nearest open `tag`, unless a `scope` element comes first; True if one closed."""
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return True
            if self.stack[i].tag in scope:
                return False
        return False

    def handle_starttag(self, tag, attrs):
        if tag in P_CLOSERS:
            self.close_until("p", BUTTON_SCOPE)
        if tag == "li":
            self.close_until("li", LIST_SCOPE)
        if tag in ("dt", "dd"):
            self.close_until("dt", LIST_SCOPE | {"dl"}) or self.close_until("dd", LIST_SCOPE | {"dl"})
        if tag in ("td", "th"):
            self.close_until("td", {"tr", "table"}) or self.close_until("th", {"tr", "table"})
        if tag == "tr":
            self.close_until("tr", {"table", "tbody", "thead", "tfoot"})
        el = Element()
        el.tag, el.attrs, el.text = tag, {k: (v or "") for k, v in attrs}, []
        el.start = self.here()
        el.open_end = el.start + len(self.get_starttag_text())
        el.close_start = el.close_end = None
        self.elements.append(el)
        if tag in VOID:
            el.close_start = el.close_end = el.open_end
        else:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        # "<div/>" stays open in HTML, as in a browser; inside <svg> or <math> the slash closes the element
        foreign = any(e.tag in ("svg", "math") for e in self.stack)
        self.handle_starttag(tag, attrs)
        if foreign and tag not in VOID and self.stack and self.stack[-1] is self.elements[-1]:
            el = self.stack.pop()
            el.close_start = el.close_end = el.open_end

    def handle_endtag(self, tag):
        at = self.here()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                el = self.stack[i]
                del self.stack[i:]
                el.close_start = at
                el.close_end = self.source.index(">", at - self.base) + 1 + self.base
                return

    def handle_data(self, data):
        for el in self.stack:
            el.text.append(data)

    def feed_all(self, source):
        self.source = source
        self.feed(source)
        self.close()


class Deck:
    """One parse of a deck file: its slides and the elements in each."""

    def __init__(self, source, parser_class=None):
        self.source = source
        self.body_start, self.body_end, self.spans = park.deck_spans(source)
        chunk = source[self.body_start:self.body_end]
        parser = (parser_class or Parser)(chunk, self.body_start)
        parser.feed_all(chunk)
        self.parser = parser
        starts = [a for a, _ in self.spans]
        self.elements = []
        for el in parser.elements:
            i = next((k for k, (a, b) in enumerate(self.spans) if a <= el.start < b), None)
            if i is None or el.start in starts:
                continue                               # outside any slide, or a slide's own <section>
            el.section = i
            self.elements.append(el)

    def title(self, i):
        a, b = self.spans[i]
        return park.title_of(self.source[a:b])

    def fingerprint(self, i):
        a, b = self.spans[i]
        return hashlib.sha1(self.source[a:b].encode()).hexdigest()[:12]

    def find(self, slide, sig, n):
        if not 0 <= slide < len(self.spans):
            raise EditError(409, f"there is no slide {slide + 1} in the file any more; reload the page (⌘R)")
        same = [e for e in self.elements if e.section == slide and e.sig() == list(sig)]
        if n >= len(same):
            raise EditError(409, "this element is no longer in the file as the page shows it (changed on disk since the page "
                                 "loaded); reload the page (⌘R) and edit again")
        return same[n]

    def descendants(self, el):
        return [e for e in self.elements if el.open_end <= e.start < (el.close_start or el.open_end)]


# ---------------------------------------------------------------- text

def entity_map(source):
    """Characters the file writes as named entities (other than &amp; &lt; &gt;), so new text is written the same way."""
    out = {}
    for name in set(re.findall(r"&([A-Za-z][A-Za-z0-9]*);", source)):
        char = html5.get(name + ";")
        if char and len(char) == 1 and name not in ("amp", "lt", "gt", "quot", "apos"):
            out.setdefault(char, f"&{name};")
    return out


def decode_run(run):
    """A stretch of source between two tags as the page shows it, or None if it holds a tag (comments allowed)."""
    bare = re.sub(r"<!--.*?-->", "", run, flags=re.S)
    return None if re.search(r"<[A-Za-z/!?]", bare) else html.unescape(bare)     # "p < 0.01" is text, not a tag


class HtmlCodec:
    """How text and new elements are written into HTML (index.html, or raw HTML inside slides.md)."""

    def __init__(self, source, old_inner):
        self.entities = entity_map(source)
        self.keep_nbsp = "&nbsp;" in old_inner or "\xa0" in old_inner
        if self.keep_nbsp:
            self.entities["\xa0"] = "&nbsp;"

    def norm(self, text):
        return str(text) if self.keep_nbsp else str(text).replace("\xa0", " ")

    def decode(self, run):
        return decode_run(run)

    def encode(self, text):
        return "".join(self.entities.get(c, c) for c in html.escape(text, quote=False))

    def open(self, tag):
        return f"<{tag}>"

    def close(self, tag):
        return f"</{tag}>"

    br = "<br>"


def splice_inner(source, inner_start, inner_end, desc, parts, codec):
    """The element's new inner source from edit.js's parts. desc: the old content's elements in document order (each
    with tag, start, open_end, close_start, close_end in `source`); codec: how text and new tags are written. Text that
    reads the same as the file's own run between the same two tags is copied from the file unchanged."""
    tokens, stack = [], []          # ("text", str) or (kind, k|tag, emitted source, source span or None)
    for p in parts:
        if not isinstance(p, dict) or len(p) != 1:
            raise EditError(400, f"bad part {p!r}")
        (kind, value), = p.items()
        if kind == "t":
            text = codec.norm(value)
            if tokens and tokens[-1][0] == "text":
                tokens[-1] = ("text", tokens[-1][1] + text)
            else:
                tokens.append(("text", text))
            continue
        if kind in ("open", "close", "keep"):
            if not isinstance(value, int) or not 0 <= value < len(desc):
                raise EditError(400, f"{kind} {value!r}: no such element in the old content")
            d = desc[value]
            if kind == "keep":
                end = d.close_end if d.close_end is not None else d.open_end
                if d.close_end is None and d.tag not in VOID:
                    raise EditError(409, f"<{d.tag}> inside has no closing tag in the file; edit it in the file")
                tokens.append(("keep", value, source[d.start:end], (d.start, end)))
            elif kind == "open":
                if d.tag in VOID or d.close_start is None:
                    raise EditError(400, f"open {value}: <{d.tag}> has no closing tag")
                stack.append(("old", value))
                tokens.append(("open", value, source[d.start:d.open_end], (d.start, d.open_end)))
            else:
                if not stack or stack[-1] != ("old", value):
                    raise EditError(400, f"close {value} does not match what is open")
                stack.pop()
                tokens.append(("close", value, source[d.close_start:d.close_end], (d.close_start, d.close_end)))
        elif kind == "new":
            if value not in NEW_TAGS:
                raise EditError(400, f"<{value}> cannot be added here")
            stack.append(("new", value))
            tokens.append(("new", value, codec.open(value), None))
        elif kind == "end":
            if not stack or stack[-1] != ("new", value):
                raise EditError(400, f"end {value} does not match what is open")
            stack.pop()
            tokens.append(("end", value, codec.close(value), None))
        elif kind == "br":
            tokens.append(("br", 0, codec.br, None))
        else:
            raise EditError(400, f"unknown part {kind!r}")
    if stack:
        raise EditError(400, "the new content leaves an element open")
    out = []
    boundary = (inner_start, inner_start)            # span of the previous tag in the file
    pending = ""
    for tok in tokens + [("end-of-element", None, "", (inner_end, inner_end))]:
        if tok[0] == "text":
            pending = tok[1]
            continue
        span = tok[3]
        if boundary is not None and span is not None:
            run = source[boundary[1]:span[0]]
            out.append(run if boundary[1] <= span[0] and codec.decode(run) == pending else codec.encode(pending))
        else:
            out.append(codec.encode(pending))
        pending = ""
        out.append(tok[2])
        boundary = span
    return "".join(out)


def written_parts(parts, codec):
    """The parts as written (non-breaking spaces turned into spaces), so the page can show exactly what the file holds."""
    out = []
    for p in parts:
        (kind, value), = p.items()
        out.append({"t": codec.norm(value)} if kind == "t" else p)
    return out


def apply_text(source, slide, sig, n, parts):
    deck = Deck(source)
    el = deck.find(slide, sig, n)
    if el.tag in VOID or el.close_start is None:
        raise EditError(409, f"<{el.tag}> has no closing tag in the file, so its text cannot be edited here; edit it in index.html")
    inner_start, inner_end = el.open_end, el.close_start
    old_inner = source[inner_start:inner_end]
    codec = HtmlCodec(source, old_inner)
    new_inner = splice_inner(source, inner_start, inner_end, deck.descendants(el), parts, codec)
    if new_inner == old_inner:
        return source, None
    new_source = source[:inner_start] + new_inner + source[inner_end:]
    after = Deck(new_source)
    new_el = next(e for e in after.elements if e.start == el.start)
    record = {"op": "text", "slide": slide, "title": deck.title(slide), "tag": el.tag,
              "old": norm("".join(el.text)), "new": norm("".join(new_el.text)),
              "undo": {"at": inner_start, "old": old_inner, "new": new_inner}}
    record["_parts"] = written_parts(parts, codec)
    return new_source, record


# ---------------------------------------------------------------- style

def merge_style(value, props):
    trailing = value.rstrip().endswith(";") if value.strip() else True
    items = [d for d in value.split(";") if d.strip()]
    for name, new in props.items():
        idx = next((i for i, d in enumerate(items) if d.split(":", 1)[0].strip().lower() == name), None)
        if new is None:
            if idx is not None:
                items.pop(idx)
        elif idx is not None:
            d = items[idx]
            head = d[:len(d) - len(d.lstrip())] + d.split(":", 1)[0].strip()
            items[idx] = f"{head}: {new}"
        else:
            items.append(f" {name}: {new}" if items else f"{name}: {new}")
    if not items:
        return ""
    return (";".join(items) + (";" if trailing else "")).strip()


def check_props(props):
    for name, value in props.items():
        if name not in STYLE_PROPS:
            raise EditError(400, f"edit mode does not set {name!r}")
        if value is not None and value != "auto" and not all(LENGTH.fullmatch(v) for v in str(value).split()):
            raise EditError(400, f"{name}: {value!r} is not a length in px")


def restyle_tag(tag_src, props):
    """(new start tag, old style value, new style value): the tag with props merged into its style attribute."""
    name_end = re.match(r"<[^\s/>]+", tag_src).end()
    style = None
    i = name_end
    while True:
        a = ATTR.match(tag_src, i)
        if not a:
            break
        if a.group(1).lower() == "style":
            style = a
        i = a.end()
    old_value = html.unescape(style.group(2).strip("\"'")) if style and style.group(2) else ""
    new_value = merge_style(old_value, props)
    escaped = new_value.replace("&", "&amp;").replace('"', "&quot;")
    if style:
        lead = style.group(0)[:len(style.group(0)) - len(style.group(0).lstrip())]
        new_tag = tag_src[:style.start()] + (f'{lead}style="{escaped}"' if new_value else "") + tag_src[style.end():]
    else:
        close = len(tag_src) - (2 if tag_src.endswith("/>") else 1)
        while close > 0 and tag_src[close - 1] in " \t\n":
            close -= 1
        new_tag = tag_src[:close] + (f' style="{escaped}"' if new_value else "") + tag_src[close:]
    return new_tag, old_value, new_value


def apply_style(source, slide, sig, n, props):
    check_props(props)
    deck = Deck(source)
    el = deck.find(slide, sig, n)
    tag_src = source[el.start:el.open_end]
    new_tag, old_value, new_value = restyle_tag(tag_src, props)
    if new_tag == tag_src:
        return source, None, new_value
    new_source = source[:el.start] + new_tag + source[el.open_end:]
    record = {"op": "style", "slide": slide, "title": deck.title(slide), "tag": el.tag, "text": norm("".join(el.text))[:80],
              "old": old_value, "new": new_value, "undo": {"at": el.start, "old": tag_src, "new": new_tag}}
    return new_source, record, new_value


# ---------------------------------------------------------------- slides

def blocks(deck):
    """The slides container cut into one block per slide (what precedes it, then the slide) and what follows them."""
    out, prev = [], deck.body_start
    for a, b in deck.spans:
        out.append(deck.source[prev:b])
        prev = b
    return out, deck.source[prev:deck.body_end]


def check_fp(deck, i, fp):
    if not 0 <= i < len(deck.spans) or deck.fingerprint(i) != fp:
        raise EditError(409, "the slides changed on disk since the page loaded; reload the page (⌘R)")


def move(source, frm, to, fp):
    deck = Deck(source)
    check_fp(deck, frm, fp)
    if not 0 <= to < len(deck.spans):
        raise EditError(400, f"no position {to + 1}")
    parts, tail = blocks(deck)
    block = parts.pop(frm)
    parts.insert(to, block)
    new = source[:deck.body_start] + "".join(parts) + tail + source[deck.body_end:]
    return new, {"op": "move", "slide": frm, "to": to, "title": deck.title(frm), "undo": {"fp": fp, "from": frm, "to": to}}


def duplicate(source, i, fp):
    deck = Deck(source)
    check_fp(deck, i, fp)
    a, b = deck.spans[i]
    section = source[a:b]
    renamed = []
    existing = set(re.findall(r'\sid="([^"]+)"', source))

    def rename(m):
        old = m.group(1)
        k, new = 2, f"{old}-copy"
        while new in existing:
            new, k = f"{old}-copy{k}", k + 1
        existing.add(new)
        renamed.append((old, new))
        return f' id="{new}"'

    copy = re.sub(r'\sid="([^"]+)"', rename, section)
    line = source.rfind("\n", 0, a)
    indent = source[line + 1:a] if line >= 0 and not source[line + 1:a].strip() else "      "
    inserted = "\n\n" + indent + copy
    new = source[:b] + inserted + source[b:]
    return new, {"op": "duplicate", "slide": i, "title": deck.title(i), "renamed_ids": renamed,
                 "undo": {"at": b, "old": "", "new": inserted}}


# ---------------------------------------------------------------- applying, logging, undo

def read(path):
    """The deck's text as stored (UTF-8, line endings kept): a splice and its undo give back the same bytes."""
    return park.read(path)


def write(deck_path, text):
    park.write(deck_path, text)


CONTEXT = 40                             # characters kept on each side of an edit, to recognise its place at undo


def with_context(record, source):
    """Keep the text around the place an edit wrote into `source` (the file after the edit), so that undo can tell
    the place is still the one it edited (unsplice)."""
    u = record.get("undo") or {}
    if "at" in u and "new" in u:
        at, end = u["at"], u["at"] + len(u["new"])
        u["before"], u["after"] = source[max(0, at - CONTEXT):at], source[end:end + CONTEXT]
    return record


def parked_name(name):
    """A parked slide's name as the page sends it: a plain file name, never a path."""
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w-]{0,99}", name):
        raise EditError(400, "not a parked slide's name")
    return name


def log_path(deck_path):
    return deck_path.parent / "notes" / "slide-edits.jsonl"


def log(deck_path, root, record):
    record = {"id": f"{datetime.datetime.now().strftime('%Y%m%dT%H%M%S%f')}-{next(_ids)}",
              "time": datetime.datetime.now().isoformat(timespec="seconds"),
              "file": str(deck_path.relative_to(root)) if root else str(deck_path), **record}
    path = log_path(deck_path)
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: v for k, v in record.items() if not k.startswith("_")}, ensure_ascii=False) + "\n")
    return record


def entries(deck_path):
    """The edit log; a line that does not parse (a write cut short) is skipped, not fatal."""
    path = log_path(deck_path)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(e, dict) and "id" in e:
            out.append(e)
    return out


def unsplice(source, undo, slide=None):
    """Put undo["old"] back where undo["new"] was written. The place must still read as it did after the edit: the
    written text with the text recorded around it (with_context), at the recorded offset or, if lines moved, at the
    one place in the file where all three still stand together. Anything else is refused rather than guessed."""
    at, old, new = undo["at"], undo["old"], undo["new"]
    before, after = undo.get("before"), undo.get("after")

    def fits(i):
        if i < 0 or source[i:i + len(new)] != new:
            return False
        if before is None:               # a record from before contexts were kept: only a written text can be checked
            return bool(new)
        return source[max(0, i - len(before)):i] == before and source[i + len(new):i + len(new) + len(after)] == after

    if fits(at):
        i = at
    else:
        hits = []
        if before is not None:
            key, k = before + new + after, -1
            while True:
                k = source.find(key, k + 1)
                if k < 0:
                    break
                hits.append(k + len(before))
        if len(hits) != 1 or not fits(hits[0]):
            raise EditError(409, "the file changed around this edit since it was made, so it cannot be undone here; "
                                 "change it back in edit mode or in the file")
        i = hits[0]
    return source[:i] + old + source[i + len(new):]


def markdown(deck_path):
    """The md_deck module if this deck is compiled from <talk>/slides.md, else None."""
    if deck_path.name == "index.html" and (deck_path.parent / "slides.md").exists():
        import md_deck
        return md_deck
    return None


def parked_state(talk, deck_path):
    parked = []
    for name in park.parked_files(talk / "parked"):
        header, body = park.split_parked(park.read(talk / "parked" / name))
        parked.append({"name": name[:-5], "title": park.title_of(body), "after": park.field(header, "after", "")})
    undone = {e.get("of") for e in entries(deck_path) if e.get("op") == "undo"}
    return {"parked": parked, "edits": sum(1 for e in entries(deck_path) if e.get("op") != "undo" and e["id"] not in undone)}


def state(deck_path):
    md = markdown(deck_path)
    if md:
        return md.state(deck_path)
    source = read(deck_path)
    deck = Deck(source)
    out = parked_state(deck_path.parent, deck_path)
    out["slides"] = [{"title": deck.title(i), "fp": deck.fingerprint(i)} for i in range(len(deck.spans))]
    return out


def style_props(props):
    """{"translate": "12px 0px", "width": None, ...} as the page sends it: only these three, each a short value."""
    if not isinstance(props, dict) or set(props) - {"translate", "width", "height"}:
        raise EditError(400, "props must be an object with translate, width or height")
    out = {}
    for k, v in props.items():
        if v not in ("", None) and (not isinstance(v, str) or len(v) > 60 or re.search(r"[;{}<>\"'\\]", v)):
            raise EditError(400, f"not a {k} value: {v!r}")
        out[k] = v if v not in ("", None) else None
    return out


def apply(deck_path, body, root=None):
    """Apply one request from edit.js to deck_path; returns the reply (a dict). Raises EditError."""
    if deck_path.name != "index.html":
        raise EditError(400, f"edit mode changes a talk's index.html, not {deck_path.name}; open the talk's index.html")
    md = markdown(deck_path)
    if md:
        return md.apply(deck_path, body, root)
    op = body.get("op")
    source = read(deck_path)
    talk = deck_path.parent
    if op == "find":                     # is this element in the file as the page shows it? (before typing into it)
        el = Deck(source).find(int(body["slide"]), body["sig"], int(body["n"]))
        return {"ok": True, "tag": el.tag, "at": el.start}
    if op == "text":
        new, record = apply_text(source, int(body["slide"]), body["sig"], int(body["n"]), body["parts"])
        if record is None:
            return {"ok": True, "message": "no change", "parts": body["parts"]}
        write(deck_path, new)
        record = log(deck_path, root, with_context(record, new))
        return {"ok": True, "message": "saved", "id": record["id"], "parts": record["_parts"]}
    if op == "style":
        props = style_props(body.get("props"))
        new, record, value = apply_style(source, int(body["slide"]), body["sig"], int(body["n"]), props)
        if record is None:
            return {"ok": True, "message": "no change", "style": value}
        write(deck_path, new)
        record = log(deck_path, root, with_context(record, new))
        return {"ok": True, "message": "saved", "id": record["id"], "style": value}
    if op == "move":
        new, record = move(source, int(body["slide"]), int(body["to"]), body["fp"])
        write(deck_path, new)
        record = log(deck_path, root, record)
        return {"ok": True, "message": "moved", "id": record["id"], "go": int(body["to"])}
    if op == "duplicate":
        new, record = duplicate(source, int(body["slide"]), body["fp"])
        write(deck_path, new)
        record = log(deck_path, root, with_context(record, new))
        note = (f"; ids renamed in the copy ({', '.join(f'{a} to {b}' for a, b in record['renamed_ids'])}): "
                "a figure drawn by the deck's code may not appear in it" if record["renamed_ids"] else "")
        return {"ok": True, "message": "copied" + note, "id": record["id"], "go": int(body["slide"]) + 1}
    if op == "hide":
        i = int(body["slide"])
        check_fp(Deck(source), i, body["fp"])
        base = re.sub(r"[^a-z0-9]+", "-", Deck(source).title(i).lower()).strip("-")[:60] or f"slide-{i}"
        name, k = base, 2
        while (talk / "parked" / f"{name}.html").exists():
            name, k = f"{base}-{k}", k + 1
        name, title, after = park.park(str(talk), i, name=name, why="hidden in edit mode", label=talk.name)
        record = log(deck_path, root, {"op": "hide", "slide": i, "title": title, "name": name, "undo": {"name": name}})
        return {"ok": True, "message": f"hidden: parked/{name}.html", "id": record["id"], "go": max(0, min(i, len(Deck(read(deck_path)).spans) - 1))}
    if op == "restore":
        name = parked_name(body.get("name"))
        if not (talk / "parked" / f"{name}.html").exists():
            raise EditError(409, f"parked/{name}.html is not there any more; reload the page (⌘R)")
        title, after, index = park.restore(str(talk), name)
        fp = Deck(read(deck_path)).fingerprint(index)
        record = log(deck_path, root, {"op": "restore", "slide": index, "title": title, "name": name,
                                       "undo": {"name": name, "fp": fp}})
        return {"ok": True, "message": f"restored after {after}", "id": record["id"], "go": index}
    if op == "undo":
        return undo(deck_path, body["id"], root)
    raise EditError(400, f"unknown op {op!r}")


def undo(deck_path, entry_id, root=None):
    all_entries = entries(deck_path)
    entry = next((e for e in all_entries if e["id"] == entry_id), None)
    if not entry:
        raise EditError(404, "that edit is not in notes/slide-edits.jsonl")
    if any(e.get("op") == "undo" and e.get("of") == entry_id for e in all_entries):
        raise EditError(409, "that edit was already undone")
    source = read(deck_path)
    talk = deck_path.parent
    u, op, go = entry["undo"], entry["op"], entry.get("slide", 0)
    if op in ("text", "style", "duplicate"):
        write(deck_path, unsplice(source, u))
    elif op == "move":
        deck = Deck(source)
        hits = [i for i in range(len(deck.spans)) if deck.fingerprint(i) == u["fp"]]
        if not hits:
            raise EditError(409, "the moved slide changed since; move it back in the slide list")
        i = u["to"] if u["to"] in hits else hits[0]
        new, _ = move(source, i, u["from"], u["fp"])
        write(deck_path, new)
        go = u["from"]
    elif op == "hide":
        if not (talk / "parked" / f"{u['name']}.html").exists():
            raise EditError(409, f"parked/{u['name']}.html is not there any more")
        _, _, go = park.restore(str(talk), u["name"])
    elif op == "restore":
        deck = Deck(source)
        hits = [i for i in range(len(deck.spans)) if deck.fingerprint(i) == u["fp"]]
        if not hits:
            raise EditError(409, "the restored slide changed since; hide it again from the slide list")
        park.park(str(talk), hits[0], name=u["name"], why="hidden again (undo in edit mode)", label=talk.name)
        go = hits[0]
    else:
        raise EditError(400, f"cannot undo {op!r}")
    log(deck_path, root, {"op": "undo", "of": entry_id, "undid": op, "slide": entry.get("slide"), "title": entry.get("title")})
    return {"ok": True, "message": f"undone: {op}", "go": go}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("talk")
    ap.add_argument("--state", action="store_true")
    ap.add_argument("--log", action="store_true")
    args = ap.parse_args()
    deck_path = Path(args.talk).resolve() / "index.html"
    if args.log:
        for e in entries(deck_path):
            what = e.get("op")
            detail = (f"{e.get('old')!r} -> {e.get('new')!r}" if what in ("text", "style") else
                      f"to {e.get('to', 0) + 1}" if what == "move" else e.get("name") or e.get("of") or "")
            print(f"{e['time']}  {what:9}  slide {(e.get('slide') or 0) + 1:>3}  {e.get('title', '')[:50]:50}  {detail}")
    else:
        print(json.dumps(state(deck_path), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
