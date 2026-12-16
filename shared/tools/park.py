"""Park a slide: take it out of the talk without losing it, and keep it runnable.

    python3 shared/tools/park.py <talk> --list
    python3 shared/tools/park.py <talk> --park <n|text> [--name NAME] [--why "..."]
    python3 shared/tools/park.py <talk> --restore NAME
    python3 shared/tools/park.py <talk> --rebuild

A parked slide moves out of `<talk>/index.html` into `<talk>/parked/<name>.html`, which holds the section verbatim
under a header saying when it was parked, why, and which section it followed. `<talk>/parked.html` is then rebuilt: it
is `index.html` with the slides replaced by the parked ones, so a parked slide keeps the talk's own scripts, data and
styles and still renders. Open it the way you open the talk:

    python3 shared/serve.py        ->  http://localhost:8000/<talk>/parked.html

Modules that draw a slide return early when their section is missing, so the ones whose slides are not in a given deck
do nothing.

A talk written in markdown (<talk>/slides.md, shared/tools/md_deck.py) parks from slides.md instead: the slide's text
goes to parked/<name>.md (with the separator that went with it, so restoring puts slides.md back byte for byte), its
HTML to parked/<name>.html for parked.html, and index.html is compiled again.

index.html is only ever spliced, never reformatted: parking cuts the section and the blank line in front of it, and
restoring puts both back where they were, so park-then-restore leaves the file byte for byte as it was. A comment
sitting above a slide stays in index.html; it is not carried into the parked file.
"""

import argparse
import ast
import datetime as dt
import hashlib
import os
import re

MARK = "<!-- parked:"
GAP = "gap: "
LEAD = "lead: "
HEADER_END = re.compile(r"^[ \t]*restore: [^\n]*-->[ \t]*\r?\n?", re.M)


def read(path):
    """A file's text as stored: UTF-8, line endings kept (a CRLF file stays CRLF, so a splice and its undo match)."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    """Write a file whole or not at all: a crash, or a reader meanwhile, never sees half of it."""
    tmp = f"{path}.saving"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def fingerprint(text):
    """A short hash of a slide's text: which slide a parked one followed, even among slides with the same title."""
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:16]


def plain(text):
    """Header text: a "-->" in a title or a reason would end the header's comment."""
    return str(text).replace("-->", "-- >")


def split_parked(text, exact=False):
    """(header, body) of a parked file. The header is the comment it starts with, ending at its restore line (and
    that line's newline). The body as it was cut when exact (slides.md text), else without leading blank lines."""
    if not text.lstrip().startswith("<!-- parked"):
        return "", text
    m = HEADER_END.search(text)
    end = m.end() if m else text.index("-->") + 3
    return text[:end], (text[end:] if exact else text[end:].lstrip("\r\n"))


def field(header, key, default=None):
    """A line "key: value" of a parked file's header (never from the slide below it)."""
    m = re.search(rf"^[ \t]*{key}:[ \t]*(.*?)[ \t]*\r?$", header, re.M)
    return m.group(1) if m else default


def literal(header, key, default):
    """A field written with repr(): read back as a literal, never run."""
    value = field(header, key)
    if value is None:
        return default
    try:
        out = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        raise ValueError(f"the parked file's {key}: line is not a quoted string: {value[:60]!r}")
    if not isinstance(out, str):
        raise ValueError(f"the parked file's {key}: line is not a string")
    return out


def follows(sections, titles, after, prev_fp, index):
    """Index of the slide a parked one goes after (-1: first): the one it followed by content, else by title (the
    one nearest its old place), else the last slide."""
    if after == "(first slide)":
        return -1
    near = (index - 1) if isinstance(index, int) else None
    if prev_fp:
        hits = [i for i, sec in enumerate(sections) if fingerprint(sec) == prev_fp]
        if hits:
            return near if near in hits else min(hits, key=lambda i: abs(i - near) if near is not None else i)
    hits = [i for i, t in enumerate(titles) if plain(t) == after]
    if hits:
        return near if near in hits else min(hits, key=lambda i: abs(i - near) if near is not None else i)
    return len(sections) - 1


def deck_spans(html):
    """(body_start, body_end, [(start, end)]) for the top-level <section> blocks of the slides container.

    Only section depth is counted: a </div> inside a slide is ignored, and the one at depth 0 ends the container.
    """
    body_start = html.index('<div class="slides">') + len('<div class="slides">')
    pattern = re.compile(r"<section\b|</section>|</div>")
    depth, i, spans, first, body_end = 0, body_start, [], None, len(html)
    while i < len(html):
        m = pattern.search(html, i)
        if not m:
            break
        tag = m.group(0)
        if tag == "<section":
            if depth == 0:
                first = m.start()
            depth += 1
        elif tag == "</section>":
            depth -= 1
            if depth == 0:
                spans.append((first, m.end()))
        elif depth == 0:
            body_end = m.start()
            break
        i = m.end()
    return body_start, body_end, spans


