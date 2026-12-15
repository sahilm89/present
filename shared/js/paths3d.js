// Paths3D: rotatable 3-D paths in side-by-side panels, for any deck. Example: example-talk/ (scripts/export_example.py).
//
// Use: load after d3 and motion.js, and put an element on a slide
//     <div class="paths3d" data-src="data/<file>.json"></div>
// It mounts itself at load (or call Paths3D.mount(element, dataOrUrl)). It fills its parent's box, so put it inside the
// slide's .fig box. Drag a panel to rotate every panel of the element together; double-click to reset the view; click a
// series in the legend to hide or show it. "rotate" spins the view and is hidden when the deck's motion is off.
//
// The data file holds the numbers and the display settings, so the deck's HTML holds neither (README.md: numbers only
// from data/). Points are [up, x, y]: "up" is drawn vertically, x and y span the floor.
//   {
//     "panels": [ { "key": "naive", "title": "...", "subtitle": "...", "color": "#1b7837",
//                   "series": { "<series key>": { "mean": [[up, x, y], ...], "paths": [[[up, x, y], ...], ...] } } }, ... ],
//     "series": [ { "key": "...", "label": "...", "color": "#..." }, ... ],        legend order and colours
//     "rays":   [ { "label": "SMDV", "vector": [up, x, y], "color": "#..." }, ... ]  optional reference directions from 0
//               optional "length" per ray: its length as a fraction of extent.ray (default 1, every ray the same length)
//     "axes":   { "up": "label", "x": "label", "y": "label" },
//     "extent": { "up": [lo, hi], "plane": half-width of the floor, "ray": ray length },
//     "view":   { "yaw": radians, "pitch": radians }                               starting view
//   }
// Each mean path is drawn thick with an arrowhead at its end and a dot at its start, segments back to front, nearer ones
// darker and wider (a depth cue); "paths" are drawn thin and faint ("single paths" toggles them). Orthographic projection,
// equal units on all three axes. Colours come from the data; text and reference lines follow the theme (--text, --text-dim).
(function () {
  if (!window.d3) { console.error("paths3d.js: load d3 first"); return; }
  const motionOn = !window.Motion || window.Motion.on !== false;

  const css = `
    .p3d-wrap { width: 100%; height: 100%; display: flex; flex-direction: column; font-size: 22px; color: var(--text, currentColor); }
    .p3d-panels { display: flex; justify-content: space-around; flex: 1; min-height: 0; }
    .p3d-panel { display: flex; flex-direction: column; align-items: center; min-height: 0; }
    .p3d-title { font-size: 28px; font-weight: 600; }
    .p3d-sub { font-size: 19px; color: var(--text-dim, currentColor); margin-top: 2px; }
    .p3d-panel svg { cursor: grab; touch-action: none; }
    .p3d-panel svg:active { cursor: grabbing; }
    .p3d-floor { fill: rgba(128,128,128,0.07); stroke: rgba(128,128,128,0.45); stroke-width: 1.2; }
    .p3d-grid { fill: none; stroke: rgba(128,128,128,0.18); stroke-width: 1; }
    .p3d-axis { fill: none; stroke: var(--text-dim, #888); stroke-width: 1.5; stroke-dasharray: 4 5; }
    .p3d-axlabel { font-size: 20px; fill: var(--text-dim, #888); }
    .p3d-ray { fill: none; stroke-width: 2; stroke-dasharray: 7 6; opacity: 0.8; }
    .p3d-raylabel { font-size: 21px; font-weight: 600; }
    .p3d-single { fill: none; stroke-width: 1; opacity: 0.14; }
    .p3d-bar { display: flex; justify-content: space-between; align-items: center; gap: 16px; margin-top: 6px; flex-wrap: wrap; }
    .p3d-legend, .p3d-tools { display: flex; gap: 10px; flex-wrap: wrap; }
    .p3d-key, .p3d-btn { font: inherit; font-size: 20px; background: transparent; color: inherit; border: 1px solid rgba(128,128,128,0.5);
      border-radius: 6px; padding: 4px 12px; display: flex; align-items: center; gap: 8px; cursor: pointer; }
    .p3d-key.off { opacity: 0.35; }
    .p3d-btn.on { background: rgba(128,128,128,0.18); }
    .p3d-swatch { width: 26px; height: 6px; border-radius: 3px; display: inline-block; }`;
  if (!document.getElementById("paths3d-style")) {
    const style = document.createElement("style"); style.id = "paths3d-style"; style.textContent = css; document.head.append(style);
  }

  function mount(element, source) {
    const load = typeof source === "string" ? fetch(source).then((r) => r.json()) : Promise.resolve(source);
    return load.then((data) => draw(element, data)).catch((e) => {
      element.textContent = `paths3d: could not load ${typeof source === "string" ? source : "data"}`; console.error(e);
    });
  }

  function draw(element, data) {
    const view0 = { yaw: -0.75, pitch: 0.35, ...(data.view || {}) };
    const ext = { up: [-3, 3], plane: 3, ray: 2.5, ...(data.extent || {}) };
    const axes = { up: "", x: "", y: "", ...(data.axes || {}) };
    const state = { ...view0, hidden: new Set(), singles: true, spinning: false };
    let timer = null;

    element.innerHTML = "";
    // a slide that is not showing has no layout size; the slide's .fig box has its size in CSS
    const box = element.parentElement || element, cs = getComputedStyle(box);
    const W = parseFloat(cs.width) || box.clientWidth || 1600, H = parseFloat(cs.height) || box.clientHeight || 700;
    const wrap = d3.select(element).append("div").attr("class", "p3d-wrap");
    const panelsDiv = wrap.append("div").attr("class", "p3d-panels");
    const bar = wrap.append("div").attr("class", "p3d-bar");
    const nPanels = data.panels.length, svgW = Math.floor(W / nPanels) - 20, svgH = Math.max(200, H - 120);
    const seriesIndex = new Map(data.series.map((s, i) => [s.key, i]));

    // one scale and centre for the whole session, fitted at the starting tilt so that the floor (any turn) and the vertical
    // axis with its label fit; they do not change while dragging, so the picture turns without zooming
    const diag = Math.SQRT2 * ext.plane, cp0 = Math.cos(view0.pitch), sp0 = Math.abs(Math.sin(view0.pitch));
    const top = ext.up[1] * cp0 + 1.0, bottom = ext.up[0] * cp0 - diag * sp0 - 0.5;
    const scale = Math.min(svgW / (2 * diag + 1.0), svgH / (top - bottom)), centre = (top + bottom) / 2, midY = svgH / 2;

    function project(p) {                                   // p = [up, x, y] -> screen x, screen y (up), depth
      const [u, x, y] = p, cy = Math.cos(state.yaw), sy = Math.sin(state.yaw), cp = Math.cos(state.pitch), sp = Math.sin(state.pitch);
      const sx = x * cy - y * sy, d = x * sy + y * cy;
      return [sx, u * cp - d * sp, u * sp + d * cp];
    }

    function render() {
      panelsDiv.selectAll("svg").each(function (panel) {
        const svg = d3.select(this);
        const xy = (p) => { const q = project(p); return [svgW / 2 + scale * q[0], midY - scale * (q[1] - centre), q[2]]; };
        const s = scale;
        const line = (pts) => "M" + pts.map((p) => { const q = xy(p); return q[0].toFixed(1) + "," + q[1].toFixed(1); }).join("L");
        const layer = svg.select("g.p3d-scene").html("");
        const f = ext.up[0], P = ext.plane;

        layer.append("path").attr("class", "p3d-floor").attr("d", line([[f, -P, -P], [f, P, -P], [f, P, P], [f, -P, P], [f, -P, -P]]));
        for (let k = Math.ceil(-P + 0.01); k <= Math.floor(P - 0.01); k++) {
          layer.append("path").attr("class", "p3d-grid").attr("d", line([[f, k, -P], [f, k, P]]));
          layer.append("path").attr("class", "p3d-grid").attr("d", line([[f, -P, k], [f, P, k]]));
        }
        layer.append("path").attr("class", "p3d-axis").attr("d", line([[ext.up[0], 0, 0], [ext.up[1], 0, 0]]));
        [[[ext.up[1] + 0.3, 0, 0], axes.up], [[f, P + 0.45, 0], axes.x], [[f, 0, P + 0.45], axes.y]].forEach(([p, t]) => {
          if (!t) return; const q = xy(p);
          layer.append("text").attr("class", "p3d-axlabel").attr("x", q[0]).attr("y", q[1]).attr("text-anchor", "middle").text(t);
        });
        (data.rays || []).forEach((r) => {
          const v = r.vector, n = Math.hypot(...v) || 1, len = r.length ?? 1, end = v.map((c) => (ext.ray * len * c) / n);
          layer.append("path").attr("class", "p3d-ray").attr("stroke", r.color).attr("d", line([[0, 0, 0], end]));
          const q = xy(end.map((c) => 1.13 * c));
          layer.append("text").attr("class", "p3d-raylabel").attr("fill", r.color).attr("x", q[0]).attr("y", q[1]).attr("text-anchor", "middle").text(r.label);
        });

        const visible = data.series.filter((sr) => !state.hidden.has(sr.key) && panel.series[sr.key]);
        if (state.singles) visible.forEach((sr) => (panel.series[sr.key].paths || []).forEach((p) =>
          layer.append("path").attr("class", "p3d-single").attr("stroke", sr.color).attr("d", line(p))));
        const segs = [];
        visible.forEach((sr) => {
          const pts = panel.series[sr.key].mean.map(xy);
          for (let i = 0; i < pts.length - 1; i++) segs.push({ a: pts[i], b: pts[i + 1], z: (pts[i][2] + pts[i + 1][2]) / 2, color: sr.color, end: i === pts.length - 2 ? seriesIndex.get(sr.key) : null });
          segs.push({ dot: pts[0], z: pts[0][2], color: sr.color });
        });
        const zmin = d3.min(segs, (d) => d.z) ?? 0, zmax = d3.max(segs, (d) => d.z) ?? 1, near = (z) => (zmax > zmin ? (z - zmin) / (zmax - zmin) : 0.5);
        const uid = svg.attr("data-uid");
        segs.sort((u, v) => u.z - v.z).forEach((d) => {
          const t = near(d.z);
          if (d.dot) { layer.append("circle").attr("cx", d.dot[0]).attr("cy", d.dot[1]).attr("r", 5 + 3 * t).attr("fill", d.color).attr("opacity", 0.55 + 0.45 * t); return; }
          layer.append("line").attr("x1", d.a[0]).attr("y1", d.a[1]).attr("x2", d.b[0]).attr("y2", d.b[1]).attr("stroke", d.color)
            .attr("stroke-width", 4 + 4 * t).attr("stroke-linecap", "round").attr("opacity", 0.55 + 0.45 * t)
            .attr("marker-end", d.end !== null ? `url(#p3d-${uid}-arrow-${d.end})` : null);
        });
      });
    }

    function setSpin(on) {
      state.spinning = on && motionOn;
      spin.classed("on", state.spinning).text(state.spinning ? "stop rotating" : "rotate");
      if (timer) { timer.stop(); timer = null; }
      if (state.spinning) { let last = 0; timer = d3.timer((t) => { state.yaw += (t - last) * 0.0004; last = t; render(); }); }
    }

    data.panels.forEach((panel, k) => {
      const cell = panelsDiv.append("div").attr("class", "p3d-panel").style("width", `${svgW}px`);
      if (panel.title) cell.append("div").attr("class", "p3d-title").style("color", panel.color || null).text(panel.title);
      if (panel.subtitle) cell.append("div").attr("class", "p3d-sub").text(panel.subtitle);
      const uid = `${Math.random().toString(36).slice(2, 8)}${k}`;
      const svg = cell.append("svg").datum(panel).attr("data-uid", uid).attr("width", svgW).attr("height", svgH).attr("viewBox", `0 0 ${svgW} ${svgH}`);
      const defs = svg.append("defs");
      data.series.forEach((sr, i) => defs.append("marker").attr("id", `p3d-${uid}-arrow-${i}`).attr("viewBox", "0 0 10 10").attr("refX", 6).attr("refY", 5)
        .attr("markerWidth", 3.2).attr("markerHeight", 3.2).attr("orient", "auto-start-reverse").append("path").attr("d", "M0,0L10,5L0,10z").attr("fill", sr.color));
      svg.append("rect").attr("width", svgW).attr("height", svgH).attr("fill", "transparent");
      svg.append("g").attr("class", "p3d-scene");
      svg.call(d3.drag().on("start", () => setSpin(false)).on("drag", (ev) => {
        state.yaw += ev.dx * 0.008; state.pitch = Math.max(-1.45, Math.min(1.45, state.pitch + ev.dy * 0.008)); render();
      })).on("dblclick", () => { Object.assign(state, view0); render(); });
    });

    const legend = bar.append("div").attr("class", "p3d-legend");
    data.series.forEach((sr) => {
      const key = legend.append("button").attr("class", "p3d-key").on("click", () => {
        state.hidden.has(sr.key) ? state.hidden.delete(sr.key) : state.hidden.add(sr.key); key.classed("off", state.hidden.has(sr.key)); render();
      });
      key.append("span").attr("class", "p3d-swatch").style("background", sr.color);
      key.append("span").text(sr.label);
    });
    const tools = bar.append("div").attr("class", "p3d-tools");
    tools.append("button").attr("class", "p3d-btn on").text("single paths").on("click", function () {
      state.singles = !state.singles; d3.select(this).classed("on", state.singles); render();
    });
    const spin = tools.append("button").attr("class", "p3d-btn").text("rotate").on("click", () => setSpin(!state.spinning));
    if (!motionOn) spin.style("display", "none");
    tools.append("button").attr("class", "p3d-btn").text("reset view").on("click", () => { Object.assign(state, view0); render(); });
    if (window.Reveal && Reveal.on) Reveal.on("slidechanged", (ev) => { if (!ev.currentSlide.contains(element)) setSpin(false); });
    render();
    return { render, state };
  }

  function mountAll() { document.querySelectorAll(".paths3d[data-src]").forEach((el) => mount(el, el.dataset.src)); }
  window.Paths3D = { mount };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountAll); else mountAll();
})();
