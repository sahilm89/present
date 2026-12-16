// Live reload for a deck served by shared/serve.py, which adds this script to every talk page it serves (no deck
// loads it itself; --no-live leaves it out, and bundles never have it).
//
// The server reports which of the talk's files changed (/__live, server-sent events). A stylesheet is reloaded in
// place; an image shown in an <img> or an SVG <image> is swapped in place; any other change (the deck's HTML,
// slides.md, a script, a data file) reloads the page and returns to the same slide and click. A change the page
// wrote itself (edit mode, the rehearsal strip's notes) is skipped: those requests carry window.DeckWriter. While text
// is being edited (edit mode or the strip), a reload waits until the editing ends; the code editor of edit mode
// (data-live-ok) keeps its text across a reload, so it does not hold one up.
// A slides.md that does not compile shows its error in a banner until it compiles again.
// The server also checks the talk's numbers on every change (shared/tools/check_numbers.py); its counts arrive here and
// go on to edit mode as a "deck-numbers" event on window (a presentation shows nothing).
(function () {
  if (window.top !== window || /print-pdf|receiver/.test(window.location.search) || !window.EventSource) return;
  const ID = Math.random().toString(36).slice(2, 10);
  window.DeckWriter = ID;
  const KEY = `deck-live:${window.location.pathname}`;
  let pending = false;
  let banner = null;

  function editing() {
    if (window.DeckHolds && window.DeckHolds.size) return true;   // a save on its way, or notes being edited (rehearse.js)
    const a = document.activeElement;
    if (a && a.closest && a.closest("[data-live-ok]")) return false;
    return !!(a && (a.isContentEditable || /^(textarea|input)$/i.test(a.tagName)));
  }

  function toast(text) {
    let el = document.getElementById("deck-live-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "deck-live-toast";
      el.style.cssText = "position:fixed;left:12px;bottom:12px;z-index:99;padding:6px 12px;border-radius:4px;" +
        "background:#222;color:#EDEDED;font:13px/1.4 -apple-system,Helvetica,sans-serif;pointer-events:none;opacity:0.92";
      document.body.appendChild(el);
    }
    el.textContent = text;
    el.style.display = "block";
    clearTimeout(el.hideTimer);
    el.hideTimer = setTimeout(() => { el.style.display = "none"; }, 2500);
  }

  function showError(message) {
    if (!message) {
      if (banner) { banner.remove(); banner = null; }
      return;
    }
    if (!banner) {
      banner = document.createElement("div");
      banner.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:99;padding:10px 16px;background:#7a1f1f;" +
        "color:#fff;font:15px/1.4 -apple-system,Helvetica,sans-serif";
      document.body.appendChild(banner);
    }
    banner.textContent = `slides.md: ${message} (the deck shows the last version that compiled)`;
  }

  function reload() {
    if (editing()) {
      if (!pending) toast("changed on disk: reloads when you finish editing");
      pending = true;
      return;
    }
    if (window.Reveal && window.Reveal.isReady && window.Reveal.isReady()) {
      sessionStorage.setItem(KEY, JSON.stringify(window.Reveal.getIndices()));
    }
    window.location.reload();
  }

  const here = (url) => new URL(url, window.location.href).pathname.replace(/^\//, "");
  const bust = (url) => {
    const u = new URL(url, window.location.href);
    u.searchParams.set("v", Date.now());
    return u.pathname + u.search;
  };

  function swapStyles() {
    for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
      const next = link.cloneNode();
      next.href = bust(link.getAttribute("href"));
      next.onload = () => link.remove();
      link.after(next);
    }
  }

  function swapImage(path) {
    let found = false;
    for (const img of document.querySelectorAll("img[src]")) {
      if (here(img.getAttribute("src")) === path) { img.src = bust(img.getAttribute("src")); found = true; }
    }
    for (const img of document.querySelectorAll("image")) {
      const ref = img.getAttribute("href") || img.getAttribute("xlink:href");
      if (ref && !ref.startsWith("data:") && here(ref) === path) { img.setAttribute("href", bust(ref)); found = true; }
    }
    return found;
  }

  function changed(items) {
    const theirs = items.filter((i) => i.writer !== ID);
    if (!theirs.length) return;
    const css = theirs.filter((i) => /\.css$/i.test(i.path));
    const images = theirs.filter((i) => /\.(png|jpe?g|gif|svg|webp|avif)$/i.test(i.path));
    const rest = theirs.filter((i) => !css.includes(i) && !images.includes(i));
    if (rest.length) return reload();
    if (css.length) swapStyles();
    for (const i of images) if (!swapImage(i.path)) return reload();   // drawn by a script: reload
    toast(`updated: ${theirs.map((i) => i.path.split("/").pop()).join(", ")}`);
  }

  function back() {
    const saved = sessionStorage.getItem(KEY);
    if (!saved || !window.Reveal) return;
    sessionStorage.removeItem(KEY);
    const go = () => {
      const { h, v, f } = JSON.parse(saved);
      window.Reveal.slide(h, v, f);
    };
    if (window.Reveal.isReady && window.Reveal.isReady()) go();
    else window.Reveal.on("ready", go);
  }

  setInterval(() => { if (pending && !editing()) { pending = false; reload(); } }, 1000);
  const source = new EventSource(`/__live?deck=${encodeURIComponent(window.location.pathname)}`);
  source.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if ("error" in msg) showError(msg.error);
    if ("numbers" in msg) window.dispatchEvent(new CustomEvent("deck-numbers", { detail: msg }));
    if (msg.changed) changed(msg.changed);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", back);
  else back();
})();
