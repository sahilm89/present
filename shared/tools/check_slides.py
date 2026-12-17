"""Check a talk's slides against the slide rules that can be measured, at every click, in Chrome as presented.

    python3 shared/tools/check_slides.py <talk>                  # every slide and click; exit 1 if anything is found
    python3 shared/tools/check_slides.py <talk> --slides 3,7-9   # only these slides (numbered from 1, as in the strip)
    python3 shared/tools/check_slides.py <talk> --json           # the findings as JSON
    options: --port 8765 (use a running shared/serve.py; default: its own, on a free port)  --wait 500 (ms per click)
             --min-size 18  --min-contrast 4.5

What it measures (talks/CLAUDE.md, "Slide rules"), on the text the audience can see at each click:
  size       text smaller than 18 px at 1920x1080 (the deck's own px scaled to a 1920-wide slide; SVG text through its
             transforms). The rule asks 20 px for text read aloud; which text is read aloud is not known here.
  contrast   text whose colour has a contrast below 4.5 against the background behind it, at full opacity (text
             stepped back with `opacity` is measured at its colour). Background: the nearest element with a colour,
             else the slide's background. Text over an image or a gradient is not measured.
  dot        a middle dot (U+00B7) in slide text: separators are spaces, commas, semicolons or line breaks.
  off-slide  text that runs past the slide's edge.
  title      a title (the slide's first h1 or h2) that wraps to more than one line.
  notes      a slide without spoken notes (text outside [square brackets]).
  clicks     notes whose spoken "Click:" markers differ in number from the slide's clicks (fragment steps).
Text inside images (PNG, SVG files) is not read: figure scripts set their own font sizes. An element marked
data-check-ok="why" is left out of size, contrast and dot, with everything inside it.

The deck is opened with ?motion=off (every state at its end at once) in headless Chrome at 1920x1080 and walked with
Reveal.next() from the first slide to the last, as presented. Standard library only, plus Chrome.
"""

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

TALKS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402

AUDIT = r"""((minSize, minContrast) => {
  const S = Reveal.getCurrentSlide(), slidesEl = document.querySelector('.reveal .slides');
  const cfg = Reveal.getConfig(), unit = 1920 / (cfg.width || 1920), rs = Reveal.getScale() || 1;
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgba = (css) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = css; cx.fillRect(0, 0, 1, 1);
                          const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const blend = (top, base) => [0, 1, 2].map((i) => top[i] * top[3] + base[i] * (1 - top[3])).concat([1]);
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
                       return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const idx = Reveal.getIndices(S);
  const slideBg = (() => { const b = Reveal.getSlideBackground(idx.h, idx.v); if (b) { const c = rgba(getComputedStyle(b).backgroundColor); if (c[3] > 0.99) return c; }
                           for (const e of [document.querySelector('.reveal'), document.body, document.documentElement]) { const c = rgba(getComputedStyle(e).backgroundColor); if (c[3] > 0.99) return c; }
                           return [255, 255, 255, 1]; })();
  function background(el) {
    const layers = [];
    for (let x = el; x && x !== slidesEl; x = x.parentElement) {
      if (x instanceof SVGElement && x.localName !== 'svg') continue;       // shapes drawn behind SVG text: not known
      const cs = getComputedStyle(x);
      if (cs.backgroundImage && cs.backgroundImage !== 'none') return null;
      if (x.localName === 'img' || x.localName === 'video' || x.localName === 'canvas') return null;
      const c = rgba(cs.backgroundColor);
      if (c[3] > 0) { layers.push(c); if (c[3] > 0.99) break; }
    }
    let base = layers.length && layers[layers.length - 1][3] > 0.99 ? layers.pop() : slideBg;
    while (layers.length) base = blend(layers.pop(), base);
    return base;
  }
  function scaleOf(el) {
    if (el instanceof SVGGraphicsElement && el.getScreenCTM) { const m = el.getScreenCTM(); return m ? Math.hypot(m.c, m.d) / rs : 1; }
    let s = 1;
    for (let x = el; x && x !== slidesEl; x = x.parentElement) {
      const cs = getComputedStyle(x);
      if (cs.transform && cs.transform !== 'none') { const m = new DOMMatrix(cs.transform); s *= Math.hypot(m.c, m.d); }
      if (cs.scale && cs.scale !== 'none') s *= parseFloat(cs.scale.trim().split(/\s+/).pop());
      if (cs.zoom && cs.zoom !== '1' && cs.zoom !== 'normal') s *= parseFloat(cs.zoom);
    }
    return s;
  }
  const shown = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility !== 'visible') return false;
    let o = 1;
    for (let x = el; x && x !== slidesEl; x = x.parentElement) o *= parseFloat(getComputedStyle(x).opacity);
    const r = el.getBoundingClientRect();
    return o > 0.02 && r.width > 0 && r.height > 0;
  };
  const label = (el) => { const t = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(' ').replace(/\s+/g, ' ').trim();
                          return t.length > 60 ? t.slice(0, 57) + '...' : t; };
  // a dot between two words separates them; between terms of an equation (θ · φ, W · a(t)) it multiplies them
  const mathy = (t) => t.length <= 2 || /[=≈≤≥±×÷∑Σ∏∫√∂∇()^_]/.test(t) || /^[\u0370-\u03ff]+$/.test(t);
  const separatorDot = (el, text) => {
    if (el.closest('math, .eq, .math, .equation, .formula, .katex, .MathJax')) return false;
    const re = /(\S*)\s*\u00b7\s*(\S*)/g;
    for (let m; (m = re.exec(text)); ) if (!(mathy(m[1]) && mathy(m[2]))) return true;
    return false;
  };
  const out = [];
  const box = slidesEl.getBoundingClientRect();
  for (const el of S.querySelectorAll('*')) {
    if (el.closest('aside.notes, script, style, template, [data-check-ok]')) continue;
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
    if (!shown(el)) continue;
    const cs = getComputedStyle(el), text = label(el);
    const px = parseFloat(cs.fontSize) * scaleOf(el) * unit;
    if (px < minSize - 0.05) out.push({ kind: 'size', text, value: Math.round(px * 10) / 10 });
    const fg = rgba(el instanceof SVGElement ? (cs.fill && cs.fill !== 'none' ? cs.fill : cs.color) : cs.color);
    const bg = background(el);
    if (bg && fg[3] > 0) {
      const c = ratio(blend(fg, bg), bg);
      if (c < minContrast - 0.005) out.push({ kind: 'contrast', text, value: Math.round(c * 100) / 100 });
    }
    if (text.includes('\u00b7') && separatorDot(el, text)) out.push({ kind: 'dot', text });
    const r = el.getBoundingClientRect();
    if (r.left < box.left - 2 || r.right > box.right + 2 || r.top < box.top - 2 || r.bottom > box.bottom + 2)
      out.push({ kind: 'off-slide', text });
  }
  return JSON.stringify(out);
})"""

