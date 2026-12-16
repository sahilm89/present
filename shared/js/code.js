// Code editor for edit mode: the script, module or stylesheet behind a figure, an image, a bound number or a box,
// edited beside the slide and run in place. shared/js/edit.js loads this file the first time "code" is used (no deck
// loads it itself; bundles leave it out). Saving and running go through shared/serve.py; shared/tools/code_edit.py
// decides what can be edited and how a script runs.
//
//   select an item, then "code" (or C)   the files behind it: the script its record names (provenance.json, or the
//                                        data file's meta), else the scripts and js/ files that name it; the list
//                                        also holds every other file of the talk that can be edited here
//   Cmd+S   save        Cmd+Enter   save and run (Python scripts in the talk folder)
//   Tab / Shift+Tab     indent / outdent      Esc    leave the text (Esc again closes)
//   Keys go to the text only once it is clicked: until then (and after Esc) M leaves edit mode, C and Esc close;
//   Cmd+S and Cmd+Enter work either way.
//   Revert              back to the text as it was when opened (then save to keep that)
//
// A run uses the interpreter, arguments and folder from the script's record (the record of the item it was opened
// for); all three can be changed above the text. Its output streams below; a line naming a file and line number
// jumps there. While it runs the page holds still; then changed images swap in place, and changed data or scripts
// reload the page at the same slide, with this editor, its text and the output as they were.
// Unsaved text survives a reload and closing the editor (in this tab), never a save that would overwrite a file that
// changed on disk meanwhile: that is refused until the file is loaded again.
(function () {
  "use strict";
  if (window.DeckCode) return;
  let ctx = null;            // from edit.js: { deck, key(name), status(text, bad), reloadAt(index), here(), relayout(), recheck() }
  let root, select, whyEl, area, text, hl, gutter, logEl, stateEl, pyIn, argsIn, scriptEl, cwdEl, runRow, msgEl, runBtn, saveBtn, revertBtn;
  let file = null;           // { path, sha, saved, opened, editable, why_not, runnable, run, language }
  let found = [];            // the files behind the item it was opened for
  let forRef = null;         // that item's file (an image, a data file): whose record says how to run the script
  let files = [];            // every file of the talk that can be edited here
  let buffers = {};          // path -> { text, sha, saved, opened }: unsaved text of files not shown
  let run = null;            // { id, next, timer, replay } while a script runs (or its output is fetched again)
  let lastRun = null;        // the id of the last run: its output is fetched again after a reload
  let lines = 0;
  const TALK = () => ctx.deck.replace(/[^/]*$/, "");
  const now = () => new Date().toLocaleTimeString();

  const CSS = `
  html.deck-editing.deck-code .reveal { width: calc(100% - var(--dc-w)) !important; }
  html.deck-editing.deck-code.deck-edit-panel .reveal { width: calc(100% - 300px - var(--dc-w)) !important; }
  .dc { position: fixed; top: 44px; right: 0; bottom: 0; width: var(--dc-w); z-index: 72; display: flex; flex-direction: column;
    box-sizing: border-box; background: #141414; color: #EDEDED; border-left: 1px solid #333;
    font: 13px/1.35 -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif; }
  .dc[hidden] { display: none; }
  .dc-grip { position: absolute; left: -4px; top: 0; bottom: 0; width: 8px; cursor: ew-resize; z-index: 2; }
  .dc-head { display: flex; gap: 6px; align-items: center; padding: 7px 8px; border-bottom: 1px solid #2A2A2A; }
  .dc-head select { flex: 1; min-width: 0; font: inherit; color: #EDEDED; background: #222; border: 1px solid #444; border-radius: 6px; padding: 4px 6px; }
  .dc button { font: inherit; color: #EDEDED; background: #262626; border: 1px solid #484848; border-radius: 6px; padding: 4px 10px; cursor: pointer; white-space: nowrap; }
  .dc button:disabled { opacity: 0.4; cursor: default; }
  .dc button.go { background: #1E3A5F; border-color: #2F80ED; }
  .dc button.stop { background: #5F1E1E; border-color: #ED2F2F; }
  .dc-why { padding: 5px 10px; color: #A8A8A8; font-size: 12px; border-bottom: 1px solid #222; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .dc-why b { color: #EDEDED; font-weight: 600; }
  .dc-run { display: flex; gap: 6px; align-items: center; padding: 6px 8px; border-bottom: 1px solid #222; font: 12px/1.3 ui-monospace, Menlo, monospace; }
  .dc-run[hidden] { display: none; }
  .dc-run input { font: inherit; color: #EDEDED; background: #1C1C1C; border: 1px solid #3A3A3A; border-radius: 4px; padding: 3px 5px; min-width: 0; }
  .dc-run .py { flex: 2; } .dc-run .args { flex: 1; }
  .dc-run .script, .dc-run .cwd { color: #A8A8A8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 30%; }
  .dc-ed { flex: 1 1 60%; min-height: 120px; display: flex; overflow: hidden; background: #0E0E0E; }
  .dc-gut, .dc-hl, .dc-text { margin: 0; font: 13px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; tab-size: 4; }
  .dc-gut { flex: none; padding: 8px 8px 40px 6px; color: #5A5A5A; text-align: right; overflow: hidden; user-select: none; min-width: 2.5em; border-right: 1px solid #222; }
  .dc-area { position: relative; flex: 1; overflow: hidden; }
  .dc-hl, .dc-text { position: absolute; inset: 0; padding: 8px 10px 40px; white-space: pre; overflow: auto; box-sizing: border-box; border: 0; }
  .dc-hl { pointer-events: none; color: #D4D4D4; overflow: hidden; }
  .dc-text { color: transparent; background: transparent; caret-color: #FFF; resize: none; outline: none; }
  .dc-text::selection { background: rgba(47, 128, 237, 0.45); color: transparent; }
  .dc-text[readonly] { caret-color: transparent; }
  .dc-hl .k { color: #C586C0; } .dc-hl .s { color: #CE9178; } .dc-hl .c { color: #6A9955; } .dc-hl .n { color: #B5CEA8; }
  .dc-hl .f { color: #DCDCAA; } .dc-hl .d { color: #4EC9B0; } .dc-hl .p { color: #9CDCFE; }
  .dc-msg { padding: 5px 10px; font-size: 12px; color: #8FD18F; border-top: 1px solid #222; min-height: 16px; }
  .dc-msg.bad { color: #FF9C8A; }
  .dc-msg button { padding: 1px 7px; font-size: 12px; margin-left: 6px; }
  .dc-outbar { display: flex; align-items: center; gap: 8px; padding: 4px 10px; font-size: 12px; color: #8A8A8A; border-top: 1px solid #2A2A2A; }
  .dc-outbar .st { flex: 1; color: #A8A8A8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .dc-outbar .st.ok { color: #8FD18F; } .dc-outbar .st.bad { color: #FF9C8A; }
  .dc-outbar button { padding: 1px 7px; font-size: 12px; }
  .dc-log { flex: 0 1 30%; min-height: 60px; margin: 0; padding: 6px 10px; overflow: auto; background: #0A0A0A; color: #CFCFCF;
    font: 12px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
  .dc-log .err { color: #FF9C8A; } .dc-log .cmd { color: #7FA8D9; }
  .dc-log a { color: #FFC28A; cursor: pointer; text-decoration: underline; }`;

  // ---- talking to shared/serve.py
  async function api(method, url, body) {
    try {
      const response = await fetch(url, { method, cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Deck-Token": window.DeckToken || "", "X-Deck-Writer": window.DeckWriter || "" },
        body: body ? JSON.stringify({ deck: ctx.deck, ...body }) : undefined });
      return await response.json().catch(() => ({ ok: false, message: `the server answered ${response.status}` }));
    } catch (error) {
      return { ok: false, message: "the deck server is not reachable (python3 shared/serve.py)" };
    }
  }
  const q = (o) => Object.entries(o).filter(([, v]) => v != null).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

  // ---- building the panel
  function build() {
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.appendChild(style);
    root = document.createElement("div");
    root.className = "dc";
    root.hidden = true;
    root.setAttribute("data-live-ok", "");          // live reload need not wait for it: it comes back after a reload
    root.innerHTML = `<div class="dc-grip" title="Drag to resize"></div>
      <div class="dc-head"><select title="The files behind the selected item, then every file of the talk that can be edited here"></select>
        <button data-act="save" title="Save (⌘S)">Save</button><button data-act="run" class="go" title="Save and run (⌘↵)">Run</button>
        <button data-act="revert" title="Back to the text as it was when opened">Revert</button><button data-act="close" title="Close (Esc)">✕</button></div>
      <div class="dc-why"></div>
      <div class="dc-run"><input class="py" spellcheck="false" title="The interpreter (from the script's record if it is on this machine)">
        <span class="script"></span><input class="args" spellcheck="false" placeholder="arguments" title="Arguments (from the record)">
        <span class="cwd"></span></div>
      <div class="dc-ed"><pre class="dc-gut"></pre><div class="dc-area"><pre class="dc-hl"></pre>
        <textarea class="dc-text" spellcheck="false" autocomplete="off" autocapitalize="off" autocorrect="off" wrap="off"></textarea></div></div>
      <div class="dc-msg"></div>
      <div class="dc-outbar"><span>Output</span><span class="st"></span><button data-act="clear">clear</button></div>
      <pre class="dc-log"></pre>`;
    document.body.appendChild(root);
    select = root.querySelector("select");
    whyEl = root.querySelector(".dc-why");
    runRow = root.querySelector(".dc-run");
    pyIn = root.querySelector(".py");
    argsIn = root.querySelector(".args");
    scriptEl = root.querySelector(".script");
    cwdEl = root.querySelector(".cwd");
    area = root.querySelector(".dc-area");
    text = root.querySelector(".dc-text");
    hl = root.querySelector(".dc-hl");
    gutter = root.querySelector(".dc-gut");
    msgEl = root.querySelector(".dc-msg");
    stateEl = root.querySelector(".dc-outbar .st");
    logEl = root.querySelector(".dc-log");
    runBtn = root.querySelector('[data-act="run"]');
    saveBtn = root.querySelector('[data-act="save"]');
    revertBtn = root.querySelector('[data-act="revert"]');
    root.addEventListener("click", (e) => {
      const act = e.target.closest("button")?.dataset.act;
      if (act === "save") save();
      else if (act === "run") (run ? stopRun() : startRun());
      else if (act === "revert") revert();
      else if (act === "close") close();
      else if (act === "clear") { logEl.textContent = ""; stateEl.textContent = ""; lastRun = null; persist(); }
      else if (act === "reload") reloadFromDisk();
    });
    root.addEventListener("keydown", (e) => {
      e.stopPropagation();                          // keys here never drive the deck, edit mode or the strip
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); run ? null : startRun(); }
      else if (e.key === "Escape" && e.target !== text) { e.preventDefault(); close(); }
    });
    document.addEventListener("keydown", (e) => {   // Cmd+S and Cmd+Enter also before the code is clicked
      if (root.hidden || root.contains(e.target) || !(e.metaKey || e.ctrlKey)) return;
      const t = e.target;
      if (t && (t.isContentEditable || /^(input|textarea|select)$/i.test(t.tagName || ""))) return;   // another text's keys
      if (e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      else if (e.key === "Enter") { e.preventDefault(); if (!run) startRun(); }
    });
    select.addEventListener("change", () => openFile(select.value));
    text.addEventListener("keydown", onKey);
    text.addEventListener("input", () => { paintText(); persistSoon(); });
    text.addEventListener("scroll", sync);
    pyIn.addEventListener("change", () => localStorage.setItem(`deck-code:python:${TALK()}`, pyIn.value.trim()));
    logEl.addEventListener("click", (e) => {
      const a = e.target.closest("a[data-line]");
      if (a) jumpTo(a.dataset.file, Number(a.dataset.line));
    });
    const grip = root.querySelector(".dc-grip");
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      const move = (ev) => setWidth(window.innerWidth - ev.clientX);
      const up = () => { grip.removeEventListener("pointermove", move); grip.removeEventListener("pointerup", up); ctx.relayout(); };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
    });
    setWidth(Number(localStorage.getItem("deck-code:width")) || Math.round(window.innerWidth * 0.42), true);
    window.addEventListener("beforeunload", persist);
  }
  function setWidth(w, quiet) {
    w = Math.max(340, Math.min(window.innerWidth - 360, Math.round(w)));
    document.documentElement.style.setProperty("--dc-w", `${w}px`);
    localStorage.setItem("deck-code:width", String(w));
    if (!quiet && window.Reveal) window.Reveal.layout();
  }

  // ---- the text: highlighting, line numbers, keys
  const KW = {
    py: "and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|True|try|while|with|yield",
    js: "async|await|break|case|catch|class|const|continue|default|delete|do|else|export|extends|false|finally|for|from|function|if|import|in|instanceof|let|new|null|of|return|static|super|switch|this|throw|true|try|typeof|undefined|var|void|while|yield",
  };
  const RULES = {
    py: [["c", /#.*/], ["s", /[rbfuRBFU]{0,2}(?:"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?)/],
      ["d", /@[\w.]+/], ["n", /\b\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?j?\b/], ["k", new RegExp(`\\b(?:${KW.py})\\b`)], ["f", /\b[A-Za-z_]\w*(?=\()/]],
    js: [["c", /\/\/.*|\/\*[\s\S]*?(?:\*\/|$)/], ["s", /`(?:[^`\\]|\\[\s\S])*`?|"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?/],
      ["n", /\b\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?\b/], ["k", new RegExp(`\\b(?:${KW.js})\\b`)], ["f", /\b[A-Za-z_$][\w$]*(?=\()/]],
    css: [["c", /\/\*[\s\S]*?(?:\*\/|$)/], ["s", /"[^"\n]*"?|'[^'\n]*'?/], ["p", /--?[\w-]+(?=\s*:[^;{}]*[;}])|[a-z-]+(?=\s*:[^;{}]*[;}])/],
      ["n", /#[0-9a-fA-F]{3,8}\b|-?\b\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|vmin|vmax|s|ms|deg|fr)?\b/]],
    json: [["p", /"(?:[^"\\\n]|\\.)*"(?=\s*:)/], ["s", /"(?:[^"\\\n]|\\.)*"?/], ["n", /-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/], ["k", /\b(?:true|false|null)\b/]],
  };
  RULES.mjs = RULES.js;
  const compiled = {};
  const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
  function highlight(src, lang) {
    const rules = RULES[lang];
    if (!rules || src.length > 400000) return esc(src);
    const re = compiled[lang] || (compiled[lang] = new RegExp(rules.map(([, r]) => `(${r.source})`).join("|"), "g"));
    let out = "", last = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(src))) {
      if (!m[0]) { re.lastIndex++; continue; }
      const k = m.slice(1).findIndex((g) => g !== undefined);
      out += esc(src.slice(last, m.index)) + `<span class="${rules[k][0]}">${esc(m[0])}</span>`;
      last = m.index + m[0].length;
    }
    return out + esc(src.slice(last));
  }
  let painting = 0;
  function paintText() {
    if (painting) return;
    painting = requestAnimationFrame(() => {
      painting = 0;
      hl.innerHTML = highlight(text.value, file && file.language) + "\n ";
      const n = text.value.split("\n").length;
      if (n !== lines) { lines = n; gutter.textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n"); }
      sync();
      paintState();
    });
  }
  function sync() {
    hl.scrollTop = text.scrollTop;
    hl.scrollLeft = text.scrollLeft;
    gutter.scrollTop = text.scrollTop;
  }
  const unit = () => (file && file.language === "py" ? "    " : /^\t/m.test(text.value) ? "\t" : "  ");
  const insert = (s) => document.execCommand("insertText", false, s);   // keeps the text's own undo (Cmd+Z)
  function onKey(e) {                             // (the panel's own handler stops every key going further)
    if (text.readOnly) return;
    const v = text.value, a = text.selectionStart, b = text.selectionEnd;
    if (e.key === "Tab" && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      if (!e.shiftKey && a === b) { insert(unit()); return; }
      const ls = v.lastIndexOf("\n", a - 1) + 1;
      let le = v.indexOf("\n", b > a && v[b - 1] === "\n" ? b - 1 : b);
      if (le < 0) le = v.length;
      const u = unit();
      const strip = new RegExp(`^(?:\\t| {1,${u === "\t" ? 4 : u.length}})`);
      const out = v.slice(ls, le).split("\n").map((l) => (e.shiftKey ? l.replace(strip, "") : u + l)).join("\n");
      text.setSelectionRange(ls, le);
      insert(out);
      text.setSelectionRange(ls, ls + out.length);
    } else if (e.key === "Enter" && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      const ls = v.lastIndexOf("\n", a - 1) + 1;
      const before = v.slice(ls, a);
      const indent = /^[ \t]*/.exec(before)[0];
      const open = file && file.language === "py" ? /:\s*(#.*)?$/.test(before) : /[{[(]\s*$/.test(before);
      insert("\n" + indent + (open ? unit() : ""));
    } else if (e.key === "Escape") {
      e.preventDefault();
      text.blur();
    }
  }
  function jumpTo(path, line) {
    if (file && path && !(file.path === path || path.endsWith("/" + file.path) || file.path.endsWith("/" + path.split("/").pop()))) {
      const match = files.concat(found.map((f) => f.path)).find((p) => path.endsWith("/" + p) || p === path);
      if (match) { openFile(match).then(() => jumpTo(null, line)); return; }
    }
    const v = text.value;
    let at = 0;
    for (let i = 1; i < line && at !== -1; i++) at = v.indexOf("\n", at) + 1 || -1;
    if (at < 0) return;
    let end = v.indexOf("\n", at);
    if (end < 0) end = v.length;
    text.focus();
    text.setSelectionRange(at, end);
    const lh = parseFloat(getComputedStyle(text).lineHeight) || 19;
    text.scrollTop = Math.max(0, (line - 4) * lh);
    sync();
  }

  // ---- state shown
  const dirty = () => !!file && text.value !== file.saved;
  function paintState() {
    if (!root) return;
    saveBtn.disabled = !file || !file.editable || !dirty();
    revertBtn.disabled = !file || !file.editable || text.value === file.opened;
    runBtn.disabled = !file || (!file.runnable && !run);
    runBtn.textContent = run ? "Stop" : "Run";
    runBtn.className = run ? "stop" : "go";
    runBtn.hidden = !(file && file.runnable) && !run;
    if (file) {
      const opt = [...select.options].find((o) => o.value === file.path);
      if (opt) opt.textContent = opt.dataset.label + (dirty() ? "  ●" : "");
    }
  }
  function message(textOrHtml, bad, html) {
    msgEl.className = `dc-msg${bad ? " bad" : ""}`;
    if (html) msgEl.innerHTML = textOrHtml;
    else msgEl.textContent = textOrHtml;
  }
  function paintSelect() {
    select.textContent = "";
    const group = (label, items) => {
      if (!items.length) return;
      const g = document.createElement("optgroup");
      g.label = label;
      for (const it of items) {
        const o = document.createElement("option");
        o.value = it.path;
        o.dataset.label = it.label;
        o.textContent = it.label;
        g.appendChild(o);
      }
      select.appendChild(g);
    };
    const behind = found.map((f) => ({ path: f.path, label: `${f.path}  (${f.why.join("; ")})` }));
    group("Behind the selected item", behind);
    group("Every file of the talk", files.filter((p) => !found.some((f) => f.path === p)).map((p) => ({ path: p, label: p })));
    if (file && ![...select.options].some((o) => o.value === file.path)) group("Open", [{ path: file.path, label: file.path }]);
    if (file) select.value = file.path;
  }
  function paintWhy() {
    if (!file) { whyEl.textContent = ""; return; }
    const f = found.find((x) => x.path === file.path);
    const parts = [];
    if (f) parts.push(f.why.join("; "));
    if (file.run && file.run.outputs.length) parts.push(`writes ${file.run.outputs.slice(0, 6).join(", ")}${file.run.outputs.length > 6 ? ` and ${file.run.outputs.length - 6} more` : ""}`);
    if (!file.editable) parts.push(`read only: ${file.why_not}`);
    whyEl.innerHTML = `<b>${esc(file.path)}</b>${parts.length ? "  " + esc(parts.join(".  ")) : ""}`;
    whyEl.title = whyEl.textContent;
  }

  // ---- opening, saving, reverting
  async function loadFiles() {
    const r = await api("GET", `/__code?${q({ deck: ctx.deck, find: JSON.stringify({ refs: [], names: [] }) })}`);
    if (r.ok) files = r.files;
  }
  function stash() {
    if (file && (dirty() || text.value !== file.opened)) buffers[file.path] = { text: text.value, sha: file.sha, saved: file.saved, opened: file.opened };
    else if (file) delete buffers[file.path];
  }
  async function openFile(path, keep) {
    stash();
    const behind = found.find((f) => f.path === path);
    const r = await api("GET", `/__code?${q({ deck: ctx.deck, file: path, for: (behind && behind.for) || forRef })}`);
    if (!r.ok) { message(r.message, true); paintSelect(); return false; }
    const buf = buffers[r.path];
    file = { path: r.path, sha: r.sha, saved: r.text, opened: r.text, editable: r.editable, why_not: r.why_not,
      runnable: r.runnable, run: r.run || null, language: r.language };
    let body = r.text;
    if (buf) {
      body = buf.text;
      file.opened = buf.opened;
      if (buf.sha !== r.sha) {
        file.sha = buf.sha;
        file.saved = buf.saved;
        message(`${r.path} changed on disk since you edited it here: saving would be refused.`, true);
        msgEl.insertAdjacentHTML("beforeend", '<button data-act="reload">load the file from disk</button>');
      } else if (buf.text !== buf.saved) message("unsaved text from before, not yet saved");
      else if (!keep) message("");
    } else if (!keep) message("");
    text.value = body;
    text.readOnly = !r.editable;
    lines = 0;
    if (file.run) {
      pyIn.value = localStorage.getItem(`deck-code:python:${TALK()}`) || file.run.python;
      argsIn.value = file.run.args;
      scriptEl.textContent = file.run.script;
      cwdEl.textContent = `in ${file.run.cwd === "." ? "the talk folder" : file.run.cwd}`;
      argsIn.title = file.run.from_record ? "Arguments from the record of the item's last run" : "No record names this script: no arguments known";
    }
    runRow.hidden = !file.runnable;
    paintSelect();
    paintWhy();
    paintText();
    text.scrollTop = 0;
    persistSoon();
    return true;
  }
  async function reloadFromDisk() {
    if (!file) return;
    if (dirty() && !window.confirm(`Drop your unsaved text in ${file.path} and load it from disk?`)) return;
    delete buffers[file.path];
    const path = file.path;
    file = null;
    await openFile(path);
    message(`loaded ${path} from disk`);
  }
  let saving = null;          // the save on its way: one at a time, so the next one carries the sha this one gets
  function save() {
    if (saving) return saving.then(() => (dirty() ? save() : true));
    saving = saveNow().finally(() => { saving = null; });
    return saving;
  }
  async function saveNow() {
    const f = file;
    const sent = text.value;     // what is written; text typed while it is on its way stays unsaved (and marked so)
    if (!f || !f.editable) return false;
    if (sent === f.saved) { message("no change to save"); return true; }
    const holds = window.DeckHolds, mark = {};
    if (holds) holds.add(mark);   // live reload waits for the reply
    let r;
    try { r = await api("POST", "/__code", { file: f.path, sha: f.sha, text: sent }); }
    finally { if (holds) holds.delete(mark); }
    if (!r.ok) {
      message(r.message, true);
      if (/changed on disk/.test(r.message)) msgEl.insertAdjacentHTML("beforeend", '<button data-act="reload">load the file from disk</button>');
      return false;
    }
    f.sha = r.sha;
    f.saved = sent;
    const b = buffers[f.path];
    if (file !== f && b) { b.sha = r.sha; b.saved = sent; }        // another file is shown now: its buffer learns it
    else if (file === f && text.value === sent) delete buffers[f.path];
    message(r.changed ? `saved ${f.path} ${now()} (logged in notes/code-edits.jsonl)` : "no change");
    paintState();
    persist();
    if (r.changed && !window.DeckWriter && /\.(m?js|css|json)$/i.test(f.path)) ctx.reloadAt(ctx.here());   // no live reload: do it here
    return true;
  }
  function revert() {
    if (!file || !file.editable) return;
    text.focus();
    text.select();
    insert(file.opened);                          // undoable with Cmd+Z
    text.setSelectionRange(0, 0);
    message("back to the text as it was when opened; save to keep it");
  }

  // ---- running
  const LOC = /File "([^"]+)", line (\d+)|((?:[\w./-]+\/)?[\w.-]+\.(?:py|js|mjs)):(\d+)(?::\d+)?/;
  function appendLines(list) {
    const frag = document.createDocumentFragment();
    for (const line of list) {
      const div = document.createElement("div");
      if (/^(Traceback|\w*Error\b|\w+Exception\b|\s+raise\b)/.test(line)) div.className = "err";
      const m = LOC.exec(line);
      if (m) {
        const path = m[1] || m[3];
        const n = m[2] || m[4];
        div.append(line.slice(0, m.index));
        const a = document.createElement("a");
        a.dataset.file = path;
        a.dataset.line = n;
        a.textContent = m[0];
        div.append(a, line.slice(m.index + m[0].length));
      } else div.textContent = line;
      frag.appendChild(div);
    }
    const atEnd = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 4;
    logEl.appendChild(frag);
    if (atEnd) logEl.scrollTop = logEl.scrollHeight;
  }
  function head(r) {
    const div = document.createElement("div");
    div.className = "cmd";
    div.textContent = `$ ${r.command}   (in ${r.cwd === "." ? "the talk folder" : r.cwd})`;
    logEl.appendChild(div);
  }
  async function startRun() {
    if (!file || !file.runnable || run) return;
    if (saving) await saving;
    if (dirty() && !(await save())) return;
    const python = pyIn.value.trim();
    const r = await api("POST", "/__run", { file: file.path, python, args: argsIn.value, cwd: file.run.cwd });
    if (!r.ok) { message(r.message, true); return; }
    logEl.textContent = "";
    head(r);
    run = { id: r.id, next: 0, timer: null, replay: false };
    lastRun = r.id;
    stateEl.className = "st";
    stateEl.textContent = "running...";
    message("");
    persist();
    paintState();
    poll();
  }
  async function poll() {
    if (!run) return;
    const r = await api("GET", `/__run?${q({ id: run.id, since: run.next })}`);
    if (!r.ok) {
      if (!run.replay) { stateEl.className = "st bad"; stateEl.textContent = r.message; }
      run = null;
      persist();
      paintState();
      return;
    }
    if (run.next === 0 && !logEl.firstChild) head(r);
    appendLines(r.lines);
    run.next = r.next;
    if (!r.done) {
      stateEl.textContent = `running... ${r.seconds} s`;
      run.timer = setTimeout(poll, 300);
      return;
    }
    finish(r);
  }
  function finish(r) {
    const replay = run && run.replay;
    run = null;
    stateEl.className = `st ${r.code === 0 ? "ok" : "bad"}`;
    const changed = r.changed.length ? `changed ${r.changed.length}: ${r.changed.slice(0, 8).join(", ")}${r.changed.length > 8 ? " ..." : ""}` : "changed no file";
    stateEl.textContent = `${r.code === 0 ? "done" : `exit ${r.code}`} in ${r.seconds} s; ${changed}`;
    stateEl.title = r.changed.join("\n");
    persist();
    paintState();
    if (replay) return;                            // output fetched again after a reload: the page is already current
    ctx.recheck();
    if (!window.DeckWriter && r.changed.length) refreshPage(r.changed);   // live reload does this when it is on
  }
  function refreshPage(changed) {
    const isImage = (p) => /\.(png|jpe?g|gif|svg|webp|avif)$/i.test(p);
    const used = changed.filter((p) => !isImage(p) && /^(data|js|css)\/|^index\.html$/.test(p));
    if (used.length) { ctx.reloadAt(ctx.here()); return; }
    const base = new URL(TALK(), window.location.href);
    for (const img of document.querySelectorAll(".reveal img[src]")) {
      const u = new URL(img.getAttribute("src"), window.location.href);
      const rel = decodeURIComponent(u.pathname.startsWith(base.pathname) ? u.pathname.slice(base.pathname.length) : u.pathname);
      if (changed.includes(rel)) { u.searchParams.set("v", Date.now()); img.src = u.pathname + u.search; }
    }
  }
  async function stopRun() {
    if (!run) return;
    await api("POST", "/__run", { stop: run.id });
    stateEl.textContent = "stopping...";
  }

  // ---- open and close; kept across reloads in this tab
  let persistTimer = null;
  const persistSoon = () => { clearTimeout(persistTimer); persistTimer = setTimeout(persist, 400); };
  function persist() {
    if (!ctx) return;
    stash();
    const keep = {};
    for (const [p, b] of Object.entries(buffers)) if (b.text.length < 1500000) keep[p] = b;
    sessionStorage.setItem(ctx.key("code"), JSON.stringify({
      open: !!root && !root.hidden, path: file && file.path, forRef, found, buffers: keep, run: lastRun, running: !!run && !run.replay,
      scroll: text ? text.scrollTop : 0, sel: text ? [text.selectionStart, text.selectionEnd] : [0, 0],
      state: stateEl ? stateEl.textContent : "", stateClass: stateEl ? stateEl.className : "" }));
  }
  let adopted = false;
  function adopt() {          // unsaved text kept in this tab (sessionStorage), also when the editor was closed
    if (adopted) return;
    adopted = true;
    const saved = JSON.parse(sessionStorage.getItem(ctx.key("code")) || "null");
    if (!saved) return;
    buffers = { ...(saved.buffers || {}), ...buffers };
    if (!found.length) { found = saved.found || []; forRef = saved.forRef || null; }
  }
  async function open(opts) {
    adopt();
    if (!root) build();
    root.hidden = false;
    document.documentElement.classList.add("deck-code");
    ctx.relayout();
    if (opts.candidates) { found = opts.candidates; forRef = opts.for || null; }
    if (!files.length) await loadFiles();
    const path = opts.path || (found[0] && found[0].path) || (file && file.path) || files[0];
    if (path && (!file || file.path !== path || opts.candidates)) await openFile(path);
    else paintSelect();
    persist();                                    // no focus: keys stay with the deck (M, C, Esc) until the code is clicked
  }
  function close() {
    if (!root || root.hidden) return;
    persist();
    root.hidden = true;
    document.documentElement.classList.remove("deck-code");
    ctx.relayout();
    persist();
  }
  async function restore() {
    const saved = JSON.parse(sessionStorage.getItem(ctx.key("code")) || "null");
    if (!saved || !saved.open) return;
    adopted = true;
    buffers = saved.buffers || {};
    found = saved.found || [];
    forRef = saved.forRef || null;
    await open({ path: saved.path });
    if (saved.scroll) { text.scrollTop = saved.scroll; sync(); }
    if (saved.sel) text.setSelectionRange(saved.sel[0], saved.sel[1]);
    if (saved.state) { stateEl.textContent = saved.state; stateEl.className = saved.stateClass || "st"; }
    if (saved.run) {                               // the last run's output (it may still be going)
      lastRun = saved.run;
      logEl.textContent = "";
      run = { id: saved.run, next: 0, timer: null, replay: !saved.running };
      paintState();
      poll();
    }
  }

  window.DeckCode = {
    init(context) { ctx = context; },
    open, close, restore,
    isOpen: () => !!root && !root.hidden,
    toggle: (opts) => (root && !root.hidden ? close() : open(opts || {})),
  };
})();
