# Offline talk decks: reveal.js + D3, with tools to rehearse, check and ship them

A small kit for building scientific talks as HTML decks that run with no network: reveal.js for slides, D3 for
figures drawn from data files, and a few Python tools to rehearse the talk, photograph every click, export a PDF, and
pack the whole deck into one HTML file that opens from a USB stick.

Everything the decks load is in this repository. Nothing is fetched from a CDN or a font service, so a deck that works
on your laptop works at the venue with the Wi-Fi off.

## What is here

```
shared/
  theme/black.css, white.css   two themes: the same rules on a black or a white background
  js/motion.js                 one switch to turn a deck's animations on or off
  js/rehearse.js               rehearsal strip: speaker notes under the deck, word count, timers, edit notes in place
  js/paths3d.js                rotatable 3-D paths in side-by-side panels, from one JSON file
  serve.py                     local server for developing and presenting (no caching; saves edited notes)
  tools/word_counts.py         spoken words and minutes per slide
  tools/capture.mjs            drive a deck in headless Chrome and photograph it
  tools/export_pdf.py          PDF with one page per click, optionally with the notes
  tools/bundle.py              the whole deck as one HTML file that opens from disk
  tools/park.py                take a slide out of a talk without deleting it
  tools/white_palette.py       convert a talk's colours from the black theme to the white one
  vendor/                      reveal.js 5.2.1 and d3 7.9.0, pinned, with their licences
example-talk/                  a four-slide deck that uses all of the above
```

## Requirements

- Python 3, standard library only.
- Google Chrome, for `capture.mjs`, `export_pdf.py` and the check in `bundle.py`. `capture.mjs` and `export_pdf.py`
  look for it at the macOS path (`/Applications/Google Chrome.app`); `bundle.py` also reads `CHROME=/path/to/chrome`.
- Node.js 18 or newer, for `capture.mjs` and `export_pdf.py` only. `export_pdf.py` runs `node` from your `PATH`.

Tested on macOS in Chrome.

## Quick start

```sh
python3 shared/serve.py            # from the repository root
# open http://localhost:8000/example-talk/
```

Press `S` for the speaker view and `R` for the rehearsal strip. Arrow keys, Space and PageDown advance.

A deck reads its data with `fetch()`, which Chrome refuses for a page opened as a file, so serve the deck rather than
double-clicking `index.html`. For a copy that does open with a double-click, see `bundle.py` below.

## Making a talk

Each talk is a folder beside `shared/`, and loads everything from `../shared/`. Copy `example-talk/` to start:

```
my-talk/
  index.html       the deck
  css/talk.css     the talk's own layout and colours
  js/              the talk's own figure code
  data/            the data the deck reads, written by scripts/
  scripts/         export scripts that write data/
  media/           videos
  notes/           word counts, logs of edited notes
```

The deck's `<head>` loads reveal.js's CSS, then one theme, then the talk's CSS. At the end of `<body>`:

```html
<script src="../shared/vendor/reveal.js/dist/reveal.js"></script>
<script src="../shared/vendor/reveal.js/plugin/notes/notes.js"></script>
<script src="../shared/vendor/d3/d3.min.js"></script>
<script src="../shared/js/motion.js"></script>      <!-- after d3, before your own modules -->
<script src="../shared/js/rehearse.js"></script>
<script src="../shared/js/paths3d.js"></script>     <!-- only if a slide uses it -->
<script src="js/your-figures.js"></script>
<script>
  Reveal.initialize({ width: 1920, height: 1080, margin: 0, center: false, controls: false, progress: false,
                      hash: true, transition: "none", plugins: [RevealNotes] });
</script>
```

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
- **Numbers come from `data/`.** An export script writes each data file with a `meta` block naming the script and its
  sources; the deck reads only from `data/`, and no number is typed into a slide by hand. `bundle.py` does not follow the
  file paths inside `meta` blocks.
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
page loaded, and logs the old and new text in `<talk>/notes/note-edits.jsonl`. The strip never appears in a
`?print-pdf` export.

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
- **`white_palette.py`** converts a talk built on black to white: neutral greys flip lightness, hued colours keep
  their hue and darken only as far as needed for contrast on white (3:1 for graphics, 4.5:1 for colours given with
  `--text`). Without `--write` it prints the table of changes.

## Presenting

- Present from your own laptop: `python3 shared/serve.py --restart 8765`, then Chrome at
  `http://localhost:8765/<talk>/`, zoom 100%.
- With an extended display: press `S` for the speaker view (allow the pop-up), move the deck window to the projector,
  press `F` for full screen. `B` blacks the screen, `G` jumps to a slide, `Esc` shows the overview.
- Carry fallbacks: the bundled copy (`bundle.py`), and a PDF (`export_pdf.py`), which has no animations or video.
- Run the whole deck once with the Wi-Fi off.

## Licence

MIT, see `LICENSE`. The vendored libraries in `shared/vendor/` keep their own licences: reveal.js (MIT), d3 (ISC), and
qrcode-terminal (Apache 2.0), which no deck loads but an export script can use to write QR codes. Their versions,
checksums and how to reproduce the copies are in `shared/vendor/README.md`.
