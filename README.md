# Offline talk decks: reveal.js + D3, with tools to rehearse, check and ship them

A small kit for building scientific talks as HTML decks that run with no network: reveal.js for slides, D3 for
figures drawn from data files, and a few Python tools to rehearse the talk, photograph every click, export a PDF, and
pack the whole deck into one HTML file that opens from a USB stick.

While you build a talk, the local server lets you edit it in the browser: move, resize and retype what is on a slide,
reorder slides, and open the script behind a figure beside the slide, change it, run it and see the figure redraw.
Every number on a slide is filled from a data file whose record names the script and inputs that made it, and a
checker says which numbers were typed by hand or have gone stale.

Everything the decks load is in this repository. Nothing is fetched from a CDN or a font service, so a deck that works
on your laptop works at the venue with the Wi-Fi off.

## What is here

```
shared/
  theme/black.css, white.css   two themes: the same rules on a black or a white background
  js/motion.js                 one switch to turn a deck's animations on or off
  js/rehearse.js               rehearsal strip: speaker notes under the deck, word count, timers, edit notes in place
  js/paths3d.js                rotatable 3-D paths in side-by-side panels, from one JSON file
  js/nums.js                   fills the numbers in slides and notes from data/*.json
  js/edit.js                   edit mode (M): move, resize and retype slide items, reorder slides; saved to the file
  js/code.js                   edit mode's code editor: the script behind a figure, edited and run beside the slide
  js/live.js                   live reload (the server adds it to the pages it serves)
  serve.py                     local server for developing and presenting: no caching, live reload, saves edits
  tools/md_deck.py             a talk written in markdown: slides.md -> index.html
  tools/provenance.py          write data files and record figures with what made them (script, sources, hashes)
  tools/check_numbers.py       every number shown traces to data/ and a current record
  tools/bind_numbers.py        numbers typed by hand -> the values in data/ they could be; binds the ones you pick
  tools/check_slides.py        the measurable slide rules (text size, contrast, titles, notes, clicks) at every click
  tools/deck_edit.py           applies edit mode's changes to index.html or slides.md, with undo (used by serve.py)
  tools/code_edit.py           finds, saves and runs the code behind a figure (used by serve.py)
  tools/check_hook.py          optional Claude Code hook: what an edit by Claude did to a talk's numbers
  tools/word_counts.py         spoken words and minutes per slide
  tools/capture.mjs            drive a deck in headless Chrome and photograph it
  tools/export_pdf.py          PDF with one page per click, optionally with the notes
  tools/bundle.py              the whole deck as one HTML file that opens from disk
  tools/park.py                take a slide out of a talk without deleting it
  tools/white_palette.py       convert a talk's colours from the black theme to the white one
  vendor/                      reveal.js 5.2.1 and d3 7.9.0, pinned, with their licences
example-talk/                  a deck written in HTML: a chart from data, 3-D paths, numbers bound to data
example-markdown/              a deck written in markdown, with a figure drawn by a script and its record
```

## Requirements

- Python 3, standard library only.
- Google Chrome, for `capture.mjs`, `export_pdf.py`, `check_slides.py` and the check in `bundle.py`. `capture.mjs` and `export_pdf.py`
  look for it at the macOS path (`/Applications/Google Chrome.app`); `bundle.py` also reads `CHROME=/path/to/chrome`.
- Node.js 18 or newer, for `capture.mjs` and `export_pdf.py` only. `export_pdf.py` runs `node` from your `PATH`, or the
  one named by `NODE=/path/to/node`.
- Your talk's own scripts can use anything (numpy, matplotlib, ...): edit mode runs them with the interpreter their
  record names, or the one you give the server (`--python`).

Tested on macOS in Chrome.

## Quick start

```sh
python3 shared/serve.py            # from the repository root
# open http://localhost:8000/example-talk/  or  http://localhost:8000/example-markdown/
```

Press `S` for the speaker view, `R` for the rehearsal strip and `M` for edit mode. Arrow keys, Space and PageDown
advance. On the markdown example's figure, press `M`, click the figure, then `C`: its script opens beside the slide;
`Cmd+Enter` runs it and the figure redraws.

