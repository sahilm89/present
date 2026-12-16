// Edit mode: change a deck's slides in the browser, saved into its index.html by shared/serve.py (any talk). Offline,
// with no other tool: the text on the slides, where things sit and how big they are, and the order of the slides.
//
//   <script src="../shared/js/edit.js"></script>   after reveal.js, d3 and motion.js, before the deck's own scripts
//                                                  and before Reveal.initialize (it notes what the file holds first)
//
// M turns it on and off (or open the deck with ?edit). Then:
//   click         select a text block, a figure or a box; "parent" in its label selects what holds it
//   drag          move it (snaps to the slide's margins, its centre and other elements; hold Alt not to snap)
//   handles       resize it (an image keeps its proportions)
//   arrows        nudge the selection by 1 px (Shift: 10 px)
//   double-click  edit the text (or Enter on a selected text block). Enter saves, Shift+Enter breaks the line,
//                 Esc cancels, Cmd+B / Cmd+I bold / italic; clicking elsewhere saves. Numbers filled in from data/
//                 stay as they are and cannot be typed over.
//   Slides        the list of slides: drag to reorder; copy or hide a slide (hidden slides go to parked/, never
//                 deleted, and come back with "restore")
//   Cmd+Z         undo the last change saved in edit mode (also after a reload)
//   Numbers       the bar counts the numbers on this slide that are typed rather than bound to data/
//                 (shared/tools/check_numbers.py, run by the server); the button marks them on the slide. Hovering a
//                 bound number shows its file, path, value and the script that wrote it, and whether that record still
//                 holds; hovering an image shows what made it. Only in edit mode: a presentation shows none of this.
//                 The server checks again whenever a file of the talk changes, and the count follows.
//   code (C)      the code behind the selected item, beside the slide (shared/js/code.js): the script its record names
//                 (an image's provenance.json entry, a bound number's data file), or the js/ module that draws a box;
//                 edit it, save (Cmd+S) and run it (Cmd+Enter) in place: the figure on the slide is redrawn when the run
//                 ends. "Code" in the bar opens it without a selection (every file of the talk that can be edited).
//                 Saves are logged in <talk>/notes/code-edits.jsonl. What can be edited and run:
//                 shared/tools/code_edit.py.
//
// In a talk written in markdown (<talk>/slides.md, shared/tools/md_deck.py) every change is written into slides.md
// instead, and index.html is compiled again.
//
// Every change is written into the deck's index.html at once and logged, with what it was before, in
// <talk>/notes/slide-edits.jsonl (shared/tools/deck_edit.py). Positions are saved as an inline style (translate,
// width, height) on the element. What a script draws (a d3 figure, a table filled from data, the 3-D view) can be
// moved and resized as a box; its content changes in its data or script ("code"). Saving needs the deck served by
// shared/serve.py; a bundled or PDF copy has no edit mode.

