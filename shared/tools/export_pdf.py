"""Export a talk as a PDF, one page per click, from the running deck (any talk; standard library only).

    python3 shared/tools/export_pdf.py <talk>                       # slides only, one full page per click
    python3 shared/tools/export_pdf.py <talk> --notes               # + the spoken text for each click, and
                                                                    #   <talk>/review/<talk>-notes.md with every note
    python3 shared/tools/export_pdf.py <talk> --notes --transitions # + a filmstrip at +0.25/+0.7/+1.5 s where it moved
    options: --port 8765 (the deck server, shared/serve.py)  --no-backup  --out <file.pdf>  --no-number-check
    NODE=/path/to/node when node is not on PATH (it runs shared/tools/capture.mjs)

Afterwards it runs shared/tools/check_numbers.py on the talk: the PDF is written either way, and the exit status is 1
if a number on the slides does not trace to data/ (typed by hand, a data file without a current record, an image
without one).

Why not reveal.js's ?print-pdf: the decks draw their states in JavaScript on each click, which a print layout does not
run, so this walks the deck in Chrome as presented (shared/tools/capture.mjs, Reveal.next() from the first slide), takes
each click's settled view, and prints a page per click with headless Chrome. Titles, click counts and notes are read
from the rendered deck. A click whose animation runs long says how long to wait with data-export-wait="<ms>" on its
fragment (or on the <section> for its entry); otherwise 4.5 s. Slides after one titled "Backup" are backups (the
rehearsal strip's rule) and are photographed at each click without the walk. A run takes about 6 s per click.
"""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

TALKS = Path(__file__).resolve().parents[2]
CAPTURE = TALKS / "shared" / "tools" / "capture.mjs"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFAULT_WAIT = 4500
FILM = (("t025", 250), ("t070", 700), ("t150", 1500))

DISCOVER = r"""(() => {
  const sections = [...document.querySelectorAll('.reveal .slides > section')];
  const divider = sections.findIndex((s) => { const h = s.querySelector('h1, h2'); return h && h.textContent.trim() === 'Backup'; });
  return JSON.stringify(sections.map((s, i) => {
    const h = s.querySelector('h1, h2');
    let title = h ? h.textContent.replace(/\s+/g, ' ').trim() : '';
    if (h && h.classList.contains('heading-swap')) title = [...h.querySelectorAll(':scope > span')].map((x) => x.textContent.trim()).join(' → ');
    if (!title) title = s.classList.contains('title-slide') ? 'Title slide' : '(untitled)';
    const steps = {};
    s.querySelectorAll('.fragment').forEach((f) => {
      const k = Number(f.getAttribute('data-fragment-index'));
      steps[k] = Math.max(steps[k] || 0, Number(f.dataset.exportWait || 0));
    });
    const order = Object.keys(steps).map(Number).sort((a, b) => a - b);
    const aside = s.querySelector('aside.notes');
    return { title, backup: divider !== -1 && i > divider, entryWait: Number(s.dataset.exportWait || 0),
             stepWaits: order.map((k) => steps[k]), notes: aside ? aside.textContent.replace(/\s+/g, ' ').trim() : '' };
  }));
})()"""