def title_of(section):
    m = re.search(r"<h[12][^>]*>(.*?)</h[12]>", section, re.S)
    text = re.sub(r"<[^>]+>", "", m.group(1)) if m else ""
    return " ".join(text.split()) or "(untitled)"


def parked_files(parked_dir):
    return sorted(f for f in os.listdir(parked_dir) if f.endswith(".html")) if os.path.isdir(parked_dir) else []


def body_of(text):
    return split_parked(text)[1]


def rebuild(talk):
    """<talk>/parked.html = index.html with the slides replaced by every parked section."""
    html = read(os.path.join(talk, "index.html"))
    body_start, body_end, _ = deck_spans(html)
    parked_dir = os.path.join(talk, "parked")
    bodies = [body_of(read(os.path.join(parked_dir, n))).rstrip() for n in parked_files(parked_dir)]
    note = ("Out of the talk, still runnable. One file each in parked/."
            if bodies else "None yet. Park one with shared/tools/park.py.")
    head = f'\n\n      <section><h2>Parked slides</h2><p class="kicker">{note}</p></section>\n'
    out = html[:body_start] + head + "\n\n".join(bodies) + "\n\n    " + html[body_end:]
    out = out.replace("<title>", "<title>Parked · ", 1)
    # This deck holds a subset of the slides, so a module whose slide is absent may throw, or may depend on another
    # module that drew nothing. Let each one fail on its own and leave the rest working. Inserted before the deck's
    # own set-up script (the last <script> with no src), so every module is defined by the time it runs.
    shim = """<script>
      for (const key of Object.getOwnPropertyNames(window)) {
        let mod;
        try { mod = window[key]; } catch { continue; }
        if (!mod || typeof mod !== "object" || typeof mod.attach !== "function") continue;
        const real = mod.attach.bind(mod);
        mod.attach = async (...args) => {
          try { return await real(...args); }
          catch (error) { console.info(`parked.html: ${key}.attach skipped (${error.message})`); }
        };
      }
    </script>
    """
    cut = out.rfind("<script>")
    out = out[:cut] + shim + out[cut:]
    write(os.path.join(talk, "parked.html"), out)
    return len(bodies)


def park(talk, index, name=None, why="", label=None):
    """Move slide `index` of <talk>/index.html into <talk>/parked/<name>.html; returns (name, title, after).

    `label` is how the talk is named in the restore command written into the file (default: the folder's name)."""
    deck = os.path.join(talk, "index.html")
    parked_dir = os.path.join(talk, "parked")
    html = read(deck)
    body_start, body_end, spans = deck_spans(html)
    titles = [title_of(html[a:b]) for a, b in spans]
    start, end = spans[index]
    floor = spans[index - 1][1] if index else body_start
    cut = start
    while cut > floor and html[cut - 1] in " \t\n":          # the blank line in front of the slide
        cut -= 1
    gap, section = html[cut:start], html[start:end]
    lead = html[floor:cut]          # what sat between the previous slide and this one (e.g. a comment above it)
    os.makedirs(parked_dir, exist_ok=True)
    name = name or re.sub(r"[^a-z0-9]+", "-", titles[index].lower()).strip("-")[:60] or f"slide-{index}"
    path = os.path.join(parked_dir, f"{name}.html")
    if os.path.exists(path):
        raise FileExistsError(f"{path} exists; pass --name")
    after = titles[index - 1] if index else "(first slide)"
    prev_fp = fingerprint(html[spans[index - 1][0]:spans[index - 1][1]]) if index else ""
    lead_line = f"     {LEAD}{lead!r}\n".replace("-->", "--\\x3e")   # a comment's end would end the header's comment
    header = (f"{MARK} {dt.date.today()}, from index.html\n"
              f"     after: {plain(after)}\n"
              f"     why:   {plain(why or '(not given)')}\n"
              f"     {GAP}{gap!r}\n" + lead_line +
              f"     prev: {prev_fp}\n"
              f"     index: {index}\n"
              f"     restore: python3 shared/tools/park.py {label or os.path.basename(talk)} --restore {name} -->\n")
    write(path, header + section + "\n")
    write(deck, html[:cut] + html[end:])
    rebuild(talk)
    return name, titles[index], after


