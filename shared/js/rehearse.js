// Rehearsal view, shared by every talk: the current slide's spoken notes in a strip under the deck, with a timer and
// the pace against the slide's own word budget. A tool for practising, never part of the presentation.
//
//   <script src="../shared/js/rehearse.js"></script>        (after reveal.js; data-wpm="140" to change the rate)
//
// Off by default. On with ?rehearse in the URL, or the R key. Never on in a ?print-pdf export.
// Keys:  R  show or hide the strip        Q  show or hide the bracketed Q&A detail        T  reset the timers
//        E  edit this slide's notes in the strip; Cmd/Ctrl+S saves them into the deck's file, Esc cancels. Saving needs
//           the deck served by shared/serve.py (it writes the file, or slides.md for a talk written in markdown, and logs
//           every edit in <talk>/notes/note-edits.jsonl); it refuses if the notes changed on disk since the page loaded.
//           The word count follows the text as you type. A number bound to data (<span data-num>) shows in the editor
//           as {{file:path|fmt}} and stays bound; type one to bind a new number (shared/js/nums.js).
//
// Spoken text follows the repo's convention: anything in [square brackets] inside a speaker note is not spoken
// (shared/tools/word_counts.py applies the same rule), so the strip dims it and leaves it out of every count.
//
// The deck is not overlaid: while the strip is open the deck's height shrinks and reveal.js rescales it, so no slide
// content is covered. Nothing here touches the deck's own CSS; the styles below are injected and scoped.

