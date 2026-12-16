// Numbers on slides and in speaker notes, filled from the talk's data files, so no number is typed into a deck
// (talks/CLAUDE.md, "Numbers"). Any talk:
//
//   <span data-num="numbers:n.worms" data-fmt="d"></span>     the value at n.worms in data/numbers.json, as an integer
//   <script src="../shared/js/nums.js"></script>              after d3/motion, before the deck's own scripts
//   <script> DeckNums.fill().then(() => Reveal.initialize({...})) </script>
//
// data-num is "file:path": file is data/<file>.json (or a path from the talk folder ending in .json), path is dot
// separated, with numbers for list items ("curves.2.12.0"). Filling before Reveal.initialize lets the notes plugin and
// the rehearsal strip see the filled text. In markdown (shared/tools/md_deck.py) the same span is {{numbers:n.worms|d}}.
//
// Formats (data-fmt; one grammar, also checked by shared/tools/check_numbers.py): a base and an optional digit count.
//   f<k>  fixed, k decimals (f1 = 2.3)            s<k>  signed, k decimals (+0.42, −0.42)
//   d     integer (rounded)                       d,    integer with thousands separated by a thin space (12 345)
//   pct   percent of a fraction, 0 decimals ("42 %", a no-break space); pct1 with one decimal
//   p     p-value: "< 0.001", 3 decimals below 0.01, else 2
//   x     fold, 1 decimal ("2.3×"); x<k> with k decimals
//   e<k>  scientific, k decimals ("1.2 × 10⁻³")    raw   the value as written in the file
// No data-fmt: a number as JavaScript writes it, text as it is. Negative numbers get a true minus (−).
// A value that cannot be found logs an error, leaves the span empty and marks it .num-missing; DeckNums.errors lists
// them. Edit mode (shared/js/edit.js) shows a number's file, path, value and the script that wrote it on hover.
window.DeckNums = (function () {
  const cache = {};
  const errors = [];
  const GRAMMAR = /^(f|s|d|pct|p|x|e|raw)(\d?)(,?)$/;
  const SUP = { "-": "⁻", 0: "⁰", 1: "¹", 2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹" };
  const minus = (s) => s.replace(/^-/, "−");

  function format(v, fmt) {
    if (typeof v !== "number" || !fmt) return typeof v === "number" ? minus(String(v)) : String(v);
    const m = GRAMMAR.exec(fmt);
    if (!m) throw new Error(`unknown format "${fmt}"`);
    const [, base, digits, comma] = m;
    const k = digits === "" ? null : Number(digits);
    switch (base) {
      case "f": return minus(v.toFixed(k ?? 2));
      case "s": return (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(k ?? 2);
      case "d": {
        const s = String(Math.round(v));
        return minus(comma ? s.replace(/\B(?=(\d{3})+(?!\d))/g, " ") : s);
      }
      case "pct": return minus((v * 100).toFixed(k ?? 0)) + "\u00a0%";
      case "p": return v < 0.001 ? "< 0.001" : v < 0.01 ? v.toFixed(3) : v.toFixed(2);
      case "x": return minus(v.toFixed(k ?? 1)) + "×";
      case "e": {
        const [mant, exp] = v.toExponential(k ?? 1).split("e");
        return `${minus(mant)} × 10${String(Number(exp)).replace(/./g, (c) => SUP[c])}`;
      }
      case "raw": return String(v);
    }
  }

  function url(file) {
    return /\.json$/.test(file) ? file : `data/${file}.json`;
  }

  function load(file) {
    if (!cache[file]) {
      cache[file] = fetch(url(file)).then((r) => {
        if (!r.ok) throw new Error(`${url(file)}: ${r.status}`);
        return r.json();
      });
    }
    return cache[file];
  }

  // The value data-num names, or undefined (and the reason in .error).
  async function value(spec) {
    const cut = spec.indexOf(":");
    const file = spec.slice(0, cut), path = spec.slice(cut + 1);
    let v = await load(file);
    for (const key of path.split(".")) v = v == null ? undefined : v[key];
    return v;
  }

  async function fill(root) {
    const els = Array.from((root || document).querySelectorAll("[data-num]"));
    await Promise.all(els.map(async (el) => {
      const spec = el.dataset.num;
      let text = null, problem = null;
      try {
        const v = await value(spec);
        if (v === undefined || v === null || typeof v === "object") problem = "no value";
        else text = format(v, el.dataset.fmt || "");
      } catch (e) {
        problem = e.message;
      }
      if (problem) {
        errors.push({ num: spec, problem });
        console.error(`nums.js: ${spec}: ${problem}`);
        el.textContent = "";
        el.classList.add("num-missing");
      } else {
        el.textContent = text;
        el.classList.remove("num-missing");
      }
    }));
    return errors;
  }

  // The file's meta block (script, sources, hashes; shared/tools/provenance.py), for edit mode's hover.
  async function meta(file) {
    try { return (await load(file)).meta || null; } catch (e) { return null; }
  }

  return { fill, format, value, meta, url, errors, GRAMMAR };
})();