SLIDE = r"""(() => {
  const S = Reveal.getCurrentSlide();
  const aside = S.querySelector('aside.notes');
  const note = aside ? aside.textContent.replace(/\s+/g, ' ').trim() : '';
  const spoken = note.replace(/\[[^\]]*\]/g, ' ').replace(/\s+/g, ' ').trim();
  const steps = new Set([...S.querySelectorAll('.fragment')].map((f) => f.getAttribute('data-fragment-index')));
  const h = S.querySelector('h1, h2');
  let title = h ? (h.innerText || h.textContent).replace(/\s+/g, ' ').trim() : '', lines = 0;
  if (h && getComputedStyle(h).display !== 'none') {
    const range = document.createRange(); range.selectNodeContents(h);
    const tops = [...range.getClientRects()].filter((r) => r.width > 1).map((r) => r.top).sort((a, b) => a - b);
    const gap = parseFloat(getComputedStyle(h).fontSize) * (Reveal.getScale() || 1) * 0.5;
    lines = tops.length ? 1 + tops.slice(1).filter((t, i) => t - tops[i] > gap).length : 0;
  }
  return JSON.stringify({ title: title || '(untitled)', spoken: spoken.length, clicks: steps.size,
                          markers: (spoken.match(/\bClick:/g) || []).length, lines });
})()"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ranges(nums):
    """[0, 1, 2, 5] -> '0-2, 5'."""
    out, nums = [], sorted(set(nums))
    for n in nums:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def wanted(spec):
    if not spec:
        return None
    keep = set()
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        keep.update(range(int(a), int(b or a) + 1))
    return keep


def audit(talk: str, port=None, wait_ms=500, min_size=18.0, min_contrast=4.5, only=None, log=print):
    """{"slides": [...], "findings": [...]} for a talk folder name under talks/."""
    srv = None
    if port is None:
        port = free_port()
        srv = subprocess.Popen([sys.executable, str(TALKS / "shared" / "serve.py"), "--no-live", str(port)], cwd=TALKS,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    chrome = bundle.Chrome(allow_localhost=True)
    cdp = chrome.cdp
    try:
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", width=1920, height=1080, deviceScaleFactor=1, mobile=False)
        cdp.call("Page.navigate", url=f"{base}/{talk}/?motion=off#/0")
        for _ in range(150):
            time.sleep(0.2)
            try:
                if cdp.eval("document.readyState === 'complete' && !!window.Reveal && Reveal.isReady()"):
                    break
            except RuntimeError:
                pass
        else:
            raise RuntimeError(f"{base}/{talk}/ did not become ready (is it a reveal.js deck?)")
        time.sleep(1.0)
        cdp.eval("Reveal.slide(0, 0, -1); 0")
        time.sleep(wait_ms / 1000)
        slides, found, seen = [], {}, set()
        for step in range(5000):
            ix = cdp.eval("JSON.stringify(Reveal.getIndices())")
            ix = json.loads(ix)
            n = cdp.eval("[...document.querySelectorAll('.reveal .slides > section')].indexOf(Reveal.getCurrentSlide().closest('.reveal .slides > section'))") + 1
            click = (ix.get("f") if ix.get("f") is not None else -1) + 1
            if only is None or n in only:
                if (n, ix.get("v", 0)) not in seen:
                    seen.add((n, ix.get("v", 0)))
                    info = json.loads(cdp.eval(SLIDE))
                    info["n"] = n
                    slides.append(info)
                    if info["spoken"] == 0:
                        found.setdefault((n, "notes", ""), {"clicks": [], "value": None})["clicks"].append(click)
                    elif info["markers"] != info["clicks"]:
                        found.setdefault((n, "clicks", f"{info['markers']} \"Click:\" in the notes, {info['clicks']} click(s) on the slide"),
                                         {"clicks": [], "value": None})["clicks"].append(click)
                    if info["lines"] > 1:
                        found.setdefault((n, "title", info["title"][:60]), {"clicks": [], "value": info["lines"]})["clicks"].append(click)
                for f in json.loads(cdp.eval(f"{AUDIT}({min_size}, {min_contrast})")):
                    entry = found.setdefault((n, f["kind"], f["text"]), {"clicks": [], "value": f.get("value")})
                    entry["clicks"].append(click)
                    if f.get("value") is not None and entry["value"] is not None:
                        entry["value"] = min(entry["value"], f["value"]) if f["kind"] != "title" else entry["value"]
            if cdp.eval("Reveal.isLastSlide() && !Reveal.availableFragments().next"):
                break
            cdp.eval("Reveal.next(); 0")
            time.sleep(wait_ms / 1000)
        titles = {s["n"]: s["title"] for s in slides}
        findings = [{"slide": n, "title": titles.get(n, ""), "kind": kind, "text": text, "value": e["value"],
                     "clicks": sorted(set(e["clicks"]))} for (n, kind, text), e in sorted(found.items(), key=lambda kv: kv[0][:2])]
        return {"talk": talk, "slides": slides, "findings": findings}
    finally:
        chrome.close()
        if srv:
            srv.terminate()
            srv.wait()


WHAT = {"size": "text below {min} px", "contrast": "contrast below {min}", "dot": "middle dot as a separator",
        "off-slide": "text past the slide's edge", "title": "title on more than one line", "notes": "no spoken notes",
        "clicks": "Click: markers and clicks differ"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("talk")
    ap.add_argument("--slides", help="only these slides, numbered from 1: 3,7-9")
    ap.add_argument("--port", type=int, help="a running shared/serve.py (default: start one on a free port)")
    ap.add_argument("--wait", type=int, default=500, help="ms to wait after each click (default 500)")
    ap.add_argument("--min-size", type=float, default=18.0)
    ap.add_argument("--min-contrast", type=float, default=4.5)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    talk = Path(a.talk).resolve().name if Path(a.talk).exists() else a.talk.strip("/")
    if not (TALKS / talk / "index.html").exists() and not (TALKS / talk / "slides.md").exists():
        sys.exit(f"no deck at {TALKS / talk}")
    res = audit(talk, a.port, a.wait, a.min_size, a.min_contrast, wanted(a.slides))
    if a.json:
        print(json.dumps(res, indent=1))
        sys.exit(1 if res["findings"] else 0)
    clicks = sum(max(1, s["clicks"] + 1) for s in res["slides"])
    print(f"check_slides: {talk} ({len(res['slides'])} slides, {clicks} clicks)")
    last, groups = None, {}
    for f in res["findings"]:                       # the same finding on many texts (a list of names): one line
        groups.setdefault((f["slide"], f["kind"], f["value"], tuple(f["clicks"])), []).append(f)
    for (n, kind, val, clicks), fs in groups.items():
        if n != last:
            print(f"slide {n}  {fs[0]['title'][:70]}")
            last = n
        at = f"  [click {ranges(clicks)}]" if kind not in ("notes", "clicks", "title") and max(clicks) > 0 else ""
        value = {"size": f" {val} px", "contrast": f" {val}", "title": f" ({val} lines)"}.get(kind, "")
        if kind == "title":
            text = ""
        elif len(fs) > 3:
            names = ", ".join(f["text"] for f in fs[:4])
            text = f" ({len(fs)} texts): {names[:90]}, ..."
        else:
            text = "".join(f"\n        {f['text']}" for f in fs) if len(fs) > 1 else (f": {fs[0]['text']}" if fs[0]["text"] else "")
        print(f"    {kind}{value}{text}{at}")
    counts = {}
    for f in res["findings"]:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    if counts:
        print("found: " + "; ".join(f"{n} x {WHAT[k].format(min=a.min_size if k == 'size' else a.min_contrast)}"
                                    for k, n in sorted(counts.items())))
        sys.exit(1)
    print("ok: every measured rule holds at every click")


if __name__ == "__main__":
    main()