(function () {
  const script = document.currentScript;
  const WPM = Number((script && script.dataset.wpm) || 140);
  const BAR_VH = 27;
  if (/print-pdf|[?&]receiver\b/.test(window.location.search) || window.top !== window) return;   // not in a PDF or the speaker view's previews

  const CSS = `
  .rehearse-bar {
    position: fixed; left: 0; right: 0; bottom: 0; height: ${BAR_VH}vh; box-sizing: border-box;
    display: none; gap: 2vw; padding: 1.2vh 2vw; z-index: 60;
    background: #000; border-top: 1px solid #3A3A3A; color: #EDEDED;
    font: 400 1.05vw/1.5 -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
  }
  html.rehearsing .rehearse-bar { display: flex; }
  html.rehearsing .reveal { height: ${100 - BAR_VH}vh !important; }
  .rehearse-notes { flex: 1 1 auto; overflow-y: auto; }
  .rehearse-notes .detail { color: #8A8A8A; }
  .rehearse-notes .detail.hidden { display: none; }
  .rehearse-notes .none { color: #8A8A8A; font-style: italic; }
  .rehearse-notes textarea {
    width: 100%; height: 100%; box-sizing: border-box; resize: none; padding: 0.6vh 0.6vw;
    background: #111; color: #EDEDED; border: 1px solid #4FB3BF; border-radius: 4px; font: inherit;
  }
  .rehearse-side .editing { color: #4FB3BF; }
  .rehearse-side .problem { color: #D17D2E; }
  .rehearse-side {
    flex: 0 0 15vw; border-left: 1px solid #3A3A3A; padding-left: 1.5vw;
    color: #8A8A8A; font-size: 0.95vw; line-height: 1.75;
  }
  .rehearse-side b { color: #EDEDED; font-weight: 600; }
  .rehearse-side .over { color: #D17D2E; }
  .rehearse-side .under { color: #4FB3BF; }
  .rehearse-side .keys { margin-top: 0.6vh; font-size: 0.8vw; color: #5E5E5E; }
  `;

  // A note's spoken parts and its bracketed detail, in order. The same rule as shared/tools/word_counts.py.
  function parts(text) {
    const out = [];
    let last = 0;
    for (const match of text.matchAll(/\[[^\]]*\]/g)) {
      if (match.index > last) out.push({ kind: "spoken", text: text.slice(last, match.index) });
      out.push({ kind: "detail", text: match[0] });
      last = match.index + match[0].length;
    }
    if (last < text.length) out.push({ kind: "spoken", text: text.slice(last) });
    return out;
  }

  const noteText = (slide) => {
    const aside = slide && slide.querySelector("aside.notes");
    return aside ? aside.textContent.replace(/\s+/g, " ").trim() : "";
  };
  // The notes as they are edited: text, with each number bound to data written as {{file:path|fmt}}.
  function noteSource(node) {
    let out = "";
    for (const child of node.childNodes) {
      if (child.nodeType === Node.TEXT_NODE) out += child.data;
      else if (child.nodeType !== Node.ELEMENT_NODE) continue;
      else if (child.dataset && child.dataset.num) out += `{{${child.dataset.num}${child.dataset.fmt ? "|" + child.dataset.fmt : ""}}}`;
      else out += noteSource(child);
    }
    return out;
  }
  const spokenWords = (text) => parts(text).filter((p) => p.kind === "spoken").map((p) => p.text).join(" ")
    .split(/\s+/).filter(Boolean).length;
  const target = (n) => (n / WPM) * 60;
  const clock = (seconds) => {
    const s = Math.max(0, Math.round(seconds));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };

  let bar = null;
  let notesEl = null;
  let sideEl = null;
  let ticking = null;
  let detail = false;
  let talkStart = null;
  let slideStart = null;
  let editing = null;   // { slide, index, original, area, hold } while the notes are being edited
  let status = "";      // the last save's outcome, shown in the side panel
  // Unsaved notes are never dropped by moving on: a slide change or a reload keeps them as a draft in this tab (until
  // saved, or dropped with Esc), and live reload (live.js) waits while notes are being edited.
  const holds = (window.DeckHolds = window.DeckHolds || new Set());
  const draftKey = (i) => `deck-notes-draft:${window.location.pathname}:${i}`;
  const flat = (t) => t.replace(/\s+/g, " ").trim();
  function keepDraft() {
    if (!editing) return false;
    const changed = flat(editing.area.value) !== editing.original;
    if (changed) sessionStorage.setItem(draftKey(editing.index), JSON.stringify({ original: editing.original, text: editing.area.value }));
    else sessionStorage.removeItem(draftKey(editing.index));
    return changed;
  }
  function endEdit() {
    if (editing) holds.delete(editing.hold);
    editing = null;
  }
  window.addEventListener("beforeunload", keepDraft);

  // Slides up to a divider titled "Backup" are the talk; the rest are resources (the repo's convention).
  function talkSlides() {
    const all = [...document.querySelectorAll(".reveal .slides > section")];
    const divider = all.findIndex((s) => {
      const h = s.querySelector("h1, h2");
      return h && h.textContent.trim() === "Backup";
    });
    return divider === -1 ? all : all.slice(0, divider);
  }

  function build() {
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.appendChild(style);
    bar = document.createElement("div");
    bar.className = "rehearse-bar";
    bar.innerHTML = '<div class="rehearse-notes"></div><div class="rehearse-side"></div>';
    document.body.appendChild(bar);
    notesEl = bar.querySelector(".rehearse-notes");
    sideEl = bar.querySelector(".rehearse-side");
  }

  function paint() {
    if (!document.documentElement.classList.contains("rehearsing")) return;
    const slide = window.Reveal.getCurrentSlide();
    if (editing && editing.slide !== slide) {               // moved on: the unsaved text is kept as a draft
      const n = editing.index + 1;
      if (keepDraft()) status = `unsaved notes of slide ${n} kept: go back to it and press E`;
      endEdit();
    }
    const text = editing ? editing.area.value : noteText(slide);
    if (!editing) {   // while editing, the textarea stays in place and only the side panel repaints
      notesEl.textContent = "";
      if (!text) {
        const none = document.createElement("span");
        none.className = "none";
        none.textContent = "no speaker notes on this slide";
        notesEl.appendChild(none);
      } else {
        for (const part of parts(text)) {
          const span = document.createElement("span");
          span.className = part.kind === "detail" ? `detail${detail ? "" : " hidden"}` : "";
          span.textContent = part.text + " ";
          notesEl.appendChild(span);
        }
      }
    }

    const all = [...document.querySelectorAll(".reveal .slides > section")];
    const talk = talkSlides();
    const index = all.indexOf(slide);
    const isBackup = index >= talk.length;
    const fragments = slide ? slide.querySelectorAll(".fragment").length : 0;
    const shown = slide ? slide.querySelectorAll(".fragment.visible").length : 0;
    const n = spokenWords(text);
    const slideTarget = target(n);
    const onSlide = slideStart ? (Date.now() - slideStart) / 1000 : 0;
    const talkTarget = talk.reduce((sum, s) => sum + target(spokenWords(noteText(s))), 0);
    const elapsed = talkStart ? (Date.now() - talkStart) / 1000 : 0;
    const pace = (value, goal) => (goal > 0 && value > goal ? "over" : "under");

    sideEl.innerHTML = `
      <div>slide <b>${index + 1}</b> of ${all.length}${isBackup ? " &middot; backup" : ""}</div>
      <div>clicks <b>${shown}</b> of ${fragments}</div>
      <div><b>${n}</b> words &middot; ${clock(slideTarget)} at ${WPM} wpm</div>
      <div>this slide <b class="${pace(onSlide, slideTarget)}">${clock(onSlide)}</b></div>
      <div>talk <b class="${pace(elapsed, talkTarget)}">${clock(elapsed)}</b> of ${clock(talkTarget)}</div>
      ${editing ? '<div class="editing">editing: &#8984;S save &middot; Esc cancel</div>' : ""}
      ${status ? `<div class="${/^saved/.test(status) ? "editing" : "problem"}">${status}</div>` : ""}
      <div class="keys">R strip &middot; Q detail &middot; T reset &middot; E edit</div>`;
  }

  // ---- editing the current slide's notes (saved by shared/serve.py)
  function startEdit() {
    const slide = window.Reveal.getCurrentSlide();
    const aside = slide && slide.querySelector("aside.notes");
    if (!aside) { status = "this slide has no notes element to edit"; return paint(); }
    const all = [...document.querySelectorAll(".reveal .slides > section")];
    const original = noteSource(aside).replace(/\s+/g, " ").trim();
    const area = document.createElement("textarea");
    const index = all.indexOf(slide);
    const draft = JSON.parse(sessionStorage.getItem(draftKey(index)) || "null");
    area.value = draft ? draft.text : original;
    area.spellcheck = true;
    notesEl.textContent = "";
    notesEl.appendChild(area);
    editing = { slide, aside, index, original, area, hold: {} };
    holds.add(editing.hold);
    status = !draft ? "" : draft.original === original ? "your unsaved notes are back (Esc drops them)"
      : "your unsaved notes are back, but this slide's notes changed on disk since: check before saving (Esc drops yours)";
    area.addEventListener("input", paint);
    area.addEventListener("keydown", (event) => {
      event.stopPropagation();   // typing never drives the deck or the strip's own keys
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") { event.preventDefault(); saveEdit(); }
      else if (event.key === "Escape") { event.preventDefault(); cancelEdit(); paint(); }
    });
    area.focus();
    paint();
  }

  function cancelEdit() {      // Esc: the edit and any draft of it are dropped
    if (editing) sessionStorage.removeItem(draftKey(editing.index));
    endEdit();
  }

  async function saveEdit() {
    const { aside, index, original, area } = editing;
    const text = area.value.replace(/\s+/g, " ").trim();
    status = "saving...";
    area.readOnly = true;      // what is saved is what is shown: no typing while it is on its way
    paint();
    try {
      const response = await fetch("/__notes", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Deck-Writer": window.DeckWriter || "",
          "X-Deck-Token": window.DeckToken || "" },
        body: JSON.stringify({ deck: window.location.pathname, index, original, text }),
      });
      const reply = await response.json().catch(() => ({ message: `the server answered ${response.status}` }));
      if (!response.ok) { area.readOnly = false; status = reply.message || `not saved (${response.status})`; return paint(); }
      if (reply.html != null) {   // the page now shows what the file holds, numbers filled from data/
        aside.innerHTML = reply.html;
        if (window.DeckNums) await window.DeckNums.fill(aside);
      } else aside.textContent = text;
      sessionStorage.removeItem(draftKey(index));
      endEdit();
      status = `saved ${new Date().toLocaleTimeString()}`;
    } catch (error) {
      area.readOnly = false;
      status = "not saved: serve the deck with shared/serve.py to save notes";
    }
    paint();
  }

  function enable() {
    if (!bar) build();
    document.documentElement.classList.add("rehearsing");
    if (!talkStart) talkStart = Date.now();
    slideStart = Date.now();
    window.Reveal.layout();
    paint();
    ticking = window.setInterval(paint, 250);
  }

  function disable() {
    if (editing) { keepDraft(); endEdit(); }      // closed mid-edit: kept as a draft, not dropped
    document.documentElement.classList.remove("rehearsing");
    window.clearInterval(ticking);
    ticking = null;
    window.Reveal.layout();
  }

  function toggle() {
    if (document.documentElement.classList.contains("rehearsing")) disable();
    else enable();
  }

  function start() {
    const reveal = window.Reveal;
    if (!reveal) return;
    reveal.on("slidechanged", () => {
      slideStart = Date.now();
      paint();
    });
    reveal.on("fragmentshown", paint);
    reveal.on("fragmenthidden", paint);
    document.addEventListener("keydown", (event) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (editing) return;   // the textarea handles its own keys
      const t = event.target;
      if (t && (t.isContentEditable || /^(input|textarea|select)$/i.test(t.tagName || ""))) return;   // typing elsewhere (edit mode)
      if (key === "e" && document.documentElement.classList.contains("rehearsing")) { event.preventDefault(); startEdit(); }
      else if (key === "r") toggle();
      else if (key === "q" && document.documentElement.classList.contains("rehearsing")) {
        detail = !detail;
        paint();
      } else if (key === "t" && document.documentElement.classList.contains("rehearsing")) {
        talkStart = Date.now();
        slideStart = Date.now();
        paint();
      }
    });
    if (/[?&]rehearse\b/.test(window.location.search)) enable();
  }

  if (window.Reveal && window.Reveal.isReady && window.Reveal.isReady()) start();
  else document.addEventListener("DOMContentLoaded", () => window.setTimeout(start, 0));

  window.Rehearse = { enable, disable, toggle };
})();