def restore(talk, name):
    """Put parked/<name>.html back after the slide it followed; returns (title, after, index it now has)."""
    deck = os.path.join(talk, "index.html")
    path = os.path.join(talk, "parked", f"{name}.html")
    html = read(deck)
    body_start, body_end, spans = deck_spans(html)
    titles = [title_of(html[a:b]) for a, b in spans]
    header, body = split_parked(read(path))
    after = field(header, "after", "")
    gap = literal(header, GAP.strip(" :"), "\n\n      ")
    section = body.rstrip("\r\n")
    index = field(header, "index")
    prev = follows([html[a:b] for a, b in spans], titles, after, field(header, "prev"),
                   int(index) if index and index.isdigit() else None)
    # Back where parking cut it: after the previous slide and whatever sat between it and this one (a comment above
    # this slide stays above it). Files parked before "lead:" was recorded go straight after the previous slide.
    lead = literal(header, LEAD.strip(" :"), "")
    anchor = spans[prev][1] if prev >= 0 else body_start
    at = anchor + len(lead) if html.startswith(lead, anchor) else anchor
    write(deck, html[:at] + gap + section + html[at:])
    os.remove(path)
    rebuild(talk)
    return title_of(section), after, prev + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("talk")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--park", help="slide number from --list, or text from its title")
    parser.add_argument("--name", help="file name to park it as (default: from the title)")
    parser.add_argument("--why", default="", help="why it was parked")
    parser.add_argument("--restore")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()
    talk = os.path.abspath(args.talk)
    if os.path.exists(os.path.join(talk, "slides.md")) and not args.rebuild:
        return main_md(args, talk)
    deck = os.path.join(talk, "index.html")
    parked_dir = os.path.join(talk, "parked")
    html = read(deck)
    body_start, body_end, spans = deck_spans(html)
    titles = [title_of(html[a:b]) for a, b in spans]

    if args.list:
        for i, t in enumerate(titles):
            print(f"{i:3d}  {t}")
        for name in parked_files(parked_dir):
            print(f"  -  parked/{name}")
        return

    if args.rebuild:
        print(f"parked.html rebuilt with {rebuild(talk)} slide(s)")
        return

    if args.park:
        if args.park.isdigit():
            index = int(args.park)
        else:
            hits = [i for i, t in enumerate(titles) if args.park.lower() in t.lower()]
            if len(hits) != 1:
                raise SystemExit(f"{len(hits)} slides match {args.park!r}; use --list and give a number")
            index = hits[0]
        try:
            name, title, after = park(talk, index, args.name, args.why, label=args.talk)
        except FileExistsError as error:
            raise SystemExit(str(error))
        print(f"parked {title!r} -> parked/{name}.html (it followed {after if index else '(none)'})")
        return

    if args.restore:
        title, after, _ = restore(talk, args.restore)
        print(f"restored {title!r} after {after!r}")
        return

    parser.print_help()


def main_md(args, talk):
    """--list, --park and --restore for a talk written in slides.md."""
    from pathlib import Path
    import md_deck
    talk = Path(talk)
    compiled = md_deck.compile_talk(talk)
    titles = [title_of(compiled["html"][a:b]) for a, b in (s["html"] for s in compiled["slides"])]
    if args.list:
        for i, t in enumerate(titles):
            print(f"{i:3d}  {t}")
        for name in parked_files(talk / "parked"):
            print(f"  -  parked/{name[:-5]}.md")
        return
    if args.park:
        if args.park.isdigit():
            index = int(args.park)
        else:
            hits = [i for i, t in enumerate(titles) if args.park.lower() in t.lower()]
            if len(hits) != 1:
                raise SystemExit(f"{len(hits)} slides match {args.park!r}; use --list and give a number")
            index = hits[0]
        name = args.name or md_deck.unique_name(talk, titles[index], index)
        try:
            new_md, title, after = md_deck.park_slide(talk, compiled["md"], compiled, index, name, args.why)
        except FileExistsError as error:
            raise SystemExit(str(error))
        md_deck.write_md(talk, new_md)
        md_deck.compile_talk(talk)
        rebuild(str(talk))
        print(f"parked {title!r} -> parked/{name}.md (it followed {after})")
        return
    if args.restore:
        if not (talk / "parked" / f"{args.restore}.md").exists():
            raise SystemExit(f"no parked/{args.restore}.md")
        new_md, title, after, _ = md_deck.restore_slide(talk, compiled["md"], compiled, args.restore)
        md_deck.write_md(talk, new_md)
        md_deck.compile_talk(talk)
        md_deck.unpark(talk, args.restore)
        print(f"restored {title!r} after {after!r}")
        return


if __name__ == "__main__":
    main()