A deck reads its data with `fetch()`, which Chrome refuses for a page opened as a file, so serve the deck rather than
double-clicking `index.html`. For a copy that does open with a double-click, see `bundle.py` below.

## Making a talk

Each talk is a folder beside `shared/`, and loads everything from `../shared/`. Copy `example-talk/` (HTML) or
`example-markdown/` (markdown) to start:

```
my-talk/
  index.html       the deck (compiled from slides.md if the talk has one)
  slides.md        optional: the deck in markdown
  css/talk.css     the talk's own layout and colours
  js/              the talk's own figure code
  data/            the data the deck reads, written by scripts/
  figures/         images made by scripts/figures/, with provenance.json
  scripts/         export scripts that write data/
  scripts/figures/ one script per figure (<name>.py writes figures/<name>.png), common.py for what they share
  media/           videos
  notes/           word counts, logs of edits made in the browser
  literals.txt     optional: numbers on slides that are not quantities (check_numbers.py)
```

The deck's `<head>` loads reveal.js's CSS, then one theme, then the talk's CSS. At the end of `<body>`:

```html
<script src="../shared/vendor/reveal.js/dist/reveal.js"></script>
<script src="../shared/vendor/reveal.js/plugin/notes/notes.js"></script>
<script src="../shared/vendor/d3/d3.min.js"></script>
<script src="../shared/js/motion.js"></script>      <!-- after d3, before your own modules -->
<script src="../shared/js/edit.js"></script>        <!-- before your own modules: it notes what the file holds -->
<script src="../shared/js/nums.js"></script>
<script src="../shared/js/rehearse.js"></script>
<script src="../shared/js/paths3d.js"></script>     <!-- only if a slide uses it -->
<script src="js/your-figures.js"></script>
<script>
  DeckNums.fill().then(() => Reveal.initialize({ width: 1920, height: 1080, margin: 0, center: false, controls: false,
                      progress: false, hash: true, transition: "none", plugins: [RevealNotes] }));
</script>
```

A talk written in markdown gets all of this from `md_deck.py`; see "Writing a talk in markdown".

The decks are laid out for 1920×1080 (16:9); reveal.js scales them to the screen. Check them at 1280×720 too, a common
projector fallback.

## Conventions the tools rely on

- **Speaker notes on every slide**, in `<aside class="notes">`. Inside a note, anything in `[square brackets]` is
  detail for questions, not spoken: the rehearsal strip dims it and the word count leaves it out. Put the spoken part
  first and the brackets last.
- **"Click:"** in a note marks where the next click falls in the spoken text. `export_pdf.py --notes` splits the note
  there, so each page carries the words for that click.
- **Backup slides** follow a slide whose title is exactly `Backup`. They are counted separately and left out of the
  talk's time.
- **Numbers come from `data/`.** An export script writes each data file with `provenance.write_data`, which adds a
  `meta` block naming the script and its sources; the deck reads only from `data/`, and no number is typed into a slide
  by hand (see "Numbers that trace to their code"). `bundle.py` does not follow the file paths inside `meta` blocks.
