# Vendored front-end libraries

Every talk loads these from local files; nothing is fetched from a CDN at runtime
(see the top-level README.md).

| Library | Version | npm release date | Files kept |
|---|---|---|---|
| reveal.js | 5.2.1 (exact) | 2025-03-28 | `dist/reset.css`, `dist/reveal.css`, `dist/reveal.js` (+ `.map`), `plugin/notes/notes.js`, `LICENSE` |
| d3 | 7.9.0 (exact) | 2024-03-12 | `d3.min.js`, `LICENSE` |
| qrcode-terminal | 0.12.0 (the copy bundled with npm 10.9.0) | 2018-03-20 | `QRCode/` (Kazuhiko Arase's QR encoder, MIT per its header), `LICENSE` (the package's, Apache 2.0) |

qrcode-terminal is not loaded by any deck: export scripts use it to write QR codes as SVG
(a talk's own export script). It was copied from
`/usr/local/lib/node_modules/npm/node_modules/qrcode-terminal/` (npm 10.9.0); `npm pack
qrcode-terminal@0.12.0` gives identical files (checked 2026-10-21).

reveal.js themes are deliberately not vendored: they `@import` web fonts. The deck uses
`shared/theme/black.css` instead. `fonts/` is empty by design for now; `black.css` uses a
system sans stack (Helvetica Neue, Helvetica, Arial, sans-serif).

## Reproduce

`package.json` and `package-lock.json` here pin both versions. From a scratch directory
holding copies of them:

    npm install --save-exact --no-audit --no-fund
    cp node_modules/reveal.js/dist/{reset.css,reveal.css,reveal.js,reveal.js.map} <talks>/shared/vendor/reveal.js/dist/
    cp node_modules/reveal.js/plugin/notes/notes.js <talks>/shared/vendor/reveal.js/plugin/notes/
    cp node_modules/reveal.js/LICENSE <talks>/shared/vendor/reveal.js/
    cp node_modules/d3/dist/d3.min.js node_modules/d3/LICENSE <talks>/shared/vendor/d3/

Do not keep `node_modules/` inside `talks/`.

## Offline check (2026-10-20)

Absolute URLs in the vendored files are inert: license-header comments (revealjs.com,
hakim.se, d3js.org, meyerweb.com), XML namespace identifiers in d3 (w3.org), and
documentation links inside marked error strings in `notes.js`. No vendored CSS contains
`@import` or `url()`. The notes plugin opens `about:blank` and writes its speaker view
inline.

## SHA-256

```
1aa8e84c9cabcbfe4d95b19879fe48b9c2c5e6d54574cbe679bc22edb9fe12b6  reveal.js/dist/reset.css
68f915a11ebf7203c0446576b7e952ff61c5dd02134a8a226ffaf62ed42136d2  reveal.js/dist/reveal.css
46538b52db48724192f59bf46f5e851a18e302777c46f4a34c32709d010d6a29  reveal.js/dist/reveal.js
efc7124c64b0ad83c7b6f2cf8fd55190eac2e0c8690929e5ad2136dcbff43cfc  reveal.js/dist/reveal.js.map
df1201d19d03241a2897d39c3d38768177df1cbd4bde06327b321cb83461ae89  reveal.js/plugin/notes/notes.js
f2094bbf6141b359722c4fe454eb6c4b0f0e42cc10cc7af921fc158fceb86539  d3/d3.min.js
4d055652012b341e0f0ca30195eebc332c6b25a8d4281ab8fc6b87b702798091  package.json
96202fc5ca9b30ba8b9aea3b9a33c25b427b82206b992cfc1364a322a6af41bd  package-lock.json
```
