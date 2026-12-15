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

index.html is only ever spliced, never reformatted: parking cuts the section and the blank line in front of it, and
restoring puts both back where they were, so park-then-restore leaves the file byte for byte as it was. A comment
sitting above a slide stays in index.html; it is not carried into the parked file.
"""

import argparse
import datetime as dt
import os
import re

MARK = "<!-- parked:"
GAP = "gap: "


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
    return text[text.index("-->") + 3:].lstrip("\n") if MARK in text else text


def rebuild(talk):
    """<talk>/parked.html = index.html with the slides replaced by every parked section."""
    html = open(os.path.join(talk, "index.html")).read()
    body_start, body_end, _ = deck_spans(html)
    parked_dir = os.path.join(talk, "parked")
    bodies = [body_of(open(os.path.join(parked_dir, n)).read()).rstrip() for n in parked_files(parked_dir)]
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
    open(os.path.join(talk, "parked.html"), "w").write(out)
    return len(bodies)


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
    deck = os.path.join(talk, "index.html")
    parked_dir = os.path.join(talk, "parked")
    html = open(deck).read()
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
        start, end = spans[index]
        floor = spans[index - 1][1] if index else body_start
        cut = start
        while cut > floor and html[cut - 1] in " \t\n":          # the blank line in front of the slide
            cut -= 1
        gap, section = html[cut:start], html[start:end]
        os.makedirs(parked_dir, exist_ok=True)
        name = args.name or re.sub(r"[^a-z0-9]+", "-", titles[index].lower()).strip("-")[:60] or f"slide-{index}"
        path = os.path.join(parked_dir, f"{name}.html")
        if os.path.exists(path):
            raise SystemExit(f"{path} exists; pass --name")
        header = (f"{MARK} {dt.date.today()}, from index.html\n"
                  f"     after: {titles[index - 1] if index else '(first slide)'}\n"
                  f"     why:   {args.why or '(not given)'}\n"
                  f"     {GAP}{gap!r}\n"
                  f"     restore: python3 shared/tools/park.py {args.talk} --restore {name} -->\n")
        open(path, "w").write(header + section + "\n")
        open(deck, "w").write(html[:cut] + html[end:])
        rebuild(talk)
        print(f"parked {titles[index]!r} -> parked/{name}.html (it followed {titles[index - 1] if index else '(none)'})")
        return

    if args.restore:
        path = os.path.join(parked_dir, f"{args.restore}.html")
        text = open(path).read()
        after = (re.search(r"after:\s*(.*)", text).group(1).strip() if "after:" in text else "")
        gap_match = re.search(rf"{GAP}(.*)", text)
        gap = eval(gap_match.group(1).strip()) if gap_match else "\n\n      "   # noqa: S307 - our own repr
        section = body_of(text).rstrip("\n")
        at = body_end
        for i, t in enumerate(titles):
            if t == after:
                at = spans[i][1]
                break
        else:
            if titles:
                at = spans[-1][1]
        open(deck, "w").write(html[:at] + gap + section + html[at:])
        os.remove(path)
        rebuild(talk)
        print(f"restored {title_of(section)!r} after {after!r}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