- **A click that only changes a figure** can be an empty fragment, `<div class="fragment step" data-fragment-index="0">`,
  whose state your script reads on reveal.js's `fragmentshown`, `fragmenthidden` and `slidechanged` events (see
  `example-talk/js/bars.js`). A click whose animation runs long can say how long to wait before it is photographed with
  `data-export-wait="<ms>"` on the fragment (or on the `<section>` for the slide's entry).

## Themes

`shared/theme/black.css` (pure black background) and `shared/theme/white.css` (pure white, which imports the black one
and swaps the tokens, so the two cannot drift apart). Load one of them.

| Token | Black | White | Use |
|---|---|---|---|
| `--bg` | `#000000` | `#FFFFFF` | background |
| `--text` | `#EDEDED` | `#1A1A1A` | primary text |
| `--text-dim` | `#8A8A8A` | `#6B6B6B` | labels, axes, secondary text |
| `--accent`, `--data`, `--model` | unset | unset | for a talk to set: `var(--accent, fallback)` |

Talk-specific colours go in the talk's own CSS. If you choose them, keep them distinguishable under red–green colour
blindness. Fonts are the system sans-serif stack; no web fonts.

## Motion

`motion.js` gives every deck one switch. With motion off, CSS transitions and animations end at once, d3 transitions
take 0 ms, and modules that ask (`Motion.on`, `Motion.ms(ms)`) show each state's end; clicks still step as before. Set
the deck's default with `<html data-motion="off">` (on if absent); the URL overrides it with `?motion=on` or
`?motion=off`. A module with its own timers should check `Motion.on`.

## Rehearsing

Add `rehearse.js` to the deck, then press `R` (or open the deck with `?rehearse`). The deck shrinks so nothing is
covered, and the current slide's notes sit underneath with its word count, its time at 140 words per minute
(`data-wpm="…"` on the script tag changes the rate), the time spent on this slide, and the total against the whole
talk's.

| Key | |
|---|---|
| `R` | show or hide the strip |
| `Q` | show or hide the bracketed detail |
| `T` | reset the timers |
| `E` | edit this slide's notes in place; `⌘S` / `Ctrl+S` saves, `Esc` cancels |

Saving needs `shared/serve.py`. It writes the note into the deck's file, refuses if the file changed on disk since the
page loaded, and logs the old and new text in `<talk>/notes/note-edits.jsonl`. Text not yet saved when you change
slide or the page reloads is kept for the tab and comes back with `E` on that slide. The strip never appears in a
`?print-pdf` export.

## Writing a talk in markdown

A talk can be written as `<talk>/slides.md` instead of HTML. `md_deck.py` compiles it into `index.html`, which every
other tool then uses as before; `serve.py` compiles it when the page is requested and whenever `slides.md` changes, and
shows a compile error as a banner over the last good deck.

```markdown
---
title: My talk
theme: white                  black (default) or white
motion: off                   on (default) or off
modules: [paths3d]            shared modules besides motion, edit, nums and rehearse
---

{.title-slide}

# My talk

---

## About {{numbers:n.per_group|d}} samples per group

- a list item {.fragment}     {...} at the end of an item: its attributes (a click, here)

![Mean per group](figures/means.png){width=1100}

::: {.side style="left:1000px; top:260px"}
A box around blocks.
:::

Note: The speaker notes. [Bracketed detail is for questions.]
```

`---` separates slides; `{{file:path|fmt}}` is a number from `data/<file>.json`; HTML on its own line passes
through. The full syntax is in the header of `shared/tools/md_deck.py`, and `example-markdown/` uses most of it.
Edit mode and the rehearsal strip write into `slides.md` when a talk has one. `index.html` carries a banner with its own
hash, so one edited by hand is never overwritten (`--force` does).

## Numbers that trace to their code

A number on a slide or in the notes is a span that names where it comes from:

```html
<span data-num="numbers:n.per_group" data-fmt="d"></span>     <!-- n.per_group in data/numbers.json, as an integer -->
```

`nums.js` fills these before reveal.js starts (`DeckNums.fill().then(...)`). Formats: `f2` (two decimals), `s2`
(signed), `d` (integer), `d,` (thousands), `pct`, `pct1`, `p` (p-value), `x` (fold), `e2` (scientific), `raw`.

Scripts write data files and figures with a record of what made them:

```python
import sys; sys.path.insert(0, "../shared/tools")      # the path to shared/tools from the script
from provenance import write_data, record_figure

write_data("data/numbers.json", {"n": {"per_group": 8}}, sources=["data/raw.csv"], seed=7)
fig.savefig("figures/means.png", dpi=200)
record_figure("figures/means.png", sources=["data/raw.csv"], seed=7)
```

The record holds the script, its sources, the talk's own modules the script imported, the sha256 of each, the seed,
the interpreter, the arguments and folder it ran with, and the commit. A data file's record is its `meta` block; a
figure's is in `provenance.json` in its folder. A script in another language records its image as its last step:

```sh
python3 shared/tools/provenance.py --figure my-talk/data/qr.svg --script my-talk/scripts/export_qr.mjs   # runner: node
```

An image no script made (a photograph, a published figure, a screen recording that cannot be made again) gets a record
that says where it came from:
`python3 shared/tools/provenance.py --asset my-talk/figures/photo.png --source "Smith et al. 2020, Fig. 2"`.
For figures that reproduce exactly, use matplotlib's Agg backend (a terminal, edit mode's run and `--rebuild` then give
the same pixels) and save SVGs with `metadata={"Date": None}` and a fixed `svg.hashsalt`.