(function () {
  "use strict";
  if (/print-pdf|receiver/.test(window.location.search) || window.top !== window) return;
  const slides = document.querySelector(".reveal .slides");
  if (!slides) return;
  const DECK = window.location.pathname;
  const SELF = document.currentScript ? document.currentScript.src : "";   // code.js sits beside this file
  const key = (k) => `deck-edit:${DECK}:${k}`;
  const SRC_TAGS = new Set(["img", "video", "audio", "source", "iframe", "embed"]);
  const VOID = new Set(["area", "br", "col", "embed", "hr", "img", "input", "source", "track", "wbr"]);
  const NEW_TAGS = new Set(["b", "strong", "i", "em", "sub", "sup", "u", "s"]);
  const INLINE = new Set(["span", "b", "strong", "i", "em", "sub", "sup", "br", "a", "small", "code", "u", "s", "mark",
    "abbr", "cite", "q", "kbd", "var", "time", "wbr", "label", "img"]);
  const TEXT_TAGS = new Set(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "figcaption", "caption", "dt",
    "dd", "blockquote", "label", "summary", "legend"]);
  const RUNTIME_CLASSES = new Set(["present", "past", "future", "visible", "current-fragment"]);   // reveal.js adds these
  const norm = (s) => s.replace(/\s+/g, " ").trim();

  // ---- what the file holds, noted now, before the deck's scripts add or fill anything
  const fromFile = new WeakSet();       // elements and text nodes as written in index.html
  const fileText = new WeakMap();       // text node -> its text as written
  const fileAttrs = new WeakMap();      // element -> { id, cls, src, style, rawStyle } as written
  const scripted = new WeakSet();       // elements whose content a script changed: their content is not edited here
  function register(node) {
    if (node.nodeType === 3) { fromFile.add(node); fileText.set(node, node.data); return; }
    if (node.nodeType !== 1) return;
    fromFile.add(node);
    const tag = node.localName.toLowerCase();
    const cls = norm(node.getAttribute("class") || "").split(" ").filter((c) => c && !RUNTIME_CLASSES.has(c)).join(" ");
    fileAttrs.set(node, { id: node.getAttribute("id") || "", cls, src: SRC_TAGS.has(tag) ? node.getAttribute("src") || "" : "",
      style: norm(node.getAttribute("style") || ""), rawStyle: node.getAttribute("style") });
    for (const child of node.childNodes) register(child);
  }
  for (const section of slides.children) register(section);

  let editing = null;   // { el, loc, before, order, ids, startParts } while text is being typed
  const observer = new MutationObserver((records) => {
    for (const r of records) {
      const el = r.type === "characterData" ? r.target.parentElement : r.target;
      if (el && !(editing && editing.el.contains(el))) scripted.add(el);
    }
  });
  observer.observe(slides, { childList: true, characterData: true, subtree: true });

  // ---- naming an element the way shared/tools/deck_edit.py finds it in the file
  const sections = () => [...slides.children].filter((c) => c.localName === "section");
  function topSection(el) {
    while (el && el.parentElement !== slides) el = el.parentElement;
    return el;
  }
  function textOf(el) {
    let s = "";
    for (const c of el.childNodes) {
      if (!fromFile.has(c)) continue;
      if (c.nodeType === 3) s += fileText.get(c);
      else if (c.nodeType === 1) s += textOf(c);
    }
    return s;
  }
  function sigOf(el) {
    const a = fileAttrs.get(el);
    return [el.localName.toLowerCase(), a.id, a.cls, a.src, a.style, norm(textOf(el))];
  }
  function locate(el) {
    const section = topSection(el);
    const sig = sigOf(el);
    const k = JSON.stringify(sig);
    const same = [...section.querySelectorAll("*")].filter((x) => fromFile.has(x) && JSON.stringify(sigOf(x)) === k);
    return { slide: sections().indexOf(section), sig, n: same.indexOf(el) };
  }

  // ---- what can be selected, moved and typed into
  function pick(target) {
    let el = target && (target.nodeType === 1 ? target : target.parentElement);
    const section = el && topSection(el);
    if (!section || el === section) return null;
    while (el && el !== section && (!fromFile.has(el) || (el.closest("svg") && el.localName !== "svg") || el.closest("aside.notes"))) {
      el = el.parentElement;
    }
    while (el && el !== section && INLINE.has(el.localName) && el.parentElement !== section && el.localName !== "img") {
      el = el.parentElement;
    }
    return el && el !== section ? el : null;
  }
  function parentItem(el) {
    const section = topSection(el);
    const up = el.parentElement;
    return up && up !== section && fromFile.has(up) ? up : null;
  }
  function textEditable(el) {
    if (!el || !fromFile.has(el) || scripted.has(el) || el.localName === "svg" || el.closest("svg") || VOID.has(el.localName)) return false;
    const ok = (node) => [...node.children].every((c) => {
      if (!fromFile.has(c) || !INLINE.has(c.localName)) return false;
      return scripted.has(c) || ok(c);
    });
    return ok(el) && (norm(textOf(el)) !== "" || TEXT_TAGS.has(el.localName));
  }
  const resizable = (el) => getComputedStyle(el).display !== "inline";

  // ---- talking to shared/serve.py
  async function post(body) {
    try {
      const response = await fetch("/__edit", { method: "POST",
        headers: { "Content-Type": "application/json", "X-Deck-Writer": window.DeckWriter || "",
          "X-Deck-Token": window.DeckToken || "" },
        body: JSON.stringify({ deck: DECK, ...body }) });
      return await response.json().catch(() => ({ ok: false, message: `the server answered ${response.status}` }));
    } catch (error) {
      return { ok: false, unreachable: true, message: "not saved: the deck server is not reachable (python3 shared/serve.py)" };
    }
  }
  // Changes go to the server one at a time, in the order they were made, and live reload (live.js) waits while any is
  // on its way: an undo never overtakes the save it undoes, and a reload never drops a save's reply (its undo id).
  const holds = (window.DeckHolds = window.DeckHolds || new Set());
  let queue = Promise.resolve();
  function send(body) {
    const mark = {};
    holds.add(mark);
    const job = queue.then(() => post(body));
    queue = job.catch(() => {});
    job.then(() => holds.delete(mark), () => holds.delete(mark));
    return job;
  }
  const undoStack = () => JSON.parse(sessionStorage.getItem(key("undo")) || "[]");
  function pushUndo(id) {
    if (!id) return;
    sessionStorage.setItem(key("undo"), JSON.stringify([...undoStack(), id].slice(-200)));
    paintBar();
  }
  function reloadAt(index) {
    sessionStorage.setItem(key("go"), String(index));
    if (window.Reveal.getConfig().hash) window.location.hash = `#/${index}`;
    window.location.reload();
  }

  // ---- interface
  const CSS = `
  .de-bar[hidden], .de-panel[hidden], .de-frame[hidden], .de-hover[hidden], .de-guide[hidden], .de-prov[hidden],
  .de-toast[hidden] { display: none !important; }   /* their own display (flex) would otherwise beat the attribute */
  html.deck-editing .reveal { top: 44px !important; height: calc(100% - 44px) !important; }
  html.deck-editing.rehearsing .reveal { height: calc(73vh - 44px) !important; }
  html.deck-editing.deck-edit-panel .reveal { left: 300px !important; width: calc(100% - 300px) !important; }
  .de-bar, .de-panel, .de-tools, .de-toast { font: 14px/1.3 -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif; }
  .de-bar { position: fixed; top: 0; left: 0; right: 0; height: 44px; z-index: 70; display: flex; align-items: center; gap: 10px;
    padding: 0 14px; box-sizing: border-box; background: #111; color: #EDEDED; border-bottom: 1px solid #333; }
  .de-bar b { font-weight: 600; }
  .de-bar button, .de-panel button { font: inherit; color: #EDEDED; background: #262626; border: 1px solid #484848; border-radius: 6px;
    padding: 4px 11px; cursor: pointer; }
  .de-bar button:disabled { opacity: 0.4; cursor: default; }
  .de-bar button.on { background: #1E3A5F; border-color: #2F80ED; }
  .de-hint { flex: 1; color: #A8A8A8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .de-status { color: #8FD18F; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 40vw; }
  .de-status.problem { color: #FF9C8A; }
  .de-frame, .de-hover { position: fixed; z-index: 65; pointer-events: none; box-sizing: border-box; }
  .de-frame { outline: 2px solid #2F80ED; outline-offset: 3px; }
  .de-frame.typing { outline-style: dashed; }
  .de-hover { outline: 1px dashed rgba(47, 128, 237, 0.9); outline-offset: 3px; }
  .de-handle { position: absolute; width: 14px; height: 14px; box-sizing: border-box; background: #2F80ED; border: 2px solid #FFF;
    border-radius: 3px; pointer-events: auto; }
  .de-handle.e { right: -10px; top: calc(50% - 7px); cursor: ew-resize; }
  .de-handle.s { bottom: -10px; left: calc(50% - 7px); cursor: ns-resize; }
  .de-handle.se { right: -10px; bottom: -10px; cursor: nwse-resize; }
  .de-frame.typing .de-handle, .de-frame.fixed .de-handle { display: none; }
  .de-tools { position: absolute; left: -3px; bottom: calc(100% + 8px); display: flex; gap: 4px; pointer-events: auto; white-space: nowrap; }
  .de-tools.below { bottom: auto; top: calc(100% + 8px); }
  .de-tools > * { font: 12px/1.2 inherit; background: #2F80ED; color: #FFF; border: 0; border-radius: 4px; padding: 3px 8px; }
  .de-tools button { cursor: pointer; background: #1B5FC1; }
  .de-guide { position: fixed; z-index: 66; pointer-events: none; background: #E6007E; }
  .de-panel { position: fixed; top: 44px; left: 0; bottom: 0; width: 300px; z-index: 70; overflow-y: auto; box-sizing: border-box;
    background: #161616; color: #EDEDED; border-right: 1px solid #333; }
  .de-panel h4 { margin: 14px 12px 6px; font-size: 12px; font-weight: 600; color: #8A8A8A; letter-spacing: 0.04em; text-transform: uppercase; }
  .de-row { display: flex; align-items: center; gap: 8px; padding: 5px 8px 5px 10px; border-bottom: 1px solid #242424; cursor: pointer; }
  .de-row:hover { background: #202020; }
  .de-row.current { background: #1E3A5F; }
  .de-row.before { box-shadow: inset 0 3px 0 #2F80ED; }
  .de-row.after { box-shadow: inset 0 -3px 0 #2F80ED; }
  .de-row .num { width: 24px; flex: none; text-align: right; color: #8A8A8A; }
  .de-row .ttl { flex: 1; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .de-row button { padding: 2px 7px; font-size: 12px; display: none; }
  .de-row:hover button, .de-row.parked button { display: inline-block; }
  .de-row.parked .ttl { color: #A8A8A8; }
  .de-toast { position: fixed; top: 12px; left: 50%; transform: translateX(-50%); z-index: 80; padding: 8px 14px; border-radius: 6px;
    background: #111; color: #EDEDED; border: 1px solid #444; }
  .de-bar button.nums.problem { border-color: #D17D2E; color: #FFC28A; }
  .de-bar button.nums.ok { color: #8FD18F; }
  .de-prov { position: fixed; z-index: 81; max-width: 460px; padding: 8px 11px; border-radius: 6px; pointer-events: none;
    background: #111; color: #EDEDED; border: 1px solid #444; font: 12px/1.45 -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif; }
  .de-prov b { color: #FFF; font-weight: 600; }
  .de-prov .k { color: #8A8A8A; }
  .de-prov .bad { color: #FFB38A; }
  .de-prov .warn { color: #C9B37A; }
  .de-prov .ok { color: #8FD18F; }
  ::highlight(deck-untraced) { background-color: rgba(255, 140, 0, 0.35); text-decoration: underline wavy #FF8C00; }
  html.deck-editing .reveal .slides section * { cursor: default; }
  html.deck-editing .reveal .slides .de-typing, html.deck-editing .reveal .slides .de-typing * { outline: none; cursor: text; caret-color: #2F80ED; }`;

  let on = false;
  let selected = null;
  let state = null;          // { slides: [{title, fp}], parked: [{name, title, after}] } from the server
  let bar, hint, statusEl, undoBtn, panelBtn, frame, tools, hover, panel, guideX, guideY, numsBtn, prov;
  let report = null;         // shared/tools/check_numbers.py's report on this talk, from the server (GET /__check)
  let marking = false;       // untraced numbers on the slide are marked
  let drag = null;           // { el, ... } while moving or resizing
  let pendingNudge = null;   // { el, timer }: arrow-key moves not saved yet (saved 600 ms after the last arrow)

  function build() {
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.appendChild(style);
    bar = document.createElement("div");
    bar.className = "de-bar";
    bar.innerHTML = `<b>Edit mode</b><button data-act="panel">Slides</button><button data-act="undo">Undo</button>
      <button data-act="nums" class="nums" title="Numbers typed on this slide rather than bound to data/ (check_numbers.py); click to mark them">Numbers</button>
      <button data-act="code" title="The code of the talk: scripts, modules, stylesheets (C; with an item selected, the code behind it)">Code</button>
      <span class="de-hint">Click to select, drag to move, double-click text to type. Enter saves, Esc cancels, ⌘Z undoes.</span>
      <span class="de-status"></span><button data-act="done">Done (M)</button>`;
    document.body.appendChild(bar);
    hint = bar.querySelector(".de-hint");
    statusEl = bar.querySelector(".de-status");
    undoBtn = bar.querySelector('[data-act="undo"]');
    panelBtn = bar.querySelector('[data-act="panel"]');
    bar.addEventListener("click", (e) => {
      const act = e.target.closest("button")?.dataset.act;
      if (act === "panel") togglePanel();
      else if (act === "undo") undo();
      else if (act === "nums") { marking = !marking; paintNumbers(); }
      else if (act === "code") toggleCode();
      else if (act === "done") disable();
    });
    numsBtn = bar.querySelector('[data-act="nums"]');
    prov = document.createElement("div");
    prov.className = "de-prov";
    prov.hidden = true;
    document.body.appendChild(prov);
    frame = document.createElement("div");
    frame.className = "de-frame";
    frame.hidden = true;
    frame.innerHTML = '<div class="de-tools"></div><div class="de-handle e"></div><div class="de-handle s"></div><div class="de-handle se"></div>';
    document.body.appendChild(frame);
    tools = frame.querySelector(".de-tools");
    tools.addEventListener("pointerdown", (e) => e.stopPropagation());
    tools.addEventListener("click", (e) => {
      const act = e.target.closest("button")?.dataset.act;
      if (act === "parent" && selected) select(parentItem(selected));
      else if (act === "text" && selected) startText(selected);
      else if (act === "code" && selected) openCode(selected);
    });
    for (const h of frame.querySelectorAll(".de-handle")) h.addEventListener("pointerdown", (e) => beginResize(e, h.classList[1]));
    hover = document.createElement("div");
    hover.className = "de-hover";
    hover.hidden = true;
    document.body.appendChild(hover);
    guideX = document.createElement("div");
    guideY = document.createElement("div");
    for (const g of [guideX, guideY]) { g.className = "de-guide"; g.hidden = true; document.body.appendChild(g); }
    panel = document.createElement("div");
    panel.className = "de-panel";
    panel.hidden = true;
    document.body.appendChild(panel);
  }

  function status(text, problem) {
    if (!statusEl) return toast(text);
    statusEl.textContent = text;
    statusEl.title = text;
    statusEl.classList.toggle("problem", !!problem);
  }
  function toast(text) {
    const t = document.createElement("div");
    t.className = "de-toast";
    t.textContent = text;
    document.body.appendChild(t);
    window.setTimeout(() => t.remove(), 6000);
  }
  function paintBar() {
    if (!bar) return;
    undoBtn.disabled = undoStack().length === 0;
    panelBtn.classList.toggle("on", !panel.hidden);
  }

  // ---- the selection frame
  function describe(el) {
    const a = fileAttrs.get(el);
    const cls = a.cls ? "." + a.cls.split(" ").join(".") : "";
    if (el.localName === "img") return `image ${a.src.split("/").pop()}`;
    return `${el.localName}${cls}`;
  }
  function place() {
    if (!selected || !selected.isConnected) { frame.hidden = true; return; }
    const r = selected.getBoundingClientRect();
    Object.assign(frame.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` });
    frame.hidden = false;
    frame.classList.toggle("typing", !!editing);
    frame.classList.toggle("fixed", !resizable(selected));
    tools.classList.toggle("below", r.top < 90);
    tools.textContent = "";
    const label = document.createElement("span");
    const s = scale();
    const given = Number(selected.getAttribute("width"));      // an image's width as the file gives it
    label.textContent = `${describe(selected)}  ${Math.round(r.width / s)}×${Math.round(r.height / s)}` +
      (selected.localName === "img" && given ? `  ${Math.round((100 * r.width) / s / given)}% of its width ${given}` : "");
    tools.appendChild(label);
    if (parentItem(selected) && !editing) tools.insertAdjacentHTML("beforeend", '<button data-act="parent">parent</button>');
    if (textEditable(selected) && !editing) tools.insertAdjacentHTML("beforeend", '<button data-act="text">edit text</button>');
    if (!editing && (codeFor.get(selected) || []).length) {
      tools.insertAdjacentHTML("beforeend", '<button data-act="code" title="Edit the code behind it (C)">code</button>');
    }
    if (editing) tools.insertAdjacentHTML("beforeend", "<span>typing: Enter saves, Esc cancels</span>");
  }
  function select(el) {
    if (pendingNudge && pendingNudge.el !== el) flushNudge();
    if (editing && editing.el !== el) commitText();
    selected = el;
    hover.hidden = true;
    place();
    if (el && !codeFor.has(el)) findCode(el).then(() => { if (selected === el) place(); });
  }
  function showHover(el) {
    if (!el || el === selected || drag) { hover.hidden = true; return; }
    const r = el.getBoundingClientRect();
    Object.assign(hover.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` });
    hover.hidden = false;
  }

  // ---- moving and resizing
  const scale = () => (window.Reveal.getScale ? window.Reveal.getScale() : 1) || 1;
  function slideBox(el) {
    const o = slides.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    const s = scale();
    return { l: (r.left - o.left) / s, t: (r.top - o.top) / s, w: r.width / s, h: r.height / s };
  }
  function translateOf(el) {
    const t = getComputedStyle(el).translate;
    if (!t || t === "none") return [0, 0];
    const [x, y] = t.split(" ").map(parseFloat);
    return [x || 0, y || 0];
  }
  function snapLines(el) {
    const cfg = window.Reveal.getConfig();
    const W = cfg.width || 1920;
    const H = cfg.height || 1080;
    const xs = [0, 120, W / 2, W - 120, W];
    const ys = [0, H / 2, H];
    const section = topSection(el);
    for (const other of section.querySelectorAll("*")) {
      if (!fromFile.has(other) || other === el || other.contains(el) || el.contains(other) || other.closest("aside.notes")) continue;
      if (other.parentElement !== section && other.parentElement.parentElement !== section) continue;
      const b = slideBox(other);
      if (!b.w || !b.h) continue;
      xs.push(b.l, b.l + b.w / 2, b.l + b.w);
      ys.push(b.t, b.t + b.h / 2, b.t + b.h);
    }
    return { xs, ys };
  }
  function snap(edges, lines) {
    let best = null;
    for (const e of edges) for (const v of lines) {
      const d = v - e;
      if (Math.abs(d) <= 6 && (!best || Math.abs(d) < Math.abs(best.d))) best = { d, v };
    }
    return best;
  }
  function showGuide(g, vertical, v) {
    if (v === null) { g.hidden = true; return; }
    const o = slides.getBoundingClientRect();
    const s = scale();
    Object.assign(g.style, vertical
      ? { left: `${o.left + v * s}px`, top: `${o.top}px`, width: "1px", height: `${o.height}px` }
      : { left: `${o.left}px`, top: `${o.top + v * s}px`, width: `${o.width}px`, height: "1px" });
    g.hidden = false;
  }

  function beginMove(e, el, wasSelected) {
    const box = slideBox(el);
    const [tx, ty] = translateOf(el);
    drag = { kind: "move", el, x: e.clientX, y: e.clientY, tx, ty, box, lines: snapLines(el), moved: false, wasSelected };
  }
  function beginResize(e, dir) {
    e.preventDefault();
    e.stopPropagation();
    if (!selected) return;
    const cs = getComputedStyle(selected);
    const w = parseFloat(cs.width);
    const h = parseFloat(cs.height);
    drag = { kind: "resize", el: selected, dir, x: e.clientX, y: e.clientY, w, h, moved: false,
      ratio: selected.localName === "img" && selected.naturalWidth ? selected.naturalHeight / selected.naturalWidth : h / w };
  }
  function onMove(e) {
    if (!drag) {
      if (on && !editing && !e.buttons) showHover(pick(e.target));
      return;
    }
    const s = scale();
    const dx = (e.clientX - drag.x) / s;
    const dy = (e.clientY - drag.y) / s;
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 4) return;
    drag.moved = true;
    if (drag.kind === "move") {
      let mx = dx;
      let my = dy;
      let gx = null;
      let gy = null;
      if (!e.altKey) {
        const b = drag.box;
        const sx = snap([b.l + dx, b.l + dx + b.w / 2, b.l + dx + b.w], drag.lines.xs);
        const sy = snap([b.t + dy, b.t + dy + b.h / 2, b.t + dy + b.h], drag.lines.ys);
        if (sx) { mx += sx.d; gx = sx.v; }
        if (sy) { my += sy.d; gy = sy.v; }
      }
      drag.el.style.translate = `${Math.round(drag.tx + mx)}px ${Math.round(drag.ty + my)}px`;
      showGuide(guideX, true, gx);
      showGuide(guideY, false, gy);
    } else {
      const img = drag.el.localName === "img";
      let w = drag.dir === "s" ? drag.w : Math.max(10, drag.w + dx);
      let h = drag.dir === "e" ? drag.h : Math.max(10, drag.h + dy);
      if (img || (e.shiftKey && drag.dir === "se")) h = w * drag.ratio;
      if (drag.dir !== "s") drag.el.style.width = `${Math.round(w)}px`;
      if (img) drag.el.style.height = "auto";
      else if (drag.dir !== "e") drag.el.style.height = `${Math.round(h)}px`;
    }
    place();
  }
  async function onUp(e) {
    if (!drag) return;
    const d = drag;
    drag = null;
    guideX.hidden = true;
    guideY.hidden = true;
    if (!d.moved) {
      if (d.kind === "move" && d.wasSelected && textEditable(d.el)) startText(d.el, e);
      return;
    }
    const props = {};
    if (d.kind === "move") {
      const [x, y] = translateOf(d.el);
      props.translate = x || y ? `${Math.round(x)}px ${Math.round(y)}px` : null;
    } else {
      if (d.dir !== "s") props.width = d.el.style.width;
      if (d.el.localName === "img") props.height = "auto";
      else if (d.dir !== "e") props.height = d.el.style.height;
    }
    await saveStyle(d.el, props);
  }
  async function saveStyle(el, props) {
    const a = fileAttrs.get(el);
    const reply = await send({ op: "style", ...locate(el), props });
    if (!reply.ok) {
      if (a.rawStyle === null) el.removeAttribute("style");
      else el.setAttribute("style", a.rawStyle);
      status(reply.message, true);
    } else {
      a.style = norm(reply.style || "");
      a.rawStyle = reply.style || null;
      if (reply.id) { pushUndo(reply.id); status(`saved ${new Date().toLocaleTimeString()}`); refreshState(); }
    }
    place();
  }
  function flushNudge() {       // save a pending nudge now (before a selection change, typing, undo or leaving)
    const p = pendingNudge;
    if (!p) return Promise.resolve();
    pendingNudge = null;
    window.clearTimeout(p.timer);
    holds.delete(p);
    const [nx, ny] = translateOf(p.el);
    return saveStyle(p.el, { translate: nx || ny ? `${Math.round(nx)}px ${Math.round(ny)}px` : null });
  }
  function nudge(dx, dy) {
    const el = selected;
    if (pendingNudge && pendingNudge.el !== el) flushNudge();
    const [x, y] = translateOf(el);
    el.style.translate = `${Math.round(x + dx)}px ${Math.round(y + dy)}px`;
    place();
    if (pendingNudge) window.clearTimeout(pendingNudge.timer);
    else { pendingNudge = { el }; holds.add(pendingNudge); }
    pendingNudge.timer = window.setTimeout(flushNudge, 600);
  }

  // ---- typing
  function record(node) {
    return { node, data: node.nodeType === 3 ? node.data : null, kids: node.nodeType === 1 ? [...node.childNodes].map(record) : null };
  }
  function putBack(r) {
    if (r.data !== null) r.node.data = r.data;
    if (r.kids) { r.node.replaceChildren(...r.kids.map((k) => k.node)); r.kids.forEach(putBack); }
  }
  function serialize(root, ids) {
    const out = [];
    (function walk(node) {
      for (const c of node.childNodes) {
        if (c.nodeType === 3) { out.push({ t: c.data }); continue; }
        if (c.nodeType !== 1) continue;
        const k = ids.get(c);
        const tag = c.localName;
        if (k !== undefined) {
          if (scripted.has(c) || VOID.has(tag)) out.push({ keep: k });
          else { out.push({ open: k }); walk(c); out.push({ close: k }); }
        } else if (tag === "br") out.push({ br: 1 });
        else if (NEW_TAGS.has(tag)) { out.push({ new: tag }); walk(c); out.push({ end: tag }); }
        else walk(c);              // whatever else the browser put in while typing: keep its text only
      }
    })(root);
    const merged = [];
    for (const p of out) {
      const last = merged[merged.length - 1];
      if ("t" in p && last && "t" in last) last.t += p.t;
      else merged.push({ ...p });
    }
    const last = merged[merged.length - 1];
    if (last && "br" in last) merged.pop();     // the line break a browser keeps at the end of an edited block
    return merged;
  }
  function rebuild(root, parts, order) {
    const stack = [];
    let cur = root;
    root.replaceChildren();
    for (const p of parts) {
      if ("t" in p) {
        const t = document.createTextNode(p.t);
        fromFile.add(t);
        fileText.set(t, p.t);
        cur.append(t);
      } else if ("keep" in p) cur.append(order[p.keep]);
      else if ("open" in p) { const e = order[p.open]; e.replaceChildren(); cur.append(e); stack.push(cur); cur = e; }
      else if ("new" in p) { const e = document.createElement(p.new); register(e); cur.append(e); stack.push(cur); cur = e; }
      else if ("close" in p || "end" in p) cur = stack.pop();
      else if ("br" in p) { const e = document.createElement("br"); register(e); cur.append(e); }
    }
    observer.takeRecords();
  }
  function caretAt(el, e) {
    const sel = window.getSelection();
    const r = e && document.caretRangeFromPoint ? document.caretRangeFromPoint(e.clientX, e.clientY) : null;
    sel.removeAllRanges();
    if (r && el.contains(r.startContainer)) { sel.addRange(r); return; }
    const end = document.createRange();
    end.selectNodeContents(el);
    end.collapse(false);
    sel.addRange(end);
  }
  async function startText(el, e) {
    if (editing || !textEditable(el)) return;
    if (selected !== el) select(el);
    await flushNudge();                                          // its new place is in the file before we look it up
    const found = await send({ op: "find", ...locate(el) });     // before typing, not after: is it in the file as shown?
    if (!found.ok) { status(found.message, true); return; }
    if (editing || selected !== el) return;
    const order = [...el.querySelectorAll("*")].filter((x) => fromFile.has(x));
    const ids = new Map(order.map((x, k) => [x, k]));
    editing = { el, loc: locate(el), before: record(el), order, ids, startParts: null };
    editing.startParts = serialize(el, ids);
    for (const x of order) if (scripted.has(x)) x.contentEditable = "false";
    el.contentEditable = "true";
    el.classList.add("de-typing");
    el.addEventListener("keydown", onTextKey);
    el.addEventListener("paste", onPaste);
    el.addEventListener("drop", stopEvent);
    el.addEventListener("blur", onBlur);
    el.focus({ preventScroll: true });
    caretAt(el, e);
    place();
  }
  const stopEvent = (e) => e.preventDefault();
  function onPaste(e) {
    e.preventDefault();
    document.execCommand("insertText", false, e.clipboardData.getData("text/plain").replace(/\s*\n\s*/g, " "));
  }
  function onBlur() { if (editing) commitText(); }
  function onTextKey(e) {
    e.stopPropagation();       // typing never drives the deck, the rehearsal strip or edit mode's own keys
    if (e.isComposing || e.keyCode === 229) return;            // Enter that ends an IME composition is not a save
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") { e.preventDefault(); commitText(); }
    else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); commitText(); }
    else if (e.key === "Enter") { e.preventDefault(); document.execCommand("insertLineBreak"); }
    else if (e.key === "Escape") { e.preventDefault(); cancelText(); }
  }
  function endTyping(ed) {
    const el = ed.el;
    el.removeEventListener("keydown", onTextKey);
    el.removeEventListener("paste", onPaste);
    el.removeEventListener("drop", stopEvent);
    el.removeEventListener("blur", onBlur);
    el.removeAttribute("contenteditable");
    el.classList.remove("de-typing");
    for (const x of ed.order) if (x.getAttribute("contenteditable") === "false") x.removeAttribute("contenteditable");
    window.getSelection().removeAllRanges();
    if (editing === ed) editing = null;
  }
  function cancelText() {
    const ed = editing;
    if (!ed) return;
    endTyping(ed);
    putBack(ed.before);
    observer.takeRecords();
    place();
  }
  async function commitText() {
    const ed = editing;
    if (!ed) return;
    const parts = serialize(ed.el, ed.ids);
    endTyping(ed);
    if (JSON.stringify(parts) === JSON.stringify(ed.startParts)) { putBack(ed.before); observer.takeRecords(); place(); return; }
    status("saving...");
    const reply = await send({ op: "text", ...ed.loc, parts });
    if (!reply.ok) {
      const typed = ed.el.innerText.replace(/\s+/g, " ").trim();
      if (on && !editing && selected === ed.el) {                 // keep typing: the text stays, nothing is lost
        resumeText(ed);
        status(`${reply.message} (your text is still here: Enter tries again, Esc drops it)`, true);
      } else {
        putBack(ed.before);
        observer.takeRecords();
        status(`${reply.message}; the text you typed was: ${typed}`, true);
      }
    } else {
      rebuild(ed.el, reply.parts, ed.order);
      pushUndo(reply.id);
      if (reply.id) { recheck(); refreshState(); }
      status(reply.id ? `saved ${new Date().toLocaleTimeString()}` : "no change");
    }
    place();
  }
  function resumeText(ed) {
    editing = ed;
    for (const x of ed.order) if (scripted.has(x)) x.contentEditable = "false";
    ed.el.contentEditable = "true";
    ed.el.classList.add("de-typing");
    ed.el.addEventListener("keydown", onTextKey);
    ed.el.addEventListener("paste", onPaste);
    ed.el.addEventListener("drop", stopEvent);
    ed.el.addEventListener("blur", onBlur);
    ed.el.focus({ preventScroll: true });
  }
  async function refreshState() {   // the slide list's fingerprints follow each saved change (copy, hide, move need them)
    const st = await loadState();
    if (st && st.ok && on) { state = st; if (!panel.hidden) paintPanel(); }
  }

  // ---- numbers: which are typed rather than bound to data/, and where each bound one comes from
  let checkTimer = null;
  async function loadCheck() {
    try {
      const reply = await (await fetch(`/__check?deck=${encodeURIComponent(DECK)}`, { cache: "no-store" })).json();
      report = reply.ok ? reply.report : null;
    } catch (error) {
      report = null;
    }
    paintNumbers();
  }
  const recheck = () => { clearTimeout(checkTimer); checkTimer = setTimeout(loadCheck, 400); };
  function paintNumbers() {
    if (!numsBtn) return;
    if (!report) { numsBtn.textContent = "Numbers: ?"; numsBtn.className = "nums"; return; }
    const here = sections().indexOf(window.Reveal.getCurrentSlide());
    const onSlide = report.typed.filter((t) => t.slide === here && !t.notes).length;
    const inNotes = report.typed.filter((t) => t.slide === here && t.notes).length;
    const total = report.typed.length;
    const fileOf = (num) => { const f = num.split(":")[0]; return f.endsWith(".json") ? f : `data/${f}.json`; };
    const staleFiles = new Set(report.bound.filter((b) => b.slide === here && report.files[fileOf(b.num)] &&
      report.files[fileOf(b.num)].problems.length).map((b) => fileOf(b.num)));
    const staleNums = report.bound.filter((b) => b.slide === here && (b.problem || staleFiles.has(fileOf(b.num)))).length;
    const badImages = Object.entries(report.images).filter(([, i]) => i.slides.includes(here) && i.problems.length);
    const parts = [];
    if (onSlide || inNotes) parts.push(`${onSlide} typed here${inNotes ? `, ${inNotes} in notes` : ""}`);
    if (staleNums) parts.push(`${staleNums} from data whose record fails`);
    if (badImages.length) parts.push(`${badImages.length} image${badImages.length > 1 ? "s" : ""} without a current record`);
    numsBtn.textContent = parts.length ? `Numbers: ${parts.join("; ")}`
      : total ? `Numbers: none typed here (${total} in the talk)` : "Numbers: all bound";
    numsBtn.className = `nums ${parts.length ? "problem" : "ok"}${marking ? " on" : ""}`;
    numsBtn.title = `${total} number(s) in the talk are typed rather than bound to data/; ` +
      `${report.counts.bound} are bound.` +
      [...staleFiles].map((f) => `\n${f}: ${report.files[f].problems.join("; ")}`).join("") +
      badImages.map(([rel, i]) => `\n${rel}: ${i.problems[0]}`).join("") +
      `\nDetails: python3 shared/tools/check_numbers.py ${report.talk}` +
      (marking ? "\nClick to stop marking them." : "\nClick to mark the typed ones on this slide.");
    const registry = window.CSS && window.CSS.highlights;   // (CSS here is this file's stylesheet)
    if (!registry) return;
    registry.delete("deck-untraced");
    if (!marking) return;
    const section = sections()[here];
    const ranges = [];
    for (const t of report.typed.filter((x) => x.slide === here && !x.notes)) {
      const r = rangeOf(section, t);
      if (r) ranges.push(r);
    }
    if (ranges.length) registry.set("deck-untraced", new Highlight(...ranges));
  }
  // The text of a typed number: in the element the server names (its own text, at the offset it gives), else the
  // first place in the slide where that number stands alone.
  function rangeOf(section, t) {
    if (t.sig) {
      const k = JSON.stringify(t.sig);
      const same = [...section.querySelectorAll("*")].filter((x) => fromFile.has(x) && JSON.stringify(sigOf(x)) === k);
      const el = same[t.n];
      if (el) {
        let pos = 0;
        for (const c of el.childNodes) {
          if (c.nodeType !== 3 || !fromFile.has(c)) continue;
          const len = c.data.length;
          if (t.offset >= pos && t.offset + t.token.length <= pos + len && c.data.substr(t.offset - pos, t.token.length) === t.token) {
            const r = document.createRange();
            r.setStart(c, t.offset - pos);
            r.setEnd(c, t.offset - pos + t.token.length);
            return r;
          }
          pos += len;
        }
      }
    }
    const walker = document.createTreeWalker(section, NodeFilter.SHOW_TEXT);
    const re = new RegExp(`(^|[^\\w.])${t.token.replace(/[.]/g, "\\.")}(?![\\w])`);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.parentElement.closest("aside.notes, [data-num]")) continue;
      const m = re.exec(n.data);
      if (m) {
        const r = document.createRange();
        r.setStart(n, m.index + m[1].length);
        r.setEnd(n, m.index + m[1].length + t.token.length);
        return r;
      }
    }
    return null;
  }
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  function recordLines(rec, problems, warnings) {
    const out = [];
    if (rec && rec.script) out.push(`<span class="k">script</span> ${esc(rec.script)}${rec.seed != null ? ` <span class="k">seed</span> ${esc(rec.seed)}` : ""}`);
    if (rec && rec.source) out.push(`<span class="k">source</span> ${esc(rec.source)}`);
    if (rec && rec.sources && rec.sources.length) out.push(`<span class="k">reads</span> ${rec.sources.map(esc).join(", ")}`);
    if (rec && rec.written) out.push(`<span class="k">written</span> ${esc(rec.written)}${rec.commit ? ` <span class="k">commit</span> ${esc(rec.commit)}${rec.uncommitted ? " (with uncommitted changes)" : ""}` : ""}`);
    for (const p of problems || []) out.push(`<span class="bad">${esc(p)}</span>`);
    for (const w of warnings || []) out.push(`<span class="warn">${esc(w)}</span>`);
    if (rec && !(problems || []).length && !(warnings || []).length) out.push('<span class="ok">the record holds: script and sources unchanged since</span>');
    return out;
  }
  async function showProvenance(target, x, y) {
    const numEl = target.closest && target.closest("[data-num]");
    let lines = null;
    if (numEl && slides.contains(numEl)) {
      const spec = numEl.dataset.num;
      const file = spec.split(":")[0];
      const rel = window.DeckNums ? window.DeckNums.url(file) : `data/${file}.json`;
      let value = "(not found)";
      try { const v = window.DeckNums && await window.DeckNums.value(spec); if (v !== undefined) value = JSON.stringify(v); } catch (e) { /* shown as not found */ }
      const f = report && report.files[rel];
      const meta = window.DeckNums ? await window.DeckNums.meta(file) : null;
      lines = [`<b>${esc(spec)}</b>${numEl.dataset.fmt ? ` <span class="k">as</span> ${esc(numEl.dataset.fmt)}` : ""}`,
        `<span class="k">value</span> ${esc(value)} <span class="k">in</span> ${esc(rel)}`,
        ...recordLines(meta || (f && f.record), f ? f.problems : [], f ? f.warnings : [])];
    } else if (target.localName === "img" && slides.contains(target) && report) {
      const path = new URL(target.getAttribute("src"), window.location.href).pathname;
      const base = window.location.pathname.replace(/[^/]*$/, "");
      const rel = decodeURIComponent(path.startsWith(base) ? path.slice(base.length) : path);
      const i = report.images[rel];
      if (i) lines = [`<b>${esc(rel)}</b>`, ...recordLines(i.record, i.problems, i.warnings)];
    }
    if (lines && /<span class="k">script<\/span>/.test(lines.join(""))) {
      lines.push('<span class="k">select it and press C to edit and run that script</span>');
    }
    if (!lines || !on) { prov.hidden = true; return; }
    prov.innerHTML = lines.map((l) => `<div>${l}</div>`).join("");
    prov.hidden = false;
    const w = prov.offsetWidth, h = prov.offsetHeight;
    prov.style.left = `${Math.min(x + 14, window.innerWidth - w - 8)}px`;
    prov.style.top = `${y + 18 + h > window.innerHeight ? y - h - 10 : y + 18}px`;
  }

  // ---- code: the files behind an item (shared/tools/code_edit.py), edited in shared/js/code.js
  const codeFor = new WeakMap();      // element -> [{path, why, for, editable, runnable}]
  function refsOf(el) {
    const refs = new Set();
    const names = new Set();
    const base = window.location.pathname.replace(/[^/]*$/, "");
    const local = (v) => {
      const u = new URL(v, window.location.href);
      const path = decodeURIComponent(u.pathname);
      return path.startsWith(base) ? path.slice(base.length) : null;
    };
    for (const n of [el, ...el.querySelectorAll("*")].slice(0, 400)) {
      for (const attr of n.attributes || []) {
        const v = attr.value.trim();
        if (attr.name === "data-num") {
          const file = v.split(":")[0];
          refs.add(window.DeckNums ? window.DeckNums.url(file).replace(/^\.\//, "") : `data/${file}.json`);
        } else if ((/^(src|href|poster|xlink:href)$/.test(attr.name) || attr.name.startsWith("data-")) && !/^(https?:|data:|#)/.test(v)
          && /\.(png|jpe?g|gif|svg|webp|avif|mp4|webm|mov|json|csv|m?js|css)(\?.*)?$/i.test(v)) {
          const r = local(v);
          if (r) refs.add(r);
        }
      }
      if (n.id) names.add(`#${n.id}`);
    }
    const a = fileAttrs.get(el);
    for (const c of ((a && a.cls) || "").split(" ")) if (c) names.add(`.${c}`);
    return { refs: [...refs].slice(0, 40), names: [...names].slice(0, 20) };
  }
  async function findCode(el) {
    try {
      const find = JSON.stringify(refsOf(el));
      const reply = await (await fetch(`/__code?deck=${encodeURIComponent(DECK)}&find=${encodeURIComponent(find)}`,
        { cache: "no-store", headers: { "X-Deck-Token": window.DeckToken || "" } })).json();
      codeFor.set(el, reply.ok ? reply.candidates : []);
    } catch (error) {
      codeFor.set(el, []);
    }
    return codeFor.get(el);
  }
  let codeLoading = null;
  function loadCode() {
    if (window.DeckCode) return Promise.resolve(window.DeckCode);
    if (!codeLoading) {
      codeLoading = new Promise((resolve) => {
        const script = document.createElement("script");
        script.src = SELF.replace(/edit\.js(\?.*)?$/, "code.js");
        script.onload = () => {
          window.DeckCode.init({ deck: DECK, key, status, reloadAt, recheck,
            here: () => sections().indexOf(window.Reveal.getCurrentSlide()),
            relayout: () => { window.Reveal.layout(); window.setTimeout(place, 50); } });
          resolve(window.DeckCode);
        };
        script.onerror = () => { codeLoading = null; status("could not load shared/js/code.js", true); resolve(null); };
        document.head.appendChild(script);
      });
    }
    return codeLoading;
  }
  async function openCode(el) {
    const code = await loadCode();
    if (!code) return;
    const found = codeFor.get(el) || await findCode(el);
    if (!found.length) status("no code found behind this item (no record names a script, and no script names it)", true);
    code.open({ candidates: found, for: found.length ? found[0].for : null });
  }
  async function toggleCode() {
    const code = await loadCode();
    if (code) code.toggle();
  }

  // ---- the slide list
  async function loadState() {
    try {
      const response = await fetch(`/__edit?deck=${encodeURIComponent(DECK)}`, { cache: "no-store" });
      const reply = await response.json().catch(() => null);
      return reply && (reply.ok ? reply : { ok: false, message: reply.message || `the server answered ${response.status}` });
    } catch (error) {
      return null;
    }
  }
  function togglePanel(force) {
    const open = force === undefined ? panel.hidden : force;
    panel.hidden = !open;
    document.documentElement.classList.toggle("deck-edit-panel", open);
    sessionStorage.setItem(key("panel"), open ? "1" : "0");
    window.Reveal.layout();
    paintPanel();
    paintBar();
    window.setTimeout(place, 50);
  }
  async function structural(body) {
    status("saving...");
    const reply = await send(body);
    if (!reply.ok) { status(reply.message, true); return; }
    pushUndo(reply.id);
    reloadAt(reply.go ?? 0);
  }
  function paintPanel() {
    if (!panel || panel.hidden || !state) return;
    const current = sections().indexOf(window.Reveal.getCurrentSlide());
    panel.textContent = "";
    const heading = (text) => {
      const h = document.createElement("h4");
      h.textContent = text;
      panel.appendChild(h);
    };
    if (state.parked.length) {
      heading(`Hidden (${state.parked.length}), kept in parked/`);
      for (const p of state.parked) {
        const row = document.createElement("div");
        row.className = "de-row parked";
        row.innerHTML = '<span class="num">–</span><span class="ttl"></span><button data-act="restore">restore</button>';
        row.querySelector(".ttl").textContent = p.title;
        row.title = `${p.title}\nwas after: ${p.after}`;
        row.querySelector("button").addEventListener("click", () => structural({ op: "restore", name: p.name }));
        panel.appendChild(row);
      }
    }
    heading(`Slides (${state.slides.length}): drag to reorder`);
    let from = null;
    let here = null;
    state.slides.forEach((s, i) => {
      const row = document.createElement("div");
      row.className = `de-row${i === current ? " current" : ""}`;
      if (i === current) here = row;
      row.draggable = true;
      row.innerHTML = `<span class="num">${i + 1}</span><span class="ttl"></span>` +
        '<button data-act="copy" title="Copy this slide after itself">copy</button>' +
        '<button data-act="hide" title="Take it out of the talk (kept in parked/)">hide</button>';
      row.querySelector(".ttl").textContent = s.title;
      row.title = s.title;
      row.addEventListener("click", (e) => {
        const act = e.target.closest("button")?.dataset.act;
        if (act === "copy") structural({ op: "duplicate", slide: i, fp: s.fp });
        else if (act === "hide") structural({ op: "hide", slide: i, fp: s.fp });
        else window.Reveal.slide(i);
      });
      row.addEventListener("dragstart", (e) => { from = i; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i)); });
      row.addEventListener("dragend", () => { from = null; });
      row.addEventListener("dragover", (e) => {
        e.preventDefault();
        const r = row.getBoundingClientRect();
        const after = e.clientY > r.top + r.height / 2;
        row.classList.toggle("before", !after);
        row.classList.toggle("after", after);
      });
      row.addEventListener("dragleave", () => row.classList.remove("before", "after"));
      row.addEventListener("drop", (e) => {
        e.preventDefault();
        const after = row.classList.contains("after");
        row.classList.remove("before", "after");
        const src = from;
        from = null;
        if (src === null) return;                                  // dragged in from elsewhere (text, a file)
        let to = i + (after ? 1 : 0);
        if (src < to) to -= 1;
        if (src !== to && src >= 0) structural({ op: "move", slide: src, to, fp: state.slides[src].fp });
      });
      panel.appendChild(row);
    });
    if (here) here.scrollIntoView({ block: "nearest" });
  }

  async function undo() {
    if (editing) return;
    await flushNudge();
    await queue;                                                  // every change made so far is saved (and stacked)
    const id = undoStack().slice(-1)[0];
    if (!id) { status("nothing to undo"); return; }
    status("undoing...");
    const reply = await send({ op: "undo", id });
    if (!reply.unreachable) sessionStorage.setItem(key("undo"), JSON.stringify(undoStack().filter((x) => x !== id)));
    if (!reply.ok) { status(reply.message, true); paintBar(); return; }
    reloadAt(reply.go ?? sections().indexOf(window.Reveal.getCurrentSlide()));
  }

  // ---- on and off
  let starting = false;      // enable() waits for the server: a second M meanwhile is ignored, not a second start
  async function enable() {
    if (on || starting) return;
    starting = true;
    const st = await loadState().finally(() => { starting = false; });
    if (!st) {
      toast("Edit mode saves through the deck server: run python3 shared/serve.py --restart 8765 and open the deck from it.");
      return;
    }
    if (!st.ok) { toast(`Edit mode: ${st.message}`); return; }
    state = st;
    if (!bar) build();
    on = true;
    document.documentElement.classList.add("deck-editing");
    sessionStorage.setItem(key("on"), window.DeckToken || "1");   // which server run it was on in
    bar.hidden = false;
    if (sessionStorage.getItem(key("panel")) === "1") togglePanel(true);
    window.Reveal.layout();
    if (state.slides.length !== sections().length) {
      status("the file has a different number of slides than the page: reload (⌘R) before editing", true);
    }
    paintBar();
    loadCheck();
    const code = JSON.parse(sessionStorage.getItem(key("code")) || "null");
    if (code && code.open) loadCode().then((c) => c && c.restore());
  }
  function disable() {
    if (!on) return;
    flushNudge();
    if (editing) commitText();
    if (window.DeckCode) window.DeckCode.close();
    on = false;
    selected = null;
    frame.hidden = true;
    hover.hidden = true;
    bar.hidden = true;
    panel.hidden = true;
    prov.hidden = true;
    if (window.CSS && window.CSS.highlights) window.CSS.highlights.delete("deck-untraced");
    document.documentElement.classList.remove("deck-editing", "deck-edit-panel");
    sessionStorage.setItem(key("on"), "0");
    window.Reveal.layout();
  }
  const toggle = () => (on ? disable() : enable());

  // ---- events
  const inUi = (t) => t && t.closest && t.closest(".de-bar, .de-panel, .de-frame, .de-toast, .dc");
  const TEXT_INPUTS = /^(text|search|email|url|tel|password|number)$/i;
  function typingIn(t) {        // a field that takes letters: there M is a letter, not "leave edit mode"
    return !!t && (t.isContentEditable || t.localName === "textarea" || (t.localName === "input" && TEXT_INPUTS.test(t.type)));
  }
  document.addEventListener("pointerdown", (e) => {
    if (!on || inUi(e.target) || e.button !== 0) return;
    if (editing && editing.el.contains(e.target)) return;          // placing the caret
    if (!slides.contains(e.target)) return;
    if (editing) commitText();
    e.preventDefault();
    e.stopPropagation();
    const a = document.activeElement;                            // keys now go to the slide, not to a text field
    if (a && a !== document.body && typingIn(a) && !slides.contains(a)) a.blur();
    const item = pick(e.target);
    if (!item) { select(null); return; }
    const wasSelected = item === selected;
    select(item);
    beginMove(e, item, wasSelected);
  }, true);
  document.addEventListener("pointermove", onMove, true);
  document.addEventListener("pointerup", onUp, true);
  document.addEventListener("click", (e) => {
    if (on && slides.contains(e.target) && !(editing && editing.el.contains(e.target))) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  document.addEventListener("dblclick", (e) => {
    if (!on || !slides.contains(e.target) || editing) return;
    const item = pick(e.target);
    if (item && textEditable(item)) { e.preventDefault(); startText(item, e); }
  }, true);
  window.addEventListener("keydown", (e) => {
    if (editing) return;                                           // the text handles its own keys
    const t = e.target;
    if (typingIn(t)) return;
    const k = e.key;
    const inCode = t && t.closest && t.closest(".dc");             // the code editor handles its own keys, but M
    if (inCode && (e.metaKey || e.ctrlKey || e.altKey || k.toLowerCase() !== "m")) return;   // leaves edit mode from its buttons too
    const stop = () => { e.preventDefault(); e.stopImmediatePropagation(); };
    if (!e.metaKey && !e.ctrlKey && !e.altKey && k.toLowerCase() === "m") { stop(); toggle(); return; }
    if (!on) return;
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && k.toLowerCase() === "z") { stop(); undo(); return; }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && k.toLowerCase() === "c") { stop(); selected ? openCode(selected) : toggleCode(); return; }
    if (k === "Escape" && !selected) { stop(); if (window.DeckCode && window.DeckCode.isOpen()) window.DeckCode.close(); return; }
    if (!selected) return;
    if (k === "Escape") { stop(); select(null); }
    else if (k === "Enter" && textEditable(selected)) { stop(); startText(selected); }
    else if (k.startsWith("Arrow") && !e.metaKey && !e.ctrlKey && !e.altKey) {
      stop();
      const step = e.shiftKey ? 10 : 1;
      nudge(k === "ArrowLeft" ? -step : k === "ArrowRight" ? step : 0, k === "ArrowUp" ? -step : k === "ArrowDown" ? step : 0);
    }
  }, true);
  window.addEventListener("resize", () => on && place());
  window.addEventListener("deck-numbers", () => on && recheck());   // the server checked again (live.js)
  document.addEventListener("pointermove", (e) => {
    if (!on || drag || !prov) return;
    if (!slides.contains(e.target)) { prov.hidden = true; return; }
    showProvenance(e.target, e.clientX, e.clientY);
  });

  function start() {
    const reveal = window.Reveal;
    reveal.on("slidechanged", () => {
      if (!on) return;
      if (editing) commitText();
      select(null);
      paintPanel();
      paintNumbers();
    });
    reveal.on("resize", () => on && window.setTimeout(place, 0));
    const go = sessionStorage.getItem(key("go"));
    if (go !== null) {
      sessionStorage.removeItem(key("go"));
      if (sections().indexOf(reveal.getCurrentSlide()) !== Number(go)) reveal.slide(Number(go));
    }
    // Back on after a reload only if this is the same server run: restarted (e.g. with --no-live to present), the
    // deck opens as it would for an audience, and M turns edit mode on again.
    const was = sessionStorage.getItem(key("on"));
    if (/[?&]edit\b/.test(window.location.search) || (was && was !== "0" && was === (window.DeckToken || "1"))) enable();
  }
  if (window.Reveal && window.Reveal.isReady && window.Reveal.isReady()) start();
  else if (window.Reveal) window.Reveal.on("ready", start);

  window.DeckEdit = { enable, disable, toggle, locate: (el) => (fromFile.has(el) ? locate(el) : null) };
})();