def run_capture(url, plan, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    plan_path = outdir / "plan.json"
    plan_path.write_text(json.dumps(plan))
    node = os.environ.get("NODE") or shutil.which("node")
    if not node:
        sys.exit("export_pdf: node is not on PATH (it runs shared/tools/capture.mjs); "
                 "give its path as NODE=/path/to/node, or put its folder on PATH")
    done = subprocess.run([node, str(CAPTURE), url, str(plan_path), str(outdir)], capture_output=True, text=True,
                          env={**os.environ, "VIEWPORT": "1920x1080", "CDP_PORT": os.environ.get("CDP_PORT", "9341")})
    if done.returncode:
        sys.exit(f"capture failed:\n{done.stdout}\n{done.stderr}")
    return done.stdout


# the deck's background (its theme's): what shows around a slide's picture on the page, so no edge of another colour
BACKGROUND = """/*bg*/ (() => { const c = (e) => getComputedStyle(e).backgroundColor, b = c(document.body);
  return /^(transparent|rgba\\(0, 0, 0, 0\\))$/.test(b) ? c(document.documentElement) : b; })()"""


def discover(url, work):
    """The slides (titles, click counts, waits, notes) and the deck's background colour."""
    out = run_capture(url, [{"wait": 6000}, {"eval": DISCOVER, "print": True}, {"eval": BACKGROUND, "print": True}],
                      work / "discover")
    lines = [l for l in out.splitlines() if " -> " in l]
    slides = json.loads(json.loads(next(l for l in lines if not l.startswith("/*bg*/")).split(" -> ", 1)[1]))
    bg = json.loads(next((l for l in lines if l.startswith("/*bg*/")), " -> null").split(" -> ", 1)[1])
    ok = isinstance(bg, str) and re.fullmatch(r"rgba?\([\d., ]+\)|#[0-9a-fA-F]{3,8}", bg) and bg != "rgba(0, 0, 0, 0)"
    return slides, bg if ok else "#000"


def spoken_parts(note):
    spoken = re.sub(r"\s*\[[^\]]*\]", "", note).strip()
    return [p.strip() for p in re.split(r"\bClick\b:?\s*", spoken)], re.findall(r"\[[^\]]*\]", note)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("talk")
    ap.add_argument("--notes", action="store_true", help="the spoken text beside each click, and a full-notes .md")
    ap.add_argument("--transitions", action="store_true", help="a filmstrip of each click's first 1.5 s")
    ap.add_argument("--no-backup", action="store_true", help="the main deck only")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--no-number-check", action="store_true",
                    help="skip shared/tools/check_numbers.py (typed numbers, data records, image records)")
    args = ap.parse_args()
    talk = TALKS / args.talk
    url = f"http://127.0.0.1:{args.port}/{args.talk}/index.html"
    try:
        urllib.request.urlopen(url, timeout=3)
    except OSError:
        sys.exit(f"no deck at {url}; start it: python3 shared/serve.py --restart {args.port}")
    review = talk / "review"
    work = review / ".export"
    shutil.rmtree(work, ignore_errors=True)
    slides, background = discover(url, work)

    # the walk: Reveal.next() from the first slide through the main deck, as presented; backups photographed directly
    plan, pages = [{"wait": 5000}, {"eval": "Reveal.slide(0, 0, -1); 0"}], []
    film = FILM if args.transitions else ()
    for i, s in enumerate(slides):
        if s["backup"] and args.no_backup:
            continue
        waits = [s["entryWait"]] + s["stepWaits"]
        for k, wait in enumerate(waits):
            g = len(pages)
            total = wait or DEFAULT_WAIT
            if s["backup"]:
                plan += [{"eval": f"Reveal.slide({i}, 0, {k - 1}); 0"}, {"wait": total}, {"shot": f"g{g:03d}_done.jpg", "scale": 0.85}]
            else:
                if g:
                    plan.append({"eval": "Reveal.next(); 0"})
                else:
                    plan.append({"wait": 0})
                elapsed = 0
                for name, at in film:
                    plan += [{"wait": at - elapsed}, {"shot": f"g{g:03d}_{name}.jpg", "scale": 0.35}]
                    elapsed = at
                plan += [{"wait": max(total - elapsed, 500)}, {"shot": f"g{g:03d}_done.jpg", "scale": 0.85}]
                if film:
                    plan.append({"shot": f"g{g:03d}_still.jpg", "scale": 0.35})
            pages.append({"g": g, "slide": i, "step": k, "clicks": len(waits) - 1, **s})
    frames = work / "frames"
    print(f"{len(pages)} pages; capturing (about {round(len(pages) * 6 / 60)} min) ...", flush=True)
    log = run_capture(url, plan, frames)
    problems = log.strip().splitlines()[-1]

    # pages
    def digest(path):
        return hashlib.md5(path.read_bytes()).hexdigest()

    label = {"t025": "+0.25 s", "t070": "+0.7 s", "t150": "+1.5 s"}
    body = []
    for p in pages:
        g, done = p["g"], frames / f"g{p['g']:03d}_done.jpg"
        strip = [(n, frames / f"g{g:03d}_{n}.jpg") for n, _ in film if (frames / f"g{g:03d}_{n}.jpg").exists()]
        still = frames / f"g{g:03d}_still.jpg"
        moved = strip and still.exists() and any(digest(f) != digest(still) for _, f in strip)
        filmstrip = ('<div class="film">' + "".join(f'<div><img src="frames/{f.name}"><span>{label[n]}</span></div>'
                                                      for n, f in strip) + "</div>") if moved else ""
        where = f"{'Backup · ' if p['backup'] else ''}slide {p['slide']} · " + \
                ("on entry" if p["step"] == 0 else f"click {p['step']} of {p['clicks']}")
        head = f'<div class="head"><b>{html.escape(p["title"])}</b> · {where} · page {len(body) + 1}</div>'
        if args.notes:
            parts, _ = spoken_parts(p["notes"])
            text = parts[p["step"]] if p["step"] < len(parts) else ""
            body.append(f'<div class="page notes">{head}<div class="left"><img class="main" src="frames/{done.name}">{filmstrip}</div>'
                        f'<div class="right"><h3>Spoken at this {"click" if p["step"] else "slide"}</h3>'
                        f'{html.escape(text) or "<i>(nothing spoken)</i>"}</div></div>')
        else:
            body.append(f'<div class="page bare"><img class="main" src="frames/{done.name}">{filmstrip}</div>')
    css = """
    @page { size: 13.333in 7.5in; margin: 0.28in; }
    body { margin: 0; font-family: -apple-system, Helvetica, Arial, sans-serif; color: #111; }
    .page { page-break-after: always; height: 6.94in; overflow: hidden; }
    .page:last-child { page-break-after: auto; }
    .page.notes { display: grid; grid-template-columns: 8.4in 1fr; grid-template-rows: 0.3in auto; align-content: start;
                  column-gap: 0.18in; row-gap: 0.06in; }
    .head { grid-column: 1 / 3; font-size: 11pt; color: #555; }
    .head b { color: #111; }
    .notes img.main { width: 8.4in; height: 4.725in; display: block; }
    .bare img.main { width: 12.333in; height: 6.94in; display: block; margin: 0 auto; object-fit: contain; }
    .bare:has(.film) img.main { height: 5.2in; width: auto; }
    .film { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.08in; margin-top: 0.08in; }
    .film img { width: 100%; display: block; }
    .film span { font-size: 8pt; color: #555; }
    .right { font-size: 11.5pt; line-height: 1.38; }
    .right h3 { font-size: 10pt; color: #555; margin: 0 0 0.06in 0; font-weight: 600; }
    """
    css += f"img.main, .film img {{ background: {background}; }}"   # the deck's own, where a picture leaves an edge
    doc = work / "export.html"
    doc.write_text(f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{''.join(body)}</body></html>")
    out = args.out or review / f"{args.talk}{'-notes' if args.notes else ''}{'-transitions' if args.transitions else ''}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={out.resolve()}",
                    "--virtual-time-budget=30000", doc.as_uri()], check=True, capture_output=True)
    if args.notes:
        md = [f"# {args.talk}: speaker notes", "", "Spoken text first; bracketed passages are detail for questions.", ""]
        for i, s in enumerate(slides):
            spoken, brackets = spoken_parts(s["notes"])
            md += [f"## {'Backup ' if s['backup'] else ''}slide {i}: {s['title']}", "",
                   " Click: ".join(spoken) or "(no notes)", ""] + [f"> {b}\n" for b in brackets]
        (out.parent / f"{args.talk}-notes.md").write_text("\n".join(md))
    shutil.rmtree(work, ignore_errors=True)
    print(f"{out} ({out.stat().st_size // 1024} KB, {len(pages)} pages); capture: {problems}")
    if not args.no_number_check:            # the PDF is written either way; a failure sets the exit status
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import check_numbers
        report = check_numbers.check(talk)
        check_numbers.print_report(report, brief=True)
        sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