`check_numbers.py <talk>` then fails on: digits in slide text or notes that are not bound to data (identifiers such as
PC1 or v3.2, dates, years and "Fig. 2" do not count; mark a real literal with `data-literal="why"` or a line in
`<talk>/literals.txt`), a binding that does not resolve, a data file without a record or whose script or source changed
since it was written (stale), a data file edited by hand, a bound file holding NaN or Infinity (which a browser cannot
parse; `write_data` refuses to write them), an image shown without a current record, and an image whose script also
made other images the deck shows (below).

**One figure, one script.** Give every figure on a slide its own script, `scripts/figures/<name>.py`, which writes
`figures/<name>.png` and runs with no arguments; its click states or variants may share it if named after it
(`<name>_2.png`). Then "code" in edit mode opens exactly that figure's code, and running it redraws only that figure.
What the figures share (style, colours, loading data, saving) goes in one module beside them, `common.py`: the record
hashes it too, so a change there shows every figure that uses it as stale until it runs again, and the code editor
lists it right after the figure's script. `example-markdown/` is laid out this way.
`--rebuild` reruns every recorded script in a scratch copy, in dependency order, and compares the data and the pixels
with the talk's; with `--record`, a data file written before `write_data` existed (a record without hashes) whose data
the rerun made again gets the full record, and only its meta block changes. `bundle.py` and `export_pdf.py` run the check after writing: the output is written either way, and
they exit with status 1 if it fails (`--no-number-check` skips it).

## Editing in the browser

Add `edit.js` to the deck (above), serve it with `serve.py`, and press `M` (or open the deck with `?edit`). A bar
appears at the top and every change is written into the deck's file at once:

| | |
|---|---|
| click | select a text block, image or box |
| drag, handles, arrows | move (snapping to the margins, the centre and other elements; Alt for none), resize, nudge |
| double-click, or Enter | edit the text in place: Enter saves, Shift+Enter breaks the line, Esc cancels |
| Slides | list the slides to reorder by dragging, copy, hide (to `parked/`, via `park.py`) or restore |
| `⌘Z` | undo the last change; a change and its undo leave the file byte for byte as it was |
| Numbers | how many numbers on this slide are typed rather than bound; hovering a number or image shows its record |
| `M` or Done | leave edit mode |

Text is saved as a splice that keeps unchanged characters and entities; positions and sizes as `translate`, `width`
and `height` in the element's inline style. Numbers filled from `data/` stay locked. Each change is logged with what it
was in `<talk>/notes/slide-edits.jsonl`. A change to an element that changed on disk since the page loaded is refused
(reload). What a script draws (a d3 figure, the 3-D view) moves and resizes as a box; its content changes in its data or
its script, below. Saves go out one at a time, and live reload waits for them. A page reloaded by the same server run
comes back in edit mode; after a server restart it opens without it. Edit mode never appears in a PDF export or a
bundle.

### The code behind a figure

