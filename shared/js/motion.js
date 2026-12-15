// One switch for a deck's motion. Load it after d3 and before the deck's own modules.
//
//   on   (default)  everything moves as written
//   off             CSS transitions and animations end at once; d3 transitions take 0 ms; modules that ask
//                   (Motion.on, Motion.ms(ms), or a static flag of the deck's own) show
//                   each state's end instead of moving to it. Clicks stay: a fragment still appears on its click.
//
// Set the deck's default with <html data-motion="off">; the URL overrides it with ?motion=on or ?motion=off
// (?static, the older spelling used for screenshots, means off). Read once at load: reload to change it.
// Off also adds the class "static" to <html>, so a deck's CSS can key on it.

(function () {
  const params = new URLSearchParams(location.search);
  const html = document.documentElement;
  const asked = params.get("motion") ?? (params.has("static") ? "off" : null) ?? html.dataset.motion ?? "on";
  if (asked !== "on" && asked !== "off") throw new Error(`motion.js: motion must be "on" or "off", not "${asked}"`);
  const on = asked === "on";
  html.dataset.motion = asked;

  if (!on) {
    html.classList.add("static");
    const css = document.createElement("style");
    css.textContent = `
      html[data-motion="off"] *, html[data-motion="off"] *::before, html[data-motion="off"] *::after {
        transition-duration: 0s !important; transition-delay: 0s !important;
        animation-duration: 0s !important; animation-delay: 0s !important; animation-iteration-count: 1 !important;
        scroll-behavior: auto !important;
      }`;
    document.head.append(css);
    if (window.d3 && d3.transition && d3.selection) {
      // every d3 transition runs in 0 ms: those that set a duration or delay, and those that rely on d3's 250 ms default
      const T = d3.transition.prototype;
      const duration = T.duration, delay = T.delay;
      T.duration = function (...a) { return a.length ? duration.call(this, 0) : duration.call(this); };
      T.delay = function (...a) { return a.length ? delay.call(this, 0) : delay.call(this); };
      const make = d3.selection.prototype.transition;
      d3.selection.prototype.transition = function (...a) { return make.apply(this, a).duration(0); };
    }
  }

  window.Motion = { on, ms: (ms) => (on ? ms : 0) };
})();