With an image, a bound number or a scripted box selected, "code" (or `C`) opens the file behind it beside the slide,
and the deck makes room: the script its record names (`provenance.json`, or the data file's `meta`), else the scripts
and `js/` files that name it; the list also holds every other text file of the talk. With nothing selected, `C` opens
the editor on its own.

| | |
|---|---|
| `⌘S` | save; refused if the file changed on disk since it was opened; logged with a diff in `notes/code-edits.jsonl` |
| `⌘Enter` | save and run a Python script of the talk with the interpreter, arguments and folder of its record (all three editable above the text); the output streams below, and a traceback line jumps to its line |
| Tab, Shift+Tab | indent, outdent |
| Esc | leave the text; Esc again closes the editor |

Keys go to the code only once you click into it, so `M` still leaves edit mode until then. While a script runs the page
holds still; then the images it changed swap in place, or the page reloads once at the same slide with the editor, its
unsaved text and the output kept. `index.html` and `slides.md` are not edited here (edit mode edits those), nor are
`notes/`, `parked/` or data files a script wrote (change the script). Start the server with `--python <interpreter>` for
scripts whose record names no interpreter on this machine.

### Live reload

`serve.py` adds `live.js` to every page it serves: a changed stylesheet or image is swapped in place, and any other
change (the deck, `slides.md`, a script, a data file, `shared/`) reloads the page at the same slide and click. A change
the page wrote itself does not reload it, and a reload waits while you type. The server also reruns `check_numbers.py`
on a talk whenever one of its files changes, prints what got typed, went stale or was fixed, and updates edit mode's
Numbers button. Present with `--no-live`.

### Who can write

Only your machine: the server listens on 127.0.0.1, answers only requests addressed to `localhost` or `127.0.0.1`, and
every write, and every read of code or of a run's output, must carry a token that it puts into the pages it serves,
which another site's page cannot read. It also refuses requests that the browser marks as coming from another site, and
its pages cannot be framed by one. A deck opened from disk or served any other way is read-only.

## Rotatable 3-D paths

```html
<div class="paths3d" data-src="data/paths.json"></div>
```

Put it inside a box with a size (it fills its parent). Dragging any panel turns all panels together, double-click
resets the view, the legend hides or shows a series, and "rotate" spins it (hidden with motion off). The JSON holds the
paths and every display setting, so the deck's HTML holds no numbers: panels, series, optional reference rays, axis
labels, extents and the starting view. The schema is in the header of `shared/js/paths3d.js`, and
`example-talk/scripts/export_example.py` writes a working file.

## Tools

All tools run from the repository root and take the talk's folder name.

```sh
python3 shared/serve.py [port]                       # default 8000
python3 shared/serve.py --restart 8765               # stop the deck server on that port, then serve
python3 shared/serve.py --stop 8765 | --status 8765  # stops only a deck server, never another process on the port
python3 shared/serve.py --no-live 8765               # without live reload (for presenting)
python3 shared/serve.py --python PY 8765             # default interpreter for "run" in edit mode

python3 shared/tools/md_deck.py <talk> [--check] [--force]      # slides.md -> index.html (serve.py does it on its own)
python3 shared/tools/check_numbers.py <talk> [--all] [--json]   # typed numbers, bound numbers, data and image records
python3 shared/tools/check_numbers.py <talk> --rebuild [--python PY] [--only GLOB] [--record]   # rerun in a copy
python3 shared/tools/bind_numbers.py <talk> [--bind OFFSET=file:path|fmt ...]   # candidates for typed numbers; bind
python3 shared/tools/check_slides.py <talk> [--slides 3,7-9] [--port 8765]     # the measurable slide rules, every click
python3 shared/tools/provenance.py --show <file> | --asset <image> --source "..."
python3 shared/tools/deck_edit.py <talk> --log | --state  # what was changed in edit mode; the slide list it sees

python3 shared/tools/word_counts.py <talk> [--wpm 140]   # -> <talk>/notes/script.md

node shared/tools/capture.mjs <url> <plan.json> <outdir>   # VIEWPORT=1920x1080, CDP_PORT=9333

python3 shared/tools/export_pdf.py <talk> [--notes] [--transitions] [--no-backup] [--port 8765] [--out FILE]
python3 shared/tools/bundle.py <talk> [--no-notes] [--compare PORT] [--include GLOB] [--exclude GLOB] [--out DIR]
python3 shared/tools/park.py <talk> --list | --park <n|text> [--why "..."] | --restore <name> | --rebuild
python3 shared/tools/white_palette.py <files...> [--write] [--text "#RRGGBB"] | --image in.png out.png
```

- **`capture.mjs`** opens a served deck in headless Chrome and runs a plan, a JSON list of steps such as
  `{"wait": 1500}`, `{"eval": "Reveal.next(); 1"}` and `{"shot": "slide2.png"}`. Chrome blocks every host but
  127.0.0.1, so a stray CDN link fails here rather than at the venue, and the run lists console errors.
- **`export_pdf.py`** walks the served deck as it is presented, one page per click; reveal.js's own `?print-pdf`
  does not run a deck's per-click JavaScript. `--notes` adds each click's spoken text and writes
  `<talk>/review/<talk>-notes.md`; `--transitions` adds a filmstrip of each click's first 1.5 s. It takes about 6 s per
  click. Serve the deck first, on the port you pass.
- **`check_slides.py`** walks the deck at every click in headless Chrome (`?motion=off`) and reports what can be
  measured of a slide's readability: text under 18 px at 1920×1080 or under 4.5 contrast against what is behind it,
  middle dots used as separators, text off the slide, titles that wrap, slides without spoken notes, and notes whose
  "Click:" markers differ in number from the slide's clicks. Text inside images is not read. `data-check-ok="why"`
  exempts an element from size, contrast and dots. Exit status 1 if anything is found.
- **`bind_numbers.py`** lists, for each number typed into slides or notes, the values in `data/` that show as exactly
  that text, ranked by the words around it. It never chooses (the top candidate is often another value of the same
  size): you pick, and `--bind` writes the `data-num` span, or refuses if the value would not show as typed. A deck
  written in markdown is listed, not edited: write `{{file:path|fmt}}` in `slides.md`.
- **`bundle.py`** writes `<talk>-standalone/index.html`, which opens with a double-click: no server, no network.
  Stylesheets, scripts and images are inlined, the files the deck fetches are stored in the page and answered by a
  small runtime, videos are copied beside it, and `manifest.json` lists every source with its sha256. It then walks
  every click from disk in headless Chrome with the network off and fails on any error, network request or file read
  from outside its folder. `--compare PORT` also photographs the served deck and compares every click. `--no-notes`
  writes a copy to send (`<talk>-slides/`) without speaker notes, HTML comments or the rehearsal strip. A path the deck
  builds by concatenation at run time needs `--include`.
- **`park.py`** moves a slide out of `index.html` into `<talk>/parked/<name>.html` with the date, the reason and the
  slide it followed, and rebuilds `<talk>/parked.html` so parked slides still render with the talk's own scripts.
  `--restore` puts it back; parking then restoring leaves `index.html` byte for byte as it was.
- **`check_hook.py`** is for [Claude Code](https://claude.com/claude-code) users: as a hook, it runs
  `check_numbers.py` before and after each edit Claude makes in a talk folder and tells Claude what that edit made
  worse (numbers typed by hand, records gone stale). It blocks nothing and is silent otherwise. To use it, put this in
  `.claude/settings.json` at the repository root:

  ```json
  {"hooks": {
    "PreToolUse":  [{"matcher": "Edit|Write|MultiEdit", "hooks": [{"type": "command",
                     "command": "python3 \"$CLAUDE_PROJECT_DIR/shared/tools/check_hook.py\" pre 2>/dev/null || true"}]}],
    "PostToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [{"type": "command",
                     "command": "python3 \"$CLAUDE_PROJECT_DIR/shared/tools/check_hook.py\" post 2>/dev/null || true"}]}]}}
  ```
- **`white_palette.py`** converts a talk built on black to white: neutral greys flip lightness, hued colours keep
  their hue and darken only as far as needed for contrast on white (3:1 for graphics, 4.5:1 for colours given with
  `--text`). Without `--write` it prints the table of changes.

## Presenting

- Present from your own laptop: `python3 shared/serve.py --no-live --restart 8765`, then Chrome at
  `http://localhost:8765/<talk>/`, zoom 100%. Without `--no-live`, a file saved during the talk would reload the page
  and drop the speaker view's connection.
- With an extended display: press `S` for the speaker view (allow the pop-up), move the deck window to the projector,
  press `F` for full screen. `B` blacks the screen, `G` jumps to a slide, `Esc` shows the overview.
- Carry fallbacks: the bundled copy (`bundle.py`), and a PDF (`export_pdf.py`), which has no animations or video.
- Run the whole deck once with the Wi-Fi off.

## Licence

MIT, see `LICENSE`. The vendored libraries in `shared/vendor/` keep their own licences: reveal.js (MIT), d3 (ISC), and
qrcode-terminal (Apache 2.0), which no deck loads but an export script can use to write QR codes. Their versions,
checksums and how to reproduce the copies are in `shared/vendor/README.md`.
